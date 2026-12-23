#!/usr/bin/env bash
# 떼돈 DB 백업·복구 스크립트 시험 (외부 서비스 없이 로컬에서 돈다).
#   - bash -n 문법, shellcheck(있으면)
#   - mock pg_dump·aws·ttedon: 실패 시 원자성, 보관 기간 정리, S3 훅, 체크섬 오류, --confirm-restore 거부
#   - 로컬 PostgreSQL 서버 바이너리(PG_BIN_DIR 또는 PATH의 initdb/pg_ctl)가 있으면
#     PG 16 임시 클러스터를 띄워 pg_dump → 체크섬 → pg_restore --list → 임시 DB 복구 → 덮어쓰기 복구 왕복을 확인한다.
#
# 실행: bash deploy/aws/tests/test-backup-restore.sh
# 환경: PG_BIN_DIR (PostgreSQL 서버 bin 디렉터리), KEEP_WORK=1 (임시 폴더 보존)
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AWS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/ttedon-backup-test.XXXXXX")"

PASS=0
FAIL=0
SKIP=0
PG_STARTED=0
PG_BIN_DIR="${PG_BIN_DIR:-}"
PGDATA="$WORK/pgdata"

pass() { PASS=$((PASS + 1)); printf '  ok   %s\n' "$*"; }
fail() { FAIL=$((FAIL + 1)); printf '  FAIL %s\n' "$*" >&2; }
skip() { SKIP=$((SKIP + 1)); printf '  skip %s\n' "$*"; }
section() { printf '\n== %s\n' "$*"; }

tail_out() { printf '%s' "${1:-}" | tail -c 500 | tr '\n' ' '; }

assert_eq() { # 기대 실제 이름 [출력]
  if [ "$1" = "$2" ]; then
    pass "$3"
  else
    fail "$3 (기대: $1, 실제: $2)${4:+ — 출력: $(tail_out "$4")}"
  fi
}
assert_contains() { # 찾을문자열 실제문자열 이름
  case "$2" in
    *"$1"*) pass "$3" ;;
    *) fail "$3 (출력에 '$1' 없음: $(tail_out "$2"))" ;;
  esac
}
assert_nonzero() { # rc 이름 [출력]
  if [ "$1" -ne 0 ]; then
    pass "$2"
  else
    fail "$2 (0이 아닌 종료 코드여야 하는데 0)${3:+ — 출력: $(tail_out "$3")}"
  fi
}
assert_exists() {
  if [ -e "$1" ]; then pass "$2"; else fail "$2 (없음: $1)"; fi
}
assert_absent() {
  if [ ! -e "$1" ]; then pass "$2"; else fail "$2 (있으면 안 됨: $1)"; fi
}

cleanup() {
  if [ "$PG_STARTED" -eq 1 ]; then
    "$PG_BIN_DIR/pg_ctl" -D "$PGDATA" stop -m immediate >/dev/null 2>&1 || true
  fi
  if [ "${KEEP_WORK:-0}" = "1" ]; then
    printf '\n작업 폴더 보존: %s\n' "$WORK"
  else
    rm -rf -- "$WORK"
  fi
}
trap cleanup EXIT

# ---------------------------------------------------------------- 1. 정적 검사
section "1. 문법·정적 검사"
SCRIPTS=(backup-db.sh restore-db.sh verify-backup.sh)
for s in "${SCRIPTS[@]}"; do
  if bash -n "$AWS_DIR/$s"; then pass "bash -n $s"; else fail "bash -n $s"; fi
done
if command -v shellcheck >/dev/null 2>&1; then
  for s in "${SCRIPTS[@]}"; do
    if shellcheck -S warning "$AWS_DIR/$s"; then pass "shellcheck $s"; else fail "shellcheck $s"; fi
  done
else
  skip "shellcheck 없음"
fi
assert_contains "backup-db.sh" "$(cat "$AWS_DIR/ttedon-backup.cron")" "cron 파일이 backup-db.sh 를 실행"
assert_contains "Asia/Seoul" "$(cat "$AWS_DIR/ttedon-backup.timer")" "systemd 타이머가 Asia/Seoul 시간대"

# ---------------------------------------------------------------- 2. dry-run·설정 검사
section "2. dry-run·설정 검사"
out="$(BACKUP_DIR="$WORK/dry-run-not-created" TTEDON_DB_MODE=local "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_eq 0 "$rc" "backup-db.sh --dry-run (local) 종료 0" "$out"
assert_contains "DRY-RUN" "$out" "dry-run 계획 출력"
assert_contains "업로드 건너뜀" "$out" "BACKUP_S3_URI 없으면 S3 건너뜀"
assert_absent "$WORK/dry-run-not-created" "dry-run 은 백업 디렉터리를 만들지 않음"

out="$(BACKUP_DIR="$WORK/dry" TTEDON_DB_MODE=local BACKUP_S3_URI="s3://bucket-name/ttedon-db" "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_eq 0 "$rc" "dry-run + S3 URI 종료 0" "$out"
assert_contains "s3://bucket-name/ttedon-db/" "$out" "S3 URI 뒤에 / 를 붙여 표시"

out="$(TTEDON_DB_MODE=docker "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_eq 0 "$rc" "dry-run (docker 기본 모드) 종료 0" "$out"
assert_contains "모드: docker" "$out" "기본 모드는 docker"

out="$(BACKUP_RETENTION_DAYS=0 TTEDON_DB_MODE=local "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_nonzero "$rc" "BACKUP_RETENTION_DAYS=0 거부" "$out"
out="$(BACKUP_RETENTION_DAYS=abc TTEDON_DB_MODE=local "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_nonzero "$rc" "BACKUP_RETENTION_DAYS=abc 거부" "$out"
out="$(TTEDON_DB_MODE=cloud "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_nonzero "$rc" "알 수 없는 TTEDON_DB_MODE 거부" "$out"
out="$(TTEDON_DB_MODE=local BACKUP_S3_URI="http://not-s3" "$AWS_DIR/backup-db.sh" --dry-run 2>&1)"; rc=$?
assert_nonzero "$rc" "s3:// 가 아닌 BACKUP_S3_URI 거부" "$out"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/backup-db.sh" --no-such-option 2>&1)"; rc=$?
assert_eq 2 "$rc" "알 수 없는 옵션 -> 종료 2" "$out"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" 2>&1)"; rc=$?
assert_eq 2 "$rc" "verify-backup.sh 파일 없이 호출 -> 종료 2" "$out"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" 2>&1)"; rc=$?
assert_eq 2 "$rc" "restore-db.sh 파일 없이 호출 -> 종료 2" "$out"
for s in "${SCRIPTS[@]}"; do
  out="$("$AWS_DIR/$s" --help 2>&1)"; rc=$?
  assert_eq 0 "$rc" "$s --help 종료 0" "$out"
done

# ---------------------------------------------------------------- 3. mock: pg_dump 실패 시 원자성
section "3. mock pg_dump 실패 — 반쪽 백업을 남기지 않는다"
mkdir -p "$WORK/failbin"
cat > "$WORK/failbin/pg_dump" <<'EOF'
#!/usr/bin/env bash
echo "pg_dump: error: connection refused (mock)" >&2
exit 1
EOF
chmod +x "$WORK/failbin/pg_dump"

out="$(PATH="$WORK/failbin:$PATH" TTEDON_DB_MODE=local BACKUP_DIR="$WORK/bk_fail" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
assert_nonzero "$rc" "pg_dump 실패면 backup-db.sh 도 실패" "$out"
assert_contains "pg_dump 실패" "$out" "실패 이유를 남김"
leftovers="$(find "$WORK/bk_fail" -maxdepth 1 -type f \( -name '*.dump' -o -name '*.sha256' -o -name '*.partial*' \) 2>/dev/null | wc -l | tr -d ' ')"
assert_eq 0 "$leftovers" "실패 후 .dump/.sha256/.partial 파일 없음"

# ---------------------------------------------------------------- 4. mock: 성공·S3 훅·권한
section "4. mock 성공 — 체크섬·권한·S3 업로드 훅"
mkdir -p "$WORK/okbin"
cat > "$WORK/okbin/pg_dump" <<'EOF'
#!/usr/bin/env bash
if [ -n "${PG_DUMP_ARGS_LOG:-}" ]; then printf '%s\n' "$*" >> "$PG_DUMP_ARGS_LOG"; fi
printf 'PGDMP-fake-custom-dump-%s\n' "$$"
EOF
cat > "$WORK/okbin/aws" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "$AWS_MOCK_LOG"
if [ "${1:-}" = "s3" ] && [ "${2:-}" = "cp" ]; then
  mkdir -p "$AWS_MOCK_S3_DIR"
  cp "$3" "$AWS_MOCK_S3_DIR/$(basename "$4")"
fi
EOF
chmod +x "$WORK/okbin/pg_dump" "$WORK/okbin/aws"

export PG_DUMP_ARGS_LOG="$WORK/pg_dump_args.log"
export AWS_MOCK_LOG="$WORK/aws_calls.log"
export AWS_MOCK_S3_DIR="$WORK/s3_mock"
out="$(PATH="$WORK/okbin:$PATH" TTEDON_DB_MODE=local BACKUP_DIR="$WORK/bk1" BACKUP_RETENTION_DAYS=14 BACKUP_S3_URI="s3://test-bucket/ttedon-db" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
assert_eq 0 "$rc" "mock 백업 성공" "$out"
assert_contains "S3 업로드 완료" "$out" "S3 업로드 완료 로그"
assert_contains "-Fc" "$(cat "$PG_DUMP_ARGS_LOG" 2>/dev/null)" "pg_dump 에 -Fc (custom 포맷) 전달"
assert_contains "--no-owner" "$(cat "$PG_DUMP_ARGS_LOG" 2>/dev/null)" "pg_dump 에 --no-owner 전달"

dump_count="$(find "$WORK/bk1" -maxdepth 1 -type f -name 'ttedon-db-*.dump' | wc -l | tr -d ' ')"
sha_count="$(find "$WORK/bk1" -maxdepth 1 -type f -name 'ttedon-db-*.dump.sha256' | wc -l | tr -d ' ')"
assert_eq 1 "$dump_count" "dump 파일 1개"
assert_eq 1 "$sha_count" "체크섬 파일 1개"
dump1="$(find "$WORK/bk1" -maxdepth 1 -type f -name 'ttedon-db-*.dump' | head -1)"
sha1="${dump1}.sha256"
assert_exists "$sha1" "체크섬 파일 이름은 <dump>.sha256"

mode_dump="$(stat -c '%a' "$dump1")"
mode_sha="$(stat -c '%a' "$sha1")"
mode_dir="$(stat -c '%a' "$WORK/bk1")"
assert_eq 600 "$mode_dump" "dump 파일 권한 600"
assert_eq 600 "$mode_sha" "체크섬 파일 권한 600"
assert_eq 700 "$mode_dir" "백업 디렉터리 권한 700"

if command -v sha256sum >/dev/null 2>&1; then
  computed="$(sha256sum "$dump1" | awk '{print $1}')"
  recorded="$(awk '{print $1}' "$sha1")"
  recorded_name="$(awk '{print $2}' "$sha1")"
  assert_eq "$computed" "$recorded" "체크섬 내용이 dump 의 SHA-256 과 일치"
  assert_eq "$(basename "$dump1")" "$recorded_name" "체크섬 파일에 백업 파일 이름 기록"
else
  skip "sha256sum 없음"
fi

aws_log="$(cat "$AWS_MOCK_LOG" 2>/dev/null)"
assert_contains "s3 cp" "$aws_log" "aws s3 cp 호출"
assert_contains "s3://test-bucket/ttedon-db/ttedon-db-" "$aws_log" "S3 목적지 경로 (끝 / 자동 보정)"
assert_contains ".dump.sha256" "$aws_log" "체크섬 파일도 S3 로 업로드"
assert_exists "$AWS_MOCK_S3_DIR/$(basename "$dump1")" "S3 에 올라간 dump"
assert_exists "$AWS_MOCK_S3_DIR/$(basename "$sha1")" "S3 에 올라간 체크섬"
if cmp -s "$dump1" "$AWS_MOCK_S3_DIR/$(basename "$dump1")"; then pass "S3 업로드 내용이 로컬 dump 와 같음"; else fail "S3 업로드 내용이 다름"; fi
aws_calls="$(wc -l < "$AWS_MOCK_LOG" | tr -d ' ')"
assert_eq 2 "$aws_calls" "aws 호출은 dump·체크섬 2번"

: > "$AWS_MOCK_LOG"
out="$(PATH="$WORK/okbin:$PATH" TTEDON_DB_MODE=local BACKUP_DIR="$WORK/bk_nos3" BACKUP_S3_URI="" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
assert_eq 0 "$rc" "S3 없이 백업 성공" "$out"
assert_contains "S3 업로드 건너뜀" "$out" "BACKUP_S3_URI 없음 로그"
aws_calls="$(grep -c 's3 cp' "$AWS_MOCK_LOG" 2>/dev/null || true)"
assert_eq 0 "${aws_calls:-0}" "S3 없으면 aws 를 부르지 않음"

# ---------------------------------------------------------------- 5. 보관 기간 정리
section "5. 보관 기간 정리"
mkdir -p "$WORK/bk_prune"
touch -d '30 days ago' "$WORK/bk_prune/ttedon-db-20260101T000000Z.dump" "$WORK/bk_prune/ttedon-db-20260101T000000Z.dump.sha256"
touch -d '20 days ago' "$WORK/bk_prune/ttedon-db-20260102T000000Z.dump" "$WORK/bk_prune/ttedon-db-20260102T000000Z.dump.sha256"
touch -d '2 days ago' "$WORK/bk_prune/ttedon-db-20260110T000000Z.dump" "$WORK/bk_prune/ttedon-db-20260110T000000Z.dump.sha256"
touch -d '30 days ago' "$WORK/bk_prune/other-file.dump"
touch -d '40 days ago' "$WORK/bk_prune/ttedon-db-20251201T000000Z.dump.sha256"
touch -d '3 days ago' "$WORK/bk_prune/.ttedon-db-x.dump.partial.999"

out="$(PATH="$WORK/okbin:$PATH" TTEDON_DB_MODE=local BACKUP_DIR="$WORK/bk_prune" BACKUP_RETENTION_DAYS=14 BACKUP_S3_URI="" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
assert_eq 0 "$rc" "보관 정리 포함 백업 성공" "$out"
assert_contains "삭제한 백업 2개" "$out" "오래된 백업 2개 삭제"
assert_absent "$WORK/bk_prune/ttedon-db-20260101T000000Z.dump" "30일 지난 dump 삭제"
assert_absent "$WORK/bk_prune/ttedon-db-20260101T000000Z.dump.sha256" "삭제한 dump 의 체크섬도 삭제"
assert_absent "$WORK/bk_prune/ttedon-db-20260102T000000Z.dump" "20일 지난 dump 삭제"
assert_exists "$WORK/bk_prune/ttedon-db-20260110T000000Z.dump" "2일 된 dump 유지"
assert_exists "$WORK/bk_prune/ttedon-db-20260110T000000Z.dump.sha256" "2일 된 체크섬 유지"
assert_exists "$WORK/bk_prune/other-file.dump" "백업 이름이 아닌 파일 유지"
assert_absent "$WORK/bk_prune/ttedon-db-20251201T000000Z.dump.sha256" "짝 없는 오래된 체크섬 정리"
assert_absent "$WORK/bk_prune/.ttedon-db-x.dump.partial.999" "하루 넘은 임시 .partial 정리"
dumps_left="$(find "$WORK/bk_prune" -maxdepth 1 -type f -name 'ttedon-db-*.dump' | wc -l | tr -d ' ')"
assert_eq 2 "$dumps_left" "남은 백업은 최근 1개 + 방금 1개"

# ---------------------------------------------------------------- 6. 검증·복구 거부 (mock dump)
section "6. 체크섬·복구 확인 절차 (mock dump)"
if [ -x /usr/bin/pg_restore ] || command -v pg_restore >/dev/null 2>&1; then
  out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$dump1" 2>&1)"; rc=$?
  assert_nonzero "$rc" "깨진(mock) dump 는 verify 실패" "$out"
else
  skip "pg_restore 없음 — TOC 검사 생략"
fi

mkdir -p "$WORK/tamper"
base1="$(basename "$dump1")"
cp "$dump1" "$WORK/tamper/$base1"
cp "$sha1" "$WORK/tamper/$base1.sha256"
printf 'tamper' >> "$WORK/tamper/$base1"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$WORK/tamper/$base1" 2>&1)"; rc=$?
assert_nonzero "$rc" "변조된 dump 는 verify 실패" "$out"
assert_contains "체크섬 불일치" "$out" "체크섬 불일치 메시지"

mkdir -p "$WORK/nosum"
cp "$dump1" "$WORK/nosum/t.dump"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$WORK/nosum/t.dump" 2>&1)"; rc=$?
assert_nonzero "$rc" "체크섬 파일 없는 dump 는 verify 실패" "$out"
assert_contains "체크섬 파일이 없습니다" "$out" "체크섬 파일 없음 메시지"

mkdir -p "$WORK/wrongname"
cp "$dump1" "$WORK/wrongname/a.dump"
printf '%s  %s\n' "$(awk '{print $1}' "$sha1")" "b.dump" > "$WORK/wrongname/a.dump.sha256"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$WORK/wrongname/a.dump" 2>&1)"; rc=$?
assert_nonzero "$rc" "다른 파일 이름을 가리키는 체크섬 거부" "$out"
assert_contains "다른 파일을 가리킵니다" "$out" "파일 이름 불일치 메시지"

printf 'not-a-checksum\n' > "$WORK/nosum/t.dump.sha256"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$WORK/nosum/t.dump" 2>&1)"; rc=$?
assert_nonzero "$rc" "형식이 깨진 체크섬 파일 거부" "$out"
assert_contains "체크섬 파일 형식" "$out" "체크섬 형식 오류 메시지"

out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" "$dump1" 2>&1)"; rc=$?
assert_eq 2 "$rc" "--confirm-restore 없으면 종료 2" "$out"
assert_contains "--confirm-restore" "$out" "확인 플래그 안내"
out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --target-db whatever "$dump1" 2>&1)"; rc=$?
assert_eq 2 "$rc" "--target-db 만 주고 --confirm-restore 없으면 종료 2" "$out"

out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --confirm-restore "$WORK/tamper/$base1" 2>&1)"; rc=$?
assert_nonzero "$rc" "체크섬이 안 맞으면 --confirm-restore 여도 복구 거부" "$out"
assert_contains "체크섬 불일치" "$out" "복구 전 체크섬 불일치 메시지"

out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --confirm-restore "$WORK/does-not-exist.dump" 2>&1)"; rc=$?
assert_nonzero "$rc" "없는 백업 파일이면 복구 거부" "$out"

# ---------------------------------------------------------------- 7. 실제 PostgreSQL 왕복
section "7. 실제 PostgreSQL 왕복 (pg_dump → 체크섬 → pg_restore --list → 복구)"

if [ -z "$PG_BIN_DIR" ]; then
  if command -v initdb >/dev/null 2>&1; then
    PG_BIN_DIR="$(dirname "$(command -v initdb)")"
  elif command -v python3 >/dev/null 2>&1; then
    pgbin="$(python3 -c 'import pathlib, pgserver; print(pathlib.Path(pgserver.__file__).parent / "pginstall" / "bin")' 2>/dev/null || true)"
    if [ -n "$pgbin" ] && [ -x "$pgbin/initdb" ]; then
      PG_BIN_DIR="$pgbin"
    fi
  fi
fi

if [ -n "$PG_BIN_DIR" ] && [ -x "$PG_BIN_DIR/initdb" ] && [ -x "$PG_BIN_DIR/pg_ctl" ]; then
  printf '  PG 서버 바이너리: %s\n' "$PG_BIN_DIR"
  if command -v python3 >/dev/null 2>&1; then
    PGPORT="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
  else
    PGPORT=$((20000 + RANDOM % 20000))
  fi

  if "$PG_BIN_DIR/initdb" -D "$PGDATA" -U kch --auth=trust -E UTF8 --locale=C > "$WORK/initdb.log" 2>&1; then
    if "$PG_BIN_DIR/pg_ctl" -D "$PGDATA" -o "-p $PGPORT -k $WORK -c listen_addresses=127.0.0.1" -l "$WORK/pg.log" -w -t 30 start > /dev/null 2>&1; then
      PG_STARTED=1
    else
      skip "임시 PG 서버 시작 실패 — $(tail -n 3 "$WORK/pg.log" | tr '\n' ' ')"
    fi
  else
    skip "initdb 실패 — $(tail -n 2 "$WORK/initdb.log" | tr '\n' ' ')"
  fi

  if [ "$PG_STARTED" -eq 1 ]; then
    export PGHOST=127.0.0.1
    export PGPORT
    export PGUSER=kch
    export PGDATABASE=ttedon_src
    export PATH="$PG_BIN_DIR:$PATH"

    "$PG_BIN_DIR/psql" -d postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE ttedon_src"
    "$PG_BIN_DIR/psql" -d postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE ttedon_target"
    "$PG_BIN_DIR/psql" -d postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE ttedon_docker_target"

    "$PG_BIN_DIR/psql" -d ttedon_src -v ON_ERROR_STOP=1 -q <<'SQL'
CREATE TABLE sessions (
  session_id text PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now(),
  payload jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE notices (
  seq bigserial PRIMARY KEY,
  session_id text NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  body text NOT NULL
);
CREATE INDEX notices_session_idx ON notices (session_id);
INSERT INTO sessions (session_id, payload)
  SELECT 's' || g, jsonb_build_object('n', g) FROM generate_series(1, 25) g;
INSERT INTO notices (session_id, body)
  SELECT 's' || (1 + g % 25), 'notice ' || g FROM generate_series(1, 100) g;
SQL
    assert_eq 0 "$?" "PG 16 임시 클러스터 기동·시드 완료"

    # 7-1. 실제 pg_dump 백업
    out="$(TTEDON_DB_MODE=local BACKUP_DIR="$WORK/bk_real" BACKUP_RETENTION_DAYS=14 BACKUP_S3_URI="" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
    assert_eq 0 "$rc" "실제 pg_dump 백업 성공" "$out"
    real_dump="$(find "$WORK/bk_real" -maxdepth 1 -type f -name 'ttedon-db-*.dump' | head -1)"
    if [ -n "$real_dump" ]; then
      pass "실제 백업 파일 생성: $(basename "$real_dump")"
      if command -v sha256sum >/dev/null 2>&1; then
        assert_eq "$(sha256sum "$real_dump" | awk '{print $1}')" "$(awk '{print $1}' "${real_dump}.sha256")" "실제 dump 체크섬 일치"
      fi

      # 7-2. verify-backup.sh (체크섬 + pg_restore --list)
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$real_dump" 2>&1)"; rc=$?
      assert_eq 0 "$rc" "verify-backup.sh 통과" "$out"
      assert_contains "SHA-256 일치" "$out" "verify: 체크섬 통과 로그"
      assert_contains "pg_restore --list 성공" "$out" "verify: TOC 읽기 성공"
      assert_contains "테이블 2개" "$out" "verify: TOC 테이블 2개"

      # 7-3. verify-backup.sh --scratch-restore
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" --scratch-restore "$real_dump" 2>&1)"; rc=$?
      assert_eq 0 "$rc" "verify-backup.sh --scratch-restore 통과" "$out"
      assert_contains "임시 DB 복구 성공: 테이블 2개" "$out" "임시 DB 에 테이블 2개 복구"
      leftover="$(psql -d postgres -At -c "select count(*) from pg_database where datname like 'ttedon_verify_%'")"
      assert_eq 0 "$leftover" "임시 DB 정리 완료"

      # 7-4. 변조된 실제 dump 는 verify 실패
      mkdir -p "$WORK/tdir"
      real_base="$(basename "$real_dump")"
      cp "$real_dump" "$WORK/tdir/$real_base"
      cp "${real_dump}.sha256" "$WORK/tdir/$real_base.sha256"
      printf 'tamper' >> "$WORK/tdir/$real_base"
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/verify-backup.sh" "$WORK/tdir/$real_base" 2>&1)"; rc=$?
      assert_nonzero "$rc" "변조된 실제 dump verify 실패" "$out"
      assert_contains "체크섬 불일치" "$out" "변조 실제 dump 체크섬 불일치"

      # 7-5. 확인 플래그 없이 복구 거부 — DB 무변경
      psql -d ttedon_target -v ON_ERROR_STOP=1 -q -c "CREATE TABLE junk (id int); INSERT INTO junk VALUES (1);"
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --target-db ttedon_target "$real_dump" 2>&1)"; rc=$?
      assert_eq 2 "$rc" "복구 --confirm-restore 없음 -> 종료 2" "$out"
      unchanged="$(psql -d ttedon_target -At -c "select coalesce(to_regclass('public.sessions')::text, 'NONE')")"
      assert_eq "NONE" "$unchanged" "--confirm-restore 없이는 대상 DB 무변경"

      # 7-6. 체크섬이 안 맞으면 --confirm-restore 여도 거부 — DB 무변경
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --confirm-restore --target-db ttedon_target "$WORK/tdir/$real_base" 2>&1)"; rc=$?
      assert_nonzero "$rc" "변조된 백업은 --confirm-restore 여도 거부" "$out"
      unchanged="$(psql -d ttedon_target -At -c "select coalesce(to_regclass('public.sessions')::text, 'NONE')")"
      assert_eq "NONE" "$unchanged" "체크섬 실패 시 대상 DB 무변경"

      # 7-7. 실제 복구
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --confirm-restore --target-db ttedon_target "$real_dump" 2>&1)"; rc=$?
      assert_eq 0 "$rc" "실제 복구 성공" "$out"
      assert_contains "복구 완료" "$out" "복구 완료 로그"
      s_count="$(psql -d ttedon_target -At -c "select count(*) from sessions")"
      n_count="$(psql -d ttedon_target -At -c "select count(*) from notices")"
      assert_eq 25 "$s_count" "복구된 sessions 행 25개"
      assert_eq 100 "$n_count" "복구된 notices 행 100개"

      # 7-8. 이미 표가 있는 DB 에 다시 덮어쓰기 (--clean --if-exists 경로) + --terminate-connections
      psql -d ttedon_target -v ON_ERROR_STOP=1 -q -c "DELETE FROM notices WHERE seq <= 10; DELETE FROM sessions WHERE session_id = 's1';"
      out="$(TTEDON_DB_MODE=local "$AWS_DIR/restore-db.sh" --confirm-restore --target-db ttedon_target --terminate-connections "$real_dump" 2>&1)"; rc=$?
      assert_eq 0 "$rc" "기존 표 덮어쓰기 복구 성공" "$out"
      assert_contains "끊은 연결" "$out" "--terminate-connections 동작"
      s_count="$(psql -d ttedon_target -At -c "select count(*) from sessions")"
      n_count="$(psql -d ttedon_target -At -c "select count(*) from notices")"
      assert_eq 25 "$s_count" "덮어쓰기 후 sessions 25개 복원"
      assert_eq 100 "$n_count" "덮어쓰기 후 notices 100개 복원"

      # 7-9. docker 모드 경로 — ttedon 래퍼 mock 이 실제 PG 에 붙는다
      mkdir -p "$WORK/mockbin"
      cat > "$WORK/mockbin/ttedon" <<'EOF'
#!/usr/bin/env bash
# 테스트용 ttedon 래퍼 mock: `ttedon exec -T db <명령...>` 만 흉내 낸다.
set -euo pipefail
if [ "${1:-}" != "exec" ]; then echo "mock ttedon: exec만 지원" >&2; exit 91; fi
shift
if [ "${1:-}" = "-T" ]; then shift; fi
service="${1:-}"
shift || true
if [ "$service" != "db" ]; then echo "mock ttedon: db 서비스만 지원 ($service)" >&2; exit 92; fi
export POSTGRES_USER="${MOCK_POSTGRES_USER:-kch}"
export POSTGRES_DB="${MOCK_POSTGRES_DB:-ttedon_src}"
exec "$@"
EOF
      chmod +x "$WORK/mockbin/ttedon"
      DOCKER_PATH="$WORK/mockbin:$PATH"

      out="$(PATH="$DOCKER_PATH" TTEDON_DB_MODE=docker BACKUP_DIR="$WORK/bk_docker" BACKUP_S3_URI="" "$AWS_DIR/backup-db.sh" 2>&1)"; rc=$?
      assert_eq 0 "$rc" "docker 모드(mock ttedon) 백업 성공" "$out"
      docker_dump="$(find "$WORK/bk_docker" -maxdepth 1 -type f -name 'ttedon-db-*.dump' | head -1)"
      if [ -n "$docker_dump" ]; then
        pass "docker 모드 백업 파일 생성: $(basename "$docker_dump")"
        out="$(PATH="$DOCKER_PATH" TTEDON_DB_MODE=docker "$AWS_DIR/verify-backup.sh" "$docker_dump" 2>&1)"; rc=$?
        assert_eq 0 "$rc" "docker 모드 verify-backup.sh 통과" "$out"
        assert_contains "pg_restore --list 성공" "$out" "docker 모드 TOC 읽기 성공"

        out="$(PATH="$DOCKER_PATH" TTEDON_DB_MODE=docker "$AWS_DIR/verify-backup.sh" --scratch-restore "$docker_dump" 2>&1)"; rc=$?
        assert_eq 0 "$rc" "docker 모드 --scratch-restore 통과" "$out"
        assert_contains "임시 DB 복구 성공: 테이블 2개" "$out" "docker 모드 임시 DB 복구"
        leftover="$(psql -d postgres -At -c "select count(*) from pg_database where datname like 'ttedon_verify_%'")"
        assert_eq 0 "$leftover" "docker 모드 임시 DB 정리 완료"

        # 대상 DB 를 주지 않으면 컨테이너 POSTGRES_DB 로 복구한다
        out="$(PATH="$DOCKER_PATH" TTEDON_DB_MODE=docker MOCK_POSTGRES_DB=ttedon_docker_target "$AWS_DIR/restore-db.sh" --confirm-restore "$docker_dump" 2>&1)"; rc=$?
        assert_eq 0 "$rc" "docker 모드 기본 대상(POSTGRES_DB) 복구 성공" "$out"
        s_count="$(psql -d ttedon_docker_target -At -c "select count(*) from sessions")"
        assert_eq 25 "$s_count" "docker 모드 복구 후 sessions 25개"
      else
        fail "docker 모드 백업 파일이 만들어지지 않음 — $(tail_out "$out")"
      fi
    else
      fail "실제 백업 파일이 만들어지지 않음 — $(tail_out "$out")"
    fi
  fi
else
  skip "로컬 PostgreSQL 서버 바이너리 없음 — 실제 왕복 시험 건너뜀 (PG_BIN_DIR 또는 PATH의 initdb 필요)"
fi

# ---------------------------------------------------------------- 결과
printf '\n== 결과: PASS %d, FAIL %d, SKIP %d\n' "$PASS" "$FAIL" "$SKIP"
if [ "$FAIL" -gt 0 ]; then
  exit 1
fi
