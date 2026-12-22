#!/usr/bin/env bash
# [초안] 떼돈 DB 복구 리허설 스크립트 — 2026-12-23 작성, 아직 실행하지 않음.
# 운영 DB에는 절대 덮어쓰지 않습니다. 별도의 임시 컨테이너(ttedon-restore-test)에만 복구합니다.
# 기본은 미리보기(dry-run), 실제 실행은 `--execute`.
#
# 흐름: 최신 백업 선택 → 임시 pgvector:pg17 컨테이너 기동 → pg_restore → 운영/복구본 행 수 비교 → 임시 컨테이너 종료
set -euo pipefail

EXECUTE=0
[ "${1:-}" = "--execute" ] && EXECUTE=1

COMPOSE_DIR=/opt/ttedon-src/deploy/aws
COMPOSE_ENV=/opt/ttedon/compose.env
BACKUP_DIR=/opt/ttedon/backups
TEST_NAME=ttedon-restore-test
TEST_PW=rehearsal-only
COUNT_SQL="SELECT 'docs',count(*) FROM docs UNION ALL SELECT 'sessions',count(*) FROM sessions UNION ALL SELECT 'users',count(*) FROM users UNION ALL SELECT 'oauth_accounts',count(*) FROM oauth_accounts UNION ALL SELECT 'family_store',count(*) FROM family_store UNION ALL SELECT 'billing_store',count(*) FROM billing_store;"

LATEST="$(ls -1t "$BACKUP_DIR"/kch_*.dump.gz 2>/dev/null | head -1 || true)"

if [ "$EXECUTE" = "0" ]; then
  echo "[dry-run] 최신 백업: ${LATEST:-<백업 없음 — 실행 전에 백업 스크립트를 먼저 돌려 주세요>}"
  [ -n "$LATEST" ] || LATEST="/opt/ttedon/backups/kch_<STAMP>.dump.gz"
  echo "[dry-run] sha256sum -c $LATEST.sha256"
  echo "[dry-run] docker run -d --rm --name $TEST_NAME -e POSTGRES_USER=kch -e POSTGRES_PASSWORD=$TEST_PW -e POSTGRES_DB=kch_restore pgvector/pgvector:pg17"
  echo "[dry-run] (pg_isready 대기) gunzip -c $LATEST | docker exec -i $TEST_NAME pg_restore -U kch -d kch_restore --no-owner --clean --if-exists"
  echo "[dry-run] 운영 행 수: docker compose --env-file $COMPOSE_ENV exec -T db psql -U kch -d kch -c '$COUNT_SQL'"
  echo "[dry-run] 복구본 행 수: docker exec -i $TEST_NAME psql -U kch -d kch_restore -c '$COUNT_SQL'"
  echo "[dry-run] docker stop $TEST_NAME   # --rm 이라 자동 삭제"
  echo "[dry-run] 실제 실행: sudo $0 --execute"
  exit 0
fi

[ "$(id -u)" = "0" ] || { echo "sudo 로 실행하세요."; exit 1; }
[ -n "$LATEST" ] || { echo "백업 파일이 없습니다: $BACKUP_DIR"; exit 1; }
sha256sum -c "$LATEST.sha256"

docker rm -f "$TEST_NAME" >/dev/null 2>&1 || true
docker run -d --rm --name "$TEST_NAME" \
  -e POSTGRES_USER=kch -e POSTGRES_PASSWORD="$TEST_PW" -e POSTGRES_DB=kch_restore \
  pgvector/pgvector:pg17 >/dev/null

for i in $(seq 1 30); do
  if docker exec "$TEST_NAME" pg_isready -U kch -d kch_restore >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$TEST_NAME" pg_isready -U kch -d kch_restore

# 복구: 실패해도 멈춰서 원인을 보여 주되, 임시 컨테이너는 정리
set +e
gunzip -c "$LATEST" | docker exec -i "$TEST_NAME" \
  pg_restore -U kch -d kch_restore --no-owner --clean --if-exists
RC=$?
set -e

echo "--- 운영 DB 행 수 (읽기 전용 SELECT) ---"
( cd "$COMPOSE_DIR" && docker compose --env-file "$COMPOSE_ENV" exec -T db psql -U kch -d kch -c "$COUNT_SQL" )
echo "--- 복구본 행 수 ---"
docker exec -i "$TEST_NAME" psql -U kch -d kch_restore -c "$COUNT_SQL"

docker stop "$TEST_NAME" >/dev/null
echo "pg_restore exit=$RC (0이면 오류 없음). 행 수를 위에서 직접 비교하고 기록하세요."
