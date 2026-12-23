# 03. PG(토스페이먼츠 · 포트원) 입점·연동 준비 문서

- 기준 코드: `zciop-nk/ttedon` `99a4d78` — `backend/app/api/billing.py`, `backend/app/billing/service.py`, `backend/app/billing/store.py`, `backend/app/api/check.py`, `backend/app/config.py`
- 작성: 2026-12-23 (KST). **가격·환불 조건은 코드에서도 전부 가설(`hypothesis: true`)이며, 이 문서의 문구는 법무·PG 심사 전 초안입니다.**
- 공식 문서 확인일: 2026-12-23 (KST). 출처 링크는 `evidence/VERIFICATION_99a4d78.md` §4. PG 정책은 바뀔 수 있으므로 신청 직전에 공식 페이지를 다시 확인합니다.

> **읽는 법 (2026-12-23 갱신):** 이 문서의 코드 상태 판정은 `99a4d78` 시점 기록입니다. 그 뒤 PR #4·#11·#12·#13으로 PG 어댑터·웹훅 어댑터·결제 화면·동의 기록이 들어왔습니다. 현재 판정은 [`01_LAUNCH_GO_NO_GO_CHECKLIST.md`](01_LAUNCH_GO_NO_GO_CHECKLIST.md) 4절을 봅니다. 화면 주소는 `https://ttedon-dun.vercel.app`입니다.

---

## 1. 현재 상태 요약 (99a4d78)

| 항목 | 상태 |
|---|---|
| 플랜 카탈로그(`GET /api/billing/plans`) | 있음. 모든 플랜 `hypothesis: true`, `real_pg_connected: false` |
| 결제·환불·구독 상태 머신(테스트 모드) | 있음 (`test_billing_state_machine.py`, `test_billing_webhook_entitlements.py` 통과) |
| 실제 PG 연동 코드 | **없음** — 토스/포트원 API 호출 0건, `pg_provider`는 `"test"` 상수 |
| 결제 진입점 | **없음** — 프런트 플랜·결제 화면 0개. `/check`의 `payment_connected`는 `False` 고정(`check/service.py`) |
| `POST /api/billing/payments` 등 상태 변경 API | `PAYMENT_TEST_MODE=false`(운영 기본)이면 **501 `payment_not_configured`** |
| `PRODUCTION_MODE=true` + `PAYMENT_TEST_MODE=true` | 시작 실패(`config.py:293-294`) → **현재 구조로는 운영에서 결제 시도 자체가 불가** |
| `POST /api/billing/webhook` | HMAC-SHA256 서명 검증 + `event_id` 멱등 구현됨. 비밀값 없으면 503(fail-closed). 단 **토스/포트원 실제 서명 형식과 다름**(§5) |
| `BILLING_WEBHOOK_SECRET` | `deploy/aws/setup.sh`·`keys.sh`가 쓰지 않음 → 운영 `.env`에 수동 추가 필요 |

> 결론: 상용 결제를 열려면 **PG 가맹 심사(사업자 서류·사이트 심사·카드사 심사)** 와 **코드 변경(§6)** 이 모두 필요합니다.

## 2. 플랜 카탈로그 (코드 값 그대로)

`billing/service.py` `PLANS` (모두 `hypothesis: true`):

| `plan_id` | 이름 | 종류 | 가격(원) | 주기 | 부여되는 유료 권한(`PLAN_ENTITLEMENTS`) |
|---|---|---|---:|---|---|
| `report_single` | 단건 안심 리포트 | one_time | 2,900 | — | `check_report` |
| `seller_verified_link` | 판매자 인증 링크 | one_time | 3,900 | — | `verified_link` |
| `transfer_package` | 양도 패키지 | one_time | 4,900 | — | `check_report`, `verified_link`, `transfer_checklist` |
| `work_package` | 업무 패키지 | one_time | 9,900 | — | `work_package` (phase2_exp) |
| `subscription_personal` | 구독 — 개인 | subscription | 4,900 | 월 | `subscription_personal` (phase3_exp) |
| `subscription_family` | 구독 — 가족 | subscription | 8,900 | 월 | `subscription_family` (최대 5명 — `max_members_hypothesis: true`) |

- `/api/check/{check_id}/unlock`에서 쓸 수 있는 플랜(`REPORT_PLANS`): `report_single`, `transfer_package`. 점검서 잠금 해제 단건 가격은 `check/service.py` `REPORT_PRICE_KRW = 2900`.
- `report_single` 포함 항목(가설): 블러 해제(계약서 원문 하이라이트), 양도비·위약금 계산표, 회당가 비교, 센터 확인 질문 5개, PDF 저장.
- 유료 결제가 취소·환불되면 유료 권한은 회수되고, **무료 안전 정보(요약·공개 항목 1건·면책)는 유지**됩니다(`check.py:_paid_access`).
- 심사 제출 전에: (1) 최종 가격 확정(가설 표기 제거), (2) 각 상품의 **화면 상세 페이지** 제작(가격·제공 내용·제공 시점·이용 기간·환불 조건·이용 방법), (3) 상품별 대표 이미지, (4) 비회원 구매 경로 또는 심사용 테스트 계정.

> 심사 관점: 토스페이먼츠는 "상품 금액과 실제 결제 금액 일치", "판매 가능한 상품 1개 이상(샘플·0원 상품 불가)", "상품 이미지 깨짐·중복 없음", "비실물 콘텐츠는 제공 기간·환불 정책 명시"를 요구합니다. 포트원 안내도 비실물(콘텐츠) 서비스는 1개 이상 상품 등록과 가격 고정을 요구합니다.

## 3. 입점 심사 준비물 체크리스트

### 3.1 사업자·계약 서류 (고나경님 본인 확인 필요)

| # | 서류·정보 | 비고 | 상태 |
|---|---|---|---|
| 1 | 사업자등록증(개인사업자) — 또는 사업자등록 선행 | 토스·포트원 모두 사업자만 계약 가능 | ⬜ 미확인 |
| 2 | 대표자 신분증 | 본인인증 절차 있음 | ⬜ |
| 3 | 정산받을 통장 사본(대표자 명의) | | ⬜ |
| 4 | 인감증명서(대표자 명의, 3개월 이내) 등 추가 구비서류 | PG가 메일로 안내 | ⬜ |
| 5 | **통신판매업 신고번호** | 국민카드 심사에 필수(간이과세자·비영리·공공기관은 예외). 필요 시 "구매안전확인증"을 PG에 요청해 발급 | ⬜ |
| 6 | 보증보험 가입 여부·보증금액 | 콘텐츠·쇼핑몰 업종에 따라 달라짐. 보증금액으로 월 정산한도가 정해짐(포트원 안내: 기준요율 약 0.953% 예시) | ⬜ PG 안내 확인 |
| 7 | 사업자 정보(상호명·사업자등록번호·대표자명·사업장 주소·대표 전화번호·이메일) | 사이트 하단에 **사업자등록증과 동일하게** 표시 | ❌ 사이트에 없음 |

### 3.2 사이트(홈페이지) 심사 항목

| # | 요구사항 (토스페이먼츠·포트원 안내 기준) | 현재 사이트(`99a4d78` 및 공개 `ttedon.vercel.app`) | 판정 |
|---|---|---|---|
| 1 | 판매 상품(서비스) 1개 이상 등록·노출, 실제 판매 가격과 결제 금액 일치 | 플랜 API만 있고 **상품/가격 페이지 없음** | ❌ |
| 2 | 상품 상세: 서비스 내용, 제공 시점·이용 기간, 건당 가격, 환불 정책 | 없음 | ❌ |
| 3 | 상품 이미지·설명에 테스트/샘플/깨진 이미지/0원 상품 없음 | 상품 페이지 없음 | ❌ |
| 4 | 비회원도 구매 가능(또는 심사용 테스트 계정 제공) | 현재 결제 자체가 비회원·회원 모두 501 | ❌ |
| 5 | 홈페이지 하단 사업자 정보 상시 노출(메인·결제 페이지 포함) | 없음 | ❌ |
| 6 | 이용약관·개인정보처리방침 링크(결제 화면에서도 접근) | `/terms`, `/privacy` 있음(2026-12-22 초안) | ⚠️ 링크 있음 · 유료 조항 없음 |
| 7 | 환불·취소·청약철회 안내 | 없음(가설 dict만 존재) | ❌ |
| 8 | 고객센터 연락처·이메일 | `/privacy`·`/terms`에 `zciop0115@gmail.com`만 있음 | ⚠️ 보강 필요 |
| 9 | 테스트 키로라도 결제창이 실제로 뜨는지 | 결제창 연동 없음 | ❌ |
| 10 | 실 운영 도메인으로 심사(테스트·staging 도메인은 일부 카드사 반려 위험) | `https://ttedon.vercel.app` 실 도메인 사용 가능 | ✅ |
| 11 | 결제 페이지·상품이 로그인 없이 확인 가능(폐쇄몰이면 테스트 계정 제공) | 공개 사이트 | ✅ |

### 3.3 심사·계약 예상 소요 (공식 안내, 조건에 따라 변동)

- **토스페이먼츠** 프로젝트 체크리스트: 가입·이용 신청 1일 → 서류·홈페이지 심사 1~2일 → **카드사 심사 최대 14일** → 결제 연동·테스트 1~2주 → QA·라이브 전환 약 1주. 카드사 심사는 계약 완료 후 보통 10~14영업일(휴일에 따라 더 길어질 수 있음).
- **포트원** 경유: 신청서 접수 후 영업일 3일 이내 계약 절차 안내 → 계약 완료까지 약 1주 → 카드사 심사 약 2주.
- 공통: 카드사 심사 완료 전 실결제는 실패하므로 **심사 완료 후 공개**를 권장. 보증보험 가입은 계약 단계에서 PG가 안내합니다.

### 3.4 토스페이먼츠 직접 vs 포트원 경유 (선택 참고)

| 관점 | 토스페이먼츠 직접 | 포트원 V2 경유 |
|---|---|---|
| 계약 | 토스페이먼츠에 전자계약 신청 | 포트원 관리자콘솔에서 신청서 접수 → 토스 계약 진행 |
| 연동 | 토스 개발자센터 v2 결제창·결제 승인·취소 API, Basic 인증(시크릿 키) | 포트원 SDK·REST API(결제 조회 `getPayment` 등), 관리자콘솔에서 채널 관리 |
| 웹훅 | `tosspayments-webhook-signature` 헤더, `{payload}:{transmission-time}` HMAC, `v1:<base64>` | Standard Webhooks(`webhook-id`, `webhook-signature`, `webhook-timestamp`), `2024-04-25` 스키마 |
| 장점 | 단일 PG와 직접 계약·정산 | PG 교체·추가가 쉬움, 관리자콘솔 통합 |
| 단점 | 다른 PG로 옮길 때 재연동 | 계층 하나 추가, 포트원 정책·수수료 확인 필요 |

어느 쪽이든 **우리 코드에는 어댑터가 새로 필요합니다**(§5~6). 소액 단건 검증이 목표라면 한 PG(토스페이먼츠)로 시작해 결제창·승인·취소·웹훅 4가지만 먼저 붙이는 것이 가장 짧습니다.

## 4. 환불 · 청약철회 안내 문구 초안 (법무·PG 검토 전)

### 4.1 현재 코드의 가설(`REFUND_POLICY_HYPOTHESIS`)

- 리포트가 열리기 전(결제 후 5분 내·미열람)에는 전액 환불(가설)
- 열람 후에는 디지털 콘텐츠 특성상 환불 제한. 단 점검 오류면 전액 환불(가설)
- 중복·오류 결제는 24시간 내 자동 취소(가설)
- `max_days: 14`, "14일 청약철회 예외(디지털 콘텐츠) 고지 필요(가설)"

> 위 가설은 **약관·화면·코드 어디에도 강제되어 있지 않습니다.** `POST /api/billing/payments/{id}/refund`는 소유자 요청 시 임의 금액(남은 금액 이내) 부분환불을 허용하므로, 정책을 확정하고 운영 절차·화면 문구·(필요 시) 코드 제한을 맞춰야 합니다.

### 4.2 결제 화면 고지문 초안

**결제 전 요약 (버튼 위 표시)**
> · 상품: 단건 안심 리포트(계약서·양도 글 위험 점검 결과 전체) · 가격: 2,900원(부가세 포함) · 제공 시점: 결제 확인 즉시 화면에서 열림
> · 이 상품은 **결제 즉시 제공이 시작되는 디지털 콘텐츠**입니다. 아래 '결제 전 동의'에 체크하셔야 결제를 진행할 수 있습니다.
> · 제공이 시작되기 전에는 언제든 전액 환불받을 수 있습니다. 제공이 시작된 뒤에는 콘텐츠를 열람한 경우 청약철회가 제한됩니다.

**결제 전 동의 체크박스 (체크 없으면 결제 버튼 비활성)**
> [ ] 나는 이 상품이 **즉시 제공되는 디지털 콘텐츠**이며, 제공이 시작되면 콘텐츠를 열람한 경우 청약철회가 제한된다는 사실을 확인했습니다. (전자상거래 등에서의 소비자보호에 관한 법률 제17조 제2항 제5호)

- **[구현 필요]** 동의 시각·동의 문구 버전·`payment_id`를 서버에 기록해야 합니다. 현재 `billing_store`에는 이런 동의 기록 필드가 없습니다.

### 4.3 환불·청약철회 안내 페이지 초안

> **1. 청약철회**
> 이용자는 재화 등을 받은 날부터 7일 이내에 청약철회를 신청할 수 있습니다. 다만 **즉시 제공이 시작되는 디지털 콘텐츠**로서 결제 전에 그 사실을 고지하고 이용자가 별도로 동의한 경우, 콘텐츠 제공이 시작된 뒤에는 청약철회가 제한됩니다. (전자상거래법 제17조 제2항 제5호)
>
> **2. 환불 기준 (초안 — 확정 전)**
> - 콘텐츠가 열리기 전(결제 후 5분 내, 미열람): 전액 환불
> - 콘텐츠를 열람한 뒤: 청약철회 제한. 다만 점검 결과가 명백히 잘못되었거나 결제 오류·중복 결제가 확인되면 전액 환불
> - 중복·오류 결제: 확인 즉시 24시간 내 취소
>
> **3. 환불 신청 방법**
> - 앱 안 '결제 내역 > 환불 요청' 또는 이메일 `zciop0115@gmail.com` (영업일 기준 3일 이내 처리, 카드사 사정에 따라 환불 반영까지 3~5영업일 소요될 수 있음)
>
> **4. 구독 해지**
> - 구독은 언제든 해지할 수 있고, 해지하면 **다음 결제일 전까지 이용한 뒤 이후 자동 갱신되지 않습니다.** 이미 결제된 기간의 요금은 원칙적으로 환불되지 않으며, 중도 해지 시 남은 기간은 위 환불 기준에 따릅니다.
>
> **5. 사업자 정보** (전자상거래법 제13조)
> - 상호: [확정 필요] · 대표자: [확정 필요] · 사업자등록번호: [확정 필요] · 통신판매업 신고번호: [확정 필요]
> - 사업장 주소: [확정 필요] · 대표 전화: [확정 필요] · 이메일: zciop0115@gmail.com

> 문구의 법적 정확성(디지털 콘텐츠 청약철회 제한의 요건, "5분 내 전액 환불" 같은 자체 정책의 유효성, 구독 중도 해지 환불 기준)은 **법무 검토**가 필요합니다. 검토 없이 "청약철회 불가"로 단정하지 않습니다.

## 5. 웹훅 연결 순서와 현재 코드 스펙

### 5.1 현재 구현 (`POST /api/billing/webhook`, `api/billing.py:358-386`)

- 인증: 세션·로그인이 아니라 서명. 헤더 `X-Webhook-Signature` 또는 `X-Billing-Signature`, 값 `sha256=<hex>`(접두사 생략 허용). **원문 그대로의 요청 본문**(파싱 전 `await request.body()`)에 대해 `HMAC-SHA256(BILLING_WEBHOOK_SECRET, raw_body)`을 hex로 계산해 `hmac.compare_digest` 비교.
- 비밀값 `BILLING_WEBHOOK_SECRET`이 비어 있으면 **503 `webhook_not_configured`**(어떤 이벤트도 처리 안 함).
- 서명 불일치 **401 `invalid_signature`**, JSON 아님/객체 아님 **422 `invalid_payload`**.
- 처리 이벤트(`WEBHOOK_EVENT_TYPES`): `payment.approved`, `payment.failed`, `payment.cancelled`, `payment.refunded`, `subscription.cancelled`.
- 본문 필드: `event_id`(필수·200자 이하, **멱등키**), `type`(필수), `payment.*`는 `payment_id`(필수) + 선택 `amount_krw`·`reason`·`idempotency_key`; `subscription.cancelled`는 `subscription_id`(필수).
- 동작: 이벤트 1건을 결제 상태 머신에 반영. 같은 `event_id`는 처음 결과를 `duplicate: true`로 반환. 상태 전이 규칙을 벗어나는 이벤트(이미 환불된 결제에 취소 등)는 409 대신 `ignored: true`로 기록하고 200(재전송 방지). 알 수 없는 `type`·필수 필드 누락은 422, 없는 `payment_id`/`subscription_id`는 404.
- 저장: `billing_store`의 `webhook` 컬렉션(key=`event_id`).

요청 예시(현재 코드 기준 — 테스트 키·스테이징에서만):

```bash
BODY='{"event_id":"evt-001","type":"payment.approved","payment_id":"pay-xxxx","amount_krw":2900}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$BILLING_WEBHOOK_SECRET" | awk '{print $2}')"
curl -sS -X POST "https://<백엔드 주소>/api/billing/webhook" \
  -H "Content-Type: application/json" -H "X-Webhook-Signature: $SIG" -d "$BODY"
```

### 5.2 ⚠️ 토스/포트원 실제 웹훅과의 차이 (공식 문서 확인)

| | 현재 코드 | 토스페이먼츠 | 포트원 V2 (`2024-04-25`) |
|---|---|---|---|
| 서명 헤더 | `X-Webhook-Signature` | `tosspayments-webhook-signature` (`v1:<base64>`, 쉼표 구분 복수 서명) | `webhook-id`, `webhook-signature`, `webhook-timestamp` (Standard Webhooks) |
| 서명 대상 | raw body | `{payload}:{tosspayments-webhook-transmission-time}` | Standard Webhooks 규격(SDK `Webhook.verify` 또는 스펙 구현) |
| 재생 방지 | 없음 | `tosspayments-webhook-transmission-time`이 수신 시각과 5분 초과 시 거부 권장 | timestamp 검증(Standard Webhooks) |
| 이벤트 키 | `event_id` | 본문 `eventId`(없는 이벤트도 있음), 발송 식별자는 `tosspayments-webhook-transmission-id` | `webhook-id`(재전송 동일), 본문 `type`·`timestamp`·`data` |
| 후속 확인 | 없음(본문 금액만 대조) | 서명 뒤 **결제 조회 API로 금액·상태·orderId·mId 교차 확인** | 서명 뒤 포트원 `getPayment`로 금액·상태 확인 |
| 응답 | 200 즉시 | 10초 내 200, 실패 시 최대 7회 재전송 | 200 즉시(오류 4xx/5xx 시 재시도) |

> 따라서 **현재 `POST /api/billing/webhook`은 토스·포트원 웹훅을 그대로 받을 수 없습니다.** PG 그대로의 웹훅을 받는 어댑터 엔드포인트(예: `/api/billing/webhook/toss`, `/api/billing/webhook/portone`)를 추가해 ① PG별 서명 검증 ② timestamp 창 검사 ③ 결제 조회 API로 금액·상태 재확인 ④ 내부 이벤트 `{event_id, type, payment_id, amount_krw}`로 변환 ⑤ 기존 `apply_webhook_event` 호출 후 10초 내 200 응답(무거운 처리는 비동기) 순서로 설계하는 것이 안전합니다.

### 5.3 연결 순서 (실행 시)

1. **비밀값 준비**(서버에서만): `openssl rand -hex 32` → `/opt/ttedon/.env`에 `BILLING_WEBHOOK_SECRET=<값>` 추가 → `sudo ttedon up -d`로 백엔드 재시작. `doctor` 대신 `curl https://<백엔드>/health/ready`로 `ok` 확인.
2. **PG 콘솔에 웹훅 URL 등록**(테스트 채널 먼저): 토스 `https://ttedon-dun.vercel.app/api/billing/webhook/toss`, 포트원 `https://ttedon-dun.vercel.app/api/billing/webhook/portone`(Vercel rewrite → 백엔드) 또는 백엔드 직접 주소. 비밀값은 각각 `TOSS_PAYMENTS_WEBHOOK_SECRET`·`PORTONE_WEBHOOK_SECRET`. 반드시 **https**.
3. **어댑터 배포**(§6): PG 서명 검증 + 결제 조회 재확인. 어댑터 없이 PG 콘솔에 바로 등록하면 401/422가 쌓입니다.
4. **테스트 결제→웹훅→권한 확인**:
   - `POST /api/billing/payments`(테스트 모드)로 pending 생성 → PG 테스트 결제창/승인 → `payment.approved` 웹훅 수신 → `GET /api/billing/payments/{id}`가 `paid`인지 → `GET /api/check/{check_id}`에서 `paid: true`(또는 entitlement `has_access`) 확인.
   - 같은 `event_id`를 두 번 보내 두 번째가 `duplicate: true`, 상태 변화 없음 확인.
   - 잘못된 서명은 401, 서명 없는 요청은 401, secret 비운 상태는 503 확인.
   - 환불: `POST /api/billing/payments/{id}/refund`(테스트) → `payment.refunded` → `GET /api/check/{id}`에서 `paid: false`, `free_safety_info: true` 확인.
5. **라이브 전환**: PG 라이브 키(시크릿 키·채널 키) 발급 → 서버 `.env`에만 입력 → 라이브 웹훅 URL·시크릿 등록 → 소액 실결제 1건으로 최종 확인 → 공개.

## 6. 상용 결제를 위한 코드 변경 요구 목록 (아직 하지 않음)

| 우선 | 변경 | 내용 |
|---|---|---|
| P0-1 | PG 결제 어댑터 신설 | 토스페이먼츠 v2(결제창→`confirm` 승인 API→`cancel`/환불 API) 또는 포트원 V2(`requestPayment`→`getPayment`→`cancelPayment`). 시크릿 키는 서버 환경변수로만 |
| P0-2 | 결제 게이트 구조 분리 | `payment_test_mode`(모의)와 `payment_provider`(`none`\|`toss`\|`portone`) 분리. 운영에서 실제 PG가 설정되면 결제 허용, 미설정이면 501. `validate_deployment`의 `payment_test_mode` 금지 규칙은 유지 |
| P0-3 | 결제 생성·승인 흐름 연결 | 우리 `payments` 레코드 `payment_id`를 PG의 `orderId`/`paymentId`로 사용, 금액은 서버의 플랜 가격으로만 고정. 승인은 서버가 PG에 확인 요청해 `amount`·`orderId`·`status`가 일치할 때만 `paid` |
| P0-4 | 웹훅 어댑터 | PG별 서명 검증·timestamp 창·결제 조회 재확인 후 기존 `apply_webhook_event` 호출. 10초 내 200 |
| P0-5 | 체크아웃 화면 | 상품 상세·가격·결제 버튼·결제 전 청약철회 동의 체크·결제 실패/취소 처리·영수증. `/check`의 `payment_connected`를 실제 PG 설정 상태로 반환 |
| P0-6 | 동의 기록 | 결제 전 디지털 콘텐츠 청약철회 제한 고지·동의 시각·문구 버전을 `billing_store`에 저장 |
| P1-1 | 구독 자동 갱신 | 빌링키 발급·저장(암호화), 갱신 스케줄러, 실패 재시도·알림. 현재 구독은 월 1회 선불 테스트 모델만 존재 |
| P1-2 | 환불 정책 코드화 | 5분·미열람 규칙 등 확정 정책을 API·화면에 반영, 관리자 수동 환불 도구 |
| P1-3 | 사이트 하단 사업자 정보·약관·환불 페이지 | 전자상거래법·PG 심사용 |
| P1-4 | 개인정보 방침 갱신 | PG 위탁(결제 정보 처리), 결제 기록 보관, 가족 공유(02 초안) |

## 7. 제출 전 최종 체크 (PG/카드사 심사에 보낼 것)

- [ ] 사업자등록증·신분증·통장 사본·인감증명서 (PG 안내에 따라)
- [ ] 통신판매업 신고 완료(또는 간이과세자 등 예외 확인)
- [ ] 판매 상품 페이지·가격·제공 내용·환불 정책·상품 이미지
- [ ] 사이트 하단 사업자 정보·통신판매업 신고번호·고객센터 연락처
- [ ] 이용약관(유료 조항)·개인정보처리방침(가족·PG·백업 반영)
- [ ] 테스트 키 결제창 호출 화면(실 도메인에서 동작)
- [ ] 테스트 계정(로그인 필수 구매 흐름인 경우)
- [ ] 카드사 심사 후 라이브 키로 소액 실결제·취소·환불 1회씩 검증 기록
