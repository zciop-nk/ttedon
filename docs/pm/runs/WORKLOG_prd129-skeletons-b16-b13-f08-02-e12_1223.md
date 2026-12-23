# 업무일지 — PRD129 남은 골격 4건: B16 정산 대사 · B13 빌링키/자동 갱신 골격 · F08-02 가족 구독 연결 버튼 · E12 전화 업무 동의 관리 화면 · 12/23

- 브랜치 `feat/prd129-skeletons-b16-b13-f08-e12`, 기준 `main` `e7fcfcf`(PR #36 머지 뒤).
- 외부 유료 API 호출 0, 실제 PG 호출 0, 실제 전화 발신 0, `.github/workflows/` 변경 없음, `main` 직접 push 없음.
- S 시나리오 기대값과 필수 안전 사례는 바꾸지 않았다.

## 항목별 결과

| 항목 | 서버 | 화면 | 테스트 | 내용 |
|---|:-:|:-:|:-:|---|
| B16 정산 검토 | ✅ | ✅ | ✅ | `backend/app/billing/reconciliation.py` + `app/api/reconciliation.py`. PG 정산 CSV 업로드(`POST /api/admin/reconciliation/settlements`, multipart `file`)·배치 목록/상세·대조(`POST /api/admin/reconciliation/run`)·요약(`GET /api/admin/reconciliation`). 내부 결제 기록(paid·partially_refunded·refunded)과 결정형 대조 → `matched`(일치)·`amount_mismatch`(금액불일치)·`internal_missing`(내부누락)·`pg_missing`(PG누락). 헤더 별칭(payment_id/order_id/주문번호, amount_krw/금액/정산금액), 금액 콤마·원 허용, 중복 결제번호·잘못된 행·크기(1MB·5,000행) 422/413, 같은 CSV 재업로드 멱등. 관리자 키(`x-admin-token`)·no-store. 화면 `/admin/reconciliation`(CSV 업로드·배치 표·대조 실행·요약 카드·대조 행 표) |
| B13 구독 (빌링키·자동 갱신 골격) | 🟡 | ✅ | ✅ | `backend/app/billing/billing_key.py` — `billing_key_readiness()`(PG 미연결 `payment_connected=false` / PG 키만 있으면 `lock_reason=pg_contract_required`), `BillingKeyAdapter.issue/charge/revoke/renew`·`issue_subscription_billing_key`·`revoke_subscription_billing_key`·`renew_subscription_now` 모두 503 잠금(상태 변경·저장 없음). `plan_renewals()`는 갱신 예정 구독만 세고 `charge_allowed=false`. API `GET /api/billing/billing-key/readiness`, `POST/DELETE /api/billing/subscriptions/{id}/billing-key`, `POST /api/billing/subscriptions/{id}/renew`. 화면 `/settings/subscription`에 잠금 안내 블록 추가. 서버 🟡는 실제 빌링키 발급·자동 청구가 PG 계약 전이기 때문 |
| F08-02 결제·이용 (가족 구독 연결 버튼) | ✅ | ✅ | ✅ | `GET /api/family/groups/{id}/billing` 응답에 `connect_gate`(allowed·payment_connected·payment_test_mode·reason_code·reason·action) 추가. 게이트: 이미 연결됨 → 대표만(owner_only) → PG 미연결·테스트 모드 아님 → payment_provider_not_configured → ready. `POST /api/family/groups/{id}/billing`도 PG 미연결·테스트 모드 아님일 때 503 `payment_provider_not_configured`(`payment_connected=false`). 화면 `/family`에 "가족 구독 연결" 버튼(잠금 시 비활성 + 사유 표시, 활성 가족 구독 없으면 구독 화면 링크) |
| E12 전화 업무 동의 관리 | 🟡 | ✅ | ✅ | 기존 `POST/GET /api/phone-consents`에 `DELETE /api/phone-consents/{consent_id}`(사유 선택·멱등·404 `consent_not_found`·사유 200자 제한) 추가. 철회 시각·사유를 남기고 원래 해시 체인 값은 그대로 둬 `audit_chain_valid` 유지, 목록에 `active_count`·`revoked_count` 추가. 화면 `/settings/phone-consents`(동의 등록 폼·목록·철회·감사 체인 상태, "실제 전화 발신 기능 없음" 명시, 설정 화면에 링크). 서버 🟡는 실제 전화 발신이 법무·통신 승인 전이기 때문 |

- `docs/pm/PRD_129_STATUS.md`: **117 / 129 = 90.70%** (직전 115/129=89.15%에서 B16·F08-02 +2). 실환경 0/129 그대로.
- 칸별: 서버 116✅·8🟡·3❌·2– / 화면 119✅·3🟡·3❌·4– / 테스트 125✅·0🟡·4❌.
- B13(🟡/✅/✅)·E12(🟡/✅/✅)는 서버 🟡을 유지해 코드 완료 수에 넣지 않았다.

## 검증

| 증거 종류 | 확인한 것 | 결과 |
|---|---|---|
| 백엔드 정적 | `ruff check .` · `ruff format --check .` | 통과 |
| 백엔드 신규 | `test_reconciliation_b16.py`(8) · `test_billing_key_b13_f08_02.py`(9) · `test_phone_consent_management_e12.py`(4) | 21 passed |
| 백엔드 관련 | `test_tasks_extensions_1223.py` · `test_market_family_extensions.py` · `test_billing_state_machine.py` · `test_admin_analytics_b18.py` + 신규 3파일 | 58 passed |
| 백엔드 전체 | `pytest -q` | 3,565 passed, 224 skipped, 1 failed(`test_voice_hardening.py::test_concurrent_requests_never_exceed_budget` — 실행 환경 `can't start new thread`, 단독 재실행 1 passed) |
| 프런트 | `npm test` · `npm run lint` · `npm run build` | 355 passed · 오류 없음 · 빌드 성공(`/admin/reconciliation`·`/settings/phone-consents` 생성 확인) |
| CI (PR #37) | backend · frontend(lint·build) · final-integration · validate · Vercel | 통과 — 백엔드 **3,787 passed·3 skipped**, PM 128 passed, browser skipped |
| 브라우저·LIVE | 실행하지 않음 | 유료 호출·실결제·실전화·실배포 0 |

## 한계

- B16은 PG 관리자 콘솔에서 내려받은 정산 CSV(헤더 `payment_id`, `amount_krw`)를 기준으로 대조한다. 실제 PG 정산 API·정산 양식·수수료·세금계산서 검토는 PG 계약 뒤에 맞춘다. 대조 금액은 결제 금액(amount_krw) 기준이고 환불액은 표시만 한다.
- B13은 빌링키 발급·자동 청구를 전혀 하지 않는다. PG 키가 있어도 계약 전이라 503 `billing_key_contract_required`로 잠근다.
- F08-02 연결 버튼은 PG가 연결되지 않은 기본 설정에서 비활성으로 잠기며, 테스트 모드에서는 실제 청구 없이 기존 가족 구독을 연결할 수 있다.
- E12는 실제 전화 발신 기능이 없다. 동의와 요약 기록, 철회만 남긴다.
