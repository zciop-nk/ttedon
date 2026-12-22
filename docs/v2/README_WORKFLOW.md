# 떼돈 v2 — 개인 저장소 ↔ 팀 저장소 양방향 Git 워크플로우

- **개인(작업·사업화) 저장소**: `origin` = https://github.com/zciop-nk/ttedon (Public — 사용자 요청으로 공개 유지)
- **팀(해커톤 원본) 저장소**: `upstream` = https://github.com/KANT-2/langsmith-kch (읽기 전용 원칙)
- **해커톤 최종 제출 고정 SHA**: `15defcfc43ff7c6bb20017116ed0f65dc94f9087` (`main`, 태그 `hackathon-submit-2026-12-22`)
- 최초 작성: 2026-12-22

> 이 문서의 모든 명령은 **`projects/ttedon` 작업 클론** 기준입니다. 그 클론은
> `origin` = `zciop-nk/ttedon`, `upstream` = `KANT-2/langsmith-kch`, 그리고
> `upstream`의 **push URL이 `no_push`로 막혀** 있습니다(실수로 팀 저장소에 push 방지).

---

## 0. 철칙 (절대 규칙)

1. `KANT-2/langsmith-kch`에는 **허가 없이 push·PR 생성·이슈 작성·설정 변경·삭제·병합하지 않는다.**
2. `git push --mirror`, 강제 push(`--force`, `--force-with-lease` 포함 남용), 자동 강제 동기화 스크립트는 **금지**한다.
3. 해커톤 제출 고정 SHA `15defcf`와 `docs/CONTRIBUTIONS.md`를 **다시 쓰지 않는다.** `main`은 `15defcf`로 둔다.
4. 미병합 PR 7건은 `main`에 병합하지 않고 **`archive/pr-*` 브랜치·태그로 원래 SHA 그대로 보존**한다.
5. 실제 API 키·`.env`·운영 DB·OAuth 앱·배포 계정 설정은 어느 저장소에도 올리지 않는다.
6. `origin`은 Public 저장소다. push 전에 항상 비밀정보가 없는지 확인한다(아래 §5).

---

## 1. 저장소 구조

| remote | fetch | push | 용도 |
| --- | --- | --- | --- |
| `origin` | `https://github.com/zciop-nk/ttedon.git` | `https://github.com/zciop-nk/ttedon.git` | 개인 사업화 개발·이력 보존 |
| `upstream` | `https://github.com/KANT-2/langsmith-kch.git` | **`no_push` (차단)** | 팀 원본 읽기 전용 |

```bash
git remote -v
# origin    https://github.com/zciop-nk/ttedon.git (fetch)
# origin    https://github.com/zciop-nk/ttedon.git (push)
# upstream  https://github.com/KANT-2/langsmith-kch.git (fetch)
# upstream  no_push (push)
```

### 이 저장소에 있는 주요 ref

- `main` — `15defcf` (해커톤 제출 고정 SHA, 건드리지 않음)
- `chore/v2-migration-docs` — 이 문서와 `MIGRATION_REPORT.md`, `BUSINESS_PLAN_V16.md`만 추가한 v2 준비 브랜치
- `archive/pr-153-feat-kant-final-1223`, `archive/pr-152-v16-contract`, `archive/pr-151-loan-interest-choice`,
  `archive/pr-116-rc5-prep`, `archive/pr-94-pg-deploy-env`, `archive/pr-65-pass-validity`, `archive/pr-36-s17-integration`
  — 미병합 PR 7건의 원본 head 보존 브랜치
- 태그 `hackathon-submit-2026-12-22` (annotated) → `15defcf`
- 업스트림의 기존 브랜치 65개·태그 36개 + 오래된 PR 12개의 loose head 태그 `archive/pull-{1,8,9,10,11,12,13,16,17,19,26,60}`

---

## 2. upstream → origin (팀 최신 변경 가져오기)

```bash
git fetch upstream --prune
git log --oneline main..upstream/main        # 새 커밋 확인
git diff --stat main upstream/main           # 변경 범위 확인
```

### 2.1 `main`을 upstream에 맞추는 경우 (제출 고정 SHA를 옮기기로 **명시적으로 결정했을 때만**)

```bash
git switch main
git merge --ff-only upstream/main            # fast-forward만 허용
git push origin main                         # origin에만 push
```

- fast-forward가 안 되면(갈라진 경우) **`--force` 금지**. 아래 2.2의 sync 브랜치를 쓴다.
- `main`을 옮기기 전에는 반드시 `hackathon-submit-2026-12-22` 태그가 가리키는 `15defcf`가 그대로인지 확인한다.

### 2.2 작업 브랜치로 가져오기 (기본 권장)

```bash
git fetch upstream --prune
git switch -c sync/upstream-$(date +%Y%m%d) upstream/main
git push -u origin sync/upstream-$(date +%Y%m%d)
```

- 이후 `origin`의 작업 브랜치에서 `git merge origin/sync/upstream-YYYYMMDD` 또는
  `git cherry-pick -x <sha>`로 필요한 커밋만 이식한다.
- **자동 주기 동기화(예약 작업/스크립트)는 두지 않는다.** 사람이 diff를 보고 이식한다.

### 2.3 archive 브랜치 최신화

업스트림에서 미병합 PR이 갱신되면 해당 보존 브랜치를 새 SHA로 갱신한다.
(예: PR #153 head가 바뀐 경우)

```bash
git fetch upstream '+refs/pull/*:refs/remotes/upstream-pr/*'   # GitHub PR head 읽기 전용
OLD=$(git rev-parse origin/archive/pr-153-feat-kant-final-1223)
NEW=$(git rev-parse refs/remotes/upstream-pr/153/head)
git log --oneline "$OLD..$NEW"               # 새 커밋 확인
git branch -f archive/pr-153-feat-kant-final-1223 "$NEW"
git push origin archive/pr-153-feat-kant-final-1223   # fast-forward만; 거부되면 --force 금지
```

핵심 PR의 원래 SHA가 바뀌어 기존 보존 브랜치와 이력이 갈리면, 새 이름
(`archive/pr-153-v2-<sha7>`)의 브랜치를 추가하고 기존 브랜치는 남긴다(덮어쓰지 않는다).

---

## 3. origin → upstream (개인 작업을 팀 저장소로 반영)

`upstream` push URL은 `no_push`라서 평소에는 실수로 팀 저장소에 보낼 수 없다.
팀에 반영하기로 **결정한 뒤** 아래 절차로 진행한다.

### 3.1 팀 저장소 반영 절차 (권장: 작업 브랜치에서 PR)

```bash
# 1) 업스트림 최신에서 깨끗한 이식 브랜치 시작
git fetch upstream --prune
git switch -c port/pr-153-upstream upstream/main

# 2) origin의 보존 브랜치에서 커밋을 이식 (merge 또는 cherry-pick 택1)
git cherry-pick -x 07d4477^..e16c411        # 최신 커밋부터 순서대로 -x 기록 포함
#   또는: git merge --no-ff origin/archive/pr-153-feat-kant-final-1223

# 3) 충돌 해소 후 확인
git status
git diff --stat upstream/main...HEAD
git push origin port/pr-153-upstream        # origin에 안전하게 먼저 push

# 4) 팀 저장소에 브랜치를 올리기로 결정한 경우에만 (upstream push URL temporarily 명시)
git push https://github.com/KANT-2/langsmith-kch.git HEAD:refs/heads/port/pr-153-upstream
```

- 팀 저장소 PR 생성: base `main` ← head `port/pr-153-upstream` (Draft 우선).
- **금지**: `main`이나 `15defcf` 위로 바로 push, `--force`, 미승인 병합.
- 반영은 항상 **한 PR = 한 관심사**로 쪼개고, `docs/CONTRIBUTIONS.md`는 수정하지 않는다.

### 3.2 cherry-pick vs merge 선택

| 상황 | 방법 |
| --- | --- |
| PR의 커밋 몇 개만 필요 | `git cherry-pick -x <sha>...` (원 커밋 SHA를 `-x`로 남김) |
| PR head 그대로 이력 보존하며 통합 | `git merge --no-ff origin/archive/pr-XXXX-...` |
| merge commit을 옮길 때 | `git cherry-pick -m 1 <merge_sha>` |
| 이식 후 원인 추적 | `git log --grep='cherry picked from'` |

---

## 4. 충돌 분석·복구

### 4.1 쓰기 없는 사전 충돌 미리보기 (main을 건드리지 않음)

```bash
git merge-base main origin/archive/pr-65-pass-validity
git merge-tree --write-tree --messages --name-only main origin/archive/pr-65-pass-validity; echo "exit=$?"
# exit=0: 충돌 없음, exit=1: 충돌 있음(출력 상단에 파일 목록)
git diff --shortstat main...origin/archive/pr-65-pass-validity
```

### 4.2 충돌 복구

```bash
git merge --abort            # merge 중단
git cherry-pick --abort      # cherry-pick 중단
git reset --hard ORIG_HEAD   # 작업 트리만 되돌리기 (공유 브랜치에는 쓰지 않음)
```

- 충돌 파일은 `git checkout --ours/--theirs <file>`보다 **양쪽 내용을 직접 읽고 합치는 것**을 우선한다.
- `frontend/lib/api.ts`는 7개 PR 중 5개(#153·#151·#116·#65·#36)가 손대는 **최대 충돌 핫스팟**이다. 이식할 때마다 함수 단위로 비교한다.
- 원인을 못 찾으면 reset 대신 새 브랜치를 만들고, 기존 브랜치는 지우지 않는다.

---

## 5. push 전 공개 저장소 안전 체크 (origin은 Public)

```bash
# 커밋에 들어가면 안 되는 파일 확인
git ls-files | grep -Ei '(^|/)\.env$|\.pem$|\.key$|id_rsa|credentials|secret.*\.json$'

# 전체 이력 스캔 (작업 공간 스크립트)
python3 /workspace/projects/ttedon-migration/scan_secrets.py /workspace/projects/ttedon-migration/source.git
```

- 스캔 결과 `finding_count`가 나와도 대부분 테스트 픽스처·플레이스홀더일 수 있으니 **원문 노출 없이** 분류한다.
- 실제 키/토큰/비밀번호/운영 자격증명이 하나라도 있으면 **그 커밋을 push하지 않고 즉시 중단**한다.
- 2026-12-22 스캔 결과는 `MIGRATION_REPORT.md` §5 참고(실제 비밀값 0건).

---

## 6. 자주 쓰는 확인 명령

```bash
git fetch origin --prune
git ls-remote origin | wc -l
git log -1 --format='%H %ad %s' origin/main
git rev-parse 'hackathon-submit-2026-12-22^{commit}'   # 15defcf...
git branch -r | grep archive/
git tag -l 'archive/*'
```

---

## 7. 원본 저장소 무변경 확인

작업 전후로 팀 저장소 상태를 비교한다.

```bash
gh pr list -R KANT-2/langsmith-kch --state open --json number,headRefOid
gh api repos/KANT-2/langsmith-kch/branches/main --jq '.commit.sha'
```

- 기준: `main` = `15defcfc43ff7c6bb20017116ed0f65dc94f9087`, open PR 7건(#153·#152·#151·#116·#94·#65·#36).
