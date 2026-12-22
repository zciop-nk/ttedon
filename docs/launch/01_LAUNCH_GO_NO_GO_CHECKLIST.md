# 01. 상용 출시 Go / No-Go 체크리스트

- 기준: `zciop-nk/ttedon` `main` **`99a4d788d205c4bb65f59c34696ce181304abc0f`** (2026-12-23 08:31 KST)
- 확인 시각: 2026-12-23 (KST)
- 방법: 코드 직접 읽기 + 로컬 pytest(`99a4d78`) + `https://ttedon.vercel.app` 읽기 전용 GET + 공식 문서
- 기호: ✅ 확인됨(통과) · ⚠️ 부분/조건부 · ❌ 차단(미구현·충돌) · ⬜ 미검증(콘솔·서버 접근 없음)

## 0. 최종 판정

> **`99a4d78` 기준 유료 상용 출시: No-Go (차단)**

차단 사유 상위 8개:

1. **실제 PG 연동 코드 없음.** `backend/app` 전체에 토스/포트원 API 호출·결제창 호출·승인 확인·취소/환불 API 호출이 0건(`pg_provider`는 `"test"` 상수만 존재).
2. **`PRODUCTION_MODE=true`에서는 결제를 받을 수 없는 구조.** `PAYMENT_TEST_MODE=false`면 모든 상태 변경 결제 API와 `/api/check/{id}/unlock`이 `501 payment_not_configured`이고(`backend/app/api/billing.py`, `backend/app/api/check.py:497-506`), `PAYMENT_TEST_MODE=true`면 `Settings.validate_deployment()`가 시작 자체를 막습니다(`backend/app/config.py:293-294`).
3. **`/check` 화면에 결제 버튼이 없음.** `backend/app/check/service.py`의 `public_view()`가 `unlock.payment_connected = False`를 고정 반환하고, `frontend/app/check/check-client.tsx`는 안내 문구만 표시합니다.
4. **공개 사이트 `https://ttedon.vercel.app`이 `99a4d78` 이전 빌드.** 2026-12-23 읽기 전용 GET에서 `/api/billing/plans`, `/api/family/groups`, `/api/check/none`이 모두 FastAPI 기본 `404 {"detail":"Not Found"}` (라우터 미탑재 빌드). `/privacy`·`/terms`는 200, `/api/auth/providers`는 `{"google":true,"kakao":false,"stub":false}`.
5. **약관이 "무상 시험 운영" 기준.** 현재 `/terms` 제3조·제12조가 "무상으로 제공"·"시험 운영"이며, 유료 결제·디지털 콘텐츠 청약철회·환불·사업자 정보(전자상거래법 제13조 표시) 조항이 없습니다. `frontend/app/terms/page.tsx`·`frontend/app/privacy/page.tsx`는 2026-12-22 기준 초안이고 운영자명도 "떼돈 팀" 자리표시자입니다.
6. **DB 자동 백업·복구 절차 없음.** `deploy/aws/README.md:56` "DB 백업은 없어요. 서버를 지우면 데이터도 사라져요." 및 `/privacy` 4장 마도 "자동 백업·스냅샷 미구축"을 명시.
7. **`ci.yml` 권한 미고정.** 다른 워크플로 5개에는 최상위 `permissions:`가 있으나 `.github/workflows/ci.yml`만 없습니다. 패치(`patches/ci-permissions.patch`)는 `99a4d78`에 `git apply --check` 통과 — 적용만 남음.
8. **가족 공유 개인정보 정책 미검토 + 삭제 범위 불일치.** 가족 정책 초안은 `02`에 준비했으나 법무 검토 전이고, `delete_account()`(`backend/app/session.py:312-341`, `713-749`)는 `family_store`·`billing_store` 레코드를 지우지 않습니다(계정 삭제 후에도 `principal`=`user:{user_id}`·`owner_session_id`가 남음).

---

## 1. 기술 · 배포

| # | 항목 | 판정 | 근거 (99a4d78 확인 사실) |
|---|---|---|---|
| T-01 | 저장소·기준 커밋 고정 | ✅ | `zciop-nk/ttedon` PUBLIC, `main` = `99a4d78` (2026-12-23 08:31 +0900, PR #1 머지 커밋) |
| T-02 | 백엔드 테스트(관련 모듈) | ✅ | 로컬 `99a4d78`: `tests/test_billing_state_machine.py` 등 5파일 **58 passed**; `tests/test_check_api.py` 등 7파일 **83 passed, 27 skipped** (skip은 `TEST_DATABASE_URL` 없는 PG 테스트) |
| T-03 | 전체 테스트(3,106건 규모) 재실행 | ⬜ | `7a4a295`에서 3,106 passed 기록은 있으나 `99a4d78`에서 전체 스위트는 이 작업에서 돌리지 않음(시간·PG 필요). 전체 CI는 GitHub Actions 결과 확인 필요 |
| T-04 | 운영 설정 검증(`validate_deployment`) | ✅ | `PRODUCTION_MODE=true`일 때 DATABASE_URL·SESSION_COOKIE_SECURE·AUTH_PROVIDER=google+client id/secret·CONNECTOR_TOKEN_KEY(32바이트+, secret과 다름)·APP_BASE_URL(https origin)·CORS 정확 origin·ALLOW_INCOMPLETE_APPROVAL=false·PAYMENT_TEST_MODE=false·redirect https·VAPID 짝·공개데이터 https·스케줄러 시 INTERNAL_TICK_TOKEN(16자+)을 요구. `test_sec_deploy.py` 통과 |
| T-05 | AWS 배포 산출물 | ✅ 존재 / ⬜ 실배포 | `deploy/aws/{setup.sh,compose.yml,Caddyfile,keys.sh}` 존재: EC2 서울 리전 `t3.small`(2 vCPU/2GB), Ubuntu 26.04, 20GB, Docker Compose(db=pgvector/pgvector:pg17 + backend + Caddy 자동 HTTPS). **`99a4d78`을 올린 개인 서버는 아직 확인 못 함** |
| T-06 | 배포 문서의 저장소 주소 | ⚠️ | `deploy/aws/README.md:22` 사용자 데이터 예시가 `git clone https://github.com/KANT-2/langsmith-kch /opt/ttedon-src`로 남아 있음. 개인 저장소 배포 시 **`https://github.com/zciop-nk/ttedon`** 로 바꿔야 함(04 런북에 수정 명령 수록) |
| T-07 | LangSmith 프로젝트 이름 불일치 | ⚠️ | `deploy/aws/setup.sh:38`이 `LANGSMITH_PROJECT=langsmith-kch`를 쓰고 `.env.example`은 `ttedon-v2` 예시. 추적은 `LANGSMITH_TRACING=false`로 꺼져 있어 기능 영향은 낮음 |
| T-08 | 환경변수 템플릿 | ✅ | `.env.example` 606줄, `Settings` 필드와 1:1 주석 분류. `tests/test_env_example_contract.py` 통과 |
| T-09 | Vercel 자동 배포 설정 | ⚠️ | 루트·`frontend/vercel.json` 모두 `"git": {"deploymentEnabled": {"main": false}}` → `main` push만으로 프로덕션 반영 안 됨. 수동 Redeploy/Promote 필요 |
| T-10 | 공개 사이트 = 최신 코드 | ❌ | `https://ttedon.vercel.app`에서 `/api/billing/plans` 404, `/api/family/groups` 404, `/api/check/none` 404 → 99a4d78 라우터가 없는 이전 빌드가 서비스 중 |
| T-11 | 헬스체크 경로 | ⚠️ | 백엔드에 `/health`, `/health/ready` 존재. 다만 Vercel rewrite는 `/api/:path*`만 넘기므로 `https://ttedon.vercel.app/health`는 404(실측). **백엔드 주소(`https://<ip-dash>.sslip.io/health`)로 직접 확인**해야 함 |
| T-12 | 내부 API 외부 차단 | ✅ 코드 / ⬜ 실서버 | Caddy가 `/api/internal`·`/api/internal/*`를 404로 응답(`deploy/aws/Caddyfile`). 실서버 외부 호출 검증은 미확인 |
| T-13 | 스케줄러 | ✅ | 기본 `SCHEDULER_ENABLED=false`. 켜면 `INTERNAL_TICK_TOKEN` 16자+ 없이는 시작 실패 |
| T-14 | 디스크·메모리 여유 | ⚠️ | 12-22 팀 배포 기록(`deploy/aws/DEPLOY_LOG_1222.md`): `t3.small` 디스크 19GB 중 3.1GB 남음(84% 사용), 백엔드 216MB. 개인 신규 서버는 실측 필요, 로그·백업 증가 시 확장 계획 필요 |

## 2. 보안 · 개인정보

| # | 항목 | 판정 | 근거 |
|---|---|---|---|
| S-01 | 운영 쿠키·CORS | ✅ | `SESSION_COOKIE_SECURE=true` 강제, `CORS_ORIGINS` 정확 origin만 허용(`config.py:242-295`), 세션 쿠키 HttpOnly·SameSite=lax(Vercel rewrite 같은 사이트) |
| S-02 | OAuth state·PKCE | ✅ | `backend/app/api/auth.py` state + PKCE S256, state HttpOnly 쿠키 600초. `test_sec_oauth.py` 통과 |
| S-03 | 연결 토큰 암호화 키 분리 | ✅ | 운영에서 `CONNECTOR_TOKEN_KEY` 32바이트+ 및 OAuth secret과 다른 값 강제 |
| S-04 | 가족·결제 ACL | ✅ | 가족: `family_id`+활성 구성원+동의 scope 3중 검증, 타인 403(`test_family_api.py`). 결제: 소유자 외 403(`test_billing_*`). 총 58+83 테스트 중 해당분 통과 |
| S-05 | GitHub Actions 최소 권한 | ❌ | `.github/workflows/ci.yml` 최상위 `permissions:` 없음. 5개 다른 워크플로에는 `permissions:` 존재. 패치 준비됨, 적용 전 |
| S-06 | 비밀값 저장 위치 | ✅ 설계 | 실제 키는 레포에 없음. `sudo ttedon-keys`가 화면에 안 보이게 입력받아 `/opt/ttedon/.env`(700 폴더, 077 umask)에 저장. GitHub Secrets는 0개를 유지 |
| S-07 | 레이트리밋·프록시 신뢰 | ⚠️ | 기본 `TRUSTED_PROXY_HOPS=0`, `TRUSTED_PROXY_CIDRS=[]`. Caddy 뒤에서는 접속 IP가 모두 Caddy 컨테이너 IP로 보여 **IP 기준 한도(체크 분석 분당 20·시간당 120, 세션 생성 등)가 전체 이용자 공용**으로 작동. `setup.sh`가 `SESSION_CREATE_LIMIT=60`으로 올려 두었지만 체크 분석 한도는 그대로. Caddy 컨테이너 대역 확인 후 `TRUSTED_PROXY_CIDRS` 설정 권장 |
| S-08 | 비회원 점검 데이터 보관 | ✅ | `/api/check` 비회원 기록은 메모리 TTL 캐시(`GUEST_CHECK_TTL_S=1800`) + HttpOnly `kch_check` 쿠키 소유 바인딩, 만료 시 410 삭제. `test_check_guest_ttl.py` 통과 |
| S-09 | 계정 삭제(Google 권한 철회 포함) | ✅ / ❌ | `DELETE /api/account`: Google revoke 시도 후 세션·로그인 토큰·`users`·`oauth_accounts` 삭제(`auth.py:delete_account`). **단, `family_store`(그룹·구성원·초대·공유·감사)와 `billing_store`(결제·구독·멱등키·웹훅) 행은 남음** → 개인정보처리방침 4장의 삭제 약속과 불일치 |
| S-10 | 가족 감사 로그 무기한 보관 | ⚠️ | `family_store`의 `audit` 컬렉션에 actor(`principal`)·상세 JSON이 남고 삭제·보존기간 코드가 없음. 02 초안에서 보존기간 제안 |
| S-11 | 가족 그룹 해체 API | ❌ | 그룹·감사·초대를 지우는 엔드포인트 없음. 대표는 제거 불가(`owner_cannot_be_removed`) |
| S-12 | 운영 모니터링·오류 관측 | ❌ | `.env.example` 10절 `SENTRY_DSN`은 "후보(현재 앱이 읽지 않는 설정)"로 표기. 업타임 알림·알림 채널 코드 없음 |
| S-13 | 접근 통제·키 관리·침해 대응 문서 | ❌ | `/privacy` 9장이 스스로 "문서로 확정되지 않았습니다(확인 필요)"로 표기 |
| S-14 | DB 전송·저장 암호화 | ⚠️ | 전송 https(Caddy) 확인. DB 내부 통신은 같은 Compose 네트워크(http), 디스크 암호화(EBS/Lightsail) 설정은 콘솔 접근 없어 미검증 |
| S-15 | 결제 웹훅 서명 fail-closed | ✅ 코드 | `BILLING_WEBHOOK_SECRET` 비면 503, 서명 불일치 401, raw body HMAC-SHA256, `event_id` 멱등. `test_billing_webhook_entitlements.py` 통과. 단 **토스/포트원 실제 서명 형식과는 다름(아래 P-06)** |

## 3. 법무 · 약관

| # | 항목 | 판정 | 근거 |
|---|---|---|---|
| L-01 | 개인정보처리방침·이용약관 공개 URL | ✅ | `https://ttedon.vercel.app/privacy` 200, `https://ttedon.vercel.app/terms` 200 (2026-12-23 실측). 데이터는 2026-12-22 기준 |
| L-02 | Google Limited Use 문구 | ✅ | `/privacy` 6장 가·바에 Limited Use 문구(영·국문)와 "학습에 사용하지 않음" 명시 |
| L-03 | 유료 서비스 약관 | ❌ | `/terms` 제3조 "무상으로 제공", 제12조 "무상 시험 제공" → 유료 결제와 직접 충돌. 결제·환불·청약철회 조항 없음 |
| L-04 | 전자상거래법 제13조 사업자 정보 표시 | ❌ | 상호명·사업자등록번호·대표자·사업장 주소·연락처·통신판매업 신고번호 표기가 사이트 어디에도 없음(프런트 컴포넌트 검색 0건). PG 심사·카드사 심사 필수 |
| L-05 | 디지털 콘텐츠 청약철회 제한 고지·동의 | ❌ | `billing/service.py`의 `REFUND_POLICY_HYPOTHESIS`에 "14일 청약철회 예외 고지 필요(가설)" 주석만 있고, 결제 전 고지·별도 동의 저장 코드 없음(03에 문구 초안) |
| L-06 | 가족 공유 개인정보 정책 | ❌ | `/privacy`·`/terms`에 가족 공유 언급 없음. `02_FAMILY_PRIVACY_POLICY_DRAFT.md` 초안만 준비 (법무 검토 전) |
| L-07 | 유료 결제 시 PG 수탁(제3자 제공) 고지 | ❌ | `/privacy` 외부 전송 표에 PG(토스페이먼츠/포트원) 없음. PG 계약 후 결제 정보 처리 위탁 추가 필요 |
| L-08 | 백업 도입 후 방침 갱신 | ⚠️ | `/privacy` 4장 마·9장이 "자동 백업 미구축"으로 기재 → 백업 도입 시 문구 갱신 필요 |
| L-09 | 운영자 표기·시행일 확정 | ⚠️ | "운영자: 떼돈 팀", 문의 `zciop0115@gmail.com`, 시행일 2026-12-22. 개인사업자 정보 확정 후 교체 필요 |
| L-10 | 만 14세 미만 보호 절차 | ❌ | `/privacy` 10장 "만 14세 이상 대상, 별도 연령 확인 절차 미구현(확인 필요)". 가족 초대에도 연령 확인 없음 |
| L-11 | 해지·환불 UI/약관 정합 | ⚠️ | 구독 해지 API는 있으나(다음 결제일까지 이용) 해지 화면·환불 신청 화면과 약관이 없음 |

## 4. 결제 (PG)

| # | 항목 | 판정 | 근거 |
|---|---|---|---|
| P-01 | 플랜 카탈로그 | ✅(가설) | `report_single` 2,900 · `seller_verified_link` 3,900 · `transfer_package` 4,900 · `work_package` 9,900 · `subscription_personal` 4,900/월 · `subscription_family` 8,900/월(최대 5명 가설). 전부 `hypothesis: true`, `real_pg_connected: false` |
| P-02 | 결제 상태 머신·멱등·환불·영수증 | ✅ 코드 | pending→paid→(partially_refunded→refunded) \| cancelled \| failed. 멱등키 충돌 409, 부분환불, 취소=전액환불, 테스트 모드 표기. `test_billing_state_machine.py` 통과 |
| P-03 | 구독 | ⚠️ | 구독 시작·해지 상태만 존재. **자동 갱신 청구 작업·빌링키 저장 없음** (테스트 모드 구독 1건 생성 후 해지만 가능) |
| P-04 | 유료 권한(entitlement) | ✅ 코드 | `PLAN_ENTITLEMENTS`: `report_single`→`check_report`, `transfer_package`→`check_report`+`verified_link`+`transfer_checklist`, `seller_verified_link`→`verified_link`, `work_package`, 구독 2종. 환불 시 권한 회수, 무료 안전 정보는 유지 |
| P-05 | 실제 PG 어댑터 | ❌ | 토스/포트원 API 호출·결제창 SDK·승인 확인·취소/환불 요청 0건. `pg_provider`는 `"test"` 하드코딩(`billing/service.py:369`) |
| P-06 | 웹훅 서명 형식 정합 | ❌ | 우리 코드: `X-Webhook-Signature: sha256=<hex>` = HMAC-SHA256(raw body, secret). 토스 공식: `tosspayments-webhook-signature` 헤더, `{payload}:{transmission-time}`을 키로 HMAC 후 `v1:<base64>` 비교. 포트원 V2: Standard Webhooks(`webhook-id`·`webhook-signature`·`webhook-timestamp`). **변환 어댑터 필요** |
| P-07 | 웹훅 후 결제 재조회 | ❌ | 토스/포트원 문서 모두 서명 검증 뒤 결제 조회 API로 금액·상태 교차 확인을 권장. 현재 코드는 웹훅 본문의 `amount_krw`만 사용 |
| P-08 | 결제창·체크아웃 UI | ❌ | 프런트에 플랜/가격/결제 화면 없음. `/check`는 `payment_connected: false` 고정, 결제 버튼·동의 체크박스·실패/취소 처리 없음 |
| P-09 | `BILLING_WEBHOOK_SECRET` 배포 반영 | ❌ | `deploy/aws/setup.sh`·`keys.sh`가 이 값을 쓰지 않음. 넣지 않으면 웹훅은 503 |
| P-10 | 프로덕션 결제 게이트 구조 | ❌ | `payment_test_mode`와 "실제 PG 연결" 플래그가 분리되어 있지 않음. 실제 PG를 붙이려면 코드 변경 필요(03 §6) |
| P-11 | 환불 정책 코드 강제 | ⚠️ | `REFUND_POLICY_HYPOTHESIS`(미열람 5분 내 전액 등)는 안내용 dict이며 API는 소유자 요청 시 임의 금액 부분환불을 허용. 약관·UI·코드 중 어디에도 강제 로직 없음 |

## 5. 운영 · 고객지원

| # | 항목 | 판정 | 근거 |
|---|---|---|---|
| O-01 | DB 자동 백업 | ❌ | 없음. `deploy/aws/README.md:56`, `/privacy` 4장 마. 04에 일일 `pg_dump` 초안 스크립트 수록(실행·cron 등록 안 함) |
| O-02 | 복구 리허설 | ❌ | 없음. 04에 운영 DB를 건드리지 않는 임시 컨테이너 리허설 절차 수록 |
| O-03 | 롤백 | ⚠️ | 백엔드: 이전 SHA 체크아웃 후 `sudo ttedon up -d --build`(수동). Vercel: 이전 배포 Promote. 문서화된 이미지 태그 보관 규칙 없음 |
| O-04 | 장애 대응·연락 체계 | ❌ | 고객 문의는 이메일 `zciop0115@gmail.com`뿐. 응대 시간·처리 절차·장애 공지 채널 문서 없음 |
| O-05 | 요금·비용 가드 | ⚠️ | OpenAI 지출 한도는 대시보드 설정(외부). 코드 자체 일일 한도: `SERVICE_DAILY_LLM_TOKENS=600000`을 `setup.sh`가 설정, 기본 일일 호출 한도 존재. Vercel Hobby의 비상업 이용 조건 여부는 Vercel 약관 확인 필요 |
| O-06 | 모니터링·알림 | ❌ | S-12와 같음. 업타임·5xx·디스크·백업 실패 알림 없음 |
| O-07 | 실결제 스모크 테스트(소액→환불) | ❌ | 미실행(실제 결제는 이 작업에서 금지) |

---

## 6. Go 전환 필수 P0 목록 (권장 순서)

| 순번 | 할 일 | Cal | 근거 문서 |
|---|---|---|---|
| 1 | `ci-permissions.patch` 적용 + GitHub Actions 기본 권한 Read-only | 5분 | 04 §4 |
| 2 | Google OAuth redirect URI 2개 등록·로그인 재확인, 동의 화면 브랜딩/스코프 입력 | 15분 | 04 §1 |
| 3 | AWS 서울 EC2(또는 Lightsail) 개인 서버에 `99a4d78` 배포 + `sudo ttedon-keys` | 30분 | 04 §2 |
| 4 | Vercel `BACKEND_ORIGIN` 변경 후 수동 Redeploy → 공개 사이트가 `99a4d78`임을 확인 | 5분 | 04 §2 |
| 5 | DB 일일 백업 등록 + 복구 리허설 1회 + 방침 갱신 | 30분 | 04 §3 |
| 6 | 사업자 정보(상호·사업자번호·대표자·주소·전화·통신판매업 신고번호) 확정·표기 | 외부 1~3영업일 | 03, 04 |
| 7 | 유료 약관·개인정보(PG 위탁·가족·백업) 개정안 반영 | 1시간+법무 검토 | 02, 03 |
| 8 | 토스페이먼츠/포트원 가맹 신청 + 심사 서류 제출 | 1일(카드사 심사 최대 10~14영업일) | 03 §2 |
| 9 | PG 어댑터·웹훅 어댑터·체크아웃 UI·청약철회 동의 기록 구현 및 테스트 키 E2E | 개발 작업(체리) | 03 §5~6 |
| 10 | 라이브 키 전환, 본인 카드 2,900원 실결제 1건→잠금 해제→환불 1건. 이후 공개 | 30분 | 05 |

> 위 10개가 끝나기 전에는 유료 결제를 공개하지 않습니다. 공개 전 `/check`의 무료 미리보기는 현재 코드로도 동작합니다(요금·결제 안내는 "아직 결제를 받지 않아요"로 정직하게 표시됨).
