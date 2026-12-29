#!/usr/bin/env bash
# 서버를 새 커밋으로 바꾸고 떼돈 목소리 모델을 넣는다. 켜지지 않으면 이전 버전으로 되돌린다.
#   sudo bash update.sh <커밋>      새 버전으로 바꾸기
#   sudo bash update.sh --back      바로 전 버전으로 되돌리기
#   sudo bash update.sh --no-voice  새 버전은 두고 목소리만 끄기
set -euo pipefail
exec </dev/null   # docker가 붙여 넣은 다음 명령을 읽어 가지 않게
SRC="${REPO_DIR:-/opt/ttedon-src}"
HOME_DIR="${HOME_DIR:-/opt/ttedon}"
MODEL="$HOME_DIR/voice/character"
BEFORE="$HOME_DIR/before.sha"
URL="${VOICE_BUNDLE_URL:-https://github.com/KANT-2/langsmith-kch/releases/download/voice-model-v1/ttedon-voice-v1.tar.gz}"
SHA256=202ba2ba64771aa9fc4f57738c91a0e7c1591309b74f5cbe65f4fa2b0e95d9ad
NEED_MB="${NEED_MB:-2600}"

say() { printf '\n== %s\n' "$*"; }
[ "$(id -u)" = 0 ] || { echo "sudo로 실행하세요."; exit 1; }
[ -n "${1:-}" ] || { echo "커밋을 적어 주세요."; exit 1; }
cd "$SRC"

inside() { ttedon exec -T backend python -c "$1"; }
healthy() {
  for _ in $(seq 1 45); do
    inside "import urllib.request as u;u.urlopen('http://localhost:8000/health/ready',timeout=3)" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
back() {
  [ -f "$BEFORE" ] && docker image inspect ttedon-backend:before >/dev/null 2>&1 || { echo "되돌릴 버전이 없습니다."; return 1; }
  git checkout -q "$(cat "$BEFORE")"
  docker tag ttedon-backend:before ttedon-backend:latest
  ttedon up -d --no-build --force-recreate backend
  healthy && echo "이전 버전으로 돌아왔습니다: $(git rev-parse --short HEAD)"
}

case "$1" in
  --back) say "이전 버전으로 되돌리기"; back; exit ;;
  --no-voice) say "목소리 끄기"; rm -rf "$MODEL.off"; [ ! -d "$MODEL" ] || mv "$MODEL" "$MODEL.off"
    mkdir -p "$MODEL"; ttedon up -d --no-build --force-recreate backend; healthy && echo "껐습니다."; exit ;;
esac

say "1/5 서버 상태"
NEW=$(git rev-parse --verify "$1^{commit}"); OLD=$(git rev-parse HEAD)
FREE=$(df -Pm /var/lib/docker | awk 'NR==2{print $4}')
echo "지금 ${OLD:0:7} → 새 버전 ${NEW:0:7} · 디스크 ${FREE}MB 남음"; free -m
[ "$FREE" -ge "$NEED_MB" ] || { echo "디스크가 ${NEED_MB}MB보다 적어 시작하지 않았습니다. 바뀐 것은 없습니다."; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "서버에서 고친 파일이 있어 멈췄습니다."; git status --short; exit 1; }

say "2/5 목소리 모델 받기"
if [ -f "$MODEL/config.json" ] && (cd "$MODEL" && python3 - <<'P'
import hashlib, json, sys
want = json.load(open("SHA256.json"))
sys.exit(any(hashlib.sha256(open(n, "rb").read()).hexdigest() != h for n, h in want.items()))
P
); then echo "이미 있습니다."; else
  mkdir -p "$HOME_DIR/voice"; T=$(mktemp -d "$HOME_DIR/voice/get.XXXXXX"); trap 'rm -rf "$T"' EXIT
  curl -fsSL --retry 3 -o "$T/voice.tar.gz" "$URL"
  echo "$SHA256  $T/voice.tar.gz" | sha256sum -c --quiet || { echo "받은 파일이 달라 멈췄습니다."; exit 1; }
  mkdir "$T/new"; tar -xzf "$T/voice.tar.gz" -C "$T/new" --no-same-owner
  rm -rf "$MODEL"; mv "$T/new" "$MODEL"; rm -rf "$T"; trap - EXIT
  echo "받았습니다: $(du -sm "$MODEL" | cut -f1)MB"
fi
chmod -R a+rX "$HOME_DIR/voice"

say "3/5 새 버전 만들기 (몇 분 걸려요. 지금 서비스는 계속 돌아요)"
[ "$OLD" = "$NEW" ] || { docker tag ttedon-backend:latest ttedon-backend:before; echo "$OLD" > "$BEFORE"; }
git checkout -q "$NEW"
ttedon build -q backend || { git checkout -q "$OLD"; echo "만들지 못했습니다. 이전 버전이 그대로 돌고 있습니다."; exit 1; }

say "4/5 바꾸기 (20초쯤 응답이 없어요)"
if ! { ttedon up -d --no-build backend && healthy; }; then
  ttedon logs --tail 30 backend || true
  say "켜지지 않아 되돌립니다"; back; exit 1
fi

say "5/5 확인"
inside "
import time
from app.config import get_settings
from app.voice.provider import make_voice_provider
p = make_voice_provider(get_settings()); print('목소리 엔진:', p.name)
for i in range(3):
    t = time.time(); r = p.synthesize('필라테스 이용권은 %d회 남았어요.' % (30 + i), voice='nova')
    print('  %.1f초 말을 %.2f초에 만듦' % (r.duration_s, time.time() - t))
" || echo "목소리 확인은 실패했습니다. 서비스는 켜져 있습니다. 이 화면을 보내 주세요."
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'; free -m; df -h / | tail -1
echo; echo "끝났습니다: ${NEW:0:7}"
