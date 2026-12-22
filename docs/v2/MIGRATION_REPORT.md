# 떼돈 v2 이전·검증 보고서 (`KANT-2/langsmith-kch` → `zciop-nk/ttedon`)

- **작성일**: 2026-12-22 (KST) — 최종 갱신 21:30 KST
- **원본(팀 저장소)**: https://github.com/KANT-2/langsmith-kch — `main` `15defcfc43ff7c6bb20017116ed0f65dc94f9087`
- **대상(개인 저장소)**: https://github.com/zciop-nk/ttedon
- **공개 범위**: **Public (사용자 요청으로 변경)** — 최초 계획은 Private 전환이었으나 2026-12-22 고나경 님이 `"Private로 바꾸지 마"`라고 명시해 `PUBLIC`을 그대로 유지했다. 저장소 설정(visibility)은 변경하지 않았다.
- **해커톤 최종 제출 고정 SHA**: `15defcfc43ff7c6bb20017116ed0f65dc94f9087` (annotated 태그 `hackathon-submit-2026-12-22`)
- **작업 위치**: 미러 `/workspace/projects/ttedon-migration/source.git`, 작업 클론 `/workspace/projects/ttedon`, 백업 `/workspace/downloads/ttedon-migration/github-backup/`

---

## 산출물 및 파일 경로

| 산출물 | 경로 |
| --- | --- |
| 이 보고서(최종) | `/workspace/downloads/ttedon-migration-report.md` |
| 저장소 내 v2 문서 | `docs/v2/MIGRATION_REPORT.md`, `docs/v2/README_WORKFLOW.md`, `docs/v2/BUSINESS_PLAN_V16.md` (`chore/v2-migration-docs` 브랜치) |
| GitHub 메타데이터 JSON 백업 | `/workspace/downloads/ttedon-migration/github-backup/` (164개 파일) |
| 1회 push용 번들 | `/workspace/downloads/ttedon-migration/ttedon-migration.bundle` (54MB, heads 75 + tags 49 + HEAD) |
| push 스크립트 | `/workspace/downloads/ttedon-migration/push-to-ttedon.ps1` (Windows), `push-to-ttedon.sh` (bash) |
| 보안 스캔 요약(마스킹) | `/workspace/downloads/ttedon-migration/security-scan-summary.json` |
| Git 미러(작업용) | `/workspace/projects/ttedon-migration/source.git` |
| 작업 클론(`origin`=`zciop-nk/ttedon` · `upstream` push=`no_push`) | `/workspace/projects/ttedon` |

---

## 0. 요약 및 현재 상태

| 항목 | 상태 |
| --- | --- |
| 대상 저장소 공개 범위 | **Public (사용자 요청으로 변경)** — `visibility: PUBLIC`, `isPrivate: false` |
| Git 전체 미러 클론 | ✅ 완료 (`source.git`, 원본 259줄 ref 전부 — heads 66·tags 36·refs/pull 156·HEAD) |
| 전 이력 비밀정보 스캔 | ✅ 완료 — 실제 비밀값 **0건** (테스트 픽스처·플레이스홀더만) |
| 미병합 PR 8건 보존 브랜치 | ✅ 생성 (`archive/pr-*` 8개) |
| 제출 고정 태그 | ✅ 생성 (`hackathon-submit-2026-12-22` → `15defcf`, annotated) |
| GitHub 메타데이터 백업 | ✅ 완료 (PR 148·이슈 6·리뷰/코멘트 JSON, 164개 파일) |
| 작업 클론·`upstream` push 차단 | ✅ 완료 (`projects/ttedon`, `upstream` push URL = `no_push`) |
| v2 문서·사업계획 수록 | ✅ `chore/v2-migration-docs` 브랜치에 로컬 커밋 (문서 3개 추가, 아래 §9 참고) |
| 로컬 회귀 검증 | ✅ `git fsck`, `ruff`, `pytest` (2993 passed / 149 skipped, 샌드박스 스레드 한도 1건은 단독 재실행 통과) |
| **GitHub로의 실제 push** | ⛔ **차단** — Pickle GitHub App 토큰에 `workflows` 권한이 없어 첫 push가 거부됨. 대상은 여전히 빈 저장소(PUBLIC)이며, **번들 + 1회 실행 스크립트**를 준비했다(§9). |
| 원본 팀 저장소 무변경 | ✅ `main` `15defcf` 그대로, 열린 PR 7건의 head SHA 그대로. 다만 **작업 중 외부에서 Draft PR #154가 새로 열려**(2026-12-22 21:27 KST, zciop-nk, `feat/video-demo-data` `623399d`) open PR이 7→8건이 됐고, 이 PR도 누락 없이 `archive/pr-154-video-demo-data`로 추가 보존했다(§3). |

> **왜 push가 막혔나**
> `refusing to allow a GitHub App to create or update workflow .github/workflows/ci.yml without workflows permission`
> 이 저장소는 거의 모든 historical tree에 `.github/workflows/*`가 들어 있어, 어떤 ref든 첫 push 순간 워크플로 파일 “생성”으로 판정되어 거부된다.
> `git push --atomic`을 썼기 때문에 거부된 push는 **아무것도 반영하지 않았다**. `gh repo view zciop-nk/ttedon`으로 `isEmpty: true`, `diskUsage: 0`, `visibility: PUBLIC` 재확인.
> Pickle 금고에 GitHub 로그인/PAT가 없어 앱 토큰 외 다른 자격증명 경로가 없다. → §9의 방법으로 **나경님 본인 계정에서 1회 push**가 필요하다.

---

## 1. 이전 기준 SHA 및 전/후 비교

| 항목 | 원본 `KANT-2/langsmith-kch` | 대상 `zciop-nk/ttedon` (반영 직후 기대값) |
| --- | --- | --- |
| `main` SHA | `15defcfc43ff7c6bb20017116ed0f65dc94f9087` | `15defcfc43ff7c6bb20017116ed0f65dc94f9087` (동일) |
| `main` 커밋 수 | 677 | 677 |
| `main` 파일 수 | 1,558 | 1,558 |
| `main` 트리 SHA | `8a76d3e6a18b69dcee8db7903f9df69303987b69` | `8a76d3e6a18b69dcee8db7903f9df69303987b69` (동일) |
| 전체 커밋 (heads+tags 기준) | 862 (refs/pull 포함 870) | 862 (heads+tags; `chore/v2-migration-docs` 1커밋 추가, 원본 heads+tags 861) |
| 브랜치 | 66 | 75 (원본 66 + `archive/pr-*` 8 + `chore/v2-migration-docs` 1) |
| 태그 | 36 | 49 (원본 36 + `archive/pull-*` 12 + `hackathon-submit-2026-12-22` 1) |
| `refs/pull/*` | 156 (head 148 + merge 8) | 0 (GitHub 전용 숨김 ref → 보존 브랜치·태그·JSON으로 대체) |
| 커밋 기간 | 2026-12-14 ~ 2026-12-22 | 동일 |
| `main` 트리 크기 | 57,234,275 bytes | 동일 |
| 저장소 크기 | `diskUsage` 54,237 KB | ~54 MB (예상) |
| LFS 사용 | 0개 | 0개 |

**반영 후 대조 명령** (한 줄씩 실행해 모두 원본과 일치해야 한다):

```bash
git ls-remote origin | wc -l                     # 124 (heads 75 + tags 49)
git ls-remote origin 'refs/heads/main'           # 15defcfc43ff7c6bb20017116ed0f65dc94f9087
git ls-remote origin 'refs/tags/hackathon-submit-2026-12-22^{}'  # → 15defcf... (peeled)
git ls-tree -r origin/main | wc -l               # 1558
git ls-tree -d origin/main                       # tree 8a76d3e6a18b69dcee8db7903f9df69303987b69
git rev-list --count origin/main                 # 677
```

> 참고: `git ls-remote origin | wc -l`가 124를 넘거나 적으면 §9의 push 명령 refspec을 다시 확인한다.
> (`git push --mirror`는 `refs/pull/*`까지 밀어 GitHub에 거부되므로 반드시 `refs/heads/*`·`refs/tags/*` 명시 refspec만 쓴다.)

---

## 2. 이전된 브랜치·태그 목록

### 2.1 미병합 PR 8건 보존 브랜치 (원본 head SHA 그대로)

| PR | 보존 브랜치 | 원본 head | 원본 브랜치 | 작성자 |
| --- | --- | --- | --- | --- |
| #154 | `archive/pr-154-video-demo-data` | `623399dee930` | `feat/video-demo-data` | zciop-nk |
| #153 | `archive/pr-153-feat-kant-final-1223` | `e16c411e2ad3` | `feat/kant-final-1223` | kyrdufmal-summer |
| #152 | `archive/pr-152-v16-contract` | `85a3480e500e` | `docs/v16-team-development-contract` | zciop-nk |
| #151 | `archive/pr-151-loan-interest-choice` | `179a2b21ed84` | `fix/loan-interest-choice` | kyrdufmal-summer |
| #116 | `archive/pr-116-rc5-prep` | `529c26f3c69b` | `feat/v15-rc5-prep` | zciop-nk |
| #94 | `archive/pr-94-pg-deploy-env` | `d4999e4b952a` | `docs/tech-pg-deploy-env-1222` | cyw0927 |
| #65 | `archive/pr-65-pass-validity` | `37c6ce2e6470` | `feat/data-pass-validity-rules` | kyrdufmal-summer |
| #36 | `archive/pr-36-s17-integration` | `12a996711419` | `feat/data-s17-integration` | kyrdufmal-summer |

- 모두 `main`에 **병합하지 않았다**. 원본 브랜치(`feat/...`, `docs/...`, `fix/...`)와 동일한 SHA를 가리키는 별도 보존 브랜치가 추가된 것이다.
- 원본의 66개 브랜치(위 8개의 원래 이름 포함)도 모두 그대로 이전된다.
- #154는 작업 도중(2026-12-22 21:27 KST) `zciop-nk` 계정에서 새로 올라온 Draft PR이다(base `fix/loan-interest-choice`, #151 위에 3커밋 추가). 누락되지 않도록 같은 기준으로 보존·분석했다.

### 2.2 오래된 PR loose head 보존 태그 (refs/pull 전용 커밋 12개)

원본 `refs/pull/{1,8,9,10,11,12,13,16,17,19,26,60}/head`는 어떤 브랜치·태그에서도 도달 불가한 커밋(총 31커밋 중 해당)이어서, 이력 유실을 막기 위해 lightweight 태그로 보존했다.

`archive/pull-1`, `archive/pull-8`, `archive/pull-9`, `archive/pull-10`, `archive/pull-11`, `archive/pull-12`, `archive/pull-13`, `archive/pull-16`, `archive/pull-17`, `archive/pull-19`, `archive/pull-26`, `archive/pull-60`

전체 `refs/pull/*` 156개의 SHA 매핑은 `github-backup/remote_refs_snapshot.json`에 있다.

### 2.3 제출 고정 태그

- `hackathon-submit-2026-12-22` (annotated tag, tagger 고나경 `<zciop@naver.com>`, 2026-12-22 21:17:23 +0900) → `15defcfc43ff7c6bb20017116ed0f65dc94f9087`

### 2.4 업스트림 기존 태그 36개

`archive/pr-18`, `archive/pr-21`, `archive/pr-27`, `archive/pr-36`, `archive/pr-44`, `archive/pr-48`, `archive/pr-49`, `archive/pr-50`, `archive/pr-51`, `archive/pr-52`, `archive/pr-53`, `archive/pr-54`, `archive/pr-55`, `archive/pr-58`, `archive/pr-59`, `archive/pr-61`, `archive/pr-62`, `archive/pr-63`, `archive/pr-64`, `archive/pr-65`, `archive/pr-66`, `archive/pr-67`, `archive/pr-68`, `archive/pr-73`, `archive/pr-75`, `archive/pr-76`, `archive/pr-79`, `archive/pr-80`, `archive/pr-81`, `archive/pr-82`, `archive/pr-83`, `archive/pr-84`, `archive/pr-85`, `archive/pr-86`, `archive/pr-87`, `archive/rc85-91b76a2`

### 2.5 업스트림 기존 브랜치 66개 (원본 이름 그대로 이전)

```
ai-review, claude/project-thread-b0enn9, claude/project-thread-znqpox,
claude/v15-final-integration, claude/v15-post85-hardening, claude/v15-voice-stages,
codex/u06-acceptance, deploy/1222-final, design/v15-soft-forest, docs/pm-collaboration-rules,
docs/tech-pg-deploy-env-1222, docs/tech-postgres-scope, docs/v15-env-example,
docs/v16-team-development-contract, evidence/live-official-rc9-ccc349c,
feat/backend-bizstatus-deadline-pm-rules, feat/backend-h9-cooldown,
feat/backend-wave1-foundation, feat/backend-wave2-proactivity-agents,
feat/backend-wave3-notifications-refunds, feat/backend-wave4-voice-connectors,
feat/data-fixtures, feat/data-pass-validity-rules, feat/data-refund-calendar,
feat/data-s17-integration, feat/kant-final-1223, feat/pm-integration-rc,
feat/pm-integration-rc-v2, feat/pm-personal-policy, feat/v15-frontend-wiring,
feat/v15-notice-source, feat/v15-rc5-prep, feat/video-demo-data,
feature/agent-task-lifecycle,
feature/v15-agent-intelligence, fix/data-eval-recovery, fix/data-pr49-bizstatus-snapshot,
fix/data-pr50-refundcheck-schema, fix/data-submission-candidate, fix/live-official-gates,
fix/loan-interest-choice, fix/pm-rc75-refund-notice, fix/pm-rc77-tcp-sources,
fix/pm-v15-release-qa, fix/tech-loans-p0, fix/tech-refund-p0, fix/tech-voice-hardening,
fix/v15-mobile-390, fix/v15-notice-policy, fix/v15-notice-policy-qa, fix/v15-qa-rc79,
fix/v15-rc79-combined, integ/rc7-125-126-127, integ/v15-rc,
integration/v15-final-agent-voice, live-official-4fe18f0, main,
qa/data-pr35-lint-1221, qa/pm-contract-triage-1221, qa/pm-v15-1221-95f59fb,
qa/rc79-offline-observations, release/v15-final-integration, review/v15-main-rc78,
sec/v15-ops-security, test/data-p0-repro, test/tech-verify-profile-scheduler
```

### 2.6 v2 준비 브랜치

- `chore/v2-migration-docs` — `main`(`15defcf`) 위에 **문서만** 추가한 커밋 1개: `docs/v2/MIGRATION_REPORT.md`, `docs/v2/README_WORKFLOW.md`, `docs/v2/BUSINESS_PLAN_V16.md`. `main`은 `15defcf` 그대로 유지.

---

## 3. 미병합 PR 8건 보존 현황 및 충돌 분석

분석 기준: `main` = `15defcf` (읽기 전용, 무변경). `git merge-tree --write-tree --messages --name-only main <head>`(쓰기 없는 3-way 병합 시뮬레이션, git 2.47)과 `git diff --shortstat main...<head>` 사용.

| PR | 제목(요약) | 상태 | main 대비 ahead / behind | 변경 파일 | +/- | `merge-tree` (main+PR) | 충돌 파일 수 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| #154 | feat: 1년치 시연 데이터 · 관계 태그와 카톡 추천 · 이용권 추천 수정 (#151 위 3커밋) | Draft, open | 6 / 4 | 64 | +2276 / −79 | ✅ 충돌 없음 (`87b51aaa`) | 0 |
| #153 | feat: 발표 전 최종 — 동네 양도·양수 찾기 + 배포 화면·영상 UX 정리 (#151 포함) | Draft, open | 8 / 0 | 79 | +1828 / −171 | ✅ 충돌 없음 (`abc1f846`) | 0 |
| #152 | docs: v1.6 양도·양수 커뮤니티, 가격 비교, 가족 이용권 및 팀 업무 분담 | Draft, open | 2 / 0 | 1 | +119 / −0 | ✅ 충돌 없음 (`cb6a6b59`) | 0 |
| #151 | fix: 이자 3가지 선택 · 시연 이용권 8장 교체 · 목소리 설정 정리 | Draft, open | 3 / 4 | 18 | +530 / −29 | ✅ 충돌 없음 (`7bc900ea`) | 0 |
| #116 | [Draft · RC5 준비] 떼돈 v1.5 (#114 RC4 + #113 실제 Luna S01 HOLD 3원인 수정) | Draft, open | 1 / 122 | 180 | +16755 / −1732 | ⚠️ 표면상 충돌 없음 (`8a76d3e6`)이나 **180개 파일 전부 main에서도 수정됨** — RC5 시점 스냅샷이라 머지 시 최신 main 내용을 일부 되돌릴 위험 | 0 (위험) |
| #94 | [병합 금지] docs(tech): Postgres 현재 상태 · 운영 모드 시작 조건 · 배포 환경변수 (#92 위) | Draft, open | 1 / 201 | 1 | +1 / −1 | ✅ 충돌 없음 (`docs/deploy.md` 자동 병합) | 0 |
| #65 | [제출 후 반영 · 조건부 후보 · 병합 금지] feat(data): 이용권 사용 기한 규정·계약 조항 원문 읽기 | Draft, open | 1 / 453 | 8 | +478 / −7 | ❌ **충돌 4파일** (`a6415abd`) | 4 |
| #36 | feat(data): S17 회차별 환불 추적·정정과 근거 검색 | Draft, open | 20 / 522 | 162 | +18980 / −72 | ❌ **충돌 9파일** (`d6fea9dc`) | 9 |

### 3.1 충돌 파일 상세

- **PR #65** (`main` + `37c6ce2`): `backend/app/passes/ocr.py`, `frontend/app/passes/[id]/pass-view.tsx`, `frontend/app/register/upload/page.tsx`, `frontend/lib/api.ts` — 모두 content conflict. `main`이 같은 파일을 merge-base(`d3a178b`) 이후 453커밋 동안 크게 바꾼 결과.
- **PR #36** (`main` + `12a9967`): `.env.example`, `backend/app/main.py`, `backend/app/schemas/event.py`, `backend/app/schemas/refund.py`(**add/add**), `backend/app/session.py`, `docs/schemas/EventEnvelope.schema.json`, `frontend/app/page.tsx`, `frontend/components/case-screen.tsx`, `frontend/lib/api.ts` — content conflict 8 + add/add 1. merge-base `db2acfd` 이후 `main`이 522커밋 앞서 있어 사실상 구버전 통합 브랜치다.

### 3.2 PR 간 파일 중복(겹침) 분석

| 조합 | 겹치는 파일 수 | 대표 파일 / 비고 |
| --- | --- | --- |
| #154 ∩ #153 | 14 | `backend/Dockerfile`, `test_demo_fixtures.py`, `data/demo/*`, `deploy/aws/compose.yml`, `guide/page.tsx`, `loans/...`, `memory/page.tsx`, `settings/page.tsx` |
| #154 ∩ #151 | 10 | #151이 **#154에 포함**(#154 merge-base `c2629d0`, `179a2b2`는 `623399d`의 조상) — #151과 #154를 함께 이식할 땐 #154만 쓰면 됨 |
| #154 ∩ #116 | 12 | `design/page.tsx`, `loans/...`, `memory/page.tsx`, `loan-relation.tsx`, `loan-talk.tsx`, `notice-form.tsx`, `pass-portfolio.tsx`, `promise-card.tsx` |
| #154 ∩ #65 | 1 | `frontend/lib/api.ts` |
| #154 ∩ #36 | 6 | `.env.example`, `config.py`, `session.py`, `design/page.tsx`, `notice-form.tsx`, `lib/api.ts` |
| #153 ∩ #151 | 18 | #151이 **#153에 이미 포함**됨 (`07d4477 merge: #151 ...`, `179a2b2`는 `e16c411`의 조상) — 중복 이식 금지 |
| #153 ∩ #116 | 34 | `frontend/app/page.tsx`, `passes/[id]/pass-view.tsx`, `loans/...` 등 프런트 다수 |
| #153 ∩ #65 | 3 | `pass-view.tsx`, `register/upload/page.tsx`, `lib/api.ts` |
| #153 ∩ #36 | 7 | `page.tsx`, `passes/page.tsx`, `case-screen.tsx`, `lib/api.ts`, `lib/inbox.*`, `presentation.ts` |
| #151 ∩ #116 | 5 | `loans/new/page.tsx`, `memory/page.tsx`, `settings/page.tsx`, `voice-settings.tsx`, `lib/api.ts` |
| #151 ∩ #65 | 1 | `frontend/lib/api.ts` |
| #151 ∩ #36 | 1 | `frontend/lib/api.ts` |
| #116 ∩ #65 | 3 | `pass-view.tsx`, `register/upload/page.tsx`, `lib/api.ts` |
| #116 ∩ #36 | 13 | `design/page.tsx`, `globals.css`, `notices/page.tsx`, `page.tsx`, `passes/page.tsx`, `case-screen.tsx` 등 |
| #65 ∩ #36 | 1 | `frontend/lib/api.ts` |
| #152 ∩ 나머지 | 0 | `docs/pm/V16_TEAM_DEVELOPMENT_CONTRACT.md` 단일 파일(신규) |

- **최대 핫스팟: `frontend/lib/api.ts`** — #154·#153·#151·#116·#65·#36 여섯 PR이 모두 수정. 순차 이식 시 매번 함수 단위 대조 필요.
- **중복 이식 주의**: #153을 먼저 이식하면 #151은 자동 포함된다. #154 역시 #151을 포함한다. #153과 #154는 서로 별개 라인(#153은 `15defcf` 위, #154는 `c2629d0` 위)이며 14개 파일이 겹치므로 둘 다 이식할 땐 #151을 건너뛰고 #153 ↔ #154 순서로 충돌을 정리한다. #152(문서)는 독립적이라 어느 순서든 안전.
- **권장 이식 순서(사업화 관점)**: #152(계약 문서) → #153(동네 양도·양수 + #151 포함) → #154(시연 데이터·관계 태그) → #94(문서 1줄) → #116은 참고용으로만(전체 cherry-pick 금지) → #65·#36은 main 최신에 맞춘 재구현/선별 cherry-pick.
- 각 PR의 원본 메타(본문·리뷰·코멘트)는 `github-backup/pr_XXXX.json`에 있다.

---

## 4. 누락 / 이전 불가 자산

Git 이력·브랜치·태그로 옮길 수 없는 것들. **운영 자격증명·비밀값은 의도적으로 이전하지 않았다.**

| 자산 | 이전 여부 | 대체/보존 방법 |
| --- | --- | --- |
| GitHub Actions **Secrets / Variables** | ❌ 이전 불가 (값 읽기 API 자체가 403) | 대상 저장소 Settings에서 별도 등록 필요. 값은 이전하지 않음 |
| GitHub Actions 실행 이력·로그·아티팩트·캐시 | ❌ 이전 불가 | 필요 시 원본 Actions URL 참조(고정 링크는 원본 소유) |
| PR/이슈 **UI 스레드·번호·타임라인·반응** | ❌ 이전 불가 | JSON 백업 `github-backup/` (PR 148개 상세+파일+리뷰+코멘트, 이슈 6개+코멘트) |
| `refs/pull/*` 숨김 ref 156개 | ❌ push 불가 | 8건 보존 브랜치 + 12개 loose 태그 + `remote_refs_snapshot.json` |
| Labels / Milestones | ⚠️ JSON만 백업 | 대상에서 재생성 필요 (`labels.json`, `milestones.json`) |
| Branch protection / Rulesets / Collaborators / Webhooks / GitHub App 설치 | ❌ 이전 불가 | 대상 저장소에서 별도 설정 |
| Wiki / Projects (원본 `has_wiki`,`has_projects` true) | ❌ 확인/이전 안 함 | 비어 있거나 GitHub UI 전용. 필요 시 원본에서 수동 확인 |
| Releases | 없음(0개) | — |
| GitHub Pages / LFS | 없음 | — |
| `.env` 실제 값·API 키·OAuth 앱(Google/Kakao)·Twilio 등 외부 계정 | ❌ 이전 안 함(규칙) | `.env.example`만 저장소에 있음. 운영 환경에서 별도 재설정 |
| Render / Vercel / AWS 운영 환경·시크릿·도메인·DB 데이터 | ❌ 이전 안 함(규칙) | `render.yaml`(autoDeploy:false), `vercel.json`(main 배포 비활성), `docs/deploy.md`에 절차만 존재 |
| 운영 PostgreSQL 데이터 | ❌ 이전 안 함 | 마이그레이션·시드 스크립트만 코드에 존재 |
| 포크/스타/워처 (0/0) | 없음 | — |
| `docs/CONTRIBUTIONS.md` | ✅ 코드 그대로 (`521938f2…` blob) | `15defcf`에 포함 |

---

## 5. 보안 검사 결과 (push 전, 전체 이력)

**방법**: `git rev-list --objects --all`로 원본 미러의 **모든 ref(브랜치 66 + 태그 36 + refs/pull 156)**에서 도달 가능한 모든 blob을 열람·정규식 스캔. 도구 `/workspace/projects/ttedon-migration/scan_secrets.py`, 원시 결과 `projects/ttedon-migration/scan_raw.json`(값은 마스킹 저장), 요약 `downloads/ttedon-migration/security-scan-summary.json`. (PR #154는 21:27 KST에 새로 올라온 뒤 미러에 추가 fetch했고, 그 커밋도 같은 스캐너로 재스캔해 이상 없음을 확인했다.)

- 스캔한 blob: **4,027개 / 약 106.9 MB** (바이너리·에셋 414개는 확장자·NUL 검사로 제외)
- 검사 패턴: OpenAI(`sk-`, `sk-proj-`), Anthropic(`sk-ant-`), LangSmith(`lsv2_`, `lsv1_`), LangChain(`lc_`), GitHub(`ghp_/gho_/ghu_/ghs_/ghr_`, `github_pat_`), AWS(`AKIA…`), Google API/OAuth(`AIza…`, `GOCSPX-…`), Slack(`xox?-`, webhook), Stripe(`sk_live_`, `whsec_`), SendGrid, Twilio(`SK…`), Twitter, Private Key block, JWT, Postgres/MySQL/Redis/MongoDB URL(비번 포함), Naver/Kakao client secret, generic secret assignment, Bearer token, 한국 주민등록번호 패턴.
- 원시 매치 62건 → 중복 blob 제거 시 **56개 (파일:줄) 컨텍스트** — 전부 분류 완료:

| 분류 | 건수(원시) | 실제 내용 | 판정 |
| --- | --- | --- | --- |
| generic secret assignment | 40 | 코드 변수(`api_key=<settings 값>` 형태), stub 토큰 문자열, 테스트용 auth 토큰 문자열 | ❌ 실제 비밀값 아님 |
| korean RRN | 11 | 테스트용 합성 주민번호(`900101-*******`) + 마스킹 검증 테스트(`backend/tests/test_p0b_*.py`) | ❌ 합성 테스트 데이터 |
| openai_key | 4 | 테스트 픽스처 `sk-fake…`, `sk-te…` (`test_g04_push_ops.py`, `test_sec_deploy.py`, `test_service_budget.py`) | ❌ 가짜 키 |
| postgres_url_with_pw | 4 | Postgres URL 비밀번호 자리에 환경변수 보간(`${DB_PASSWORD}`)만 있는 `deploy/aws/compose.yml`, `docs/pm/RUN_WINDOWS_1222.md`의 문서 예시(`사용자`·`비밀번호` 자리표시자) | ❌ 플레이스홀더 |
| private_key_block | 3 | 테스트 픽스처 VAPID 가짜 키 블록(본문 `test`) | ❌ 가짜 키 |

- **파일명 검사**: 전 이력에서 `.env` 계열은 `.env.example`, `frontend/.env.example` **2개뿐**. `.pem`/`.key`/`id_rsa`/`credentials`/`service-account` 파일 0건.
- **커밋 메시지** 전체 토큰 패턴 스캔: 0건.
- **연락처 스캔**: 텍스트 blob에서 비-예시 이메일은 5종뿐 — 테스트용 `a@gmail.com`, `manager@gmail.com`, `-2027-01-10@ttedon.local`, `pw@fcm.googleapis.com`, 그리고 **나경님 본인 연락처 `zciop0115@gmail.com`**(`frontend/app/privacy/page.tsx`, `frontend/app/terms/page.tsx`, 이미 공개된 upstream에 존재). 전화번호는 합성 테스트 번호 외 발견 없음.
- **결론**: 실제 API 키/토큰/운영 자격증명/실제 개인정보 **0건**. Public 저장소 push에 보안상 문제 없음. (upstream이 이미 Public이므로 기존 공개 내용의 노출 범위가 새로 넓어지는 것도 없다.) 단, `zciop0115@gmail.com`은 Public 저장소에 계속 노출되므로 원치 않으면 privacy/terms 문구를 별도로 바꾸는 것을 권장.

---

## 6. CI · 회귀 테스트 결과

### 6.1 GitHub Actions / 자동 배포

- **대상 `zciop-nk/ttedon`**: 빈 저장소이므로 **실행된 Actions run 0건** 확인(`gh api repos/zciop-nk/ttedon/actions/runs` → `total_count: 0`, `actions/workflows` → `total_count: 0`). Private 전환을 하지 않았으므로 Actions 설정 변경도 없다.
- **push 시 자동으로 돌 워크플로** (`.github/workflows/*.yml`의 `on:` 분석):
  - `ci.yml` — `push: [main]`, `pull_request` → **main push 시 실행**
  - `final-integration.yml` — `push: [main]`, `pull_request: [main]` → **main push 시 실행**
  - `pm-integration.yml`, `pm-manifest.yml` — `pull_request`만 (경로 필터)
  - `pm-v15-qa.yml` — `pull_request` (branch `fix/pm-v15-release-qa`)
  - `rc5-ui.yml` — `pull_request`
  - **배포를 수행하는 워크플로는 없음** (`.github/workflows` 6개 모두 CI/검증).
- **자동 배포 트리거 점검**:
  - 루트 `vercel.json` 및 `frontend/vercel.json`: `"git": {"deploymentEnabled": {"main": false}}` → Vercel 자동 배포 꺼짐.
  - `render.yaml`: `autoDeploy: false` → Render 자동 배포 꺼짐.
  - 대상 저장소에는 Vercel/Render 연동 자체가 새로 생기지 않는다(저장소 설정 이전 안 함).
  - → **개인 저장소에 push해도 의도치 않은 외부 자동 배포는 일어나지 않는다.**
- 주의: push 후 `ci.yml`·`final-integration.yml`이 GitHub-hosted runner에서 돌 수 있다. `docs/v2`만 추가한 `chore/v2-migration-docs` 브랜치는 main push가 아니므로 `ci.yml`은 돌지 않는다.

### 6.2 로컬 최소 회귀 (main `15defcf`, 작업 클론)

| 검사 | 결과 |
| --- | --- |
| `git fsck --full` (미러) | 오류 0 (dangling 없음, 9,180 objects) |
| `ruff check .` (backend 429 files) | `All checks passed!` |
| `ruff format --check .` | `429 files already formatted` |
| `pytest` (backend 전체, 공유 venv `/workspace/projects/langsmith-kch-final-verify/backend/.venv`) | **2993 passed, 149 skipped, 62 subtests passed** (72.0s), 수집 3142개 |
| 실패 1건 | `tests/test_voice_hardening.py::test_concurrent_requests_never_exceed_budget` — 샌드박스 스레드 생성 한도(`RuntimeError: can't start new thread`)로 인한 환경 실패. **단독 재실행 1 passed** (0.11s) — 코드 문제 아님 |
| `main` 트리 대조 | 파일 1,558 · 커밋 677 · tree `8a76d3e6…` — 원본 `ls-remote` 값과 일치 |

> 프런트엔드 단위 테스트는 이 작업 환경에 Node 바이너리가 없어 재실행하지 못했다(코드 무변경). push 후 GitHub `ci.yml`의 frontend job에서 확인 가능.

---

## 7. 양방향 반영 방법 (요약 — 상세는 `README_WORKFLOW.md`)

- **remote 구조**: `origin` = `zciop-nk/ttedon`, `upstream` = `KANT-2/langsmith-kch` (fetch만, **push URL = `no_push`**)
- **upstream → origin**:
  - 원칙은 `git switch -c sync/upstream-YYYYMMDD upstream/main`으로 새 브랜치에 받아 diff를 보고 선별 이식.
  - `main`을 맞출 땐 `git merge --ff-only upstream/main`만 허용. 갈라지면 `--force` 금지.
  - 자동 주기 동기화/스크립트 **금지**.
- **origin → upstream**:
  - `git switch -c port/<이름> upstream/main` → `git cherry-pick -x <sha>` 또는 `git merge --no-ff origin/archive/pr-...` → `git push origin port/<이름>` → 팀 합의 후에만 `git push https://github.com/KANT-2/langsmith-kch.git HEAD:refs/heads/port/<이름>` + Draft PR.
  - `main` 직접 push, `--force`, 무단 병합 금지. `15defcf`·`docs/CONTRIBUTIONS.md` 변경 금지.
- **충돌 예방**: `git merge-tree --write-tree --messages --name-only main <sha>`로 쓰기 없이 미리 확인. `frontend/lib/api.ts`는 5개 PR 공통 핫스팟.
- **충돌 복구**: `git merge --abort` / `git cherry-pick --abort`, `git reset --hard ORIG_HEAD`(공유 브랜치 금지), 원인 미상이면 새 브랜치 생성 후 기존 브랜치 보존.
- **push 전 안전 체크**: `docs/v2/README_WORKFLOW.md` §5 (`.env`/키 파일 grep + `scan_secrets.py`).

---

## 8. 사업화 12개 모듈 준비 매핑

기준: `main 15defcf` + 보존 브랜치 #153/#152 + `docs/v2/BUSINESS_PLAN_V16.md`(사업계획 v1.6). 준비도: 🟢 기반 구현 있음 / 🟡 부분·설계만 / 🔴 신규.

| # | 모듈 | 현재 준비 자산 (코드·문서) | 준비도 | 다음 작업(제안) |
| --- | --- | --- | --- | --- |
| 1 | **떼돈 2.0 통합 PRD** | `docs/v2/BUSINESS_PLAN_V16.md`, `V16_TEAM_DEVELOPMENT_CONTRACT.md`(PR #152), `docs/pm/RESUME_1222.md`, `SUBMISSION_KIT.md` | 🟡 초안 있음 | Phase 1 `/check` 5화면·가격 티어·KPI를 단일 PRD로 통합(이 문서 §8이 뼈대) |
| 2 | **전체 IA·UI/UX** | `docs/design/UX_MAPPING_1222.md`, `UX_POLISH_1222.md`, `UX_AGENT_1222.md`, `design-system.md`, `v15-screens.md`; `frontend/app` 29개 라우트; PR #153 동네 탐색 화면 | 🟢 v1.5 기준 완비 | v2 IA(비회원 `/check` → 블러 → 결제 → 리포트/공유 → 커뮤니티 → 가족)로 정보구조 확장 |
| 3 | **돈의 디지털 트윈** | `backend/app/personal`, `passes`, `loans`, `events`, `graph`, `scheduler`; `frontend/app/{passes,loans,records,refunds}`; `docs/pm/PERSONAL_AGENT_HANDOFF.md` | 🟢 도메인 모델·이벤트 그래프 구현 | 이용권·차용·목표를 한 화면에서 시뮬레이션하는 "트윈 뷰" + 스냅샷/시나리오 API 신규 |
| 4 | **본전 최적화** | `backend/app/award`(`deadlines.py`, `portfolio.py`, `legal.py`, `contract_terms.py`, `result_report.py`), `p0b/{prevention,impact,recovery}.py`, `reports/monthly_pdf.py` | 🟢 만료·회수·손실 방어 엔진 | 본전 회수 우선순위·대안 선택(전략 비교) v2 규칙 계약 + 평가셋 |
| 5 | **장기 업무 에이전트** | `backend/app/scheduler`(router/runner/tick), `agents/`, `tasks/lifecycle.py`, `approval/`(24h 승인), `notifications/` 50종, `docs/pm/FOLLOWUP_80_CONTRACT.md` §04 | 🟢 실행 기반 구현 | 다주(多週) 목표·부분 위임·중간 보고 계약(장기 실행) 확장 |
| 6 | **모델 라우팅·비용 최적화** | `backend/app/usage/service_budget.py`(서비스 예산), `voice/adapters.py`, `config.py`; `docs/pm/AGENT_INTELLIGENCE_V2.md`(모델 호출 절약 기록) | 🟡 예산 가드레일만 | 모델 티어 라우터(분류/생성/저가 모델), 요청별 비용 계측, 실패 시 다운시프트 |
| 7 | **양도·양수 커뮤니티** | `main`의 `#140` 양도·양수 검토 엔진, `frontend/app/transfers`; PR #153 `archive/pr-153-…` (동네 양도·양수 찾기 + UX, 79파일, `data/demo` 10파일); PR #152 T01~T08 계약 | 🟢 프로토타입 수준 | Phase 2: 서울 1개 구 × 헬스·필라테스 2업종 한정 오픈, `#153`을 main 최신에 이식 |
| 8 | **역방향 장터** | 전용 구현·문서 없음(PR #152·#153에도 미포함). `transfers`·검토 엔진·demo 데이터를 재사용해 "구해요(수요글)→매물 매칭"으로 확장 설계 | 🔴 신규 | 요구사항 정의(수요 등록, 조건 매칭, 알림), `transfers` 스키마 확장 |
| 9 | **가족 이용권** | PR #152 F01~F05 계약(가족 권한·별칭 계약), 설계만 존재. 현재 코드 0 | 🟡 설계만 | Phase 3: 경량 "가족 별칭"부터 → 실계정 읽기 전용 ACL |
| 10 | **실시간 음성·캐릭터** | `backend/app/voice`, `voice_server/`(OpenVoice/MeloTTS, VAD), `frontend/components/{voice-conversation,voice-settings,proactive-voice,browser-voice-settings}.tsx`, PR #151 목소리 설정 정리, `docs/voice/*` | 🟢 음성 파이프라인 구현 (V01 502 수정 필요, PASS 25/BLOCKED 10) | Phase 3: 실시간 대화 지연·캐릭터 페르소나·운영 TTS 비용 최적화 |
| 11 | **비회원 점검·공유 리포트 `/check`** | `backend/app/reports/{pdf.py,monthly_pdf.py}`, `verify/`, `award/`, `passes/`, `frontend/app/register/upload`, `results`; `docs/v2/BUSINESS_PLAN_V16.md` Phase 1 5화면 | 🟡 부품 있음, `/check` 진입 없음 | **Phase 1 최우선**: 비로그인 업로드→블러 미리보기→2,900원 결제→PDF→`/r/[token]` 공개 마스킹 링크 |
| 12 | **결제·구독·상용 운영** | `backend/app/usage/service_budget.py`, `docs/deploy.md`, `docs/postgres-scope.md`, `render.yaml`(autoDeploy:false), `deploy/aws/compose.yml`, `vercel.json`(main 배포 비활성) | 🟡 인프라 문서만 | Phase 1: 포트원/토스페이먼츠 단건 결제 + 영수증/환불, Phase 3에 구독·정산·에스크로 검토 |

- 모든 모듈은 `docs/v2/BUSINESS_PLAN_V16.md`의 Phase 1 → 2 → 3 로드맵과 팀원별 WBS(나경/영우/여름/수아)에 대응된다.
- `#152`의 `T·M·F·V` ID와 매핑: 7↔T01~08, 2/8↔M01~05(가격 비교는 2·7에 포함), 9↔F01~05, 10↔V01~05.

---

## 9. GitHub 반영(푸시) — 권한 차단과 실행 방법

### 9.1 차단 증거

- 명령: `git push target --atomic 'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'` (`target` = `https://github.com/zciop-nk/ttedon.git`)
- GitHub 응답: `! [remote rejected] … (refusing to allow a GitHub App to create or update workflow .github/workflows/ci.yml without workflows permission)`
- `--atomic`이라 전부 거부 → `gh repo view zciop-nk/ttedon --json isPrivate,isEmpty,diskUsage,visibility` 결과 `isEmpty: true`, `diskUsage: 0`, `visibility: PUBLIC`.
- 원인: Pickle GitHub App 설치 토큰에 **Workflows 쓰기 권한**이 없음. 이 저장소는 모든 이력에 `.github/workflows/*`가 있어 우회 불가.

### 9.2 준비한 것 (나경님 계정에서 1회 실행)

- 번들: `/workspace/downloads/ttedon-migration/ttedon-migration.bundle` (heads 75 + tags 49 + HEAD, 전체 객체)
- 스크립트: `/workspace/downloads/ttedon-migration/push-to-ttedon.ps1` (Windows PowerShell), `push-to-ttedon.sh` (bash)
- 스크립트 내용 요약(수동 실행도 동일):

```powershell
# 1) 번들로 bare 미러 준비
git clone --mirror .\ttedon-migration.bundle ttedon-push
cd .\ttedon-push

# 2) 원격 확인 (이미 빈 저장소)
git ls-remote https://github.com/zciop-nk/ttedon.git

# 3) heads/tags만 명시 push (--mirror 금지)
git push https://github.com/zciop-nk/ttedon.git "refs/heads/*:refs/heads/*" "refs/tags/*:refs/tags/*"
```

- push는 **대상 저장소 `zciop-nk/ttedon`에만** 한다. 원본 팀 저장소에는 아무것도 보내지 않는다.
- `zciop-nk/ttedon`은 **Public 그대로** 둔다(Private로 바꾸지 않는다).

### 9.3 반영 후 검증 체크리스트

```bash
gh repo view zciop-nk/ttedon --json visibility,isPrivate,isEmpty,diskUsage   # PUBLIC, false, false, >0
gh api repos/zciop-nk/ttedon/branches/main --jq '.commit.sha'               # 15defcfc43ff7c6bb20017116ed0f65dc94f9087
gh api repos/zciop-nk/ttedon/git/ref/tags/hackathon-submit-2026-12-22 --jq '.object'
gh api "repos/zciop-nk/ttedon/branches?per_page=100" --jq 'length'          # 75
gh api "repos/zciop-nk/ttedon/tags?per_page=100" --jq 'length'              # 49
gh run list -R zciop-nk/ttedon --limit 10                                   # ci.yml / final-integration.yml (main push)
gh pr list -R KANT-2/langsmith-kch --state open --json number               # 8건 (기존 7 + 작업 중 올라온 #154)
gh api repos/KANT-2/langsmith-kch/branches/main --jq '.commit.sha'          # 여전히 15defcf...
```

- `docs/v2/MIGRATION_REPORT.md`의 §0 "GitHub push 차단" 문구는 push 성공 후 "완료"로 갱신하면 된다(별도 커밋).

---

### 부록 — 백업 파일 목록

`/workspace/downloads/ttedon-migration/github-backup/` (164개 JSON, 약 61MB)

- `repo.json`, `branches.json`, `tags.json`, `labels.json`, `milestones.json`, `releases.json`
- `pulls_all.json` (148개 목록), `issues_all.json` (6개 목록)
- `pr_0001.json` ~ `pr_0154.json` (번호 기준 148개): `detail`, `files`, `reviews`, `issue_comments`, `review_comments`
- `issue_0001.json` 등 6개: `detail`, `comments`
- `remote_refs_snapshot.json` (원본 `ls-remote` 259개 ref 스냅샷)
- `_backup_summary.json` (요약: PR 148 = open 8 · merged 91 · closed 49, issues 6, releases 0)
