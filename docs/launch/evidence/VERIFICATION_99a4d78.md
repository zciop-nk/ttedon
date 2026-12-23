# 증빙 기록 — `99a4d78` 확인 로그

작성: 2026-12-23 (KST). 이 문서의 명령은 모두 **읽기 전용 조회 또는 로컬 테스트**이며, 결제·배포·외부 제출·저장소 변경은 하지 않았습니다.

## 1. 기준 커밋

```text
$ gh api repos/zciop-nk/ttedon/commits/99a4d78 --jq '.sha, .commit.message, .commit.date'
99a4d788d205c4bb65f59c34696ce181304abc0f
Merge pull request #1 from zciop-nk/feat/v2-release-candidate

feat: TTEDON 2.0 Release Candidate

2026-12-23 08:31:00 +0900
```

- 저장소: `zciop-nk/ttedon`, PUBLIC, default branch `main`

## 2. 로컬 테스트 (체크아웃 `99a4d78`, `backend/`)

```text
$ uv sync --frozen
$ uv run pytest -q tests/test_billing_state_machine.py tests/test_billing_webhook_entitlements.py \
    tests/test_family_api.py tests/test_sec_deploy.py tests/test_env_example_contract.py
58 passed in 2.87s

$ uv run pytest -q tests/test_check_api.py tests/test_check_guest_ttl.py \
    tests/test_integrated_security_regression.py tests/test_account_delete.py \
    tests/test_sec_oauth.py tests/test_sec_tokens.py tests/test_track_c_safety.py
83 passed, 27 skipped in 15.82s
```

- 27 skipped는 `TEST_DATABASE_URL` 미설정으로 건너뛴 PostgreSQL 전용 테스트입니다. Postgres 경로는 이번에 실행하지 않았습니다.
- 전체 백엔드 스위트(약 3,100건)는 이번에 재실행하지 않았습니다.

## 3. `ci-permissions.patch` 적용 가능 여부

```text
$ git -C /workspace/work/ttedon-launch apply --check .../ci-permissions.patch
PATCH_APPLIES_CLEAN   (exit 0)
```

- 현재 `.github/workflows/ci.yml`에는 최상위 `permissions:`가 없고, `final-integration.yml`·`pm-integration.yml`·`pm-manifest.yml`·`pm-v15-qa.yml`·`rc5-ui.yml` 5개에는 있습니다.

## 4. 공개 사이트 읽기 전용 GET (2026-12-23 KST, `https://ttedon.vercel.app`)

| 경로 | HTTP | 응답 요약 | 해석 |
|---|---:|---|---|
| `/privacy` | 200 | 개인정보처리방침 HTML(2026-12-22 기준) | 공개됨 |
| `/terms` | 200 | 서비스 이용약관 HTML(2026-12-22 기준, "무상"·"시험 운영") | 공개됨 · 유료 조항 없음 |
| `/login` | 200 | 로그인 화면 | 공개됨 |
| `/api/auth/providers` | 200 | `{"google":true,"kakao":false,"stub":false}` | Google 로그인 켜짐 |
| `/api/me` | 401 | `세션이 없거나 만료됐어요...` | 정상 인증 요구 |
| `/api/billing/plans` | 404 | `{"detail":"Not Found"}` | **99a4d78 라우터 미탑재(구버전)** |
| `/api/billing/subscriptions` | 404 | `{"detail":"Not Found"}` | 구버전 |
| `/api/family/groups` | 404 | `{"detail":"Not Found"}` | 구버전 (99a4d78이면 401 `session_required`) |
| `/api/check/none` | 404 | `{"detail":"Not Found"}` | 구버전 (99a4d78이면 404 `check_not_found`) |
| `/health`, `/health/ready` | 404 | 프런트 HTML | Vercel rewrite가 `/api/*`만 넘기므로 화면 주소에서는 백엔드 헬스 경로가 없음 |
| `/api/public-data/status` | 200 | nts·consumer_agency·kakao_local 모두 `connection_pending`, 키 미설정 | 공공데이터 키 미연결 |

- 응답 헤더 `server: Vercel`, `x-vercel-cache: HIT`, `strict-transport-security` 확인.
- `/api/billing/plans` 404는 배포된 백엔드가 `99a4d78`보다 이전이라는 근거입니다. `99a4d78`에서 `GET /api/billing/plans`는 라우터에 정의되어 있습니다(`backend/app/api/billing.py:165-167`).

## 5. 코드에서 확인한 핵심 사실(파일:줄)

- `backend/app/config.py:211` `payment_test_mode: bool = False`
- `backend/app/config.py:216` `billing_webhook_secret: str = ""`
- `backend/app/config.py:242-330` `validate_deployment()` — 운영 필수값 검증. `:293-294` `if self.payment_test_mode: raise RuntimeError("PAYMENT_TEST_MODE must be false in production")`
- `backend/app/billing/service.py:37-107` `PLANS` (2,900 / 3,900 / 4,900 / 9,900 / 구독 4,900·8,900, 전부 `hypothesis: True`)
- `backend/app/billing/service.py:115-128` `REFUND_POLICY_HYPOTHESIS` (전부 가설)
- `backend/app/billing/service.py:369` `"pg_provider": "test"`
- `backend/app/billing/service.py:915-921` `WEBHOOK_EVENT_TYPES` = payment.approved / failed / cancelled / refunded, subscription.cancelled
- `backend/app/billing/service.py:1011-1020` `verify_webhook_signature()` — HMAC-SHA256(raw body, secret) hex, `sha256=` 접두사 허용
- `backend/app/api/billing.py:358-386` `POST /api/billing/webhook` — 헤더 `x-webhook-signature` / `x-billing-signature`; secret 비면 503
- `backend/app/api/check.py:497-520` `POST /api/check/{check_id}/unlock` — `payment_test_mode`가 아니면 501
- `backend/app/check/service.py:903` `"price_krw": REPORT_PRICE_KRW` (29행 `REPORT_PRICE_KRW = 2900`), `"payment_connected": False` 고정
- `frontend/app/check/check-client.tsx:299-313` 결제 버튼 없음, 안내 문구만 표시
- `backend/app/api/family.py` 전체 라우트 목록(문서 02 §2와 동일)
- `backend/app/family/service.py:49-76` `SCOPE_FIELDS`·`DEFAULT_SCOPES`·`NEVER_SHARED`
- `backend/app/family/service.py:17-46` 초대 TTL 7일(최대 30), 상수 목록
- `backend/app/session.py:312-341`, `713-749` `delete_account()` — `users`·`oauth_accounts`·`sessions`만 삭제. `family_store`·`billing_store`는 지우지 않음
- `deploy/aws/README.md:9-10` 서울 리전 `t3.small`(2 vCPU, 2GB), Ubuntu 26.04, 20GB, `<IP-dash>.sslip.io`
- `deploy/aws/README.md:22` `git clone https://github.com/KANT-2/langsmith-kch /opt/ttedon-src` (개인 저장소로 바꿔야 함)
- `deploy/aws/README.md:56` "DB 백업은 없어요."
- `deploy/aws/setup.sh:18-39` EC2 메타데이터 `169.254.169.254/latest/meta-data/public-ipv4`로 `API_HOST` 생성, `.env` 자동 작성(`LANGSMITH_PROJECT=langsmith-kch`), `PAYMENT_TEST_MODE`·`BILLING_WEBHOOK_SECRET` 미작성
- `deploy/aws/keys.sh` 입력 대상: `OPENAI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`
- `deploy/aws/Caddyfile` `/api/internal`·`/api/internal/*` → 404
- `frontend/vercel.json`, `vercel.json` → `git.deploymentEnabled.main = false`
- `backend/app/api/auth.py` — 로그인 콜백 `${APP_BASE_URL}/api/auth/google/callback`
- `backend/app/connectors/google.py:43-52` — 연결 콜백 `${APP_BASE_URL}/api/connectors/google/callback`, 스코프 `gmail.readonly`, `calendar.readonly`, `drive.readonly`
- `backend/app/auth/provider.py:69` — 로그인 스코프 `("openid", "email", "profile")`, `access_type="online"`, `prompt="select_account"`

## 6. 공식 문서 출처 (2026-12-23 KST 조회)

| 주제 | 출처 URL | 이 문서에 반영한 내용 |
|---|---|---|
| 토스페이먼츠 계약 과정·서류·홈페이지 심사 | https://docs.tosspayments.com/guides/v2/get-started/payment-products | 개인사업자 서류(사업자등록증), 상품 1개 이상, 하단 사업자 정보, 비회원 구매, 카드사 심사 최대 14일, 테스트 연동 1~2주 |
| 토스페이먼츠 카드사 심사 체크리스트(2026-10-06 게시) | https://www.tosspayments.com/blog/articles/53711 | 통신판매업 신고번호(국민카드 필수, 간이과세자·비영리·공공기관 예외), 상품 금액 일치, 비회원/테스트 계정, 카드사 심사 10~14영업일 |
| 토스페이먼츠 웹훅 이벤트·서명 검증 | https://docs.tosspayments.com/reference/using-api/webhook-events | `tosspayments-webhook-signature`, `{payload}:{transmission-time}` HMAC-SHA256, `v1:` base64 복수 서명, 5분 창 |
| 토스페이먼츠 웹훅 연결 가이드 | https://docs.tosspayments.com/guides/v2/webhook | 서명 검증 후 결제 조회 API로 금액·상태 재확인 |
| 포트원 토스페이먼츠 계약 절차 | https://help.portone.io/content/tosspayments-contract | 신청서 접수 후 3영업일 내 안내, 계약 약 1주, 카드사 심사 약 2주 |
| 포트원 서비스 필수 구축요건 | https://help.portone.io/content/requirements | 비실물 콘텐츠 1개 이상, 상품·환불·약관·방침, 하단 사업자 정보·통신판매업번호 |
| 포트원 이용절차(보증보험·구비서류) | https://help.portone.io/category/procedure/pg-application/contract | 개인사업자 구비서류, 보증보험 기준요율 약 0.953% 예시 |
| 포트원 V2 웹훅 연동·Standard Webhooks | https://developers.portone.io/opi/ko/integration/webhook/readme-v2 | `webhook-id`/`webhook-signature`/`webhook-timestamp`, `2024-04-25` 스키마, 결제 조회 재확인 |
| Google 제한 스코프 목록 | https://support.google.com/cloud/answer/13464325?hl=en | `gmail.readonly`·`drive.readonly`가 Restricted |
| Google 민감 스코프 검증 | https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification | 민감 스코프 검증 절차·데모 영상·약 10일 |
| Google 제한 스코프 검증 | https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification | 제한 스코프 검증·보안 평가 가능성 |
| Google 검증 FAQ(유형·기간) | https://support.google.com/cloud/answer/13463817?hl=en | 브랜드 2~3영업일, 민감 약 10영업일, 제한 약 6주(보장 안 됨) |
| Google 검증 요건 | https://support.google.com/cloud/answer/13464321?hl=en | 최소 스코프·상세 정당화·기능 시연 영상·제한 스코프 보안 평가 |

## 7. 확인하지 못한 것 (추정 금지)

- `zciop-nk/ttedon` `99a4d78`을 올린 실제 AWS/Lightsail 서버의 존재·상태·접속(서버 접근 권한 없음).
- Google Cloud Console의 OAuth 클라이언트·동의 화면·검증 상태(콘솔 접근 없음). 12-22 팀 배포 기록의 `redirect_uri_mismatch`가 지금도 남아 있는지는 실제 로그인 시도로만 확인 가능.
- 토스페이먼츠·포트원 계정·심사 상태·수수료·보증보험 조건(신청 당사자만 확인 가능).
- 실제 Google 로그인·Gmail/Calendar/Drive 연결 E2E, 실제 PG 테스트 결제.
- PostgreSQL 경로 테스트(로컬에 `TEST_DATABASE_URL` 없음), 전체 백엔드 스위트 3,100건 재실행.
- 사용자의 사업자등록·통신판매업 신고 상태.
