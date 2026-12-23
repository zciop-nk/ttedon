#!/usr/bin/env bash
# 떼돈 Postgres 백업 검증.
#   1) 파일 존재·비어 있지 않음
#   2) SHA-256 체크섬 일치 (.dump.sha256)
#   3) pg_restore --list 로 읽히는지 (TOC 항목 수)
#   4) --scratch-restore: 임시 DB에 실제로 복구해 테이블 수를 확인하고 임시 DB를 지운다
#
# 사용:
#   deploy/aws/verify-backup.sh [--checksum-file FILE] [--scratch-restore] BACKUP_FILE
#
# 환경변수: TTEDON_DB_MODE(docker|local), DB_SERVICE
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TTEDON_DB_MODE="${TTEDON_DB_MODE:-docker}"
DB_SERVICE="${DB_SERVICE:-db}"
BACKUP_FILE=""
CHECKSUM_FILE=""
SCRATCH_RESTORE=0
SCRATCH_DB=""
TOC_FILE=""
MAINT_DB="${PGMAINTENANCE_DB:-postgres}"

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
err() { printf '[%s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
ok() { log "OK   $*"; }
die() { err "$*"; exit 1; }

usage() {
  cat <<'EOF'
사용법: verify-backup.sh [옵션] BACKUP_FILE

  --checksum-file FILE   체크섬 파일 (기본: BACKUP_FILE.sha256)
  --scratch-restore      임시 DB에 실제로 복구해 확인한 뒤 임시 DB를 지운다
  --help                 이 도움말

환경변수: TTEDON_DB_MODE(docker|local), DB_SERVICE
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
    --checksum-file)
      if [ $# -lt 2 ]; then err "--checksum-file 뒤에 경로가 필요합니다"; exit 2; fi
      CHECKSUM_FILE="$2"
      shift
      ;;
    --checksum-file=*) CHECKSUM_FILE="${1#*=}" ;;
    --scratch-restore) SCRATCH_RESTORE=1 ;;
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

if [ -z "$BACKUP_FILE" ]; then
  err "백업 파일 경로가 필요합니다"
  usage >&2
  exit 2
fi

# ---------------------------------------------------------------- 1. 파일
if [ ! -f "$BACKUP_FILE" ]; then
  die "백업 파일이 없습니다: $BACKUP_FILE"
fi
if [ ! -r "$BACKUP_FILE" ]; then
  die "백업 파일을 읽을 수 없습니다: $BACKUP_FILE"
fi
if [ ! -s "$BACKUP_FILE" ]; then
  die "백업 파일이 비어 있습니다: $BACKUP_FILE"
fi
size="$(wc -c < "$BACKUP_FILE" | tr -d '[:space:]')"
ok "파일 존재: $BACKUP_FILE (${size} bytes)"

# ---------------------------------------------------------------- 2. 체크섬
if [ -z "$CHECKSUM_FILE" ]; then
  CHECKSUM_FILE="${BACKUP_FILE}.sha256"
fi
if ! verify_checksum "$BACKUP_FILE" "$CHECKSUM_FILE"; then
  die "검증 실패: 체크섬이 맞지 않습니다 ($BACKUP_FILE)"
fi
ok "SHA-256 일치: $(basename "$CHECKSUM_FILE")"

# ---------------------------------------------------------------- 모드·명령
case "$TTEDON_DB_MODE" in
  docker|local) ;;
  *) die "TTEDON_DB_MODE는 docker 또는 local만 됩니다: $TTEDON_DB_MODE" ;;
esac

COMPOSE=()
INNER_PSQL='psql -U "$POSTGRES_USER" -d "$1" -At -v ON_ERROR_STOP=1'
INNER_PG_RESTORE='pg_restore -U "$POSTGRES_USER" -d "$1" --single-transaction --exit-on-error --no-owner --no-privileges'

if [ "$TTEDON_DB_MODE" = docker ]; then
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
else
  if ! command -v pg_restore >/dev/null 2>&1; then
    die "local 모드에는 pg_restore가 필요합니다"
  fi
  if ! command -v psql >/dev/null 2>&1; then
    die "local 모드에는 psql이 필요합니다"
  fi
fi

# $1 = DB 이름, stdin = SQL
run_psql() {
  local db="$1"
  if [ "$TTEDON_DB_MODE" = docker ]; then
    "${COMPOSE[@]}" exec -T "$DB_SERVICE" sh -c "$INNER_PSQL" sh "$db"
  else
    psql -d "$db" -At -v ON_ERROR_STOP=1
  fi
}

drop_scratch_db() {
  local db="${SCRATCH_DB:-}"
  [ -n "$db" ] || return 0
  if printf 'DROP DATABASE IF EXISTS "%s" WITH (FORCE);\n' "$db" | run_psql "$MAINT_DB" >/dev/null 2>&1; then
    log "임시 DB 정리: $db"
  else
    err "임시 DB를 지우지 못했습니다. 직접 지우세요: DROP DATABASE \"$db\" WITH (FORCE);"
  fi
}

cleanup() {
  if [ -n "$TOC_FILE" ]; then rm -f -- "$TOC_FILE"; fi
  if [ -n "$SCRATCH_DB" ]; then drop_scratch_db || true; fi
}
trap cleanup EXIT

# ---------------------------------------------------------------- 3. pg_restore --list
TOC_FILE="$(mktemp "${TMPDIR:-/tmp}/ttedon-toc.XXXXXX")"
rc=0
if [ "$TTEDON_DB_MODE" = docker ]; then
  "${COMPOSE[@]}" exec -T "$DB_SERVICE" pg_restore --list < "$BACKUP_FILE" > "$TOC_FILE" || rc=$?
else
  pg_restore --list < "$BACKUP_FILE" > "$TOC_FILE" || rc=$?
fi
if [ "$rc" -ne 0 ]; then
  die "검증 실패: pg_restore --list 실패 (exit $rc) — 백업 파일이 손상됐거나 읽을 수 없습니다"
fi
entries="$(awk '$1 !~ /^;/ && NF > 0 {c++} END {print c + 0}' "$TOC_FILE")"
# TOC 의 'TABLE public x' 만 센다. 같은 표의 'TABLE DATA public x' 는 뺀다
table_entries="$(awk '$1 !~ /^;/ && $4 == "TABLE" && $5 != "DATA" {c++} END {print c + 0}' "$TOC_FILE")"
if [ "$entries" -gt 0 ]; then
  ok "pg_restore --list 성공: TOC 항목 ${entries}개 (테이블 ${table_entries}개)"
else
  log "WARN pg_restore --list 결과 TOC 항목이 0개입니다 (빈 DB 백업일 수 있음)"
fi

# ---------------------------------------------------------------- 4. 임시 DB 복구
if [ "$SCRATCH_RESTORE" -eq 1 ]; then
  SCRATCH_DB="ttedon_verify_$(date -u +%Y%m%d%H%M%S)_$$"
  log "임시 DB 생성: $SCRATCH_DB"
  if ! printf 'CREATE DATABASE "%s";\n' "$SCRATCH_DB" | run_psql "$MAINT_DB" >/dev/null; then
    die "검증 실패: 임시 DB를 만들지 못했습니다"
  fi

  rc=0
  if [ "$TTEDON_DB_MODE" = docker ]; then
    "${COMPOSE[@]}" exec -T "$DB_SERVICE" sh -c "$INNER_PG_RESTORE" sh "$SCRATCH_DB" < "$BACKUP_FILE" || rc=$?
  else
    pg_restore -d "$SCRATCH_DB" --single-transaction --exit-on-error --no-owner --no-privileges < "$BACKUP_FILE" || rc=$?
  fi
  if [ "$rc" -ne 0 ]; then
    drop_scratch_db
    SCRATCH_DB=""
    die "검증 실패: 임시 DB 복구 실패 (exit $rc)"
  fi

  sql_count="select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema');"
  restored_tables="$(printf '%s\n' "$sql_count" | run_psql "$SCRATCH_DB")"
  if [ "${restored_tables:-0}" -lt "$table_entries" ]; then
    drop_scratch_db
    SCRATCH_DB=""
    die "검증 실패: 임시 DB 테이블 수(${restored_tables:-?})가 TOC 테이블 수($table_entries)보다 적습니다"
  fi
  ok "임시 DB 복구 성공: 테이블 ${restored_tables}개 (TOC 테이블 ${table_entries}개)"

  drop_scratch_db
  SCRATCH_DB=""
fi

log "검증 통과: $BACKUP_FILE"
