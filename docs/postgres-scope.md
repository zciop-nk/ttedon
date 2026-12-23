# Postgres 전환 범위와 공수 (B)

## 0. 현재 상태 (12/22 갱신 · 기준 #92 `release/v15-final-candidate` `80b0f38`)

아래 1~7절은 12/17에 쓴 **계획** 기록이다. 그 뒤 실제로 구현된 것은 이 절이 기준이다.

**구현됨**
- `DATABASE_URL`이 있으면 `PgStore`(`backend/app/approval/pg_store.py`) + `PgSessionRegistry`(`backend/app/session.py`),
  없으면 예전처럼 메모리(`InMemoryStore`·`SessionRegistry`). 테스트·키 없는 시연은 메모리 그대로다
- 표 17개(시작할 때 `CREATE TABLE IF NOT EXISTS`, 스키마 생성은 advisory lock으로 한 번만):
  `sessions`·`passes`·`notices`·`notice_dedup`·`pass_state`·`cases`·`drafts`·`outbox`·`records`·`runs`·`docs`·`workers`
  ·`users`·`oauth_accounts`·`session_logins` + 인덱스. 모든 세션 표는 `session_id`(세션 삭제 시 CASCADE)
- 계획의 P1(선호·차용)은 별도 표 대신 `docs(session_id, kind, doc_id)` jsonb 한 표로 들어갔다:
  Personal 프로필·선호(`personal_profile`·`pass_pref`·`profile`), 차용·상환·차용 산출물, 환불 확인(`refund_check`),
  알림·이벤트 장부(`notification`·`events`), 음성·대화 사용량(`voice_usage`·`agent_chat_usage`), 확인 카드 등
- 보장 (계획 3절 그대로 구현)
  - 같은 공지 재처리 방지: `notice_dedup` UNIQUE(session_id, pass_id, notice_hash)
  - 동시 승인 1건: 구간 안에서 요청서 `SELECT … FOR UPDATE` + `outbox` UNIQUE(session_id, draft_id)
  - `with store.lock:` = 한 트랜잭션. 같은 프로세스는 RLock, 프로세스 사이는 세션별 `pg_advisory_xact_lock`.
    구간 안 예외는 전부 되돌리고, 의도한 결과를 알리는 예외(`KeepWrites`, 예: 승인 직전 stale 409)만 남긴다
  - 서버 재시작: 처리 중 작업에 워커 ID를 적고 `workers` 하트비트(10초)로 살아 있음을 남긴다.
    45초 넘게 끊긴 워커의 작업만 error로 정리하고, 무중단 배포로 겹친 살아 있는 워커 작업은 건드리지 않는다
  - 스케줄러 tick: 프로세스 lock + PG advisory lock(`kch-scheduler-tick`)으로 여러 인스턴스에서도 한 번만
  - 로그인: 게스트 세션을 계정 기준 세션으로 합친다(`merge_sessions`)
- 시험: `TEST_DATABASE_URL`이 있을 때만 도는 `test_pg_store`(12)·`test_pg_loans`(6)·`test_pg_refund`(3)
  ·`test_pg_voice_budget`(2) + 세션·인증·저장소 인터페이스 시험의 PG 변형. CI는 `postgres:16` 서비스 컨테이너로 매번 돈다

**아직 아님 / 확인 필요**
- 배포 환경에서 실제 Postgres 연결·재시작 후 데이터 유지는 아직 확인 안 됨(관리형 Postgres 미생성, Render 미연결 12/22).
  `render.yaml`에는 `DATABASE_URL`이 `sync: false`로만 있다 — 대시보드에서 넣는다
- 마이그레이션 도구 없음: 표 추가는 `IF NOT EXISTS`로만 한다. 기존 표의 열 변경이 생기면 수동 SQL이 필요하다
- 서비스 전체 하루 AI 사용 한도(`SERVICE_DAILY_*`)는 인스턴스 메모리 카운터라 여러 대로 늘리면 Postgres로 옮겨야 한다
- LangGraph 체크포인트(P2)는 아직 Postgres에 두지 않는다

**상용 하드닝 추가 (12/23 · `feat/v2-commercial-hardening`, base `main 99a4d78`)**
- 커넥션 풀 stale 연결 복구: `open_pool`(`app/approval/pg_store.py`)이 `check=ConnectionPool.check_connection`으로
  풀에서 꺼낸 연결을 검사한다. PostgreSQL이 재시작(`AdminShutdown`, 57P01)돼 풀에 남은 연결이 끊겨 있어도
  첫 요청부터 새 연결로 처리한다(평가 2.3의 "PG 재시작 직후 첫 요청 1회 500" 해소). 회귀: `tests/test_pg_resilience.py`
- 비회원 점검 임시 캐시·429 레이트리밋의 PostgreSQL 공유(다중 워커·재시작 일관):
  - `guest_checks` 표 — `GuestCheckCache(pool=...)`이 쓰는 TTL 임시 캐시. 소유 브라우저 쿠키(`kch_check`) 해시에 묶고,
    TTL(기본 1800초)이 지나면 410 `check_expired`, grace(3600초) 뒤 정리, 상한 초과 시 만료·오래된 것부터 삭제.
    `DATABASE_URL`이 없으면 기존처럼 프로세스 메모리(monotonic 시계). PG 경로는 벽시계(epoch) 기준
  - `check_analyze_hits` 표 — `CheckAnalyzeRateLimiter(pool=...)`의 분당·시간당 슬라이딩 윈도. 판정은
    `pg_advisory_xact_lock`으로 직렬화하고, 거절 시 어느 키에도 기록하지 않는다
  - 두 저장소 모두 `app.main` 시작 시 `DATABASE_URL`(풀)이 있으면 자동으로 PG를 쓰고, 없으면 메모리로 폴백한다
  - 회귀: `tests/test_pg_guest_state.py`
- 헬스 진단: `GET /health/ready`의 `checks.guards`에 운영 안전 스위치(`PAYMENT_TEST_MODE`, `VOICE_ALLOW_PAID_FALLBACK`,
  `SEED_DEMO_FIXTURES`/실효 `demo_fixtures_enabled`, `BILLING_WEBHOOK_SECRET`·`INTERNAL_TICK_TOKEN` 설정 여부)를
  **부울로만** 싣고, `checks.guest_cache`에 저장 위치(postgres/memory)·TTL을 보여 준다. 비밀값 원문은 싣지 않는다
- AI 도구 실행 권한 계층(`app/security/authority.py`) 배선: Deep Agents 도구 미들웨어(`main_agent.tool_gate_middleware`),
  맡긴 일 실행기(`tasks/lifecycle._gated_runner`), MCP 도구 호출(`connectors/mcp.call_tool`)이 모두
  `AuthorityGate.authorize_tool_call`을 지난다. 부작용 행동(send·pay·approve·write·delete·publish 등)에 매핑되는 도구는
  사용자의 1회성 `user_direct` 동의(grant)가 없으면 실행하지 않는다(읽기 전용 도구는 그대로 통과). 회귀: `tests/test_ai_authority_wiring.py`

---

작성 12/17 · 기준 main `6676459` (+ #25 그래프 브랜치)
목적: 12/18 P0 통합 게이트 전에 "무엇을 DB로 옮길지, 내일까지 어디까지 되는지"를 정해 두기.

## 1. 지금 상태

- 저장소는 세션(게스트 쿠키)마다 하나씩 생기는 `InMemoryStore`(`backend/app/approval/store.py`)뿐이다.
  서버가 다시 켜지거나 Render 무료 플랜이 잠들었다 깨면 **전부 사라진다**.
- 동시성은 세션별 `threading.RLock` 하나로 막는다. 서버 프로세스가 1개일 때만 맞다.
- `psycopg[binary,pool]`, `langgraph-checkpoint-postgres`는 이미 의존성에 있다. DB 코드는 아직 없다.
- 저장소 필드를 직접 읽고 쓰는 곳: main 38곳 + #25 그래프 14곳. 객체를 꺼내 고친 뒤 따로 저장하지 않는
  곳(`d.status = ...` 등)이 7곳 있어, 이 부분은 "고친 뒤 저장" 호출로 바꿔야 한다.

## 2. 저장 대상 (PM 12/17 17:28 목록 기준)

| 대상 | 지금 위치 | 테이블(안) | 키·제약 | 필수 |
|---|---|---|---|---|
| 세션 | `SessionRegistry` (메모리) | `sessions` | `session_id` PK, `last_seen`, 만료 | P0 |
| 이용권 | `store.passes` (fixture 시드) | `passes` | (`session_id`, `pass_id`) PK, JSON 본문 | P0 |
| 계약 버전 | `Pass.contract.version` | `passes` 안 | 버전 컬럼 따로 둠 | P0 |
| 공지·접수 순서 | `notices`, `notice_seq` | `notices` | `seq` 증가값 | P0 |
| 중복 키 | `seen_hashes` | `notice_dedup` | **UNIQUE(`session_id`, `pass_id`, `notice_hash`)** | P0 |
| 기준 공지 | `relevant_notice` | `pass_state` | (`session_id`, `pass_id`) PK | P0 |
| 사건(Case) | `cases` | `cases` | JSON + `pass_id`, `notice_id`, `supersedes` | P0 |
| 대기 요청서 | `drafts` | `drafts` | `status`, 스냅샷 4값, `row_version` | P0 |
| 발송함 | `outbox` | `outbox` | **UNIQUE(`draft_id`)** | P0 |
| 기록 | `records` | `records` | 추가만 | P0 |
| 처리 상태 | `runs`, `run_pass` | `runs` | 서버 재시작 시 `running` → `error` 정리 | P0 |
| 선호(Personal) | 아직 저장 없음 (#20) | `preferences` | `version`, `profile_version` | P1 (#20 머지 후) |
| 차용·상환 | 스키마만 (`loan.py`) | `loans`, `repayments` | `terms_version`, `repayment_version` | P1 |
| 진행 이벤트(SSE) | `events` | 저장 안 함 | 화면용, 재시작 시 사라져도 됨 | — |
| 그래프 체크포인트 | 없음 | `langgraph-checkpoint-postgres` | 나중에 | P2 |

## 3. PM이 요구한 보장과 방법

| 보장 | 방법 | 확인할 테스트 |
|---|---|---|
| 재시작해도 같은 공지를 두 번 처리 안 함 | `notice_dedup` UNIQUE. 넣을 때 충돌하면 기존 `case_id` 반환 | 서버 재시작 후 같은 공지 재전송 → 같은 case, 요청서 추가 0 |
| 옛 버전 요청서는 승인 불가 | 지금처럼 승인 직전 스냅샷 재계산 비교(S03). 비교 대상 값을 DB에서 읽음 | 정정 공지 → 재시작 → 옛 요청서 승인 → 409 stale |
| 동시에 승인해도 발송 1건 | 한 트랜잭션에서 `SELECT … FOR UPDATE`로 요청서 행 잠금 + `outbox(draft_id)` UNIQUE | 승인 2개 동시 요청 → 발송함 1건, 둘 다 같은 결과 |
| 처리 중이면 승인 대기 | `runs`에 `running` 있으면 409 busy (지금과 같음) | 기존 테스트 유지 |
| 세션 격리 | 모든 테이블에 `session_id`, 모든 조회에 조건 | B 세션이 A 사건 조회 → 404 (기존 테스트를 DB로 재실행) |

## 4. 방식

1. `Store` 인터페이스를 정한다: 지금 `InMemoryStore`가 하는 일을 메서드로 묶는다
   (`get_draft`, `save_draft`, `add_outbox`, `claim_notice` …). 메모리 구현은 그대로 남겨 테스트·키 없는 시연에 쓴다.
2. `PgStore`를 같은 인터페이스로 만든다. 행은 JSON(jsonb) + 조회·제약에 필요한 컬럼만.
3. `DATABASE_URL`이 있으면 `PgStore`, 없으면 메모리. 배포 환경 변수 하나로 바꾼다.
4. 기존 테스트 전체를 두 저장소로 각각 돌린다(Postgres는 CI에서 서비스 컨테이너).

## 5. 공수

| 묶음 | 내용 | 예상 |
|---|---|---|
| ① 인터페이스 정리 | 직접 접근 52곳을 메서드로, "고친 뒤 저장" 7곳 | 0.5일 |
| ② PgStore + 스키마 | 테이블 9개, 트랜잭션·잠금, 재시작 정리 | 1일 |
| ③ 보장 테스트 | 재시작 중복·옛 버전·동시 승인·격리, CI Postgres | 0.5일 |
| ④ 배포 연결 | 관리형 Postgres, `DATABASE_URL`, 점검 스크립트 | 0.25일 |
| ⑤ Personal·차용 | #20 머지 후 선호·차용 테이블 | 0.5일 (#20 이후) |

**P0(①~④) 합계 약 2.25일.** #25(그래프)가 먼저 머지돼야 ①을 한 번에 할 수 있다.

## 6. 내일(12/18)까지 되는 것 · 제안

- 12/18 게이트까지 P0 전체는 **어렵다**. ①은 내일 끝낼 수 있다.
- 제안 A (권장): 12/18 게이트는 메모리 저장소로 통과, ①을 12/18, ②③을 12/19 S17까지, ④를 12/20 동결 전.
  ⑤는 동결 이후로 미루고 시연에서는 "저장 안 됨"으로 표시.
- 제안 B: 동결까지 메모리 저장소 유지, "재시작하면 초기화"를 시연 안내에 명시. DB는 제출 후.
- 어느 쪽이든 **동시 승인 1건 보장은 지금도 메모리 + 잠금으로 지켜진다** (서버 1개 기준).

## 7. 정해 줘야 할 것 (PM)

1. 제안 A / B 중 어느 쪽인지
2. Postgres를 어디에 둘지 (배포 플랫폼과 같이 정함. 무료 플랜은 기간·용량 제한이 있어 확인 필요)
3. 시연용 데이터가 재시작 후에도 남아야 하는지, 아니면 매번 fixture로 다시 시작해도 되는지
