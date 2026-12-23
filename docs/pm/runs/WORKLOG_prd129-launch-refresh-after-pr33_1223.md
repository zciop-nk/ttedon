# 업무일지 — PRD 129 현황표·출시 체크리스트를 PR #33 뒤 `main` 기준으로 다시 판정 · 12/23

- 브랜치 `docs/prd129-launch-refresh-after-pr33`, 기준 커밋 `main` `05f9583`(PR #33 머지 `91772ac` 뒤 프런트 중복 `invalid_period` 키 정리). 문서만 바꿨고 코드·`.github/workflows/`는 바꾸지 않았다.
- 바꾼 문서: `docs/pm/PRD_129_STATUS.md`, `docs/launch/01_LAUNCH_GO_NO_GO_CHECKLIST.md`.
- 결과: 코드·화면·테스트 완료 **111 / 129 = 86.05%** (직전 문서값 89/129=68.99%에서 +22개), 실제 배포 환경 확인 **0 / 129 = 0.00%**. 유료 출시는 여전히 No-Go.

| 증거 종류 | 확인한 것 | 결과 |
|---|---|---|
| 정적 대조(`05f9583`) | 129개 항목의 서버 API 경로(정적 라우트 350개), 화면 호출(프런트 400개 파일), 테스트 파일(304개 이름) | 129개·누락 0건 |
| 코드 읽기 | PR #24·#31·#32·#33의 서버 라우트·화면 호출·테스트 연결, 남은 18개 항목 | 위 표와 같이 재판정 |
| CI(`05f9583`) | CI·Final integration | 백엔드 3,692 passed·3 skipped(Postgres 포함), PM 128 passed, 프런트 lint·build, Final integration 통과. 93건 stub 55/28/0/10, 회귀 0건 |
| 공개 GET(19:2x KST) | `ttedon-dun.vercel.app` | `/api/share/loan/{token}`는 `share_not_found`(PR #24 반영). `/api/opportunities`·`/api/hybrid-balances`·`/api/evidence-bundles`·`/api/admin/analytics/overview`·`/api/billing/payments/.../refund-eligibility`·`/evidence`·`/market/partners` 404, `/api/billing/plans`에 `refund_policy_enforced` 없음 → 배포본은 PR #31~#33 이전 |
| 브라우저·LIVE | 실행하지 않음 | 유료 호출 없음. Run ID 없음 |

## 이번에 ✅/✅/✅로 올라간 22개

- PR #32(Track A): F01-04, F01-07, F03-07, F04-08, F09-06, F09-07
- PR #33(Track B): F05-02, F05-03, F07-04, F07-06, F12-03, F12-05, E09
- PR #31(Track C): B05, B09, B10, B14, B15, B18, F11-06
- PR #24: F05-04, F05-06

## 출시 체크리스트에서 바뀐 것

- T-13: 스케줄러 시작 오류는 PR #27(`30e934c`, `test_scheduler_startup.py` 2건)로 코드에서 해소. 배포 서버는 구버전·스케줄러 꺼짐이라 배포 뒤 켜서 확인 필요.
- T-05·T-10: 공개 배포가 최신 `main`보다 구버전(직접 GET 근거 404) → T-10을 ❌로 되돌림.
- S-09·S-16: 차용 확인 링크는 PR #30으로 삭제(24건 테스트)했지만, **점검 공유 링크(`/api/r/{token}`, 30일)는 계정 삭제 때 철회되지 않음**(`auth.py` `delete_account`에 점검 공유 철회 없음, `get_share_view`가 저장된 report를 반환) → S-16은 "차용만 해소"로 기록하고 차단 유지.
- P-11·L-11: 환불 규칙 강제·환불 신청 화면(PR #31). 단 `REFUND_POLICY.hypothesis=true`라 규칙 확정 필요, 배포 서버에는 아직 없음.
- `PRD_129_STATUS.md`의 직전 값 표기: `22af43f` 초판 71 → PR #28 88 → PR #29 89 → 이번 111.

## 확인하지 못한 것

- AWS·Vercel·Google·PG 콘솔, EC2 서버(접속 금지). 서버 SHA·`/health/ready`·배포 시각.
- 로컬에서 테스트를 새로 돌리지 않았다(CI 로그로 대체). 129개 화면을 하나씩 눌러 보지 않았다.
- 실제 Google 로그인·실결제·음성 서버·실기기.

## 남은 일

- 최신 `main` 배포와 스케줄러 기동 확인, 점검 공유 링크 삭제, 백업 설치, PG 계약·실결제, 유료 약관·사업자 정보·방침, 모니터링.
