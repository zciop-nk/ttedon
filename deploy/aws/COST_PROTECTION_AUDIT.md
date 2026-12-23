# 비용 보호 정책 점검·유지 (떼돈 2.0 · 2026-12-23)

기준 커밋: `main 99a4d78` + 이 PR. **유료 API 호출 0건**으로 코드·설정만 읽어 확인했다.
"무엇이 막는지"와 "아직 막지 못하는 것"을 나눠 적는다. 없는 보호를 있다고 적지 않는다.

## 1. 지금 작동하는 보호

| 보호 | 위치 | 동작 |
|---|---|---|
| 서비스 전체 하루 호출·토큰 한도 | `backend/app/usage/service_budget.py` (`ServiceBudget`, `service_callbacks`) | LLM 호출 **직전** `llm_calls`·`llm_tokens` 확인(넘으면 `ServiceBudgetExceeded`→429/HOLD). 음성 `voice_calls`, OCR `ocr_calls`, 임베딩 `embedding_calls` 별도 카운터. 0이면 끔 |
| 사용자별 하루 카운터(영속) | `record_user_usage` / `user_usage` (`usage_counter` 문서, 세션 저장소) | OCR·음성 호출을 계정별 하루 문서에 누적. 같은 계정의 새 세션에도 이어짐 |
| OCR 사용자 하루·월 한도 + 추정 비용 | `backend/app/p0b/ocr_guard.py` (`reserve_ocr_call`) | 사용자별 일 20회·월 100회(`OCR_DAILY_CALL_LIMIT`·`OCR_MONTHLY_CALL_LIMIT`), 호출 전 차감, `est_cost_usd` 누적(`OCR_COST_PER_CALL_USD=0.01`, **추정**) |
| 세션 합계 한도 | `backend/app/config.py` (`MAX_REQUESTS_PER_SESSION=30`, `MAX_TOKENS_PER_SESSION=200000`) | 세션 단위 요청·토큰 |
| 대화·음성 시간당 한도 | `backend/app/voice/assistant.py`, `backend/app/api/voice.py` | 세션 저장소 문서에 한 시간 창: 에이전트 대화 120회·60,000토큰/h, 음성 60회/h (VAD가 무음으로 판정하면 STT 호출·차감 없음) |
| Deep Agents(메인+하위 3역할) 합산 | `backend/app/agents/main_agent.py`, `personal_budget.py`, `personal_skill.py` | 모델 객체 하나(`service_callbacks` 포함)를 메인·하위가 공유 → 모든 호출이 서비스 카운터에 합산. `ExecutionBudget`도 하나를 메인·하위 미들웨어가 공유(`REVIEW_MAX_CALLS=48`, `REVIEW_MAX_TOKENS=100000`, 호출당 출력 2048, 위임 5회, 하위 재위임 0) |
| `run_goal_live.py` 호출 상한 | `backend/scripts/run_goal_live.py` | `--max-model-calls`로 `SERVICE_DAILY_LLM_CALLS`를 낮춰 실행 전에 막음. 승인 플래그·키 없으면 exit 2 |
| LIVE 평가 비용 상한 | `backend/scripts/run_personal_live_eval.py` (`CostGuard`, `cost_estimate`, `--budget-ledger`) | 호출 전 최악 비용(호출 수×호출당 상한×단가)이 `--max-cost-usd`(기본 5)를 넘거나 단가를 모르면 exit 2, 호출 0. 실행 중 실제 사용량으로 계산해 다음 호출이 상한을 넘으면 중단(`stopped_by_cost_cap`). 단가 없는 유료 모델은 `--price-per-mtok`/`LIVE_PRICE_PER_MTOK` 없으면 거절 |
| Deep Agents LIVE 예산 | `personal_budget.ExecutionBudget` (`bounded_model`) | 모델을 복사해 `max_tokens`·`max_retries=0`·남은 timeout을 걸고 전송 전 검증. 예산·시간 초과는 HOLD |
| 재시도 억제 | `personal_budget.bounded_model`, `voice/luna.py` | Personal 평가·에이전트 경로 `max_retries=0`, Luna 음성 `max_retries=0`. 분류기·Personal 판단·메인 모델은 `max_retries=1`(1회 제한) |
| 유료 음성 폴백 금지 | `config.py` `voice_allow_paid_fallback=False`, `setup.sh`·`.env.example` 명시 | `VOICE_PROVIDER=auto`에서 로컬/원격 음성 서버가 없어도 유료 OpenAI 음성으로 자동 전환하지 않음(로컬·stub 경로) |
| RAG·임베딩 별도 집계 | `backend/app/rag/index.py` (`MeteredEmbeddings`, `usage_hook(None,"embedding_calls")`) | 임베딩 호출은 서비스 `embedding_calls`로만 집계(LLM 토큰과 분리). 오프라인 비용 추정은 평가 스크립트에만 있음 |
| 평가 결과의 비용 기록 | `run_personal_live_eval.py` `cost.spent_usd`, `rag_compare.py` `estimated_cost_usd`, `ocr_guard` `est_cost_usd` | 모두 **추정치**이며 실제 청구서가 아니다 |

## 2. 아직 못 막는 것 (정직하게 남김)

| 한계 | 근거 | 보강 지점 |
|---|---|---|
| 서비스 전체 카운터가 **프로세스 메모리 전용** | `ServiceBudget._day` — 재시작하면 0으로 시작, 워커가 여러 개면 워커마다 따로 셈 | 프로덕션 다중 워커·재시작 전에 Postgres(또는 Redis) 일별 카운터로 옮기고 `SELECT ... FOR UPDATE`로 원자 차감 |
| 사용자별 LLM 일·월 한도 없음 | `record_user_usage`는 OCR·음성만 기록. LLM은 세션 시간당 한도와 서비스 전체 한도뿐 | 사용자별 LLM 토큰·호출 일/월 한도 추가(계정 저장소 `usage_counter` 재사용) |
| 서비스 전체 **월간** 한도 없음 | `ServiceBudget`은 KST 하루 단위 | 월간 누적·예산 알림(예: `SERVICE_MONTHLY_*`) |
| 모델별 토큰·비용 장부 없음 | 서비스 카운터는 `llm_tokens` 합계만. 모델명·입출력 구분·USD 미기록 | 콜백에서 `model`별 입/출력 토큰과 단가 버전을 일별 문서에 기록. 단가는 **잠정 추정** 표시 |
| 실제 청구 금액과 추정치 차이 | 코드의 단가(`0.10/0.50` 잠정, 임베딩 `0.02/0.13`, OCR `0.01/회`)는 실제 청구서가 아님 | 월 1회 OpenAI Usage/Costs 확인 후 `.env`만 조정, 문서에는 "청구서 확인" 절차 유지 |
| Deep Agents 메인·분류기 1회 재시도 | `ChatOpenAI(max_retries=1)` (`main_agent.py`, `classify.py`, `personal_step.py`) | 재시도로 인한 중복 과금 우려 시 `max_retries=0`으로 낮추고 실패는 HOLD 처리(비용 테스트 승인 필요) |
| 임베딩 사용자별 한도 없음 | `usage_hook(None, "embedding_calls")`는 서비스 전체만 | 사용자별 임베딩 한도·캐시(Dense 인덱스 재사용) |
| OCR `est_cost_usd`는 상수 추정 | `ocr_cost_per_call_usd=0.01` 고정 | 페이지·이미지 크기별 실측 단가 반영 |
| 서비스 한도를 워커별로 낮춰도 전체는 합산 안 됨 | 위 1번과 같은 이유 | 영속 카운터 전환 후 워커 수와 무관하게 강제 |

## 3. 이번 변경에서 확인한 설정 (§ 모델·단가 일관)

| 항목 | `.env.example` | `config.py` | `setup.sh` | 비고 |
|---|---|---|---|---|
| `OPENAI_MODEL` | `gpt-6-luna` | `gpt-6-luna` | `gpt-6-luna` | 같음 |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | `text-embedding-3-small` | `text-embedding-3-small` | 같음 |
| `LANGSMITH_PROJECT` | `ttedon-v2` | `ttedon-v2`(이번에 수정) | `ttedon-v2`(이번에 수정) | 예전 값 `langsmith-kch` 제거 |
| `LIVE_PRICE_PER_MTOK` | `0.10,0.50`(잠정 추정 주석) | 해당 없음(`os.environ`) | 주석 예시만 | 실행기 `run_personal_live_eval.py`가 환경변수 → `.env` 순으로 읽음. `gpt-6-luna`는 잠정 추정 단가로 평가하되 실제 청구 아님을 결과 `price_source`·`price_provisional`에 남김. 표에 없는 유료 모델은 계속 `unknown_model_price`로 거절 |
| `VOICE_ALLOW_PAID_FALLBACK` | `false` | `false` | `false` | 유지 |
