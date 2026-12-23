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
# 선택: 공공데이터·지도·법령 키. 없으면 그 기능만 '연결 대기'로 남는다.
ask NTS_SERVICE_KEY "국세청 사업자 조회 키(공공데이터포털, 없으면 Enter)"
ask CONSUMER_AGENCY_API_URL "소비자원 피해구제 API 주소(https로 시작, 없으면 Enter)"
ask KAKAO_REST_API_KEY "카카오 REST API 키(없으면 Enter)"
ask LAW_API_OC "국가법령정보 OC(없으면 Enter)"
# 선택: /admin/support 화면에 들어갈 때 쓰는 키. 직접 정한 긴 값을 넣고 따로 보관한다.
ask USAGE_ADMIN_TOKEN "관리자 화면 키(직접 정한 영문·숫자 24자 이상, 없으면 Enter)"
v="$(sed -n 's/^USAGE_ADMIN_TOKEN=//p' "$F")"
if [ -n "$v" ] && ! [[ "$v" =~ ^[A-Za-z0-9_-]{24,}$ ]]; then
  grep -v "^USAGE_ADMIN_TOKEN=" "$F" > "$F.new"; mv "$F.new" "$F"
  echo "  관리자 화면 키가 짧거나 다른 글자가 섞여서 지웠습니다. 영문·숫자·-·_ 24자 이상으로 다시 넣어 주세요."
fi
# 자동화: 켜겠다고 답할 때만 바꾼다. 다시 끄려면 .env의 SCHEDULER_ENABLED를 false로 바꾼다.
yes_to() { local a; read -rp "$1 [y/N]: " a; [ "$a" = y ] || [ "$a" = Y ]; }
if ! grep -q '^SCHEDULER_ENABLED=true$' "$F" && yes_to "마감·환불 확인을 5분마다 자동으로 돌릴까요?"; then
  { grep -v '^SCHEDULER_ENABLED=' "$F" || true; echo 'SCHEDULER_ENABLED=true'; } > "$F.new"; mv "$F.new" "$F"
  echo "  자동 확인을 켰습니다."
fi
if ! grep -q '^VAPID_PRIVATE_KEY=.' "$F" && yes_to "휴대폰·브라우저 푸시 알림 키를 만들까요?"; then
  b64() { base64 | tr -d '\n=' | tr '+/' '-_'; }
  pem="$(openssl ecparam -name prime256v1 -genkey -noout)"
  priv="$(openssl ec -outform DER <<<"$pem" 2>/dev/null | tail -c +8 | head -c 32 | b64)"
  pub="$(openssl ec -pubout -outform DER <<<"$pem" 2>/dev/null | tail -c 65 | b64)"
  if [ "${#priv}" = 43 ] && [ "${#pub}" = 87 ]; then
    { grep -v '^VAPID_' "$F" || true
      printf 'VAPID_PUBLIC_KEY=%s\nVAPID_PRIVATE_KEY=%s\nVAPID_SUBJECT=%s\n' "$pub" "$priv" "$(sed -n 's/^APP_BASE_URL=//p' "$F")"
    } > "$F.new"; mv "$F.new" "$F"; echo "  푸시 알림 키를 만들었습니다."
  else echo "  푸시 알림 키를 만들지 못했습니다. 다른 값은 그대로입니다."; fi
fi
for k in GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET; do
  grep -q "^$k=." "$F" || { echo "$k 가 없어서 켜지 않았습니다."; exit 1; }
done
[ -n "${NO_START:-}" ] || ttedon up -d
echo "켰습니다."
