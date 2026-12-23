#!/usr/bin/env bash
# 키를 직접 입력해 /opt/ttedon/.env 에 저장하고 백엔드를 켠다. 입력값은 화면에 보이지 않는다.
set -euo pipefail
F="${ENV_FILE:-/opt/ttedon/.env}"
[ "$(id -u)" = 0 ] || { echo "sudo ttedon-keys 로 실행하세요."; exit 1; }
[ -n "${SKIP_READY:-}" ] || [ -f /opt/ttedon/ready ] || { echo "아직 준비 중입니다. 몇 분 뒤에 다시 실행하세요."; exit 1; }
umask 077
ask() {
  local v
  read -rsp "$2 (그대로 두려면 Enter): " v; echo
  v="${v//[$'\r\n\t ']/}"; v="${v#"$1="}"
  # 화면에 안 보여서 두 번 붙여 넣기 쉽다. 같은 값이 이어 붙었으면 한 번만 남긴다.
  local h=$(( ${#v} / 2 ))
  if [ "$h" -gt 9 ] && [ "${v:0:h}${v:0:h}" = "$v" ]; then v="${v:0:h}"; echo "  두 번 붙여 넣어서 한 번만 남겼습니다."; fi
  [ -n "$v" ] || return 0
  { grep -v "^$1=" "$F" || true; printf '%s=%s\n' "$1" "$v"; } > "$F.new"
  mv "$F.new" "$F"; echo "  저장했습니다 (${#v}자)"
}
ask OPENAI_API_KEY "OpenAI 키"
ask GOOGLE_OAUTH_CLIENT_ID "Google 클라이언트 ID"
ask GOOGLE_OAUTH_CLIENT_SECRET "Google 클라이언트 비밀번호"
# 선택: PG 웹훅 서명 비밀값(없으면 Enter). 실제 PG 연동 때 openssl rand -hex 32 값 또는 PG 콘솔 시크릿을 넣는다.
# 토스·포트원 어댑터용 TOSS_PAYMENTS_WEBHOOK_SECRET·PORTONE_WEBHOOK_SECRET은 /opt/ttedon/.env에 직접 추가한다.
ask BILLING_WEBHOOK_SECRET "PG 웹훅 비밀값(없으면 Enter)"
for k in GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET; do
  grep -q "^$k=." "$F" || { echo "$k 가 없어서 켜지 않았습니다."; exit 1; }
done
[ -n "${NO_START:-}" ] || ttedon up -d
echo "켰습니다."
