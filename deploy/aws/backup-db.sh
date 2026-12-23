#!/usr/bin/env bash
# 떼돈 Postgres 자동 백업.
#   컨테이너 안 pg_dump(-Fc) → SHA-256 체크섬 → 임시 파일을 원자적으로 이동 → 보관 기간 정리 → (선택) S3 업로드
#
# 사용:
#   deploy/aws/backup-db.sh [--dry-run] [--help]
#
# 설정은 환경변수 또는 /opt/ttedon/backup.env 로 준다 (deploy/aws/backup.env.example 참고).
#   BACKUP_DIR              백업 저장 디렉터리 (기본 /var/backups/ttedon)
#   BACKUP_RETENTION_DAYS   로컬 보관 일수 (기본 14, 1 이상 정수)
#   BACKUP_S3_URI           선택. s3://버킷/경로/ — 비어 있으면 업로드를 건너뛴다. 자격증명은 코드·파일에 두지 않는다
#   TTEDON_DB_MODE          docker(기본, 서버) | local(개발·시험: PATH의 pg_dump + libpq PG* 환경변수)
#   DB_SERVICE              docker 모드의 compose 서비스 이름 (기본 db)
#   DB_NAME                 local 모드에서만: pg_dump --dbname (비우면 PGDATABASE 사용)
#
# 비밀번호는 쓰지 않는다: docker 모드의 pg_dump는 db 컨테이너 안에서 로컬 소켓(trust)으로 실행된다.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/ttedon}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
BACKUP_S3_URI="${BACKUP_S3_URI:-}"
TTEDON_DB_MODE="${TTEDON_DB_MODE:-docker}"
DB_SERVICE="${DB_SERVICE:-db}"
FILE_PREFIX="ttedon-db-"

DRY_RUN=0
TMP_DUMP=""
TMP_SHA=""

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
err() { printf '[%s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die() { err "$*"; exit 1; }

cleanup() {
  if [ -n "$TMP_DUMP" ]; then rm -f -- "$TMP_DUMP"; fi
  if [ -n "$TMP_SHA" ]; then rm -f -- "$TMP_SHA"; fi
}
trap cleanup EXIT

usage() {
  cat <<'EOF'
사용법: backup-db.sh [--dry-run] [--help]

떼돈 Postgres를 custom 포맷(-Fc)으로 덤프해 SHA-256 체크섬과 함께 BACKUP_DIR에 저장한다.
보관 기간이 지난 로컬 백업을 정리하고, BACKUP_S3_URI가 있으면 같은 이름으로 S3에 올린다.

  --dry-run   pg_dump·삭제·업로드 없이 실행 계획만 출력한다
  --help      이 도움말

환경변수: BACKUP_DIR, BACKUP_RETENTION_DAYS, BACKUP_S3_URI, TTEDON_DB_MODE(docker|local), DB_SERVICE, DB_NAME
EOF
}

sha256_hex() {
  local file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$file" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$file" | awk '{print $1}'
  else
    err "sha256sum 또는 shasum 명령이 필요합니다"
    return 1
  fi
}

prune_old_backups() {
  local retention_min=$(( BACKUP_RETENTION_DAYS * 1440 ))
  local removed=0
  local f s

  # 비정상 종료로 남은 하루 이상 된 임시 파일(.partial) 정리
  find "$BACKUP_DIR" -maxdepth 1 -type f -name ".${FILE_PREFIX}*.partial.*" -mmin +1440 -delete 2>/dev/null || true

  # 보관 기간이 지난 백업은 체크섬 파일과 함께 지운다
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    rm -f -- "$f" "${f}.sha256"
    log "정리: 보관 기간(${BACKUP_RETENTION_DAYS}일) 경과로 삭제 $f"
    removed=$((removed + 1))
  done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name "${FILE_PREFIX}*.dump" -mmin +"$retention_min" | sort)

  # 짝이 되는 dump가 없는 체크섬 파일도 보관 기간이 지나면 정리
  while IFS= read -r s; do
    [ -n "$s" ] || continue
    if [ ! -f "${s%.sha256}" ]; then
      rm -f -- "$s"
      log "정리: 짝 없는 체크섬 삭제 $s"
    fi
  done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name "${FILE_PREFIX}*.dump.sha256" -mmin +"$retention_min" | sort)

  log "정리 완료: 삭제한 백업 ${removed}개 (보관 ${BACKUP_RETENTION_DAYS}일)"
}

upload_to_s3() {
  local dump="$1" sha="$2"
  if [ -z "$BACKUP_S3_URI" ]; then
    log "S3 업로드 건너뜀 (BACKUP_S3_URI 없음)"
    return 0
  fi
  if ! command -v aws >/dev/null 2>&1; then
    err "BACKUP_S3_URI가 설정됐지만 aws CLI가 없습니다. 로컬 백업은 남아 있습니다: $dump"
    return 1
  fi
  local dest
  dest="${BACKUP_S3_URI}$(basename "$dump")"
  log "S3 업로드 시작: $dest"
  if ! aws s3 cp "$dump" "$dest" --only-show-errors; then
    err "S3 업로드 실패: $dest (로컬 백업은 남아 있습니다)"
    return 1
  fi
  if ! aws s3 cp "$sha" "${dest}.sha256" --only-show-errors; then
    err "S3 체크섬 업로드 실패: ${dest}.sha256 (로컬 백업은 남아 있습니다)"
    return 1
  fi
  log "S3 업로드 완료: $dest"
}

# ---------------------------------------------------------------- 인자
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help) usage; exit 0 ;;
    *)
      err "알 수 없는 인자: $1"
      usage >&2
      exit 2
      ;;
  esac
  shift
done

# ---------------------------------------------------------------- 설정 검사
case "$BACKUP_RETENTION_DAYS" in
  ''|*[!0-9]*) die "BACKUP_RETENTION_DAYS는 1 이상의 정수여야 합니다: $BACKUP_RETENTION_DAYS" ;;
esac
if [ "$BACKUP_RETENTION_DAYS" -lt 1 ]; then
  die "BACKUP_RETENTION_DAYS는 1 이상의 정수여야 합니다: $BACKUP_RETENTION_DAYS"
fi

case "$TTEDON_DB_MODE" in
  docker|local) ;;
  *) die "TTEDON_DB_MODE는 docker 또는 local만 됩니다: $TTEDON_DB_MODE" ;;
esac

if [ -n "$BACKUP_S3_URI" ]; then
  case "$BACKUP_S3_URI" in
    s3://*) ;;
    *) die "BACKUP_S3_URI는 s3://버킷/경로/ 형식이어야 합니다: $BACKUP_S3_URI" ;;
  esac
  s3_rest="${BACKUP_S3_URI#s3://}"
  s3_bucket="${s3_rest%%/*}"
  if [ -z "$s3_bucket" ]; then
    die "BACKUP_S3_URI에 버킷 이름이 없습니다: $BACKUP_S3_URI"
  fi
  case "$BACKUP_S3_URI" in
    */) ;;
    *) BACKUP_S3_URI="${BACKUP_S3_URI}/" ;;
  esac
fi

# ---------------------------------------------------------------- 덤프 명령
COMPOSE=()
INNER_PG_DUMP='pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -Z 6 --no-owner --no-privileges'
DUMP_CMD=()

if [ "$TTEDON_DB_MODE" = docker ]; then
  if command -v ttedon >/dev/null 2>&1; then
    # 서버의 /usr/local/bin/ttedon 래퍼: deploy/aws에서 docker compose --env-file /opt/ttedon/compose.env 를 부른다
    COMPOSE=(ttedon)
  elif command -v docker >/dev/null 2>&1; then
    COMPOSE=(docker compose -f "$SCRIPT_DIR/compose.yml")
    env_file="${TTEDON_COMPOSE_ENV_FILE:-/opt/ttedon/compose.env}"
    if [ -f "$env_file" ]; then
      COMPOSE+=(--env-file "$env_file")
    fi
  elif [ "$DRY_RUN" -eq 1 ]; then
    COMPOSE=(ttedon)
  else
    die "docker 또는 ttedon 래퍼를 찾을 수 없습니다. (로컬 시험은 TTEDON_DB_MODE=local)"
  fi
  DUMP_CMD=("${COMPOSE[@]}" exec -T "$DB_SERVICE" sh -c "$INNER_PG_DUMP")
else
  if ! command -v pg_dump >/dev/null 2>&1 && [ "$DRY_RUN" -ne 1 ]; then
    die "local 모드에는 pg_dump가 필요합니다"
  fi
  DUMP_CMD=(pg_dump -Fc -Z 6 --no-owner --no-privileges)
  if [ -n "${DB_NAME:-}" ]; then
    DUMP_CMD+=(--dbname="$DB_NAME")
  fi
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FINAL_DUMP="$BACKUP_DIR/${FILE_PREFIX}${STAMP}.dump"
FINAL_SHA="${FINAL_DUMP}.sha256"

if [ "$DRY_RUN" -eq 1 ]; then
  log "DRY-RUN: 백업 계획 (파일을 만들지 않습니다)"
  log "  모드: $TTEDON_DB_MODE"
  if [ "$TTEDON_DB_MODE" = docker ]; then
    log "  명령: ${COMPOSE[*]} exec -T $DB_SERVICE sh -c '$INNER_PG_DUMP'"
  else
    log "  명령: ${DUMP_CMD[*]}"
  fi
  log "  백업 파일: $FINAL_DUMP"
  log "  체크섬 파일: $FINAL_SHA"
  log "  보관: ${BACKUP_RETENTION_DAYS}일 지난 ${FILE_PREFIX}*.dump 삭제"
  if [ -z "$BACKUP_S3_URI" ]; then
    log "  S3: 업로드 건너뜀 (BACKUP_S3_URI 없음)"
  else
    log "  S3: ${BACKUP_S3_URI}$(basename "$FINAL_DUMP") 로 업로드"
  fi
  exit 0
fi

# ---------------------------------------------------------------- 백업
mkdir -p -- "$BACKUP_DIR"

# cron과 수동 실행이 겹치지 않게 한다
if command -v flock >/dev/null 2>&1; then
  exec 9>"$BACKUP_DIR/.backup.lock"
  if ! flock -n 9; then
    die "다른 백업이 이미 실행 중입니다 ($BACKUP_DIR/.backup.lock)"
  fi
fi

log "백업 시작: 모드=$TTEDON_DB_MODE → $FINAL_DUMP"
TMP_DUMP="$BACKUP_DIR/.$(basename "$FINAL_DUMP").partial.$$"
TMP_SHA="$BACKUP_DIR/.$(basename "$FINAL_SHA").partial.$$"

rc=0
"${DUMP_CMD[@]}" > "$TMP_DUMP" || rc=$?
if [ "$rc" -ne 0 ]; then
  die "pg_dump 실패 (exit $rc). 임시 파일을 지우고 백업을 남기지 않습니다."
fi
if [ ! -s "$TMP_DUMP" ]; then
  die "pg_dump 출력이 비어 있습니다. 백업을 남기지 않습니다."
fi

digest="$(sha256_hex "$TMP_DUMP")"
printf '%s  %s\n' "$digest" "$(basename "$FINAL_DUMP")" > "$TMP_SHA"

# 같은 디렉터리 안에서 원자적으로 바꿔 끼운다: 반쯤 쓰인 파일이 백업으로 보이지 않는다
mv -f -- "$TMP_DUMP" "$FINAL_DUMP"
mv -f -- "$TMP_SHA" "$FINAL_SHA"
TMP_DUMP=""
TMP_SHA=""

size="$(wc -c < "$FINAL_DUMP" | tr -d '[:space:]')"
log "백업 저장: $FINAL_DUMP (${size} bytes, sha256 $digest)"

prune_old_backups

if upload_to_s3 "$FINAL_DUMP" "$FINAL_SHA"; then
  log "백업 완료: $FINAL_DUMP"
else
  exit 1
fi
