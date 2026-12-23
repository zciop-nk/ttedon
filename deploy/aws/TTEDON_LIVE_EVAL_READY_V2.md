# 떼돈 2.0 LIVE 평가 실행 준비표 (v2 · 2026-12-23)

- 대상 저장소: `zciop-nk/ttedon` · 이번 PR 브랜치 `feat/v2-pg-adapters-and-account-delete` (base `main 99a4d78`)
- 이 문서 작성까지 **유료 API 호출 0건**, 실제 API 키 없음(키 값은 어디에도 쓰지 않음).
- 실행 스크립트: `backend/scripts/run_live_eval_v2.ps1` (Windows PowerShell, `-WhatIf` 지원)
- 요약 스크립트: `backend/scripts/summarize_live_eval.py` (로컬 JSON만 읽음, 비용 0)
- 환경변수 전체 표: `deploy/aws/ENV_CHECKLIST.md` · 비용 보호 점검: `deploy/aws/COST_PROTECTION_AUDIT.md`

## 1. 키 연결 방법 (하드코딩 금지)

| 방법 | 설명 |
|---|---|
| 환경변수 | `$env:OPENAI_API_KEY="..."`, `$env:LANGSMITH_API_KEY="..."` — 그 터미널 프로세스에만 적용 |
| 가려진 프롬프트 | 스크립트가 환경변수가 없을 때만 `Read-Host -AsSecureString`으로 받아 프로세스 환경에만 넣는다(화면 출력 없음) |
| 키 파일(권장) | 저장소 **밖** 파일(예: `C:\keys\teddon.env`)을 `-EnvFile C:\keys\tteddon.env`로 넘긴다. 저장소 안이면 경고 |

- 스크립트·문서·로그·GitHub에 키 값이 남지 않는다. 스크립트는 키를 출력하지 않는다.
- `-WhatIf`는 키를 묻지 않고 명령·상한만 보여 주며 실제 호출·파일 쓰기를 하지 않는다.

## 2. 모델·단가 설정 (일관 확인 완료)

| 변수 | 값 | 비고 |
|---|---|---|
| `OPENAI_MODEL` | `gpt-6-luna` | `.env.example` · `config.py` · `setup.sh` 동일 |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | 〃 |
| `OPENAI_VISION_MODEL` | `gpt-6-luna` | 〃 |
| `LANGSMITH_TRACING` | `true` (로컬) / `false` (서버 기본) | 추적은 키가 있을 때만 |
| `LANGSMITH_PROJECT` | `ttedon-v2` | `.env.example` · `config.py`(이번에 `langsmith-kch`→`ttedon-v2`) · `setup.sh` 동일 |
| `LIVE_PRICE_PER_MTOK` | `0.10,0.50` | **잠정 추정 단가** — 입력 $0.10 / 출력 $0.50 per 1M tokens(12-22 학원 안내). **실제 청구 금액이 아니다** |
| `VOICE_ALLOW_PAID_FALLBACK` | `false` | 유료 음성 자동 폴백 금지 유지 |

`unknown_model_price` 반복 방지 수정(이번 PR):
- `run_personal_live_eval.py`가 환경변수가 없으면 `.env`(저장소 루트 → `backend/.env`)에서 `LIVE_PRICE_PER_MTOK`를 읽는다(CLI 실행 때만, 기존 환경변수는 덮지 않음).
- `openai:gpt-6-luna`는 **잠정 추정 단가** 표에 있다. 결과 JSON의 `cost.price_source`가 `provisional estimate ... not an actual bill`, `cost.price_provisional: true`로 찍힌다.
- 단가가 없는 다른 유료 모델은 예전처럼 `unknown_model_price`로 거절된다(안전성 유지). `--price-per-mtok`나 `LIVE_PRICE_PER_MTOK`를 주면 그 값이 우선한다.
- 스크립트를 `cd backend; uv run python scripts/...`로 바로 실행해도 `app`을 찾도록 `sys.path`를 보정했다.

## 3. 순차 10단계 — 실행 명령과 예상 최대 비용

> **모든 금액은 과대 추정 상한(USD)이며 실제 청구서가 아니다.** 원화는 1 USD = 1,400원 가정(잠정, 실제 환율 아님)으로 환산했다.
> 공통: `cd <저장소>\backend` → `uv sync --locked` → `powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -WhatIf`

| # | 단계 | 단독 실행 (`-Step N`)이 돌리는 것 | 검증 내용 | 최대 호출 | 예상 최대 비용 USD | ≈ KRW(1,400원/$) | 결과 파일 (`docs\pm\runs\live-v2\`) |
|---|---|---|---|---|---:|---:|---|
| 1 | OpenAI 모델 응답 | `run_personal_live_eval.py --cases C07 --dry-run` 후 `--cases C07 --trace --verify-runs` | 키·단가 사전 점검(호출 0) → 실제 모델 응답 + 구조화 분류 1건 | 2 | $0.006048 | 약 8원 | `personal-01-model.json` |
| 2 | 임베딩 Small·Large | `rag_compare.py --configs dense_small` / `dense_large --i-approve-paid-calls` | `text-embedding-3-small`·`-large` 실호출, 40문항 검색 | 임베딩 4회 | $0.000669 + $0.004347 = $0.005016 | 약 7원 | `eval\results\<날짜>\rag_compare_live-v2-small`·`-large` |
| 3 | BM25·Dense·Hybrid·Reranking | `rag_compare.py --configs bm25,dense_small,dense_large,hybrid_small,hybrid_large` | BM25(무료) + Dense/Hybrid Small·Large. **Reranking은 이 저장소에 구현이 없다(grep 0건) → 건너뜀($0), 숫자 지어내지 않음** | 임베딩 4회 | $0.010031 (BM25 $0 포함) | 약 14원 | `rag_compare_live-v2-all` |
| 4 | Structured Output/Tool Calling | `run_personal_live_eval.py --cases C07,P01 --trace --verify-runs` | 분류기 구조화 출력 + 에이전트 도구 호출·판단 비교 | 5 | $0.01512 | 약 21원 | `personal-04-structured-tools.json` |
| 5 | Deep Agents | `run_goal_live.py --model gpt-6-luna --max-model-calls 30 --i-approve-paid-calls` | 메인 + 하위 3역할 위임·계약/원문 읽기·LangSmith Run 확인. `SERVICE_DAILY_LLM_CALLS`를 30으로 낮춰 강제, 실행 예산 100,000 토큰 | 30 | ≤ 약 $0.05 (100k 토큰을 전부 출력 단가로 잡은 상한) | 약 70원 | `goal-05-deep-agents.json` |
| 6 | LangSmith 기록 생성·조회 | `list_langsmith_runs.py --since <시작 시각> --project ttedon-v2` | 1·4·5의 추적이 프로젝트 `ttedon-v2`에 남았는지 API로 조회 | 0 (LIVE 추적은 1·4·5에서) | $0 | 0원 | `langsmith-runs-06.json` |
| 7 | Vision OCR | `ocr_vision_probe.py --live` | `GET /models`(무료) + 아주 작은 이미지로 Vision 1회(출력 ≤512토큰). 호출 안 한 것을 supported로 적지 않음 | 1 유료 + 1 무료 | ≤ 약 $0.001 | 약 1원 | `ocr-07-vision.json` |
| 8 | 기존 93개 / 필수 안전성 38개 | `docs\pm\stub_pack_runner.py --backend . --production-approval` → `regression_gate.py` | 93개 팩(stub·rule, 유료 호출 0)과 기준선 회귀 비교. 필수 안전성 38개는 같은 팩의 `required_safety_ids`로 집계(서비스 안전 게이트 통과 아님) | 0 | $0 | 0원 | `stub-pack-08.json` (+ 요약은 10번) |
| 9 | 신규 2.0 통합 평가 | 전체 `pytest -q` + `docs\pm` 테스트(`$0`) → `run_personal_live_eval.py --official --trace --verify-runs --max-cost-usd 5 --budget-ledger ...` | 회귀 전체 + 공식 Personal LIVE(분류기 54·파이프라인 20·정책 48 = 216 call 상한, 비용 상한 $5·누적 원장) | 216 | $0.653184 | 약 914원 | `personal-09-official.json`, `budget-ledger.sqlite` |
| 10 | 응답시간·토큰·비용 측정 | `summarize_live_eval.py --dir <OutDir> --rag-dir <최신 eval\results 날짜>` | 위 결과 JSON에서 실제 호출·토큰(입/출/합)·지연(평균/p95/최대)·추정 비용·LangSmith 확인/누락·93개 팩 counts·안전성 38 집계 | 0 | $0 | 0원 | `summary-10.json` |
| | **합계(1~10 모두 실행, 중복 포함 과대 추정)** | | | | **약 $0.7404** | **약 1,037원** | |

### 비용 상한 계산 근거

- Personal 평가 1회 호출 상한 = 입력 20,000토큰 × $0.10/1M + 출력 2,048토큰 × $0.50/1M = **$0.003024** (`run_personal_live_eval.py` dry-run이 실제로 출력한 `per_call_worst_usd`).
  - 대표 5건 = 10 call → `worst_case_usd` 0.03024 · 안전성 14건 = 14 call → 0.042336 · 공식 전체 = 216 call → 0.653184 (dry-run 실측값).
  - 공식 실행에는 `--max-cost-usd 5`와 `--budget-ledger`가 걸린다(실제 사용량이 상한을 넘기면 다음 호출 전에 멈춤).
- `rag_compare` 임베딩 상한: `data/sources` 원문 JSON 26,716토큰 + 질문 40건 6,721토큰(tiktoken `cl100k_base`, 오프라인 계산, 원문 JSON 그대로라 실제 청크보다 큼) × 2(dense+hybrid) = 66,874토큰. Small $0.02/1M → $0.001337, Large $0.13/1M → $0.008694, 합계 **$0.010031**.
- Deep Agents: `ExecutionBudget(max_tokens=100,000)`(메인·하위 공유)을 전부 출력 단가 $0.50/1M로 잡아도 **$0.05**.
- Vision: 8×8 회색 PNG 1장 + 출력 512토큰 상한 → $0.0004 안팎, 반올림 **≤$0.001**.
- 8번(93개 팩)·전체 pytest·`docs/pm` 테스트·10번 요약은 모델 호출이 없어 **$0**.
- 2번과 3번은 같은 임베딩 호출을 두 번 포함하므로 합계는 실제보다 크다.

## 4. 그대로 붙여넣는 실행 예

```powershell
cd C:\work\ttedon\backend
uv sync --locked

# (선택) 키 파일을 저장소 밖에 만들었다면:
# $env:OPENAI_API_KEY / $env:LANGSMITH_API_KEY 대신 아래처럼
$ENV_FILE = "C:\keys\teddon.env"

# 0) 호출 없이 계획·상한만 확인
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -WhatIf

# 1) 단계 하나씩 (권장: 싸고 빠른 것부터)
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 1 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 2 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 3 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 4 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 5 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 6 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 7 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 8 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 9 -EnvFile $ENV_FILE
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 10 -EnvFile $ENV_FILE

# 또는 한 번에
powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step all -EnvFile $ENV_FILE -CapUsd 5 -MaxModelCalls 30
```

단계별 직접 명령(스크립트 없이):

```powershell
cd <저장소>\backend
uv run python scripts/run_personal_live_eval.py --model openai:gpt-6-luna --cases C07 --dry-run --max-cost-usd 5
uv run python scripts/run_personal_live_eval.py --model openai:gpt-6-luna --cases C07 --trace --verify-runs --max-cost-usd 5 --out ..\docs\pm\runs\live-v2\personal-01-model.json
cd ..
uv run --project backend python eval/experiments/rag_compare.py --configs dense_small --i-approve-paid-calls --tag live-v2-small
uv run --project backend python eval/experiments/rag_compare.py --configs dense_large --i-approve-paid-calls --tag live-v2-large
uv run --project backend python eval/experiments/rag_compare.py --configs bm25,dense_small,dense_large,hybrid_small,hybrid_large --i-approve-paid-calls --tag live-v2-all
cd backend
uv run python scripts/run_personal_live_eval.py --model openai:gpt-6-luna --cases C07,P01 --trace --verify-runs --max-cost-usd 5 --out ..\docs\pm\runs\live-v2\personal-04-structured-tools.json
uv run python scripts/run_goal_live.py --model gpt-6-luna --max-model-calls 30 --i-approve-paid-calls --out ..\docs\pm\runs\live-v2\goal-05-deep-agents.json
uv run python scripts/list_langsmith_runs.py --since "2026-12-23T00:00:00Z" --project ttedon-v2 --out ..\docs\pm\runs\live-v2\langsmith-runs-06.json
uv run python scripts/ocr_vision_probe.py --live --out ..\docs\pm\runs\live-v2\ocr-07-vision.json
uv run python ..\docs\pm\stub_pack_runner.py --backend . --production-approval > ..\docs\pm\runs\live-v2\stub-pack-08.json
uv run python ..\docs\pm\regression_gate.py ..\eval\results\2026-12-22\runner-adapters\stub-production-approval.json ..\docs\pm\runs\live-v2\stub-pack-08.json
uv run pytest -q
$env:PYTHONPATH="."; uv run pytest -q ..\docs\pm --ignore=..\docs\pm\qa; Remove-Item Env:PYTHONPATH
uv run python scripts/run_personal_live_eval.py --model openai:gpt-6-luna --official --trace --verify-runs --max-cost-usd 5 --budget-ledger ..\docs\pm\runs\live-v2\budget-ledger.sqlite --out ..\docs\pm\runs\live-v2\personal-09-official.json
uv run python scripts/summarize_live_eval.py --dir ..\docs\pm\runs\live-v2 --rag-dir ..\eval\results\<오늘 날짜> --out ..\docs\pm\runs\live-v2\summary-10.json
```

## 5. 결과에서 확인할 것

| 항목 | 볼 곳 | 통과 기준 |
|---|---|---|
| 사전 점검 | 1번 dry-run 출력 | `ready_for_live: true`, `cost.refusals: []` (키·단가·패키지 문제 없음) |
| 비용 | 각 JSON `cost.spent_usd`, `cost.calls_started`, `cost.stopped_by_cost_cap` | `stopped_by_cost_cap: false`, `spent_usd` ≤ 상한 |
| 단가 출처 | `cost.price_source`, `cost.price_provisional` | 잠정 추정이면 `price_provisional: true` — 실제 청구 아님 |
| 품질 게이트 | `passed`, `gates`, `mandatory_safety_failures` | `passed: true`, 게이트 실패 0 — 실패는 실패로 기록(통과로 바꾸지 않음) |
| LangSmith | `langsmith_runs.verified/missing/lookup_errors/failed_runs`, 6번 목록 | `missing`·`lookup_errors`가 있으면 프로젝트명(`ttedon-v2`)·키 확인 후 재조회 |
| Vision | `status` | `supported` 또는 `unsupported`/`error` — 호출 전에는 `unverified` |
| 93개/안전성 38 | 10번 요약의 `stub_pack` | counts·safety_counts를 그대로 보고. stub/policy 수준은 서비스 안전 게이트가 아님 |
| 응답시간·토큰 | 10번 `summary-10.json` / `summary.text` | 지연 평균·p95·최대, 입/출력 토큰, RAG p95·임베딩 토큰 |

종료 코드: `run_personal_live_eval.py` 0=게이트 통과, 1=실행했으나 실패, 2=시작 거절(`refusals` 확인). `run_goal_live.py` 0=검증, 1=실행·미검증, 2=키/승인 없음. 스크립트는 실패 단계를 마지막에 모아 보여 주고 exit 1.

## 6. 남은 한계 (정직하게)

- **단가는 잠정 추정**이다(0.10/0.50 USD/1M). 실제 청구 금액과 다를 수 있으니 실행 후 OpenAI Usage/Costs 화면과 대조해 `.env`의 `LIVE_PRICE_PER_MTOK`만 조정한다.
- **Reranking은 저장소에 구현돼 있지 않다** — 3단계에서 건너뛰며 비용 0으로 둔다. LLM 리랭커를 새로 넣으려면 별도 승인·비용 검토가 필요하다.
- 2·3단계는 임베딩 호출이 겹친다. 합계 표는 과대 추정이다.
- 공식 LIVE(9단계)는 이전 팀 실행에서 `LengthFinishReasonError`(단일 호출 비교 최대 출력 512→2048로 이미 조정됨)와 LangSmith 조회 지연이 있었다. 결과는 있는 그대로 보고한다.
- 서버의 서비스 전체 비용 한도는 **프로세스 메모리 기준**이라 워커가 여러 개거나 재시작하면 초기화된다. 사용자별 LLM 일·월 한도, 모델별 USD 장부는 아직 없다 → `deploy/aws/COST_PROTECTION_AUDIT.md` §2.
- `deploy/aws/setup.sh`는 `BILLING_WEBHOOK_SECRET`·`TOSS_PAYMENTS_WEBHOOK_SECRET`·`PORTONE_WEBHOOK_SECRET`을 **주석 템플릿(값 없음)**으로만 둔다. 실제 값은 `sudo ttedon-keys` 또는 서버 `/opt/ttedon/.env`에 직접 넣는다.
- 이 스크립트는 Windows PowerShell에서만 검증 가능한 문법을 쓴다(작업 환경에 PowerShell이 없어 실행 검증은 못 함). `-WhatIf`로 먼저 확인한 뒤 단계별 실행을 권장한다.
