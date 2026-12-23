#!/usr/bin/env bash
# 떼돈 Postgres 복구.
#   체크섬 확인 → --confirm-restore 확인 → pg_restore 로 대상 DB를 백업 시점으로 덮어쓴다.
#   pg_restore --clean --if-exists --single-transaction: 한 트랜잭션에서 덮어쓰고, 하나라도 실패하면 전부 되돌린다.
#
# 사용:
#   deploy/aws/restore-db.sh --confirm-restore [--target-db DB] [--checksum-file FILE]
#                            [--terminate-connections] BACKUP_FILE
#
# --confirm-restore 없이 부르면 대상 DB에 아무것도 하지 않고 종료 코드 2로 끝난다.
# 미리 확인만 하려면 verify-backup.sh 를 쓴다.
# 대상 DB 기본값: docker 모드 = db 컨테이너의 POSTGRES_DB, local 모드 = RESTORE_TARGET_DB → PGDATABASE → kch
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TTEDON_DB_MODE="${TTEDON_DB_MODE:-docker}"
DB_SERVICE="${DB_SERVICE:-db}"
RESTORE_TARGET_DB="${RESTORE_TARGET_DB:-}"
BACKUP_FILE=""
CHECKSUM_FILE=""
CONFIRM_RESTORE=0
TERMINATE_CONNECTIONS=0

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
err() { printf '[%s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die() { err "$*"; exit 1; }

usage() {
  cat <<'EOF'
사용법: restore-db.sh --confirm-restore [옵션] BACKUP_FILE

BACKUP_FILE은 backup-db.sh가 만든 custom 포맷(.dump) 백업이다.
대상 DB의 같은 이름 객체를 지우고(--clean --if-exists) 한 트랜잭션에서 다시 만든다.
백업 파일에 없던 객체는 남는다.

  --confirm-restore        필수. 이 플래그가 없으면 대상 DB를 건드리지 않는다
  --target-db DB           복구 대상 DB 이름 (기본: 컨테이너 POSTGRES_DB / PGDATABASE / kch)
  --checksum-file FILE     체크섬 파일 (기본: BACKUP_FILE.sha256)
  --terminate-connections  복구 전에 대상 DB의 다른 연결을 끊는다
  --help                   이 도움말

환경변수: TTEDON_DB_MODE(docker|local), DB_SERVICE, RESTORE_TARGET_DB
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

verify_checksum() {
  local file="$1" sumfile="$2"
  if [ ! -f "$sumfile" ]; then
    err "체크섬 파일이 없습니다: $sumfile"
    return 1
  fi
  local actual recorded recorded_name base
  actual="$(sha256_hex "$file")" || return 1
  recorded="$(awk 'NR == 1 {print $1}' "$sumfile")"
  recorded_name="$(awk 'NR == 1 {print $2}' "$sumfile")"
  recorded_name="${recorded_name#\*}"
  base="$(basename "$file")"

  case "$recorded" in
    ''|*[!0-9a-fA-F]*)
      err "체크섬 파일 형식이 잘못됐습니다: $sumfile"
      return 1
      ;;
  esac
  if [ "${#recorded}" -ne 64 ]; then
    err "체크섬이 SHA-256(64자리 16진수)이 아닙니다: $sumfile"
    return 1
  fi
  if [ -n "$recorded_name" ] && [ "$recorded_name" != "$base" ]; then
    err "체크섬 파일이 다른 파일을 가리킵니다: 기록=$recorded_name, 백업=$base"
    return 1
  fi
  if [ "$recorded" != "$actual" ]; then
    err "체크섬 불일치: 기록=$recorded, 실제=$actual ($file)"
    return 1
  fi
  return 0
}

# ---------------------------------------------------------------- 인자
while [ $# -gt 0 ]; do
  case "$1" in
    --confirm-restore) CONFIRM_RESTORE=1 ;;
    --target-db)
      if [ $# -lt 2 ]; then err "--target-db 뒤에 DB 이름이 필요합니다"; exit 2; fi
      RESTORE_TARGET_DB="$2"
      shift
      ;;
    --target-db=*) RESTORE_TARGET_DB="${1#*=}" ;;
    --checksum-file)
      if [ $# -lt 2 ]; then err "--checksum-file 뒤에 경로가 필요합니다"; exit 2; fi
      CHECKSUM_FILE="$2"
      shift
      ;;
    --checksum-file=*) CHECKSUM_FILE="${1#*=}" ;;
    --terminate-connections) TERMINATE_CONNECTIONS=1 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*)
      err "알 수 없는 옵션: $1"
      usage >&2
      exit 2
      ;;
    *)
      if [ -n "$BACKUP_FILE" ]; then
        err "백업 파일은 하나만 지정합니다"
        exit 2
      fi
      BACKUP_FILE="$1"
      ;;
  esac
  shift
done
while [ $# -gt 0 ]; do
  if [ -n "$BACKUP_FILE" ]; then
    err "백업 파일은 하나만 지정합니다"
    exit 2
  fi
  BACKUP_FILE="$1"
  shift
done

# ---------------------------------------------------------------- 확인 절차
if [ -z "$BACKUP_FILE" ]; then
  err "백업 파일 경로가 필요합니다"
  usage >&2
  exit 2
fi
if [ "$CONFIRM_RESTORE" -ne 1 ]; then
  err "대상 DB를 덮어쓰려면 --confirm-restore 플래그가 필요합니다. 아무것도 바꾸지 않았습니다."
  err "미리 확인만 하려면: verify-backup.sh $BACKUP_FILE"
  exit 2
fi
if [ ! -f "$BACKUP_FILE" ]; then
  die "백업 파일이 없습니다: $BACKUP_FILE"
fi
if [ ! -r "$BACKUP_FILE" ]; then
  die "백업 파일을 읽을 수 없습니다: $BACKUP_FILE"
fi
if [ ! -s "$BACKUP_FILE" ]; then
  die "백업 파일이 비어 있습니다: $BACKUP_FILE"
fi

if [ -z "$CHECKSUM_FILE" ]; then
  CHECKSUM_FILE="${BACKUP_FILE}.sha256"
fi
if ! verify_checksum "$BACKUP_FILE" "$CHECKSUM_FILE"; then
  die "체크섬 확인 실패 — 복구하지 않았습니다."
fi
log "체크섬 확인 OK: $(basename "$BACKUP_FILE")"

# ---------------------------------------------------------------- 모드·명령
case "$TTEDON_DB_MODE" in
  docker|local) ;;
  *) die "TTEDON_DB_MODE는 docker 또는 local만 됩니다: $TTEDON_DB_MODE" ;;
esac

COMPOSE=()
INNER_PG_RESTORE='pg_restore -U "$POSTGRES_USER" -d "${1:-$POSTGRES_DB}" --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges'
INNER_PSQL='psql -U "$POSTGRES_USER" -d "${1:-$POSTGRES_DB}" -At -v ON_ERROR_STOP=1'

if [ "$TTEDON_DB_MODE" = docker ]; then
  psql_target() {
    printf '%s\n' "$1" | "${COMPOSE[@]}" exec -T "$DB_SERVICE" sh -c "$INNER_PSQL" sh "$RESTORE_TARGET_DB"
  }
  if command -v ttedon >/dev/null 2>&1; then
    COMPOSE=(ttedon)
  elif command -v docker >/dev/null 2>&1; then
    COMPOSE=(docker compose -f "$SCRIPT_DIR/compose.yml")
    env_file="${TTEDON_COMPOSE_ENV_FILE:-/opt/ttedon/compose.env}"
    if [ -f "$env_file" ]; then
      COMPOSE+=(--env-file "$env_file")
    fi
  else
    die "docker 또는 ttedon 래퍼를 찾을 수 없습니다. (로컬 시험은 TTEDON_DB_MODE=local)"
  fi
  TARGET_LABEL="${RESTORE_TARGET_DB:-<컨테이너 POSTGRES_DB>}"
else
  if ! command -v pg_restore >/dev/null 2>&1; then
    die "local 모드에는 pg_restore가 필요합니다"
  fi
  if ! command -v psql >/dev/null 2>&1; then
    die "local 모드에는 psql이 필요합니다"
  fi
  if [ -z "$RESTORE_TARGET_DB" ]; then
    RESTORE_TARGET_DB="${PGDATABASE:-kch}"
  fi
  TARGET_LABEL="$RESTORE_TARGET_DB"
  psql_target() {
    printf '%s\n' "$1" | psql -d "$RESTORE_TARGET_DB" -At -v ON_ERROR_STOP=1
  }
fi

# ---------------------------------------------------------------- 복구
if [ "$TERMINATE_CONNECTIONS" -eq 1 ]; then
  log "대상 DB의 다른 연결을 끊습니다: $TARGET_LABEL"
  sql_terminate="select count(*) from (select pg_terminate_backend(pid) from pg_stat_activity where datname = current_database() and pid <> pg_backend_pid()) t;"
  killed="$(psql_target "$sql_terminate")"
  log "끊은 연결: ${killed:-0}개"
fi

log "복구 시작: 대상 DB=$TARGET_LABEL ← $BACKUP_FILE"
rc=0
if [ "$TTEDON_DB_MODE" = docker ]; then
  "${COMPOSE[@]}" exec -T "$DB_SERVICE" sh -c "$INNER_PG_RESTORE" sh "$RESTORE_TARGET_DB" < "$BACKUP_FILE" || rc=$?
else
  pg_restore -d "$RESTORE_TARGET_DB" --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges < "$BACKUP_FILE" || rc=$?
fi
if [ "$rc" -ne 0 ]; then
  die "복구 실패 (exit $rc). --single-transaction 이라 대상 DB는 바뀌지 않았습니다."
fi

sql_count="select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema');"
if tables="$(psql_target "$sql_count")"; then
  log "복구 완료: 대상 DB=$TARGET_LABEL, 테이블 ${tables}개"
else
  err "복구는 끝났지만 테이블 수를 확인하지 못했습니다 (대상 DB=$TARGET_LABEL)"
fi
