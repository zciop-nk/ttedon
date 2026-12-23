# 개인 떼돈 2.0 환경변수 체크리스트 — AWS · Vercel · 로컬 LIVE 평가

기준: `zciop-nk/ttedon` `main`. 2026-12-23에 `22af43f` 코드로 다시 확인했다(첫 작성 기준은 `99a4d78`). 배포할 SHA는 [배포 런북 §0](../../docs/launch/04_OAUTH_AND_DEPLOY_RUNBOOK.md)에서 직접 확인한다. 값은 코드 기본값·`.env.example`·`deploy/aws/setup.sh`와 같아야 한다.
**비밀값은 저장소·문서·채팅에 적지 않는다.** 서버 `/opt/ttedon/.env` 또는 저장소 밖 키 파일(`C:\keys\ttedon.env`)에만 넣는다.

## 0. 모델·임베딩·LangSmith·단가 (공통 값)

| 변수 | 값 | 어디에 | 비고 |
|---|---|---|---|
| `OPENAI_MODEL` | `gpt-6-luna` | 로컬 `.env` · AWS `.env` · `config.py` 기본값 | 학원 키 허용 모델. temperature=0은 400이라 보내지 않음 |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | 〃 | Dense 검색용. 비우면 BM25만 |
| `OPENAI_VISION_MODEL` | `gpt-6-luna` | `.env` (선택) | 실제 지원 여부는 `ocr_vision_probe.py --live`로만 판정 |
| `LANGSMITH_PROJECT` | `ttedon-v2` | 로컬 `.env` · AWS `.env` · `config.py` 기본값 | 이전 팀 프로젝트 `langsmith-kch`와 섞지 않음 |
| `LIVE_PRICE_PER_MTOK` | `0.10,0.50` | **로컬 `.env`만** | **잠정 추정 단가**(학원 안내 0.10/0.50 USD per 1M tokens). 실제 청구 금액이 아니다. 없으면 유료 LIVE가 `unknown_model_price`로 거절된다 |
| `VOICE_ALLOW_PAID_FALLBACK` | `false` | 로컬 `.env` · AWS `.env` | 유료 OpenAI 음성 자동 폴백 금지(유지) |

## 1. 로컬 LIVE 평가 (`backend`에서 실행)

| 변수 | 필수 | 비밀 | 값·설명 |
|---|---|---|---|
| `OPENAI_API_KEY` | 유료 단계 필수 | ✅ | 환경변수 또는 `-EnvFile`(저장소 밖). 스크립트는 없을 때만 가려진 프롬프트로 받는다 |
| `LANGSMITH_API_KEY` | 추적·Run 확인 시 필수 | ✅ | `LANGSMITH_TRACING=true`와 함께 |
| `LANGSMITH_TRACING` | 선택 | | `true` (추적) |
| `LAW_API_OC` | 선택 | | 국가법령정보 OC. 없으면 검증 코퍼스만 |
| `GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` | 선택 | `_SECRET` ✅ | 로그인·연결 실로컬 확인용 |
| `CONNECTOR_TOKEN_KEY` | 선택 | ✅ | 연결 토큰 암호화 |
| `TEST_DATABASE_URL` | 선택 | | Postgres 테스트(PG 16 CI와 같은 규칙) |

- 실행: `cd backend` → `powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -WhatIf`(호출 0) → `-Step 1`처럼 단계별.
- 상세 명령·예상 최대 비용: [`TTEDON_LIVE_EVAL_READY_V2.md`](TTEDON_LIVE_EVAL_READY_V2.md) (작업 공간 `downloads/TTEDON_LIVE_EVAL_READY_V2.md`와 같은 내용)
- 비용 보호 현황·한계: [`COST_PROTECTION_AUDIT.md`](COST_PROTECTION_AUDIT.md)

## 2. AWS 서버 (`/opt/ttedon/.env` — `setup.sh`가 자동 작성)

| 변수 | 값 | 작성 |
|---|---|---|
| `PRODUCTION_MODE` | `true` | `setup.sh` |
| `APP_BASE_URL` | `https://ttedon-dun.vercel.app` (`WEB_ORIGIN`) | `setup.sh` |
| `CORS_ORIGINS` | `["https://ttedon-dun.vercel.app"]` | `setup.sh` |
| `AUTH_SUCCESS_REDIRECT` | `https://ttedon-dun.vercel.app/` | `setup.sh` |
| `CONNECTOR_SUCCESS_REDIRECT` | `https://ttedon-dun.vercel.app/settings` | `setup.sh` |
| `SESSION_COOKIE_SECURE` / `SESSION_COOKIE_SAMESITE` | `true` / `lax` | `setup.sh` |
| `SESSION_CREATE_LIMIT` | `60` | `setup.sh` |
| `ALLOW_INCOMPLETE_APPROVAL` | `false` | `setup.sh` |
| `AUTH_PROVIDER` | `google` | `setup.sh` |
| `CONNECTOR_TOKEN_KEY` | `openssl rand -hex 32` (랜덤) | `setup.sh` |
| `INTERNAL_TICK_TOKEN` | `openssl rand -hex 24` (랜덤) | `setup.sh` |
| `LANGSMITH_TRACING` | `false` (운영 기본) | `setup.sh` |
| `LANGSMITH_PROJECT` | `ttedon-v2` | `setup.sh` |
| `OPENAI_MODEL` | `gpt-6-luna` | `setup.sh` |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | `setup.sh` |
| `VOICE_ALLOW_PAID_FALLBACK` | `false` | `setup.sh` |
| `SERVICE_DAILY_LLM_TOKENS` | `600000` | `setup.sh` |
| `PAYMENT_TEST_MODE` | **넣지 않음(기본 false)** — 운영에서 true면 시작 실패 | — |

> `setup.sh`는 `.env`가 이미 있으면 덮어쓰지 않는다. 예전에 만든 서버는 위 화면 주소 네 줄을 직접 확인한다.
> 새 코드는 `ttedon-keys`로 반영되지 않는다. `git fetch` → `git checkout <배포할 SHA>` → `sudo ttedon up -d --build`가 필요하다([런북 §2.1-B](../../docs/launch/04_OAUTH_AND_DEPLOY_RUNBOOK.md)).

`sudo ttedon-keys`(화면에 안 보이는 입력)로 넣는 값:

| 변수 | 필수 | 비고 |
|---|---|---|
| `OPENAI_API_KEY` | 운영 LLM 쓸 때 | 서버 `.env`에만 |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` | 로그인 켤 때 | 둘 다 있어야 켜짐 |
| `BILLING_WEBHOOK_SECRET` | 선택 | 레거시/내부 웹훅 HMAC. 비어도 서버는 뜸(웹훅 503). PG 연동 때 `openssl rand -hex 32` 값 |
| `NTS_SERVICE_KEY` | 선택 | 국세청 사업자 상태 조회. 비면 '연결 대기' |
| `CONSUMER_AGENCY_API_URL` | 선택 | 소비자원 피해구제. 키는 `NTS_SERVICE_KEY`를 같이 쓴다 |
| `KAKAO_REST_API_KEY` | 선택 | 업체·지역 검색 |
| `LAW_API_OC` | 선택 | 국가법령정보 최신 조문 조회 |
| `USAGE_ADMIN_TOKEN` | 문의에 답할 때 | `/admin/support`에 들어가는 키. 직접 정한 영문·숫자 24자 이상 |

`ttedon-keys`는 마지막에 두 가지를 묻는다. `y`라고 답할 때만 바뀐다.

- `SCHEDULER_ENABLED=true`: 마감·환불 확인을 5분마다 자동으로 돌린다. 모델은 부르지 않는다.
- `VAPID_PUBLIC_KEY`/`VAPID_PRIVATE_KEY`/`VAPID_SUBJECT`: 휴대폰·브라우저 푸시 키를 서버에서 만든다. 켜면 알림을 허용한 이용자에게 실제 푸시가 간다.

> 이미 만든 서버의 `ttedon-keys`는 예전 복사본이다. 새 코드를 받은 뒤 `sudo install -m 755 /opt/ttedon-src/deploy/aws/keys.sh /usr/local/bin/ttedon-keys`로 바꾼다.

실제 PG 계약 뒤 서버 `/opt/ttedon/.env`에 **직접** 추가(저장소·이 문서에 값 금지):

```bash
BILLING_PROVIDER=toss              # toss | portone. 기본 none(미연결). 고른 PG의 서버 키가 비면 운영 시작 실패
TOSS_PAYMENTS_SECRET_KEY=...       # toss일 때 필수(서버 전용)
TOSS_PAYMENTS_CLIENT_KEY=...       # toss 결제창
PORTONE_API_SECRET=...             # portone일 때 필수(서버 전용)
PORTONE_STORE_ID=...               # portone 결제창
PORTONE_CHANNEL_KEY=...            # portone 결제창
TOSS_PAYMENTS_WEBHOOK_SECRET=...   # 토스페이먼츠 개발자센터 웹훅 보안 키 (/api/billing/webhook/toss)
PORTONE_WEBHOOK_SECRET=whsec_...   # 포트원 V2 웹훅 시크릿 (/api/billing/webhook/portone)
```

운영 비용 한도 기본값(`config.py`, 필요하면 `.env`에서 조정):

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `SERVICE_DAILY_LLM_CALLS` | `2000` | 서비스 전체 하루 LLM 호출 수(프로세스 메모리 기준) |
| `SERVICE_DAILY_LLM_TOKENS` | `2000000` (`setup.sh`는 `600000`) | 서비스 전체 하루 LLM 토큰 |
| `SERVICE_DAILY_VOICE_CALLS` | `500` | 서비스 전체 하루 음성 호출 |
| `SERVICE_DAILY_OCR_CALLS` | `200` | 서비스 전체 하루 OCR 호출 |
| `SERVICE_DAILY_EMBEDDING_CALLS` | `2000` | 서비스 전체 하루 임베딩 호출 |
| `OCR_DAILY_CALL_LIMIT` / `OCR_MONTHLY_CALL_LIMIT` | `20` / `100` | 사용자별 OCR 한도(세션 저장소 영속) |
| `AGENT_CHAT_MAX_REQUESTS_PER_HOUR` / `_TOKENS_PER_HOUR` | `120` / `60000` | 세션별 한 시간 창 |
| `VOICE_MAX_REQUESTS_PER_HOUR` | `60` | 세션별 한 시간 창 |
| `MAX_REQUESTS_PER_SESSION` / `MAX_TOKENS_PER_SESSION` | `30` / `200000` | 세션 합계 |

> `LIVE_PRICE_PER_MTOK`는 서버 운영에 필요 없다(서버는 유료 LIVE 평가를 돌리지 않는다).

## 3. Vercel (화면 · Production)

| 변수 | 값 |
|---|---|
| `BACKEND_ORIGIN` | `https://<EC2 공인 IP를 -로 이은 값>.sslip.io` |
| `NEXT_PUBLIC_API_URL` | `/` |

- 두 값 모두 빌드 때 읽는다 → **배포 전에 먼저 넣고**, 그다음 Deployments → **Create Deployment**에 배포할 SHA를 넣어 새 배포를 만든다.
- 옛 배포의 **Redeploy**는 그 배포를 다시 빌드하므로 최신 코드가 올라가지 않는다.
- `BACKEND_ORIGIN`은 Production에만 넣는다. Preview에 넣으면 시험 화면이 운영 DB에 쓴다.
- `vercel.json`의 `git.deploymentEnabled.main=false`라 main push로 자동 배포하지 않는다.
- 화면에 키는 없다(`OPENAI_API_KEY`·`LANGSMITH_API_KEY` 등은 Vercel에 넣지 않음).

## 4. 배포 후 읽기 전용 확인

```bash
curl -sS https://<ip-dash>.sslip.io/health/ready
curl -sS https://ttedon-dun.vercel.app/api/billing/plans | head -c 400
curl -sS -o /dev/null -w '%{http_code}\n' https://ttedon-dun.vercel.app/api/family/groups   # 401
curl -sS -X POST https://ttedon-dun.vercel.app/api/billing/webhook -d '{}' -H 'Content-Type: application/json'          # 503 (미설정)
curl -sS -X POST https://ttedon-dun.vercel.app/api/billing/webhook/toss -d '{}' -H 'Content-Type: application/json'     # 503 (미설정)
curl -sS -X POST https://ttedon-dun.vercel.app/api/billing/webhook/portone -d '{}' -H 'Content-Type: application/json'  # 503 (미설정)
```
