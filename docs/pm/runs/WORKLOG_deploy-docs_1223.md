# 업무일지 — 배포 문서 갱신 (2026-12-23)

- 기준 커밋: `22af43f` (`main`, PR #18 머지)
- 모드: 문서와 CI 설정만 변경. 실제 배포 0건, 키 입력 0건, 유료 호출 0건
- 관련 S 시나리오: 동작 변경 없음. 93건 기대값과 필수 안전 38건은 건드리지 않음

| 한 일 | 결과물 |
|---|---|
| 고정 SHA 제거, 화면 주소를 `ttedon-dun.vercel.app`으로 통일 | `docs/launch/03`·`04`·`05`, `docs/launch/README.md`, `deploy/aws/ENV_CHECKLIST.md` |
| 기존 서버 갱신 절차와 Vercel 새 배포 순서 추가 | `docs/launch/04` §2.1-B·§2.3, `deploy/aws/README.md` |
| 출시 체크리스트 재판정(첫 판정과 나란히 기록) | `docs/launch/01` |
| CI 최소 권한 | `.github/workflows/ci.yml` |

## 확인한 것

- 로컬 테스트: **220 passed, 51 skipped**(건너뛴 것은 로컬에 Postgres 주소가 없는 테스트. CI에서는 Postgres로 실행됨)
- 백업 스크립트 시험: Linux 컨테이너(`pgvector/pgvector`, 네트워크 차단)에서 PASS 108 · FAIL 0 · SKIP 1(shellcheck 없음), 실제 Postgres 백업→복구 왕복 포함. Windows에서 직접 돌리면 파일 권한(600/700) 확인 3건이 실패하고 복구 왕복은 건너뜀
- `main` CI(`22af43f`): 백엔드 3,551 passed · 3 skipped, stub 93건 = 통과 55 · 실패 28 · 막힘 10(기준 대비 회귀 0)
- 공개 GET: `ttedon-dun.vercel.app`의 `/privacy`·`/terms` 200, `/api/*` 4개 경로 404

## 발견한 문제(이번에 고치지 않음)

- 계정을 삭제해도 고객 문의·신고 기록에 계정 식별자와 내용이 남음(`backend/app/api/auth.py`의 `delete_account()`)

## 확인하지 못한 것

- AWS 서버의 존재·SHA·상태, Vercel·Google·PG 콘솔 설정, 실제 로그인, 실제 PG 호출, 백업 설치 여부
- 새 배포 절차는 문서로만 확인했고 실제로 실행하지 않음. LIVE Run ID 없음
