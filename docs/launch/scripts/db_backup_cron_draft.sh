#!/usr/bin/env bash
# [초안] 떼돈 운영 DB 일일 백업 스크립트 — 2026-12-23 작성, 아직 실행·cron 등록하지 않음.
# 검토 후 서버의 /opt/ttedon/backups/backup.sh 로 복사해 사용합니다.
# 기본은 미리보기(dry-run)이며, 실제 실행은 `--execute` 를 붙였을 때만 합니다.
#
# 전제: EC2/Lightsail 의 /opt/ttedon-src 에 저장소가 있고,
#      /opt/ttedon/compose.env 에 DB_PASSWORD·API_HOST 가 있으며,
#      `sudo ttedon` 래퍼(deploy/aws/setup.sh 가 설치) 또는 docker compose 가 동작.
#
# cron 예 (서버 시간대가 UTC 인 경우: UTC 19:00 = KST 04:00)
#   0 19 * * * /opt/ttedon/backups/backup.sh --execute >> /opt/ttedon/backups/backup.log 2>&1
# CRON_TZ=Asia/Seoul 을 지원하는 cron 이면: 0 4 * * * (KST 04:00)
# 보관: 로컬 14일. 서버 손실 대비로 주 1회 S3(비공개·버전관리·SSE) 등 오프사이트 복사는 별도 검토.
set -euo pipefail

EXECUTE=0
[ "${1:-}" = "--execute" ] && EXECUTE=1

COMPOSE_DIR=/opt/ttedon-src/deploy/aws
COMPOSE_ENV=/opt/ttedon/compose.env
BACKUP_DIR=/opt/ttedon/backups
RETENTION_DAYS=14
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$BACKUP_DIR/kch_${STAMP}.dump.gz"

if [ "$EXECUTE" = "0" ]; then
  echo "[dry-run] install -d -m 700 $BACKUP_DIR"
  echo "[dry-run] cd $COMPOSE_DIR && docker compose --env-file $COMPOSE_ENV exec -T db pg_dump -U kch -d kch --format=custom --file=- | gzip -9 > $OUT"
  echo "[dry-run] chmod 600 $OUT && sha256sum $OUT > $OUT.sha256"
  echo "[dry-run] find $BACKUP_DIR -name 'kch_*.dump.gz*' -mtime +$RETENTION_DAYS -delete"
  echo "[dry-run] 실제 실행: sudo $0 --execute"
  exit 0
fi

[ "$(id -u)" = "0" ] || { echo "sudo 로 실행하세요."; exit 1; }
[ -f "$COMPOSE_ENV" ] || { echo "compose.env 없음: $COMPOSE_ENV"; exit 1; }
install -d -m 700 "$BACKUP_DIR"
umask 077

cd "$COMPOSE_DIR"
docker compose --env-file "$COMPOSE_ENV" exec -T db \
  pg_dump -U kch -d kch --format=custom --file=- | gzip -9 > "$OUT"
chmod 600 "$OUT"
sha256sum "$OUT" > "$OUT.sha256"
chmod 600 "$OUT.sha256"

# 빈 파일·너무 작은 파일은 실패로 처리(백업이 조용히 깨지는 것 방지)
SIZE=$(stat -c %s "$OUT")
if [ "$SIZE" -lt 1024 ]; then
  echo "백업 파일이 너무 작습니다($SIZE bytes): $OUT" >&2
  exit 2
fi

find "$BACKUP_DIR" -name 'kch_*.dump.gz*' -mtime +"$RETENTION_DAYS" -delete
echo "OK $(date -u +%FT%TZ) $OUT ${SIZE}bytes"
