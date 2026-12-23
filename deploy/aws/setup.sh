#!/usr/bin/env bash
# 새 Ubuntu 서버에서 한 번 실행한다 (EC2 user data). 키는 넣지 않는다: 끝나면 ttedon-keys로 직접 입력.
set -euo pipefail
WEB_ORIGIN="${WEB_ORIGIN:?화면 주소를 WEB_ORIGIN=https://... 로 넣어 주세요}"
REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
HOME_DIR=/opt/ttedon
export DEBIAN_FRONTEND=noninteractive

if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
apt-get update -q && apt-get install -yq docker.io docker-compose-v2 docker-buildx openssl
systemctl enable --now docker

T=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')
IP=$(curl -sf -H "X-aws-ec2-metadata-token: $T" http://169.254.169.254/latest/meta-data/public-ipv4)
install -d -m 700 "$HOME_DIR"
umask 077
[ -f "$HOME_DIR/compose.env" ] || cat > "$HOME_DIR/compose.env" <<E
DB_PASSWORD=$(openssl rand -hex 24)
API_HOST=${IP//./-}.sslip.io
E
[ -f "$HOME_DIR/.env" ] || cat > "$HOME_DIR/.env" <<E
PRODUCTION_MODE=true
APP_BASE_URL=$WEB_ORIGIN
CORS_ORIGINS=["$WEB_ORIGIN"]
AUTH_SUCCESS_REDIRECT=$WEB_ORIGIN/
CONNECTOR_SUCCESS_REDIRECT=$WEB_ORIGIN/settings
SESSION_COOKIE_SECURE=true
SESSION_COOKIE_SAMESITE=lax
# Caddy(같은 compose 망) 뒤에서 실제 클라이언트 IP로 세션 생성 한도를 센다 (S-07).
# TRUSTED_PROXY_CIDRS는 compose.yml 기본 망 대역(TTEDON_SUBNET, 기본 172.30.0.0/24)과 같아야 한다.
TRUSTED_PROXY_HOPS=1
TRUSTED_PROXY_CIDRS=["172.30.0.0/24"]
SESSION_CREATE_LIMIT=10
ALLOW_INCOMPLETE_APPROVAL=false
AUTH_PROVIDER=google
CONNECTOR_TOKEN_KEY=$(openssl rand -hex 32)
INTERNAL_TICK_TOKEN=$(openssl rand -hex 24)
LANGSMITH_TRACING=false
LANGSMITH_PROJECT=ttedon-v2
OPENAI_MODEL=gpt-6-luna
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
VOICE_ALLOW_PAID_FALLBACK=false
SERVICE_DAILY_LLM_TOKENS=600000
# --- PG 웹훅 비밀값(레거시 내부 서명용). 실제 PG 연동 때 ttedon-keys 또는 /opt/ttedon/.env에 직접 넣는다.
# 비밀값은 코드·저장소에 하드코딩하지 않는다. 생성 예: openssl rand -hex 32
# BILLING_WEBHOOK_SECRET=<openssl rand -hex 32 로 만든 값을 여기에>
# 토스/포트원 어댑터(/api/billing/webhook/toss · /portone)를 쓸 때 .env에 따로 넣는다:
# TOSS_PAYMENTS_WEBHOOK_SECRET=<토스페이먼츠 개발자센터 웹훅 보안 키>
# PORTONE_WEBHOOK_SECRET=<포트원 콘솔 웹훅 시크릿 whsec_...>
# LIVE_PRICE_PER_MTOK=0.10,0.50 (로컬 LIVE 평가 전용, 잠정 추정 단가 — 서버에는 넣지 않아도 됨)
E
cat > /usr/local/bin/ttedon <<E
#!/usr/bin/env bash
cd "$REPO_DIR/deploy/aws" && exec docker compose --env-file "$HOME_DIR/compose.env" "\$@"
E
install -m 755 "$REPO_DIR/deploy/aws/keys.sh" /usr/local/bin/ttedon-keys
chmod 755 /usr/local/bin/ttedon
/usr/local/bin/ttedon build backend
/usr/local/bin/ttedon up -d db
touch "$HOME_DIR/ready"
echo "준비 끝. sudo ttedon-keys 로 키를 입력하세요."
