# 떼돈 상용 출시 패키지 (법무 · 결제 · OAuth · 배포 런북)

- 첫 작성 기준 코드: `zciop-nk/ttedon` `main` **`99a4d788d205c4bb65f59c34696ce181304abc0f`** (2026-12-23 08:31 KST)
- 갱신: 2026-12-23, `97baaf2` 코드와 공개 사이트 응답으로 `01`을 다시 판정했습니다. `04`·`05`의 배포 절차와 주소는 `22af43f` 때 고쳤습니다. `02`·`03`의 코드 판정과 `evidence/`는 `99a4d78` 시점 기록입니다.
- 화면 주소: `https://ttedon-dun.vercel.app`. 배포할 SHA는 `04` §0에서 직접 확인합니다.
- 작성 시각: 2026-12-23 (KST) — 이 패키지는 **문서·체크리스트·스크립트 초안**만 담고 있습니다.
- 이 작업으로 하지 않은 일: 유료 리소스 생성, 실제 결제, 외부 제출·게시, 운영 배포, `main` 직접 push, `.github/workflows/` 변경, 원본 팀 저장소 `KANT-2/langsmith-kch` 변경 — **전부 0건**.
- 판정 한 줄: **`97baaf2` 기준 유료 상용 출시는 여전히 No-Go(차단).** PG 연동 코드는 들어왔지만 PG 계약·키·실결제 검증, 사업자 정보, 유료 약관이 없습니다. 공개 사이트는 백엔드에 연결됐습니다. 상세는 `01_LAUNCH_GO_NO_GO_CHECKLIST.md`.

## 문서 목록

| 파일 | 내용 |
|---|---|
| [`01_LAUNCH_GO_NO_GO_CHECKLIST.md`](01_LAUNCH_GO_NO_GO_CHECKLIST.md) | 상용 출시 전 기술·보안·법무·결제·운영 Go/No-Go 표 (`97baaf2` 재판정, `99a4d78` 판정과 비교) |
| [`02_FAMILY_PRIVACY_POLICY_DRAFT.md`](02_FAMILY_PRIVACY_POLICY_DRAFT.md) | 가족 이용권 공유(`app/api/family.py`) 개인정보 분리·동의 범위·철회·감사 로그·미성년 보호 정책 초안 (법무 검토 전) |
| [`03_PG_TOSS_PORTONE_READINESS.md`](03_PG_TOSS_PORTONE_READINESS.md) | 토스페이먼츠/포트원 입점 심사 준비물, 플랜·환불/청약철회 문구 초안, 웹훅 연결 순서와 현재 코드와의 간극 |
| [`04_OAUTH_AND_DEPLOY_RUNBOOK.md`](04_OAUTH_AND_DEPLOY_RUNBOOK.md) | Google OAuth 프로덕션 게시 입력값·스코프 정당화 초안, AWS 서울 리전 EC2/Lightsail 배포 순서, 기존 서버 갱신, Vercel 새 배포, DB 백업/복구 리허설 |
| [`05_USER_ACTION_ORDER.md`](05_USER_ACTION_ORDER.md) | 고나경님이 직접 눌러야 할 일만 소요 시간·순서·계정·비용 기준으로 압축한 1~10번 실행표 (첫 유료 `/check` 최단 경로) |

## 부속 파일

| 파일 | 용도 |
|---|---|
| [`patches/ci-permissions.patch`](patches/ci-permissions.patch) | `.github/workflows/ci.yml`에 최상위 `permissions: {contents: read}`를 추가하는 3줄 패치 (99a4d78에 `git apply --check` 통과). **`ci.yml`에 반영함 — 다시 적용하지 않음** |
| [`scripts/db_backup_cron_draft.sh`](scripts/db_backup_cron_draft.sh) | DB 일일 백업 초안 (이전 초안. 지금은 `deploy/aws/BACKUP_RUNBOOK.md`를 씀) |
| [`scripts/db_restore_rehearsal_draft.sh`](scripts/db_restore_rehearsal_draft.sh) | 운영 DB를 건드리지 않는 임시 컨테이너 복구 리허설 초안 (이전 초안. 지금은 `deploy/aws/verify-backup.sh --scratch-restore`를 씀) |
| [`evidence/VERIFICATION_99a4d78.md`](evidence/VERIFICATION_99a4d78.md) | 이 패키지 작성에 쓴 명령·테스트 결과·공개 사이트 응답·공식 문서 출처 |

## 사실 확인 기준 (첫 작성, `99a4d78`)

1. **코드 직접 읽기**: `backend/app/config.py`, `.env.example`, `backend/app/api/billing.py`, `backend/app/billing/service.py`, `backend/app/api/check.py`, `backend/app/api/family.py`, `backend/app/family/service.py`, `backend/app/family/store.py`, `backend/app/session.py`, `deploy/aws/*`, `frontend/app/privacy/page.tsx`, `frontend/app/terms/page.tsx`, `frontend/app/check/check-client.tsx` 등.
2. **로컬 실행**: `99a4d78` 체크아웃에서 관련 pytest 2묶음 실행 — **58 passed**, **83 passed / 27 skipped**(Postgres 테스트는 `TEST_DATABASE_URL`이 없어 skip).
3. **공개 GET 확인(읽기 전용)**: `https://ttedon.vercel.app`의 `/privacy`, `/terms`, `/api/auth/providers`, `/api/billing/plans`, `/api/family/groups`, `/api/check/...` 응답.
4. **공식 문서**: 토스페이먼츠 개발자센터·포트원 개발자 문서, Google OAuth 검증 도우미 문서(2026-12-23 KST 조회). 출처 링크는 `evidence/VERIFICATION_99a4d78.md`에 모았습니다.

## 표기 규칙

- **확인됨(✅)**: 코드·테스트·공개 GET·공식 문서로 확인.
- **부분/조건부(⚠️)**: 코드는 있으나 설정·검증·결정이 남음.
- **차단(❌)**: 미구현이거나 요구사항과 충돌.
- **미검증(⬜)**: 운영 콘솔·서버에 접근 권한이 없어 확인하지 못함. **추정으로 통과 처리하지 않았습니다.**
- 모든 가격·환불 조건은 코드에서도 `hypothesis: true`(가설)로 표시되어 있으며, 이 문서의 문구 초안은 **법무·PG 심사 전 초안**입니다.
