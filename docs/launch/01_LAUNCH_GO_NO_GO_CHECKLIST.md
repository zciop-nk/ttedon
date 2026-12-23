# 01. 상용 출시 Go / No-Go 체크리스트

- 재판정 기준: `zciop-nk/ttedon` `main` **`05f9583`**(PR #33 머지 뒤 프런트 중복 메시지 키 정리, 2026-12-23 19:15 KST). 배포할 때는 그때의 SHA를 다시 확인합니다([04 §0](04_OAUTH_AND_DEPLOY_RUNBOOK.md)). `97baaf2` 판정 뒤 머지된 PR #24·#27·#29·#30·#31·#32·#33을 반영했습니다.
- 이전 판정: `97baaf2` 기준은 [PR #28 버전](https://github.com/zciop-nk/ttedon/blob/2f57ac8/docs/launch/01_LAUNCH_GO_NO_GO_CHECKLIST.md), `22af43f` 기준은 [PR #19 버전](https://github.com/zciop-nk/ttedon/blob/0f79a2b/docs/launch/01_LAUNCH_GO_NO_GO_CHECKLIST.md)에 있습니다.
- **이후 보완(PR #35, 브랜치 `feat/launch-hardening-privacy-proxy`, 2026-12-23 머지)**: S-07(compose 망 고정 + `setup.sh`의 `TRUSTED_PROXY_*` + Caddy `header_up`), S-10(감사 로그 1년 뒤 정리, tick), S-11(가족 그룹 해체 API·`/family` 버튼), L-06·L-07(`/privacy`에 가족·장터·PG 예정 고지·삭제 뒤 잔존 기록), F06-03(내 위치 반경 검색), F06-04(매칭 정확도 기록), S-16의 점검 공유 링크 파기. 아래 표의 "지금" 열과 최종 판정은 `05f9583` 기준 그대로이며, 이 보완이 들어간 `main`을 배포할 때 그 SHA로 다시 판정합니다.
- 첫 판정 기준: `99a4d78` (2026-12-23 08:31 KST). 표의 "첫 판정" 열에 그대로 남겼습니다. 당시 근거 전문은 [PR #3 버전](https://github.com/zciop-nk/ttedon/blob/4311edb/docs/launch/01_LAUNCH_GO_NO_GO_CHECKLIST.md)과 [`evidence/VERIFICATION_99a4d78.md`](evidence/VERIFICATION_99a4d78.md)에 있습니다.
- 재판정 방법: 코드 직접 읽기, `main` CI·Final integration 로그(`05f9583`), GitHub API(PR #24~#33), `https://ttedon-dun.vercel.app` 읽기 전용 GET(2026-12-23 19:2x KST). **AWS·Vercel·Google·PG 콘솔과 실제 서버에는 접속하지 않았습니다.**
- 기호: ✅ 확인됨(통과) · ⚠️ 부분/조건부 · ❌ 차단(미구현·충돌) · ⬜ 미검증(콘솔·서버 접근 없음)
- "확인한 곳" 열: **코드** = 저장소 코드·테스트로 확인 · **CI** = GitHub Actions 로그 · **공개** = 공개 주소 GET·GitHub API · **미확인** = 콘솔·서버라 확인 못 함

## 0. 최종 판정

> **`05f9583` 기준 유료 상용 출시: 여전히 No-Go (차단)**
>
> 무료 공개는 아래 1~3번을 해결하고 실제 Google 로그인을 확인한 뒤 따로 판단합니다. 코드·화면·테스트는 PRD 129개 중 **111개(86.05%)**까지 올라왔지만, 실제 배포 환경에서 확인한 항목은 **0개(0.00%)**입니다([PRD 129 현황표](../pm/PRD_129_STATUS.md)).

**지금 막고 있는 것**

1. **최신 main이 배포되지 않음.** 공개 주소 `ttedon-dun.vercel.app`은 PR #31~#33의 신규 경로·화면이 모두 404이고 `/api/billing/plans`에 `refund_policy_enforced`도 없습니다. 차용 확인 링크(PR #24) 응답은 있습니다. 최신 `main` `05f9583`을 AWS·Vercel에 다시 배포하고 확인해야 합니다. (T-05, T-10)
2. **자동 확인(스케줄러)은 코드만 고쳐짐.** PR #27로 `SCHEDULER_ENABLED=true` 시작 오류를 고쳤지만(코드·테스트), 배포 서버는 아직 구버전이고 스케줄러가 꺼져 있습니다. 배포 뒤 켜서 마감·환불·가격·기회 알림이 도는지 확인해야 합니다. (T-13)
3. **점검 공유 링크는 계정·세션 삭제 뒤에도 최대 30일 열림.** 차용 확인 링크는 PR #30으로 삭제되게 고쳤지만(코드·테스트 24건), 점검 공유 링크(`/api/r/{token}`)는 계정 삭제 흐름이 철회하지 않습니다. 약관 제8조의 "연결된 모든 데이터를 삭제"와 맞지 않습니다. (S-16)
4. **백업이 실제로 도는지 모름.** 스크립트는 있지만 서버에 설치해야 동작합니다. (O-01, O-02)
5. **PG 계약·키·실결제 검증이 없음.** 연동 코드는 가짜 PG 응답으로만 시험했고, 배포된 서버도 `billing_provider=none`입니다. (P-05, O-07)
6. **유료 약관·사업자 정보가 없음.** 공개 약관은 "무상 제공"이고 "결제하지 않습니다"라고 적혀 있습니다. 결제 화면의 사업자 정보는 값이 비어 있습니다. (L-03, L-04)
7. **개인정보처리방침이 실제 코드보다 뒤처짐.** 가족 공유, 이용자끼리의 장터 거래·대화, PG 위탁, 계정 삭제 뒤 남는 기록(익명 결제 기록, 문의·신고 접수 번호와 처리 상태)이 빠져 있습니다. (L-06, L-07)
8. **모니터링·장애 대응 절차가 없음.** 12-23에 배포 서버가 몇 분 동안 502를 낸 일이 있었지만(PR #27 기록) 자동 알림은 없습니다. (S-12, O-04, O-06)
9. **환불 규칙은 코드로 강제됐지만 규칙이 아직 가설.** PR #31의 규칙은 `hypothesis: true`(열람 전·결제 후 5분 이내 전액 환불, 열람 뒤 청약철회 제한)라 확정·법무 검토가 필요합니다. (P-11)

**`97baaf2` 판정 뒤 풀린 것**: 스케줄러 시작 오류 수정(PR #27, T-13 코드), 세션·계정 삭제 때 차용 확인 링크 삭제(PR #30, S-16 차용 부분), 환불 규칙 강제와 환불 신청 화면(PR #31, P-11·B05), 공유 유입·전환 실험·제휴 표시·전환·운영 분석·음성 위임 화면(PR #31), 복합 이용권·휴회 이력·업체 비교·증빙 ZIP·증빙 검색(PR #32), 약정 수정·이자 분할·하루 단가·사업자 상태 배지·중복 구매 경고·기회 탐색(PR #33), 차용 상대방 확인 링크 화면(PR #24), 점검 확인 질문·사진/파일 점검(PR #29).

**`22af43f` 판정 뒤 풀린 것**: 공개 화면과 백엔드 연결, 개인 서버에 최신 코드 배포(T-05·T-10), 계정·세션 삭제 때 문의·신고 정리(PR #20), 미결제·환불 점검에서 유료 내용이 응답에 나오던 문제(PR #23), 문의·신고 담당자 화면(PR #25).

**그 전에 풀린 것**: PG 어댑터·운영 결제 게이트(PR #11·#12), 토스·포트원 웹훅 검증(PR #4), 결제 화면(PR #12·#13), 청약철회 동의 기록(PR #12), 계정 삭제 시 가족·결제·장터 정리(PR #4·#18), 백업·복구 스크립트(PR #9), 배포 문서의 저장소 주소와 LangSmith 이름(PR #4), `ci.yml` 권한(PR #19).

---

## 1. 기술 · 배포

| # | 항목 | 첫 판정 | 지금 | 확인한 곳 | 근거 |
|---|---|:---:|:---:|---|---|
| T-01 | 저장소·기준 커밋 | ✅ | ✅ | 공개 | `main` = `05f9583`. 문서는 특정 SHA에 고정하지 않고 배포 직전에 확인 |
| T-02 | 관련 백엔드 테스트 | ✅ | ✅ | CI | 이번에는 로컬에서 따로 실행하지 않고 `05f9583` CI로 확인: 백엔드 전체 **3,692 passed, 3 skipped**(Postgres 포함). 새 테스트 파일 11개(`test_prd129_a_pass_tools.py`·`test_refund_rules_b05.py`·`test_admin_analytics_b18.py`·`test_partner_offers_b14_b15.py`·`test_loan_terms_installment.py`·`test_market_unit_price.py`·`test_bizstatus_badge.py`·`test_duplicate_purchase.py`·`test_opportunities.py`·`test_scheduler_startup.py`·`test_share_loan_owner_purge.py`)가 들어 있음 |
| T-03 | 전체 테스트 | ⬜ | ✅ | CI | `05f9583` CI: 백엔드 **3,692 passed, 3 skipped**(Postgres 포함), PM 평가 도구 128 passed, 프런트 lint·build와 Final integration 통과. 93건 stub 평가는 통과 55 · 실패 28 · 막힘 10이고 기준 대비 회귀 0건. PR #33 머지 커밋 `91772ac`은 프런트 타입 오류(`lib/api.ts` 중복 `invalid_period` 키)로 CI가 실패했고 `05f9583`에서 고침. **CI 성공은 출시 승인이 아님** |
| T-04 | 운영 설정 검증 | ✅ | ✅ | 코드 | `Settings.validate_deployment()`(`backend/app/config.py`). PG를 고르고 서버 키를 비우면 시작을 막는 규칙이 있음 |
| T-05 | AWS 배포 | ✅ 산출물 / ⬜ 실배포 | ✅ 산출물 / ⚠️ 구버전 | 공개 / 미확인 | 공개 주소를 거친 `/api/share/loan/{token}`(PR #24)은 `share_not_found`로 응답하지만 `/api/opportunities`·`/api/hybrid-balances`·`/api/evidence-bundles`·`/api/admin/analytics/overview`·`/api/billing/payments/.../refund-eligibility`는 404, `/api/billing/plans`에 `refund_policy_enforced` 없음 → 배포본은 PR #31~#33 이전. 서버 SHA와 `/health/ready`는 직접 확인하지 않음 |
| T-06 | 배포 문서의 저장소 주소 | ⚠️ | ✅ | 코드 | `deploy/aws/README.md`가 `zciop-nk/ttedon`을 클론. `test_deploy_config_consistency.py`가 검사 |
| T-07 | LangSmith 프로젝트 이름 | ⚠️ | ✅ | 코드 | `setup.sh`·`.env.example`·`config.py` 모두 `ttedon-v2` |
| T-08 | 환경변수 템플릿 | ✅ | ✅ | 코드 | `.env.example`에 PG 설정까지 포함. `test_env_example_contract.py`가 검사 |
| T-09 | Vercel 배포 방식 | ⚠️ | ⚠️ | 코드 / 공개 | 두 `vercel.json` 모두 `main` 자동 배포를 끔. 새 버전은 04 §2.3 순서로 직접 배포해야 함. 지금 공개 배포는 구버전(T-10) |
| T-10 | 공개 사이트 = 최신 코드 | ❌ | ❌ | 공개 | 19:2x KST GET: `/api/auth/providers` 200, `/api/billing/plans` 200(`billing_provider=none`, `refund_policy_enforced` 없음). `/api/opportunities`·`/api/hybrid-balances`·`/api/evidence-bundles`·`/api/admin/analytics/overview` 404, `/evidence`·`/market/partners` 404. 최신 `main` `05f9583`을 04 §2.3 순서로 다시 배포해야 함 |
| T-11 | 헬스체크 | ⚠️ | ⚠️ | 코드 / 미확인 | `/health`·`/health/ready` 있음. 화면 주소로는 404가 정상이므로 백엔드 주소로 직접 확인해야 함. 응답에 커밋 SHA가 없어 서버에서 `git rev-parse HEAD`로 봐야 함 |
| T-12 | 내부 API 외부 차단 | ✅ 코드 / ⬜ 실서버 | ✅ 코드 / ⚠️ 실서버 | 코드 / 공개 | Caddy가 `/api/internal*`에 404. 화면 주소의 `/api/internal/tick`도 404. 백엔드 주소로 직접 부르는 것은 안 해 봄 |
| T-13 | 스케줄러 | ✅ | ✅ 코드 / ⬜ 배포 후 확인 | 코드 | 기본 꺼짐(`SCHEDULER_ENABLED=false`). PR #27(`30e934c`)이 `app/scheduler/runner.py`를 앱 lifespan 래핑으로 바꿔 FastAPI 0.168에서도 켜면 시작함. `tests/test_scheduler_startup.py` 2건, 로컬에서 `SCHEDULER_ENABLED=true`로 `/health` 200 확인(PR #27 기록). 배포 서버는 구버전이고 꺼져 있어 배포 뒤 켜서 확인 필요 |
| T-14 | 디스크·메모리 여유 | ⚠️ | ⬜ | 미확인 | 12-22 팀 서버 기록은 디스크 84% 사용. 개인 서버는 측정한 적 없음. 로컬 백업 14일치가 더해지므로 배포 뒤 확인 필요 |

## 2. 보안 · 개인정보

| # | 항목 | 첫 판정 | 지금 | 확인한 곳 | 근거 |
|---|---|:---:|:---:|---|---|
| S-01 | 운영 쿠키·CORS | ✅ | ✅ | 코드 / 공개 | Secure 쿠키 강제, 정확한 origin만 허용. 공개 로그인 시작 주소의 `redirect_uri`가 `ttedon-dun`이라 `APP_BASE_URL`은 맞음. 서버의 CORS 값은 미확인 |
| S-02 | OAuth state·PKCE | ✅ | ✅ 코드 / ⬜ 실제 로그인 | 코드 / 공개 | `backend/app/api/auth.py`, `test_sec_oauth.py`. 공개 사이트의 Google 로그인 시작은 302로 넘어감. Google 콘솔에 그 주소가 등록됐는지와 로그인 완료는 미확인 |
| S-03 | 연결 토큰 암호화 키 분리 | ✅ | ✅ | 코드 | 32바이트 이상, OAuth 비밀값과 다른 값 강제 |
| S-04 | 가족·결제 접근 제한 | ✅ | ✅ | 코드 | `test_family_api.py`, `test_billing_*.py` |
| S-05 | GitHub Actions 최소 권한 | ❌ | ✅ | 코드 / 공개 | `ci.yml`에 `permissions: contents: read`(PR #19). 저장소 기본 권한도 `read`. `main` 브랜치 보호는 꺼져 있어 CI가 끝나기 전에도 머지할 수 있음 |
| S-06 | 비밀값 저장 위치 | ✅ 설계 | ✅ 설계 / ⬜ 실서버 | 코드 / 미확인 | `ttedon-keys`가 `/opt/ttedon/.env`에 저장. 실제 서버 파일 권한은 확인 못 함 |
| S-07 | 요청 한도·프록시 신뢰 | ⚠️ | ⚠️ | 코드 | `setup.sh`가 `TRUSTED_PROXY_*`를 넣지 않아 Caddy 뒤에서는 IP 기준 한도를 전체 이용자가 함께 씀. 공개 전에 Caddy 대역 설정 필요 |
| S-08 | 비회원 점검 데이터 보관 | ✅ | ✅ | 코드 | 30분 뒤 만료. PR #5부터 Postgres가 있으면 공유 저장소에 임시 보관. `test_check_guest_ttl.py` |
| S-09 | 계정 삭제 | ✅ / ❌ | ✅ 삭제 / ⚠️ 방침 | 코드 | 가족은 해체·철회·익명화, 결제는 **익명화해 보존**(PR #4), 장터는 정리(PR #18). 문의·신고는 접수 번호·분류·처리 상태·시각만 남기고 식별자와 내용을 지움(PR #20, `test_account_delete_support.py`). 차용 확인 링크도 상대 별칭·답과 함께 삭제하고 `loan_shares.links_deleted`를 응답에 추가(PR #30, `test_share_loan_owner_purge.py`). 점검 공유 링크·이미 삭제된 계정의 과거 접수 건은 남음(S-16) |
| S-10 | 가족 감사 로그 보관 기간 | ⚠️ | ⚠️ | 코드 | 계정 삭제 때 익명화는 됨. 기간이 지나면 지우는 코드는 없음 |
| S-11 | 가족 그룹 해체 API | ❌ | ⚠️ | 코드 | 계정을 삭제할 때만 해체됨. 계정을 유지한 채 그룹만 없애는 API는 없음 |
| S-12 | 모니터링·오류 관측 | ❌ | ❌ | 코드 | `SENTRY_DSN`은 여전히 후보 주석(`.env.example`). 업타임 알림 없음 |
| S-13 | 접근 통제·키 관리·침해 대응 문서 | ❌ | ❌ | 코드 | `/privacy` 9장이 스스로 "문서로 확정되지 않았습니다"라고 적음 |
| S-14 | 전송·저장 암호화 | ⚠️ | ⚠️ 코드 / ⬜ 실서버 | 코드 / 미확인 | 외부는 Caddy https 설정. EBS 디스크 암호화는 콘솔이라 확인 못 함 |
| S-15 | 결제 웹훅 서명 거절 | ✅ 코드 | ✅ 코드 | 코드 | 비밀값이 비면 503, 서명이 틀리면 거절. 토스·포트원 형식도 지원(P-06) |
| S-16 | 삭제 뒤 공유 링크 | – | ❌ 차용만 해소 | 코드 | **차용 확인 링크(`/api/share/loan/{token}`, 최대 7일)는 PR #30에서 해소**: 세션 삭제·계정 삭제·게스트 로그아웃·게스트 만료 때 링크를 상대 별칭·답과 함께 지우고, 조회·응답은 410 `share_owner_unavailable`(`test_share_loan_owner_purge.py` 24건). **점검 공유 링크(`/api/r/{token}`, 30일)는 남음**: 계정 삭제 흐름(`backend/app/api/auth.py` `delete_account`)이 점검 공유를 철회하지 않고, `get_share_view`는 저장된 `report` 스냅샷을 계속 돌려줌. 약관 제8조의 "연결된 모든 데이터를 삭제"와 맞지 않음. 배포 확인 전 |

## 3. 법무 · 약관

| # | 항목 | 첫 판정 | 지금 | 확인한 곳 | 근거 |
|---|---|:---:|:---:|---|---|
| L-01 | 방침·약관 공개 URL | ✅ | ✅ | 공개 | `ttedon-dun.vercel.app/privacy`·`/terms` 200 |
| L-02 | Google Limited Use 문구 | ✅ | ✅ | 코드 | `/privacy` 6장 |
| L-03 | 유료 서비스 약관 | ❌ | ❌ | 코드 | `/terms` 제3조·제12조 "무상", 제5조 "결제하지 않습니다"가 유료 결제와 충돌. 초안은 `docs/legal/PAID_TERMS_AND_BIZ_FOOTER_TEMPLATE.md`에만 있고 법무 검토 전 |
| L-04 | 사업자 정보 표시 | ❌ | ❌ | 코드 | 결제 화면에 칸은 생겼지만 값이 비어 있음(`frontend/lib/checkout.ts`의 사업자 정보 값 `null`) |
| L-05 | 청약철회 제한 고지·동의 | ❌ | ✅ 코드 / ⬜ 법무 | 코드 | 결제 화면 필수 체크, 서버가 문구 버전과 동의 시각 저장(PR #12). 문구의 법적 효력은 검토 전 |
| L-06 | 가족 공유 개인정보 정책 | ❌ | ❌ | 코드 | `/privacy`에 가족 공유, 미성년 보호자 동의, 장터 거래·대화 내용이 없음. `02` 초안만 있음 |
| L-07 | PG 위탁 고지 | ❌ | ❌ | 코드 | `/privacy` 외부 전송 표에 토스페이먼츠·포트원 없음 |
| L-08 | 백업 도입 뒤 방침 갱신 | ⚠️ | ⚠️ | 코드 | `/privacy`가 여전히 "백업 미구축". 서버에 백업을 켠 날 함께 고쳐야 함 |
| L-09 | 운영자 표기·시행일 | ⚠️ | ⚠️ | 코드 | "떼돈 팀"과 개인 메일 그대로 |
| L-10 | 만 14세 미만 보호 | ❌ | ⚠️ | 코드 | 가족 기능에서 대표가 구성원을 미성년으로 바꾸고, 보호자 동의를 체크해야 공유됨(PR #14·#26). 동의한 사람이 실제 법정대리인인지 확인하지 않고, 가입할 때 연령 확인도 없음 |
| L-11 | 해지·환불 화면과 약관 | ⚠️ | ⚠️ | 코드 | 결제 내역·구독 화면과 환불 신청 화면(`/settings/payments/[paymentId]/refund`, PR #31)이 생김. 구독 버튼은 비활성, 유료 약관 없음 |

## 4. 결제 (PG)

아래 ✅는 **코드와 가짜 PG 응답 테스트** 기준입니다. 실제 토스페이먼츠·포트원 호출은 한 번도 확인하지 않았습니다.

| # | 항목 | 첫 판정 | 지금 | 확인한 곳 | 근거 |
|---|---|:---:|:---:|---|---|
| P-01 | 상품·가격 | ✅(가설) | ✅(가설) | 코드 | 6종 모두 `hypothesis: true`. 가격 확정 전 |
| P-02 | 결제 상태·중복 방지·환불·영수증 | ✅ 코드 | ✅ 코드 | 코드 | `test_billing_state_machine.py` |
| P-03 | 구독 | ⚠️ | ⚠️ | 코드 | 자동 갱신·빌링키 없음. 실제 PG를 켜면 구독 생성은 409로 막힘 → 첫 출시 상품에서 제외 권장 |
| P-04 | 유료 권한 | ✅ 코드 | ✅ 코드 | 코드 | 실결제 여부·금액·환불 여부까지 확인한 뒤 잠금 해제(PR #12). 맡기기 초안·점검 질문·환불 뒤 공유 링크에 유료 내용이 나오던 문제는 PR #23에서 막음 |
| P-05 | 실제 PG 어댑터 | ❌ | ✅ 코드 / ⬜ 실제 호출 | 코드 / 공개 | 토스 v1·포트원 V2 결제창 정보·승인·조회·취소(PR #11, `backend/app/billing/providers/`). 배포된 서버는 `billing_provider=none`, `real_pg_connected=false`(19:2x KST 공개 GET 재확인) |
| P-06 | 웹훅 서명 형식 | ❌ | ✅ 코드 / ⬜ 실제 수신 | 코드 / 미확인 | `/api/billing/webhook/toss`·`/portone`(PR #4, `webhook_adapters.py`) |
| P-07 | 웹훅 뒤 결제 재조회 | ❌ | ✅ 코드 / ⬜ 실제 호출 | 코드 / 미확인 | 같은 PG가 `BILLING_PROVIDER`로 켜져 있을 때 금액·상태를 다시 조회(PR #11) |
| P-08 | 결제 화면 | ❌ | ✅ 코드 / ⬜ 실제 결제창 | 코드 / 미확인 | `/check` 결제 패널과 성공·실패 화면(PR #12·#13). PG 키가 없으면 버튼 비활성 |
| P-09 | PG 비밀값 배포 반영 | ❌ | ⚠️ | 코드 | `ttedon-keys`는 `BILLING_WEBHOOK_SECRET`만 물음. `BILLING_PROVIDER`와 PG 키는 서버 `.env`에 직접 넣어야 함([ENV_CHECKLIST](../../deploy/aws/ENV_CHECKLIST.md) §2) |
| P-10 | 운영 결제 게이트 | ❌ | ✅ 코드 | 코드 | 테스트 모드와 실제 PG 설정 분리. 운영에서 테스트 모드 금지, 실제 PG만 허용(PR #11·#12) |
| P-11 | 환불 정책 강제 | ⚠️ | ✅ 코드 / ⚠️ 정책 확정 | 코드 | PR #31(`backend/app/billing/refund_rules.py`): `pg-cancel`·`refund-request`가 PG 취소 전에 규칙을 확인. 유료 결과 열람 뒤 409 `refund_blocked_after_view`(본인이어도 차단·PG 호출 0), 결제 후 5분 경과 미열람 409 `refund_window_expired`, 승인 시각 미상 fail-closed. `test_refund_rules_b05.py` 10건, 환불 신청 화면 `/settings/payments/[paymentId]/refund`. 단 `REFUND_POLICY.hypothesis=true`라 규칙 확정·법무 검토 필요. 배포 서버에는 아직 없음(`refund_policy_enforced` 없음) |

## 5. 운영 · 고객지원

| # | 항목 | 첫 판정 | 지금 | 확인한 곳 | 근거 |
|---|---|:---:|:---:|---|---|
| O-01 | DB 자동 백업 | ❌ | ✅ 코드 / ⬜ 서버 설치 | 코드 / 미확인 | PR #9 `backup-db.sh`와 타이머·cron 파일. Linux 컨테이너 시험 108건 통과. **설치 전까지 백업은 없음** |
| O-02 | 복구 연습 | ❌ | ⚠️ 도구 / ⬜ 실행 기록 | 코드 / 미확인 | `verify-backup.sh --scratch-restore` 있음. 운영 백업으로 해 본 기록 없음 |
| O-03 | 되돌리기 | ⚠️ | ⚠️ | 코드 / 미확인 | 절차는 04 §2.4. DB 스키마를 되돌리는 절차와 실제 연습 기록은 없음 |
| O-04 | 장애 대응·연락 | ❌ | ⚠️ | 코드 | 문의·신고 접수(PR #14·#18), 담당자 답변 화면 `/admin/support`(PR #25), 운영 지표 화면 `/admin/analytics`(PR #31)가 있음. 장애 공지·담당 절차는 없음. **게스트 문의는 마지막 사용 24시간 뒤 내용이 지워지는데 답변 목표가 24~48시간**이라, 답하기 전에 지워질 수 있음(PM 결정 필요) |
| O-05 | 비용 한도 | ⚠️ | ⚠️ | 코드 / 미확인 | 사용자별·서비스 일일 한도 있음(PR #6·#7). OpenAI 대시보드 한도는 확인 못 함. [Vercel 약관](https://vercel.com/terms)은 Hobby를 개인·비상업 용도로 제한하므로 **유료 공개 전 Pro 전환 필요** |
| O-06 | 알림 | ❌ | ❌ | 코드 | 업타임·5xx·디스크·백업 실패 알림 없음. 12-23의 502도 자동으로 알려 주는 장치가 없었음 |
| O-07 | 실결제 소액 시험·환불 | ❌ | ❌ | 미확인 | 실행 기록 없음. 이번 작업에서도 하지 않음 |

---

## 6. Go 전환 필수 P0 목록 (권장 순서)

| 순번 | 할 일 | 상태 | 근거 문서 |
|---|---|---|---|
| 1 | 배포할 `main` SHA 확인, CI 통과 확인 | `05f9583` CI·Final integration 통과 | 04 §0 |
| 2 | Google 리디렉션 URI 2개를 `ttedon-dun` 주소로 등록하고 실제로 로그인 | 앱이 보내는 주소는 맞음. 등록과 로그인 완료는 확인 필요 | 04 §1 |
| 3 | AWS 서버에 그 SHA 배포(기존 서버는 `git fetch` → `git checkout` → `ttedon up -d --build`) | 공개 GET 기준 배포본은 PR #31~#33 이전 구버전. `05f9583` 배포 필요(스케줄러 수정 PR #27 포함). 배포 뒤 자동 확인을 켜서 확인 | 04 §2.1, §2.1-B |
| 4 | Vercel 환경변수 2개를 넣고 같은 SHA로 새 배포 | 구버전 배포 상태(새 화면 `/evidence`·`/market/partners` 404). 새 커밋마다 다시 배포 | 04 §2.3 |
| 5 | 서버에 백업 타이머 설치, 임시 DB 복구 1회, 방침 문구 수정 | 스크립트만 준비됨 | `deploy/aws/BACKUP_RUNBOOK.md` |
| 6 | 사업자 정보 확정·화면 반영 | 미완료 | 03, `docs/legal/` |
| 7 | 유료 약관과 개인정보처리방침(PG·가족·장터·계정 삭제·백업) 개정, 삭제 뒤 공유 링크 닫기(S-16) | 차용 확인 링크는 PR #30으로 해소. 점검 공유 링크(`/api/r/{token}`)와 방침은 남음 | 02, 03, `docs/legal/` |
| 8 | PG 가맹 신청·심사 | 확인 못 함 | 03 §3 |
| 9 | PG 테스트 키로 결제창·승인·웹훅·취소를 실제로 확인, 환불 규칙을 코드로 강제 | 환불 규칙 강제는 PR #31로 코드에 들어옴(가설, 배포 전). PG 테스트 키 실제 호출은 미완료 | 03 §5 |
| 10 | 프록시 신뢰 설정(S-07), 업타임·백업 실패 알림(O-06), Vercel Pro 전환(O-05) | 미완료 | 이 문서 |
| 11 | 라이브 키로 본인 카드 2,900원 결제 → 잠금 해제 → 환불 1건 | 미완료 | 05 |

> 이 목록이 끝나기 전에는 유료 결제를 공개하지 않습니다. PG 키가 없으면 결제 버튼은 열리지 않습니다.
