# 백엔드 API (화면 연결용)

담당: 테크 리드. 데이터 모양은 [`docs/schemas/`](schemas/) (필드 snake_case, 돈은 원, 날짜 `YYYY-MM-DD`).
지금 판단은 **LangGraph 공지 그래프**(`app/graph/notice_graph.py`)입니다. `OPENAI_API_KEY`가 있으면 공지 종류를 AI가 읽고(구조화 출력, 근거 문장이 원문에 없으면 버림), 없거나 실패하면 단어 규칙으로 읽습니다(처리 기록에 어느 쪽인지 남김). 판정·금액·경로는 코드 규칙입니다. 근거 조항은 경로마다 검색기(`app/rag`)로 찾고 인용 검증(`app/verify/citations.py`)을 통과한 것만 요청서에 붙입니다(`app/graph/evidence.py`). 어느 경로에도 근거가 없으면 HOLD(`citation_not_verified`). 요청서는 키가 있으면 요청서 작성 AI, 없으면 같은 검사를 거치는 규칙 문장(`app/graph/drafting.py`)입니다. 저장은 **메모리**라 서버를 다시 켜면 사라집니다. 주소와 응답 모양은 근거 검색·DB를 붙여도 그대로입니다.

## 로컬 실행

```bash
cd backend
FIXTURES_DIR=$PWD/tests/fixtures ALLOW_INCOMPLETE_APPROVAL=true uv run uvicorn app.main:app --reload
```

- `FIXTURES_DIR`: 이용권 JSON 폴더 (안 주면 `data/fixtures/`). 위 예는 사용자 A 예제
- `ALLOW_INCOMPLETE_APPROVAL=true`: 근거 인용이 없는 요청서도 승인 허용. **가짜 파이프라인으로 화면 만들 때만** 켭니다 (기본 false → 409 `incomplete`)
- API 문서: http://localhost:8000/docs

## 세션 (먼저 한 번)

모든 `/api/*`는 **게스트 세션 쿠키**가 있어야 합니다. 없거나 만료면 **401**. (`/health`, `POST /api/session`만 예외)

```
POST   /api/session  → 201 {"created": true,  "expires_in_s": 86400}  새 세션 (예제 이용권으로 시작)
                     → 200 {"created": false, ...}                    쿠키가 살아 있으면 이어 씀
DELETE /api/session  → 204  내 세션 데이터 삭제 + 쿠키 삭제
DELETE /api/account  → 200  로그인한 계정·연결된 모든 데이터 삭제 + 쿠키 삭제 (되돌릴 수 없음, 게스트는 401)
```

- 쿠키 `kch_session`은 HttpOnly라 화면 코드에서 읽을 수 없습니다. **모든 fetch에 `credentials: "include"`**, SSE는 `new EventSource(url, { withCredentials: true })`
- 세션마다 데이터가 따로입니다. 다른 세션의 사건·요청서는 **404**로만 보입니다 (존재 자체를 숨김)
- 마지막 사용 후 24시간(`SESSION_TTL_S`)이 지나면 삭제. 만들고 한 번도 안 쓴 세션은 10분(`SESSION_FRESH_TTL_S`)
- 쿠키는 브라우저를 닫을 때까지 유지(Max-Age 없음). 서버에서 만료되면 401 → 화면이 POST를 다시 부른다
- 500개(`MAX_SESSIONS`)가 차면 **새 세션을 거절**(503, `Retry-After`). 쓰고 있는 세션은 밀어내지 않는다
- 같은 IP에서 10분에 10개(`SESSION_CREATE_LIMIT`/`_WINDOW_S`)를 넘게 만들면 429. 쿠키가 살아 있는 재호출은 세지 않음
- 프록시 뒤 배포면 `TRUSTED_PROXY_HOPS`(앞단 프록시 수, 보통 1)와 `TRUSTED_PROXY_CIDRS`(믿는 프록시 대역)를 **함께** 설정
  (홉만 넣으면 시작 실패). 접속한 쪽이 그 대역일 때만 X-Forwarded-For를 보고, 오른쪽부터 믿는 대역 주소를 건너뛴
  첫 주소를 IP로 씀 → 홉을 크게 잡거나 앱에 직접 접속해도 위조 헤더로 429를 피할 수 없음. 직접 노출이면 0 유지
- 배포 체크: 앱 포트를 외부에 직접 열지 않기, 플랫폼 프록시 대역 확인 — 배포 PR에서 실측
- 용량 정책: 한 IP의 생성 제한은 여러 IP를 쓰는 공격까지 막지 못한다. 그 경우에도 **기존 사용자는 밀려나지 않고**
  새 사용자만 503. 데모 규모(동시 수십 명)에 맞춘 선택이며, 실서비스는 로그인·CAPTCHA·Postgres 저장이 필요
- 세션을 지우거나 만료되면 진행 중인 처리와 SSE도 멈춘다
- 서버를 다시 켜면 세션도 사라집니다 (재시작 복원은 Postgres 단계)
- 배포(https): `SESSION_COOKIE_SECURE=true`. 화면과 API 도메인이 다른 사이트면 `SESSION_COOKIE_SAMESITE=none`도 함께, `CORS_ORIGINS`에 화면 주소

## 흐름

```
POST /api/session            → 201 (쿠키)
POST /api/notices            → 202 { notice_id, case_id, case_url, stream_url }
GET  /api/cases/{id}/stream  → SSE 진행 단계 … case.done
GET  /api/cases/{id}         → 200 Case   (처리 중이면 202 {"status":"running"})
GET  /api/cases/{id}/drafts  → Draft[]
POST /api/drafts/{id}/approve | reject     PUT /api/drafts/{id} {"body"}
POST /api/drafts/{id}/info {"items": [{"label", "value"}]}   ← 필수 빈칸 채우기
GET  /api/outbox · /api/records?case_id= · /api/passes
```

## 공지 보내기

`POST /api/notices`

```json
{ "pass_id": "pass-a", "body": "12월 15일부로 운영을 종료합니다.", "channel": "group_chat" }
```

정정 공지는 `"corrects_notice_id": "<원래 notice_id>"`를 붙입니다. 지점은 `branch_text`로, 없으면 본문 속 "OO점"으로 비교해 내 지점이 아니면 SILENT(`other_branch`)입니다.

**소식 출처 신뢰도**: `"source_trust": "official" | "sms" | "community"` (기본 `official` — 기존 요청과 호환). 공식 근거 없이 `community`(커뮤니티 글)만 있으면 요청서를 만들지 않고 HOLD(`missing_notice_source`)로 보류합니다. 같은 내용의 공식 공지가 나중에 오면 그때 정상 판단합니다.

**관련 공지**(종료·승계 공지, 또는 정정 공지)가 처리되면 그 이용권의 대기 중 요청서는 무효(`invalidated`)가 되고, 새 사건의 `supersedes_case_id`에 옛 사건이 들어갑니다 (S03). 가격 안내·휴업·소문은 기존 요청서를 건드리지 않습니다.
공지가 거의 동시에 여러 건 와도 **나중에 접수된 관련 공지가 기준**입니다. 먼저 접수됐는데 늦게 끝난 공지는 요청서를 만들지 않고 SILENT(`newer_notice_exists`)로 끝납니다.

## 진행 단계 (SSE)

`GET /api/cases/{case_id}/stream` — `event:` 이름과 `data:` [`ProgressEvent`](schemas/ProgressEvent.schema.json)

`event.received → precheck.done → contract.read → rules.search → verify.done → draft.ready → case.done`

- 사전 확인에서 멈추면 `precheck.done` 다음 바로 `case.done`, 분류에서 멈추면 중간 단계가 빠집니다
- 요청서 작성기가 검사·재작성 한도까지 통과하지 못하면 요청서 없이 `HOLD` `execution_failed` (승인·발송 불가, S01-V06)
- `case.done`의 `detail` = 판정(`ACTION`/`SILENT`/`HOLD`). 받으면 `GET /api/cases/{id}`로 사건을 불러옵니다
- `case.error`: 실패. `detail`에 안내 문구. 다시 시도 버튼
- 늦게 연결해도 지나간 단계부터 다시 보냅니다. **끊기면** `GET /api/cases/{id}`를 2초마다 → 200이면 멈춤 (202 처리 중, 500 실패)
- 300초 안에 끝나지 않으면 `case.error`(같은 `ProgressEvent` 모양, `detail` = 시간 초과)를 보내고 닫습니다

## 승인 · 거절 · 본문 수정

| 요청 | 성공 | 실패 |
|---|---|---|
| `POST /api/drafts/{id}/approve` (보내는 값 없음) | 200 Draft `status: "mock_sent"`. 다시 눌러도 200 같은 결과, 모의 발송함 1건 | 409 `stale`, `rejected`, `busy`, `incomplete`, `approval_expired` |
| `POST /api/drafts/{id}/reverify` (보내는 값 없음) | 201 **새** Draft (`pending_approval`, 새 `draft_id`·`verified_at`). 옛 것은 `superseded`. 자동 승인은 하지 않음 | 409 `approval_not_expired`(`expires_at`), `stale`, `incomplete`, `rejected`, `already_sent`, `busy` |
| `POST /api/drafts/{id}/reject` | 200 Draft `status: "rejected"` | 409 `already_sent`, 409 `stale` |
| `PUT /api/drafts/{id}` `{"body": "…"}` | 201 **새** Draft (`origin: "user_edit"`, `supersedes_draft_id`). 옛 것은 `superseded`. 빈칸(`missing_info`)은 그대로 남음 | 422 `banned_words`(`words`), 422 `invalid_body`, 409 `not_editable`, `stale`, `busy` |
| `POST /api/drafts/{id}/info` `{"items": [{"label": "카드 승인번호", "value": "12345678"}]}` | 201 **새** Draft. 채운 빈칸은 `missing_info`에서 빠지고 `provided_info`에 들어감. 옛 것은 `superseded` | 422 `invalid_info`(`errors: [{label, reason}]`, 하나라도 틀리면 아무것도 안 바뀜), 409 `not_editable`, `stale`, `busy` |

실패 본문: `{ "error": "<코드>", "draft": {…지금 상태}, "new_case_id": …, "new_draft_id": … }`

- **`stale`**: 다시 확인해 보니 공지·계약·결제·이용 기록·확인된 목표·사건 판단 중 하나가 바뀌어 무효. `new_case_id`(정정 사건)나 `new_draft_id`(고친 요청서)를 다시 불러옵니다. 둘 다 `null`이면(예: 목표나 결제·이용 기록만 바뀜) 사건 목록을 새로 고치고 안내를 보여 줍니다
  - `reverify_issues`: 바뀐 것을 화면 문구로 줍니다. 예: `["확인된 목표가 바뀌었어요"]`. 이미 바뀐 새 버전이 있어서 무효면 `[]`일 수 있습니다
  - 한 사건의 요청서가 모두 무효이고 이어받은 사건이 없으면, 같은 공지를 다시 보낼 때 중복으로 보지 않고 지금 목표·기록으로 새 사건과 요청서를 만듭니다. 한 건이라도 보냈거나 거절했으면 그대로 중복입니다
- **`approval_expired`**: 마지막 검증(`verified_at`)부터 24시간이 지남. `expires_at`·`server_time_utc`(UTC, `Z`), `ttl_seconds`, `recover_url`(`/api/drafts/{id}/reverify`)을 줍니다. 요청서는 `pending_approval` 그대로이고 발송은 0건입니다. 화면은 만료 안내와 재검증 버튼을 보여 주고, 재검증이 201이면 **새 `draft_id`로** 다시 승인받습니다
  - 만료 시각은 Draft의 `verified_at` + 24시간입니다(`verified_at`이 `null`이면 `created_at`). 본문 수정·빈칸 채우기로 새 Draft가 생겨도 `verified_at`은 그대로라 유효기간이 늘지 않습니다. 만료 뒤에도 빈칸을 채우고 고칠 수는 있습니다
  - 이용권 목표(`PUT /api/passes/{id}/preference`의 `goal`)를 바꾸면 그 이용권의 대기 중 요청서는 바로 `invalidated`가 됩니다. 알림 날짜·말투·조용한 시간만 바꾸거나 같은 목표를 다시 저장하면 그대로입니다
- **`busy`**: 같은 이용권의 새 공지를 처리하는 중. 그 사건의 SSE가 `case.done`이 되거나 `retry_after_s`(2초) 뒤 다시 시도합니다. 처리 결과에 따라 이 요청서가 `stale`이 될 수 있습니다
- **`incomplete`**: 근거 인용이 없거나, 승인 직전 원문 대조를 통과하지 못했거나(`citation_issues`), 승인을 막는 빈칸(`missing_info`)이 남았거나, 채운 값이 다시 검사에서 틀림(`info_issues`). `missing_info`를 화면에 보여 줍니다
- **빈칸 세 가지** (나누기는 서버 `app/approval/info.py`, AI가 아님):
  - `missing_info` 필수 정보: 승인을 막음. 입력칸을 보여 주고 `POST /info`로 채움 (본문 수정으로는 안 풀림)
  - `missing_info` 중 근거 부족("근거 조항 …"): 승인을 막음. 입력으로 못 채움, 입력칸 없이 안내만
  - `optional_info` 선택: 승인을 막지 않음. "없어도 보낼 수 있어요"로 표시만
  - `provided_info` 채운 값 `[{label, value}]`: 요청서와 함께 보여 줌. 승인 때 다시 검사
- 401(세션 없음·만료), 404(없는 ID 또는 다른 세션), 입력 모양 오류 422는 위 `{error, draft}` 모양이 아니라 FastAPI 기본 `{"detail": ...}` 모양입니다
- 버튼은 누른 직후 비활성화해 주세요 (서버도 중복을 막지만 화면이 깔끔해집니다)
- 본문 검사는 `backend/app/verify/wording.py` (= `frontend/lib/copy.ts`의 금지어). 인용·증빙은 고칠 수 없고 그대로 옮겨집니다

## 경로 규칙 (가짜 파이프라인에도 적용)

- 카드사: 카드 할부이고 남은 할부가 있을 때만. 아니면 `excluded_routes`에 이유
- 센터: 항상
- 보증기관: `prepayment_guarantee`가 `verified`/`stated`면 포함, `not_stated`면 제외 + `checklist`에 "센터에 가입 여부 묻기", `unknown`이면 `checklist`에 "계약서에서 확인"
- 승계 공지면 승계 업체 경로 추가. 이미 해결·신청한 경로는 제외

## 사업자 상태 조회 (국세청 · 가짜 명부)

- 공지 그래프: 종료 공지에 사업자번호(`business.biz_reg_no`)가 있으면 상태를 조회합니다. 종료일이 지났는데 아직 정상 영업이거나, 휴업이거나, 조회 실패·없는 번호면 HOLD(`status_conflict` · `execution_failed` · `impact_unknown`). 종료일 전 정상 영업·폐업 일치는 공지 판단 그대로 요청서를 만듭니다. 사업자번호가 없으면 기존 흐름 그대로입니다
- `POST /api/bizstatus/scan` `{"as_of": "YYYY-MM-DD", "pass_id": "…"}` (둘 다 선택)
  - 공지 없이 조회만으로 **잠수 폐업 → ACTION**(`status_closed_no_notice`, 알림 N20) · **휴업 → HOLD**(`impact_unknown`) · 조회 실패 → HOLD(`execution_failed`) · 정상 영업 → SILENT(사건 없음)
  - 응답 `{"as_of", "checked", "created", "results": [{pass_id, biz_reg_no, status, decision, reason, message, case_id, created}]}`
  - 같은 이용권·같은 조회 결과는 다시 사건을 만들지 않습니다(`created: false`, 같은 `case_id`)

## 선결제 기한 점검

- `POST /api/passes/prepay-deadlines` `{"as_of": "2026-12-22T09:00:00+09:00", "replay_id": null}`
  - ① 카드 할부 다음 청구일: D-3 · D-0 (`prepay_deadline` 이벤트). 기본 D-3·D-0, 이용권 선호가 있으면 그 설정
  - ② 요청서 발송 후 7일 미답변 재확인: 모의 발송함 또는 `POST /api/drafts/{id}/sent`(‘보냈어요’) 뒤 7일 (`prepay_followup` 이벤트). 해결 기록·정정·거절은 제외
  - 응답 `{"as_of", "count", "events": [EventEnvelope…]}`. 같은 키는 다시 만들지 않음
- `GET /api/passes/prepay-deadlines` → `{"seen": [키…]}`
- `POST /api/drafts/{id}/sent` `{"sent_at": "…"}` (선택) → `{"draft_id", "sent_at", "recorded": true}`. 거절·무효 요청서는 409

## 알림 발송 정책 (조용한 시간 · 하루 1번)

- `GET /api/notifications/settings` · `PUT /api/notifications/settings` `{"quiet_hours": {"enabled": true, "start": "21:00", "end": "09:00"}, "daily_notification_limit": 1}`
  - 기본 조용한 시간 21:00~09:00(KST), 일반 알림 하루 1회. `PersonalProfile.quiet_hours` · `Preference.quiet_hours` · `PersonalProfile.daily_notification_limit` 스키마도 있음
- `POST /api/notifications/dispatch` `{"at": "…", "commit": true}` (둘 다 선택)
  - 위험 알림(운영 종료·잠수 폐업, 코드 `N20`)은 조용한 시간과 일일 한도를 건너뛰고 바로 발송(`risk_exempt`)
  - 일반 알림은 조용한 시간이면 다음 09:00으로(`quiet_hours`), 오늘 한도를 채웠으면 다음 날로(`daily_limit`) 미룸. `commit: true`면 오늘 보낸 일반 알림 수를 기록
  - 응답 `{"at", "quiet_hours", "daily_notification_limit", "sent_general_today", "delivered": […], "held": [{…, "defer_until"}]}`

## H9 환불 예정일 경과 확인 (`H9` · S17 · 알림 N28)

"약속한 날이 지났어요. 계좌를 보지 않아요 · 미확인 ≠ 받지 못함 · 앱 안에서 여쭤봐요: 받으셨나요?"

- `PUT /api/cases/{case_id}/refund-plan` `{"expected_refund_on": "2026-12-25", "route": "business"}` (route 선택)
  - 발송·진행 중인(요청서 경로가 있는) 선결제 사건에 환불 예정일을 기록합니다. `GET`으로 조회, 기록 전이면 404
  - 요청서 경로가 없는 사건(SILENT) → 409 `not_refund_case`, 이미 해결된 이용권 → 409 `already_resolved`, 이미 응답한 사건 → 409 `already_answered`
  - 예정일을 바꾸면 지난 확인은 지우고 새 예정일로 다시 점검합니다(새 키)
- `POST /api/passes/refund-checks` `{"as_of": "2026-12-26T09:00:00+09:00", "replay_id": null}` (둘 다 선택)
  - `as_of`(KST 날짜)가 예정일을 **지났는데**(예정일 당일은 아님) 입금 확인 기록(`ResolutionKind.REFUND_RECEIVED`)이 없으면 `prepay_refund_check` 이벤트(EventEnvelope) 1건을 만듭니다. 같은 이용권·사건·예정일·계약 버전 키는 다시 만들지 않음
  - 응답 `{"as_of", "count", "events": [EventEnvelope…]}` · `GET /api/passes/refund-checks` → `{"seen": [키…]}`
  - 알림함(`GET /api/notifications`)에 코드 `N28` "환불 예정일이 지났어요" (`kind: "confirm"`, `target.type: "refund"`)로 보입니다. 응답하면 알림함에서 빠집니다
- `POST /api/cases/{case_id}/refund-check` `{"response": "received" | "not_received", "at": "…"(선택)}`
  - 예정일 경과 확인 전이면 409 `not_due`, 예정일 기록이 없으면 409 `no_refund_plan`
  - `received`(받았어요) → 이용권에 `refund_received` 해결 기록(`settles_all: true`) · `status: "received"` → **해결 완료, 이후 SILENT** (이후 공지는 `already_resolved`, 확인 요청·알림 없음). 두 번 눌러도 같은 결과
  - `not_received`(아직 못 받았어요) → `status: "not_received"` + `next_steps`(A12: 가게에 다시 요청 → 카드사 할부 항변 → 1372 소비자상담센터). 나중에 실제로 받으면 `received`로 바꿀 수 있음
  - 응답 `{"case_id", "pass_id", "expected_refund_on", "response", "status": "resolved"|"follow_up", "silent_after", "next_steps", "responded_at"}`

## 거절한 추천 7일 쿨다운 (`S.memory`)

"거절한 추천 · 같은 조건이면 다시 권하지 않기 · 7일"

- 요청서 거절 `POST /api/drafts/{draft_id}/reject` `{"at": "…"(선택)}` → 거절한 사건의 **공지 종류**(`closure` · `transfer` · `suspension`)를 조건으로 쿨다운을 기록합니다(`source: "draft_reject"`). `at`을 비우면 지금
- 추천 거절 `POST /api/passes/{pass_id}/declines` `{"condition": "closure" | "transfer" | "suspension" | "*", "route": "business"(선택), "at": "…"(선택)}` · `GET /api/passes/{pass_id}/declines`
  - 응답 `RecommendationDecline` `{"pass_id", "condition", "route", "source", "declined_at", "declined_until"}`. `declined_until = declined_at + 7일`
  - `condition: "*"`는 모든 조건을 막음. 같은 이용권의 다른 조건(새로운 위험)은 막지 않음
- 쿨다운 중 같은 이용권·같은 조건의 공지가 오면 요청서·알림을 만들지 않고 SILENT(`recommend_declined`, "거절한 추천이라 같은 조건은 OO까지 다시 권하지 않아요"). `declined_until`이 지나면 다시 `ACTION`으로 요청서를 만듭니다
- 판단 기준 시각은 `app.state.status_as_of`(시험·재생용 날짜)가 있으면 그 날 끝, 없으면 지금(KST)
## Wave 1 — 계정·이용권 등록·Personal (기반)

### 계정·로그인 (06)

| 요청 | 성공 | 설명 |
|---|---|---|
| `GET /api/auth/google/login` | 302 | OAuth 동의 화면(Google 키가 없으면 로컬 stub)으로 보낸다. `state`는 HttpOnly `kch_oauth_state` 쿠키(10분) |
| `GET /api/auth/google/callback` | 302 + `kch_session` 쿠키 | `state` 확인 → 코드 교환 → 계정 연결. 게스트 데이터를 계정 기준 세션으로 승계하고 `/api/me`(또는 `AUTH_SUCCESS_REDIRECT`)로 보낸다. `state` 불일치 400 `invalid_state`, provider 오류 502 `oauth_failed` |
| `POST /api/auth/logout` | 200 `{"logged_out": true}` | 쿠키를 끊는다. 로그인 사용자의 데이터는 계정에 남아 다음 로그인에서 이어진다. 게스트 세션은 삭제 |
| `GET /api/me` | 200 | `{"authenticated", "user": {user_id,email,name,provider,created_at}|null, "user_id", "email", "name"}`. 게스트도 세션 쿠키가 있으면 200(authenticated=false), 쿠키가 없으면 401 |
| `DELETE /api/account` | 200 `{"deleted": true, "user_id", "sessions", "oauth_accounts", "revoke_attempted", "tokens_revoked"}` | 로그인한 본인 계정과 연결된 모든 데이터를 실제로 삭제한다(되돌릴 수 없음). 저장된 Google 연결 토큰은 권한 철회(`revoke`)를 먼저 시도하고 성공 여부와 무관하게 본인 소유 세션 전체(`sessions` ON DELETE CASCADE: 이용권·공지·사건·요청서·발송함·기록·문서·기억·연결 토큰)·로그인 토큰 전부·`oauth_accounts`·`users`를 지운 뒤 쿠키를 지운다. 게스트(미로그인)는 401 `login_required` → `DELETE /api/session`을 쓴다. 다른 사용자의 데이터는 건드리지 않는다. 메모리·Postgres 같은 규칙 |

- 미로그인 게스트 쿠키(`kch_session`) 흐름은 기존과 100% 같다
- `users`·`oauth_accounts`·`sessions.user_id`는 `DATABASE_URL`이 있으면 Postgres에 남는다. 같은 OAuth 신원은 같은 `user_id`·같은 기준 세션으로 이어진다
- 다른 사용자의 세션으로 로그인해도 데이터를 섞지 않는다(새 세션 배정)

### 이용권 등록·수정·사용량 (05)

| 요청 | 성공 | 실패 |
| `POST /api/passes` | 201 `Pass` | 409 `pass_exists`, 422(입력 검증) |
| `GET /api/passes/{pass_id}` | 200 `Pass` | 404 `not_found` |
| `PATCH /api/passes/{pass_id}` `{"expected_version": 1, "contract": {…}, "payment": {…}, "business": {…}, "usage": {…}}` | 200 `Pass` (`contract.version` +1) | 409 `stale`(`current_version`, `latest`), 422 `invalid_pass`, 404 |
| `POST /api/passes/{pass_id}/usage` `{"delta": 1}` · `{"sessions": 1}` · `{"used_sessions": 9}` (빈 본문 = 1회) | 200 `Pass` | 422 `invalid_usage`(0 미만·총 횟수 초과·모르는 사용 횟수에 증가 기록), 409 `stale`(`expected_version`을 보냈을 때) |

- `POST /api/passes` 본문은 중첩(`member`·`business`·`contract`·`payment`·`usage`) 또는 납작한 폼 필드(`business_name`, `product_name`, `total_sessions`, `payment_method` …)를 받는다. `pass_id`·`member`·`usage`를 비우면 서버가 만든다(사용 횟수 기본 0)
- `PATCH`는 보낸 키만 깊게 합친다. `expected_version`은 필수이며 지금 `contract.version`과 다르면 409 `stale`(데이터는 바뀌지 않음). 성공하면 `contract.version`이 +1
- 사용량 기록은 `contract.version`을 올리지 않는다(PR #49 선결제 기한 중복 키 `c{contract.version}` 보호)

#### 문서 인식 intake (OCR 보완 2026-12-22)

| `POST /api/passes/intake/uploads` (multipart `file`, 선택 `consent_external`) | 201 `{intake_id, status:"draft", filename, content_type, size_bytes, parser, draft, extracted, missing_fields, warnings, quality, quality_warnings, pages, page_count, page_source, clauses, field_evidence, field_meta, source_text_masked, privacy, ocr_status, ocr_engine, ocr_measured, ocr, edits, revisions, created_at}` | 400 `empty_file`, 413 `file_too_large`, 415 `unsupported_file_type`, 428 `external_ocr_consent_required`, 429 `ocr_budget_exceeded` |
| `POST /api/passes/intake/{intake_id}/confirm` (본문 선택) | 201 `Pass` (이미 확정한 초안은 200 같은 `Pass`). 고친 필드는 `edits`/`revisions`에 기록 | 404, 422 `missing_fields`(`errors`) |
| `GET /api/ocr/capability` | OCR 엔진 능력 보고서 (`parser`, `external`, `vision.status:"unverified"`, `paddleocr.installed`·`license`, `privacy`) — 실제 호출 없이 검증됨을 참으로 두지 않는다 | — |
| `GET /api/ocr/usage` | 이 세션의 OCR 호출 한도·사용량 | — |
| `GET /api/passes/{pass_id}/ocr-record` | `{has_record, ocr:{status, engine, measured, verified}, quality, page_count, pages[{page,text,width,height,lines[{text,bbox,confidence}]}], clauses[{…, bbox}], field_evidence, field_meta, edits, revisions, source_text_masked}` | 404 |
| `GET /api/passes/{pass_id}/clauses` · `/clauses/verify` | 저장한 쪽·조항(+bbox)·원문 일치 검증 | 404 |

- 업로드: JPG/JPEG/PNG/WEBP/PDF, 기본 10MB(`MAX_UPLOAD_BYTES`). 확장자·MIME·크기를 모두 검증하고 원본 파일은 저장하지 않는다
- `passes/ocr.py`의 `DocumentParser`를 갈아 끼울 수 있다. `OCR_ENGINE=auto|openai_vision|paddleocr|rule`. `auto`는 키가 있으면 Vision(`OPENAI_VISION_MODEL`), 없으면 설치된 PaddleOCR, 그래도 없으면 규칙 stub(`parser:"rule"`)
- **정직한 상태**: `ocr_status`는 `recognized`(실제 OCR/Vision 성공, `ocr_measured=true`) · `text_layer`(PDF 글자층, OCR 아님) · `stub_text` · `ocr_pending`(사진인데 실제 OCR 미실행) · `unavailable`(엔진 미설치) · `failed`. 규칙 stub은 사진을 읽은 척하지 않고 필드를 비운다
- **촬영 이미지**: EXIF 방향 보정·긴 변 리사이즈(기본 2000px)·흐림 점수(라플라시안 분산)·잘림 의심을 `quality`에 남기고 재촬영 권장 시 경고를 붙인다
- **좌표**: 쪽 `width/height`와 `lines[].bbox`, 조항 `bbox`, 필드 `field_evidence{page,char_start,char_end,bbox,confidence}`. 좌표가 없으면 null (지어내지 않음)
- **불확실 표시**: `field_meta[path] = {present, uncertain, reason, confidence, source, page, bbox}` — `missing` · `low_confidence`(<0.75) · `unverified_not_ocr`(규칙/텍스트층) · `not_located_in_source`
- **외부 전송 동의 게이트**: 외부 Vision 파서는 `consent_external=true`가 없으면 호출·비용 차감 없이 428. 마스킹된 원문·필드만 저장(주민번호·전화·계좌·카드·이메일, 전각/비분리 하이픈 포함)
- confirm 본문으로 추출 초안을 고쳐 보낼 수 있다: `{"contract": {"price": 1200000}, "payment": {…}, "draft": {…}}`. 고친 이력은 `GET /api/passes/{id}/ocr-record`의 `edits`에 남는다 (`via: intake_confirm|pass_patch`)

### Personal 프로필·기억·선호 (02a)

- `GET /api/personal/profile` → `PersonalProfile` 모양(`owner_id`, `profile_version`, `display_name`, `default_tone`, `quiet_hours`, `daily_notification_limit`, `preferences`, `updated_at`). 아직 저장 전이면 `profile_version: 0`과 기본값(조용한 시간 21:00~09:00, 일일 한도 1)
- `PATCH /api/personal/profile` `{"display_name"|"name", "default_tone", "quiet_hours": {"enabled", "start", "end"}, "daily_notification_limit", "expected_version"}` → 200. `expected_version`이 다르면 409 `stale`(`current_version`, `latest`), 이름 422 `invalid_name`, 조용한 시간 422 `invalid_quiet_hours`, 한도 422 `invalid_daily_limit`
- 이름은 기존 `/api/profile`의 `display_name`과 같은 값으로 맞춰진다. 조용한 시간은 자정을 넘는 구간(예: 21:00~09:00)을 지원하고 `start == end`는 422
- `GET /api/memories?scope=&pass_id=&confirmed=&usable=&tier=&kind=` → 목록. 각 항목에 `active_for_judgment`(확인 완료 여부)가 붙는다
- `POST /api/memories` `{"scope": "global"|"pass", "pass_id"(scope=pass), "tier"?("M1"|"M2"), "kind", "content", "confirmed"? / "confirmed_at"?}` → 201 `Memory`. `confirmed_at`이 없으면 목록에는 보이지만 판단(`active_memories`)에는 넘기지 않는다. scope=pass는 그 이용권이 있어야 한다(없으면 404)
- `PATCH /api/memories/{id}` 부분 수정. `{"confirmed": true}`면 지금 시각으로 `confirmed_at`을 남기고, `{"confirmed": false}`/`{"confirmed_at": null}`이면 미확인으로 되돌린다
- `DELETE /api/memories/{id}` → 204. 지우는 즉시 목록·판단 경로에서 빠진다
- `GET /api/passes/{pass_id}/preference` → 저장된 `Preference` 모양. 없으면 `version: 0` 기본값
- `PUT /api/passes/{pass_id}/preference` `{"reminder_enabled", "reminder_days": 0|3, "quiet_hours", "tone", "goal", "expected_version"?}` (또는 `{"reminder": "d3"|"d0"|"off"}` 단축값) → 200 `Preference`
  - 저장 위치는 `docs`의 `kind="pass_pref"`, `doc_id=pass_id` (PR #49 선결제 기한 점검이 읽는 경로). `PersonalProfile.preferences`도 함께 맞춘다
  - `reminder_enabled: true`에는 `reminder_days`(0|3)가 필요하고, 껐을 때는 넣지 않는다(422 `invalid_preference`). `expected_version` 불일치 409 `stale`

### 스키마
- `cd backend && uv run python -m app.schemas.export`로 `docs/schemas/`를 갱신한다 (`PersonalProfile`에 `QuietHours`·`display_name` 추가, `Memory`·`PassCreate`·`PassPatch`·`UsageRecordIn` 추가)

## Wave 2 — 능동 실행 스케줄러 · Deep Agents (02b · 03)

### 내부 tick (스케줄러)

`POST /api/internal/tick` — Render Cron Job·외부 워커가 호출한다. 모든 활성 세션(사용자)에 대해
① 차용 기한 점검(`check_deadlines`) ② 이용권 만료(`PASS_EXPIRY`)·공지(`NOTICE`) 능동 스캔 →
EventEnvelope를 `docs(kind="events")`에 영속 저장 ③ EventKind → Case/Notification 라우터
(`app/notifications/store.py`, `docs(kind="notification")`)를 차례로 돌린다.

| 항목 | 내용 |
|---|---|
| 헤더 | `X-Internal-Tick-Token`(또는 `INTERNAL_TICK_TOKEN`). 서버 `INTERNAL_TICK_TOKEN`이 비어 있으면 헤더 없이 허용, 설정돼 있고 다르면 401 |
| 본문(선택) | `{"as_of": "2026-12-21T09:00:00+09:00", "replay_id": null, "session_ids": null}` (`as_of`는 시간대 포함, 비우면 지금 KST) |
| 성공 응답 | 200 `{"executed": true, "as_of", "replay_id", "sessions", "deadlines_new", "pass_expiry_events", "notice_events", "refund_check_events", "prepay_followup_events", "intake_nudges_new", "events_new", "notifications_new", "details": [{session_id, ...}]}` (Wave 3에서 환불 확인·7일 재확인·등록 초안·주간 브리핑 단계 추가) |
| 중복 실행 방지 | 이미 도는 tick이 있으면 `{"executed": false, "reason": "busy"}`, Postgres advisory lock을 다른 인스턴스가 쥐고 있으면 `{"executed": false, "reason": "locked_elsewhere"}` (200) |
| 멱등성 | 같은 `as_of`를 두 번 돌려도 중복 이벤트·알림 0건. `replay_id`를 주면 재생 이벤트는 실제 점검과 키가 분리된다 |

- 이벤트는 `EventEnvelope` 모양 그대로 `docs(kind="events", doc_id=event_id)`에 남는다.
  새 `EventKind.PASS_EXPIRY`(이용권 유효기간 도래, `AgreementKind.PASS`) 추가 → `docs/schemas/EventEnvelope.schema.json` 갱신
- `PASS_EXPIRY` 알림: 카탈로그 코드 `N09`(D-n, 제목 "우리 사이에 유효기간이 있대." · 본문 "{업체} 이용 기한까지 N일 남았어요.") / 기한 당일 `N10`("오늘이 마지막 날이에요" · "{업체} 이용 기한이 오늘까지예요."). `target: {"type": "pass", "pass_id"}`. 발송 시점은 pass_pref가 확인돼 있으면 그 설정(`reminder_days`·0), 없으면 D-7·D-3·D-0

### 알림함 연동

- `GET /api/notifications`는 기존 사건·차용 파생 항목과 스케줄러·라우터가 저장한 알림(`docs(kind="notification")`)을 합쳐 돌려준다. 같은 `notification_id`(`ntf-{case_id}`)는 파생 항목을 우선해 이중 표시가 없다
- `POST /api/notifications/{notification_id}/read`는 저장된 알림에도 같은 `notif_read` 문서로 읽음을 남긴다

### Deep Agents 메인 · Personal 통합

- `app/agents/main_agent.py`: `create_deep_agent` 메인 + 하위 3역할(`contract_checker` 계약·결제 확인, `rules_researcher` 규정·근거 조사, `request_writer` 요청서 미리보기·증빙). 모든 모델·도구 호출은 `personal_budget` 미들웨어(`ExecutionBudget`)로 상한을 걸고, 도구 허용목록 밖이거나 외부 발송·결제·쓰기 도구(`is_forbidden_tool`)는 도구 목록에서 빼고 호출도 거부한다. 실패·예산 초과는 `HOLD(execution_failed)`로 닫는다
- `app/agents/tools.py`: 읽기 전용 도구 `get_contract`, `get_payments`, `get_usage`, `get_preference`, `get_memories`, `get_profile`, `search_rules`, `read_source`, `draft_request`, `build_evidence_list`. 서버가 확인해 결속한 세션·이용권 값만 읽고, 기억은 확인된 것(`confirmed_at != None`, `active_memories`)만 돌려준다
- Personal 통합(`graph/personal_step.py`, `graph/notice_graph.py`, `loans/service.py`): Wave 1 `PersonalProfile`·확인된 `pass_pref`/차용 선호·확인된 기억만 구조화된 사실로 판단 노드에 전달한다(미확인 기억·미확인 선호 goal은 제외). 모델 키가 없으면 결정형 정책(`personal_policy.py`/`personal_notice.py`)으로 폴백하고, 실행 실패·예산 초과는 `HOLD(execution_failed)`로 승격하며 판단 이유를 기록(`[차용 판단 이유]`, Personal note)에 남긴다
- `OPENAI_API_KEY`·`LANGSMITH_API_KEY`가 있으면 `trace_config` 메타데이터(run_name·tags·pass_id·agreement_id·profile_version·preference_version·memory_count·model)가 붙는다

## Wave 4 — 음성 에이전트 · 외부 데이터 연결 · MCP (07 · 08)

### 07 음성 에이전트

| `POST /api/voice/transcribe` (multipart `file`) | 200 `VoiceTranscription` `{transcript, duration_s, provider, filename, content_type, size_bytes, format, language, warning, vad?}` — 서버 VAD 게이트(`VOICE_VAD_GATE=auto`)가 무음으로 판정하면 stt 호출·한도 차감 없이 `transcript:""` + `vad{checked,speech:false,reason:"no_speech",backend,probability,skipped_stt:true}` | 400 `empty_file`, 413 `file_too_large`, 415 `unsupported_file_type`·`audio_format_mismatch`, 401(세션 없음), 429 `voice_budget_exceeded`, 502 `stt_failed`, 503 `voice_not_configured` |
| `POST /api/voice/briefing` `{scope:"today"\|"week", focus:"full"\|"notifications", voice?, include_audio?, response_format:"json"\|"audio", script?}` | 200 `VoiceBriefingResponse` `{scope, focus, script, provider, audio_content_type, audio_base64, audio_size_bytes, item_count, generated_at, warning}` 또는 `response_format:"audio"`면 원시 오디오(`audio/wav` 또는 `audio/mpeg`, 헤더 `X-Voice-Provider`) | 422 `audio_disabled`·입력 검증, 429 `voice_budget_exceeded`, 502 `tts_failed`, 503 `voice_not_configured` |
| `POST /api/agent/chat` `{message, channel:"text"\|"voice", pass_id?}` | 200 `AgentChatResponse` (`intent:"unknown"`은 답할 수 없는 질문, 도구 호출 없음. `"money"`는 금액 질문, `data.amounts`에 이용권별 두 금액) `{reply, intent, channel, tool_calls, data, pending_confirmation, blocked, llm, budget}` — `llm{used,fallback,reason,model,prompt_tokens,completion_tokens,total_tokens,latency_ms,attempts,traced,repeat_guard,unsafe_claim}` | 404(모르는 `pass_id`), 422 `invalid_message`, 429 `request_budget_exceeded`·`token_budget_exceeded`(+`budget`) |

- 오디오 업로드는 wav·mp3·m4a·webm·ogg만(기본 10MB `VOICE_MAX_UPLOAD_BYTES`). 확장자·MIME·**매직 바이트**를 모두 검증하고 원본 파일은 저장하지 않는다. `duration_s`는 WAV 헤더에서, 나머지는 어림값
- provider: `VOICE_PROVIDER` 정책(`auto` 기본) — 로컬 오픈소스(faster-whisper + MeloTTS 패키지가 둘 다 설치됨) → `OPENAI_API_KEY`가 있으면 `OpenAIVoiceProvider`(STT `/v1/audio/transcriptions`·TTS `/v1/audio/speech`, `VOICE_*` 설정) → 없으면 `StubVoiceProvider`(로컬·테스트 한정). `VOICE_PROVIDER=local`은 로컬만(패키지가 없으면 503 `voice_local_unavailable`), `openai`·`stub`는 명시 선택이다. 학교 키처럼 OpenAI 음성 모델이 404인 키여도 로컬 패키지가 있으면 무료 로컬을 먼저 쓴다. **실패를 성공처럼 보이지 않는다**: OpenAI 호출 실패·빈 응답은 502 `stt_failed` / `tts_failed`(가짜 전사·무음으로 대체하지 않음). 운영(`PRODUCTION_MODE` 또는 `SESSION_COOKIE_SECURE`)에서 키가 없으면 503 `voice_not_configured`. 로컬·테스트 stub 응답은 `provider:"stub"`으로 구분하고 화면이 시험 모드로 안내한다. 인터페이스는 `app/voice/provider.py`의 `STTProvider`/`TTSProvider`. 화면 폴백(프런트): 서버 TTS 실패 → 브라우저 Web Speech(`speechSynthesis`), 서버 STT 502(2회 재시도 뒤)·503 → 브라우저 `SpeechRecognition` → 없으면 글(`docs/voice/VOICE_6_SETUP.md`)
- 음성 인식·브리핑(TTS)은 세션마다 한 시간 창에 `VOICE_MAX_REQUESTS_PER_HOUR`(기본 60)번까지. 넘으면 429 `voice_budget_exceeded`(`budget:{requests_used, requests_limit}`). 글 대본만 받는 `include_audio:false` 브리핑은 한도에 넣지 않는다
- 브리핑 대본은 모델 없이 결정적으로 만든다: 알림함(사건·차용 파생 + 저장 알림), 이용권 만료(D-0 / 7일), 차용 상환일, 대기 중 요청서 수를 말로 읽기 좋은 문장으로 잇는다. `script`를 보내면 그 문장을 TTS로 읽는다. TTS 스텁은 짧은 무음 WAV(`audio/wav`)
- `/api/agent/chat`: 규칙 기반 의도 파악 → **읽기 도구**(`passes`·`cases`·`notifications`·`loans`·`goals`·`refunds`, 기존 저장소 메서드)만 호출하고 `tool_calls`·`data`에 기록. `VOICE_LLM_ENABLED=auto`(기본)로 켜지고 `OPENAI_API_KEY`가 있으면 이 읽기 전용 자료(이용권·환불·차용·알림·공지 사건·맡긴 일)와 최근 3턴 history로 GPT-6 Luna가 `reply` 문장을 만들고 `llm.used=true`가 남는다. 규칙 응답·실패·타임아웃·429·예산 초과·같은 답 반복·실행 주장(`unsafe_claim`)이면 자동으로 규칙 `reply` 폴백(`llm.fallback=true`). 차단·확인 카드·브리핑 의도는 Luna를 부르지 않는다(`llm.reason="guarded_intent"|"briefing_script"`)
  - 실행·변경 요청(등록·추가·기록·수정·승인·거절·취소·삭제 등)은 **실행하지 않고** `pending_confirmation` 카드(`confirmation_id`, `action`, `summary`, `details`, `requires_confirmation:true`, `status:"pending"`, `expires_at`=기본 10분)만 만든다. 카드는 `docs(kind="pending_confirmation")`에 저장
  - 외부 발송(메일·문자·전송)과 결제·송금·이체는 `blocked: {reason:"external_send_blocked"|"payment_blocked", detail}`로 차단하고 카드·발송함 기록을 만들지 않는다
  - 예산: 세션마다 한 시간 창에 `AGENT_CHAT_MAX_REQUESTS_PER_HOUR`(기본 120)회·`AGENT_CHAT_MAX_TOKENS_PER_HOUR`(기본 60,000토큰 추정) 상한. 초과 시 429 (`docs(kind="agent_chat_usage")`), 메시지는 최대 2,000자

### 08 외부 데이터 연결 — Google Workspace (읽기 전용)

| `GET /api/connectors/status` | 200 `{connectors:[{provider, connected, scopes, connected_at, expires_at, token_masked, has_refresh_token, needs_reauth, capabilities}], oauth_mode, mcp_servers}` | 401 |
| `GET /api/connectors/google/connect` | 302 Google 동의 화면(키 없으면 stub 콜백). `state`는 HttpOnly `kch_connector_state` 쿠키(10분) | 401 |
| `GET /api/connectors/google/callback` | 302 `CONNECTOR_SUCCESS_REDIRECT` 또는 `/api/connectors/status`. 코드 교환 → 토큰 암호화 저장 | 400 `invalid_state`·`oauth_denied`·`missing_code`·`invalid_code`, 502 `oauth_failed` |
| `DELETE /api/connectors/{provider}` | 200 `{provider, disconnected:true}` | 404 `unknown_provider`·`not_connected` |
| `POST /api/connectors/gmail/sync` `{pass_id?, query?, max_messages?}` | 200 `GmailSyncResponse` `{provider, checked, created, duplicates, ignored, unmatched, candidates:[{message_id, subject, sender, received_at, source_trust, status, reason?, pass_id?, notice_id?, case_id?, decision?, notice_type?}]}` | 409 `not_connected`·`reauth_required`, 404(모르는 `pass_id`), 502 `google_api_error` |
| `GET /api/connectors/calendar/events?days=14&include_internal=true` | 200 `CalendarEventsResponse` `{provider, time_min, time_max, events, deadlines, count}` | 409 `not_connected`·`reauth_required`, 502 |
| `GET /api/connectors/drive/files` | 200 `{provider, files:[{file_id, name, mime_type, modified_at, size_bytes}]}` | 409, 502 |
| `POST /api/connectors/drive/import` `{file_id?, pass_id?}` | 201 인식 초안 (`passes/intake/uploads`와 같은 모양 + `source:"drive"`, `drive_file_id`, `pass_id`) → `POST /api/passes/intake/{id}/confirm`으로 확정 | 404 `file_not_found`, 413 `file_too_large`, 415 `unsupported_file_type`, 409, 502 |

- 요청 스코프는 `gmail.readonly`·`calendar.readonly`·`drive.readonly` 3개뿐. `GOOGLE_OAUTH_CLIENT_ID/SECRET`이 있고 `AUTH_PROVIDER`가 `stub`이 아니면 실제 Google, 아니면 `StubWorkspaceProvider`. Google Cloud Console 승인된 redirect URI에 `${APP_BASE_URL}/api/connectors/google/callback`을 추가한다
- 토큰 저장: 세션(사용자) 저장소 `docs(kind="connector_token", doc_id="google")`. 액세스·리프레시 토큰은 **암호화해서만** 저장하고(HMAC-SHA256 스트림 + HMAC 태그, 키는 `CONNECTOR_TOKEN_KEY`→`GOOGLE_OAUTH_CLIENT_SECRET`→로컬 고정 키), 응답에는 `token_masked`(앞 4·뒤 4글자)만 넣는다. 만료 임박 시 refresh token으로 갱신, 갱신 실패·리프레시 없음은 409 `reauth_required`
- **Gmail → 공지**: 메일에서 공지 후보(`운영 종료·폐업·휴업·승계·환불` 등)를 고르고, 보낸이 주소로 `source_trust="official"`(업체 도메인) / `"sms"`(문자 전달·개인 메일)를 표시한 뒤 맞는 이용권을 찾아 `Notice(channel="email", source_trust=…)`로 기존 공지 그래프(`notice_graph.run`)를 돌린다. 광고·이벤트 메일은 `ignored`, 맞는 이용권이 없으면 `unmatched`. 같은 `message_id`는 다시 돌려도 `duplicate`(중복 사건 0건, `docs(kind="gmail_sync")`)
- **Calendar**: Google Calendar 향후 일정(`events`, `source:"google_calendar"`)과 서버가 아는 기한(`deadlines`: 이용권 만료 `kind:"pass_expiry"`, 차용 상환일 `kind:"loan_due"`)을 합쳐 보여 준다
- **Drive**: PDF·이미지를 내려받아 Wave 1 `ocr.validate_upload`(확장자·MIME·크기)→`DocumentParser`→`pass_intake` 초안으로 등록한다. 원본 파일은 저장하지 않는다

### 08 MCP 클라이언트

| `POST /api/connectors/mcp/servers` `{name, url, transport?, tools:[{name, description?, risk?}], allowlist?, auth_token?}` | 201 `MCPServerView` (도구별 `read_only`·`allowed`·`reason`, `auth_masked`) | 422 `invalid_server_url`·`invalid_server`·`invalid_allowlist`, 409 `too_many_servers` |
| `GET /api/connectors/mcp/servers` | 200 `{servers:[MCPServerView]}` | 401 |
| `DELETE /api/connectors/mcp/servers/{id}` | 200 `{server_id, deleted:true}` | 404 |
| `POST /api/connectors/mcp/{id}/call` `{tool, arguments?}` | 200 `MCPToolCallResult` `{server_id, server_name, tool, allowed, is_error, content, provider, elapsed_ms}` | 403 `dangerous_tool_blocked`·`write_tool_blocked`·`not_read_only`·`not_in_allowlist`·`unknown_tool`, 404, 413 `arguments_too_large`, 502 `mcp_call_failed` |

- URL은 `https://` 또는 로컬·테스트용 `stub://<name>`만 허용(http·localhost·사설 IP·자격증명 포함 URL 차단). `stub://` 서버는 네트워크 없이 같은 모양의 응답을 돌려준다
- 호출 전 ① 서버에 선언된 도구인지 ② 허용목록(allowlist, 비우면 읽기 전용 도구 전부)에 있는지 ③ 읽기 전용인지 검사한다. 도구 이름에 위험 토큰(`send`·`delete`·`update`·`create`·`write`·`pay`·`transfer`·`run`·`exec` 등)이 있거나 `risk`가 `read`가 아니면 차단한다. `risk:"read"`여도 이름이 위험하면 차단
- 호출은 HTTP JSON-RPC 2.0 `tools/call`(시간제한 `MCP_TIMEOUT_S`, 응답 상한 `MCP_MAX_RESPONSE_BYTES`). `auth_token`은 암호화 저장하고 응답에는 마스킹만 노출. 세션마다 서버 `MCP_MAX_SERVERS`(기본 10)개
- 스키마: `uv run python -m app.schemas.export` → 48개 모델(`VoiceTranscription`·`VoiceBriefingRequest/Response`·`AgentChatRequest/Response`·`PendingConfirmation`·`ConnectorStatus(List)`·`GmailSyncResponse`·`NoticeCandidate`·`CalendarEventsResponse`·`DriveFile(List)`·`MCPServer*`·`MCPTool*` 추가, `Notice`에 `channel:"email"`·`source_trust` 추가)
## Wave 3 — 알림 50종·유예 큐·주간 브리핑·Web Push (09) · S17 환불 후속 완성 (10)

### 알림 50종 카탈로그 (`app/notifications/catalog.py`)

PM `떼돈_v1.5_PM반영.html`의 PUSH 표 N01–N50을 그대로 옮겼다. 각 항목은 코드·영역(선결제/차용)·상황·시점·우선순위 P0–P4·채널(인앱/인앱 우선/푸시/조건부/선택적)·제목/본문 템플릿·조건부 규칙·최소 간격(일)·분류(`risk`/`general`)를 갖는다. `risk`는 운영 종료(N20)·환불 신청 기한(N19)·환불 예정일 확인(N28)으로 조용한 시간·일일 한도 예외다.

- 기존 코드 매핑: `HOLD → N24`, `PASS_EXPIRY → N09`(D-n) / `N10`(D0). N20·N28·N36·N37은 같은 코드
- **지금 데이터로 발행하는 코드(16종)**: N01·N02·N03·N09·N10·N20·N23·N24·N25·N26·N27·N28·N29·N30·N36·N37
  - N01/N02: `POST /api/passes`·문서 인식 confirm 직후 (빠진 정보가 있으면 N02)
  - N03: 24시간 넘게 남은 문서 인식 초안 (스케줄러 tick)
  - N09/N10: 이용권 유효기간 (스케줄러 tick의 PASS_EXPIRY 이벤트 → 카탈로그 코드)
  - N20: 운영 종료 공지 ACTION · N23: 정정 공지 사건 · N24: 확인 필요(HOLD) · N25: 요청서 초안 준비(다른 ACTION·다시 요청서) · N26: 정정으로 초안 무효화
  - N27: `PREPAY_FOLLOWUP`(요청서 발송 7일 미답변)
  - N28: H9 환불 예정일 경과 · N29: 일부 환불 · N30: 환불·이용 완료
  - N36/N37: 차용 상환 D-3/D0
- `GET /api/notifications` 항목 모양(`notification_id`, `code`, `kind`, `title`, `body`, `target`, `created_at`, `read`)과 `{items, unread}` 계약은 그대로다. `?at=<ISO8601>`을 주면 그 시각 기준으로 `user_snooze` 중인 항목을 숨긴다
- 정정·대체된 사건의 옛 N20·N28은 자동으로 빠진다. H9 '받았어요'(전체 해결)나 해결 기록이 생기면 그 이용권의 옛 공지·기한 알림(N20·N09·N10)도 알림함에서 빠진다

### 유예/스누즈 영속 큐 · 알림 설정 · dispatch

| 요청 | 성공 | 설명 |
|---|---|---|
| `POST /api/notifications/{id}/snooze` `{"reason": "user_snooze"\|"quiet_hours"\|"daily_limit", "days"?: 1–30, "until"?: ISO8601, "at"?: ISO8601}` | 200 `{notification_id, reason, defer_until, code, title, queued, duplicate}` | `user_snooze` 기본 7일(7일 안 재요청은 더 짧게 당기지 않음·중복 한 줄), `quiet_hours`는 조용한 시간 끝(아침) 또는 다음 조용한 시간 시작, `daily_limit`은 다음 브리핑(아침). 끝난 시각보다 이른 `until`은 422 `invalid_until` |
| `DELETE /api/notifications/{id}/snooze` | 200 `{notification_id, cleared}` | 유예 취소 |
| `GET /api/notifications/queue?at=` | 200 `{at, items, active, due}` | 영속 큐(docs kind `notif_defer`) 조회 |
| `GET /api/notifications/settings` | 200 `{quiet_hours, daily_notification_limit, effective, profile_version}` | 기존 설정 문서 + 실제 적용값 요약 |
| `PUT /api/notifications/settings` | 200 | 기존 알림 설정 문서 저장. Wave 1 `PersonalProfile`·`pass_pref`가 있으면 그쪽이 우선 |
| `POST /api/notifications/dispatch` `{"at"?: ISO8601, "commit"?: true, "push"?: true}` | 200 `{at, quiet_hours, daily_notification_limit, overrides, sent_general_today, delivered[], held[], queue[], push[]}` | 아래 규칙으로 발송 판단 |

dispatch 규칙 (`app/notifications/policy.py`):
- 설정 우선순위: `pass_pref.quiet_hours`(그 이용권 알림) → `PersonalProfile.quiet_hours`·`daily_notification_limit` → 기존 `notif_settings` → 기본값(21–09, 하루 1회)
- `risk` 알림은 조용한 시간·일일 한도를 건너뛰고 바로(`reason: risk_exempt`)
- 일반 알림은 조용한 시간이면 `quiet_hours`(아침 9시로), 하루 한도를 채웠으면 `daily_limit`(다음 아침)로 미루고 `notif_defer` 큐에 남긴다
- 같은 알림을 같은 날 또 보내지 않고(`already_sent`), 같은 코드·같은 대상은 카탈로그 `min_interval_days`(예: N09 7일) 안에 다시 보내지 않는다(`min_interval`, `defer_until`=마지막 발송+간격). 발송 기록은 docs kind `notif_delivery`
- `commit=true`면 발송 기록·큐 저장, false면 계획만 돌려준다
- 보낸 알림 중 카탈로그 채널이 인앱 전용이 아니면 Web Push를 시도한다. 키 미설정·구독 없음·발송 실패는 `push[].fallback: "in_app"`으로 표시하고 알림함 항목은 그대로 둔다

### 주간 브리핑 (`GET /api/briefings/weekly?as_of=`)

`as_of`가 속한 주(월요일~일요일, KST) 요약을 돌려준다. 응답: `{week_start, week_end, as_of, generated_at, summary, counts{deadlines,refunds_in_progress,refunds_waiting,refunds_received,refunds_partial,refunds_not_received,refunds_later,resolved,notifications_delivered}, deadlines[](pass_expiry·installment·refund_expected·loan_due), refunds{counts, items[]}, resolved{count, items[]}, notifications{delivered, risk, general}}`.
- 스케줄러 tick은 같은 주 브리핑을 docs kind `weekly_briefing`(doc_id=월요일 날짜)에 주당 한 번 저장한다(`weekly_briefing_saved`)

### Web Push (`app/api/push.py` · `app/notifications/push.py`)

| `GET /api/push/vapid-public-key` | 200 `{public_key, configured, subject}` | 키가 없으면 `configured:false` |
| `POST /api/push/subscriptions` (브라우저 `PushSubscription.toJSON()`: `{endpoint, keys:{p256dh, auth}, expiration_time?, user_agent?}`) | 201 새 구독 / 200 같은 endpoint 갱신 | `subscription_id`는 endpoint 해시(`sub-…`). endpoint는 https만, 422 검증 |
| `GET /api/push/subscriptions` | 200 `{items: [{subscription_id, endpoint, created_at, updated_at}]}` | 내 세션 구독 목록 |
| `DELETE /api/push/subscriptions/{subscription_id}` | 200 `{subscription_id, deleted: true}` | 없으면 404 |

- env: `VAPID_PUBLIC_KEY`(Application Server Key base64url) · `VAPID_PRIVATE_KEY`(PEM) · `VAPID_SUBJECT`(mailto:…). `uv run vapid --gen` / `uv run vapid --applicationServerKey`로 만든다
- 발송은 pluggable transport(`PyWebPushTransport`는 `pywebpush` 사용). 404/410 구독은 지우고, 그 밖의 실패·키 미설정은 인앱 폴백. 발송 로그는 docs kind `push_log`

### S17 환불 후속 완성 (`app/api/refunds.py` · `app/schemas/refund.py`)

| 요청 | 성공 | 실패 / 규칙 |
| `PUT /api/cases/{case_id}/refund-plan` `{"expected_refund_on": "YYYY-MM-DD", "route"?: Route}` | 200 `RefundCheck` | 경로가 없는 사건 409 `not_refund_case`, 해결된 이용권·`received` 사건 409 `already_resolved`, 정정·대체 사건 409 `superseded`, 사건 경로가 아닌 `route` 422 `invalid_route`. `not_received`·`partial`·`later` 뒤에는 새 예정일 재등록 허용(이전 응답은 `history`에 보존) |
| `GET /api/cases/{case_id}/refund-plan` | 200 `RefundCheck` | 기록 전 404 |
| `POST /api/passes/refund-checks` `{"as_of"?: ISO8601, "replay_id"?: str}` | 200 `{as_of, count, events[], checks[{case_id, round, event_id}]}` | 예정일이 지나고 입금 확인이 없는 건(WAITING, 또는 `later` 유예 종료)에 `prepay_refund_check` 이벤트 생성. 정정·대체된 사건은 자동 제외하고 대기 중 확인을 새 사건으로 옮기거나 `superseded`로 접는다. 같은 키는 한 번만 |
| `GET /api/passes/refund-checks` | 200 `{seen[], checks[]}` | 점검 키와 확인 문서 목록 |
| `POST /api/cases/{case_id}/refund-check` `{"response": "received"\|"partial"\|"not_received"\|"later", "received_amount"?: int, "at"?: ISO8601}` | 200 `{case_id, pass_id, expected_refund_on, route, response, status, settles_all, silent_after, next_steps[], next_steps_detail[], installment_dispute, expected_refund_amount, received_amount, remaining_amount, snooze_until, responded_at, notifications[], catalog_codes[]}` | 아래 4분기 |
| `POST /api/cases/{case_id}/re-request` | 201 새 `Draft` (`pending_approval`, `supersedes_draft_id`=보낸 초안) | 보낸 요청서가 없으면 409 `no_sent_draft` — 첫 요청서가 승인 전이면 `pending_draft_id`·`next_action{type:approve_draft}`(승인·발송 안내), 초안이 없으면 `next_action{type:prepare_draft}`. 이미 다시 준비한 초안이 있으면 409 `pending_draft`(`draft_id`), 해결·대체 409 |

H9 4분기:
- **`received`** (네, 다 받았어요): `REFUND_RECEIVED`·`settles_all=true` 해결 기록, `status: "resolved"`·`silent_after: true`, `N30` 알림. 같은 이용권의 옛 N20·N28은 알림함에서 빠지고 이후 공지는 SILENT(`already_resolved`). 다시 눌러도 같은 결과
- **`partial`** (일부만 받았어요, `received_amount` 필수): `settles_all=false`, `remaining_amount`=계약 기준 금액−받은 금액, `N29` 알림. 이용권은 해결되지 않고 N20은 남는다. 남은 금액에 새 예정일을 등록해 계속 챙길 수 있고, 이후 다 받으면 `received_amount`는 누적 합계·N30
- **`not_received`** (아직 못 받았어요): `status: "follow_up"`, A12 후속 조치 `next_steps`(문자열 3단계) + `next_steps_detail`(구조화: `re_request` A12 · `card_installment` A13 · `consumer_agency` A12). **`code`(A12/A13)는 화면 묶음 코드**다(A12=미수령·다음 행동 화면, A13=카드 할부 항변 화면). 단계별 고유 식별자는 `kind`다. + `installment_dispute`(남은 할부 회차·금액·다음 청구일) 저장. 새 예정일 재등록 허용. 같은 응답을 다시 보내면 `responded_at`을 덮어쓰지 않는다
- **`later`** (잘 모르겠어요 · 나중에): `status: "snoozed"`, `snooze_until`=응답일+3일. N28은 숨고 그날(당일 포함) tick이 새 라운드 키(`…|r1`)로 다시 묻는다
- 계약 기준 금액보다 큰 `partial` 금액은 422 `invalid_amount`
- 정정·대체된 사건의 옛 N28·N20은 알림함에서 즉시 빠진다. 정정 사건에 환불 경로가 있으면 확인 문서를 새 사건으로 옮기고, 없으면 `superseded`로 접는다
- `PREPAY_FOLLOWUP`: 모의 발송함에 저장된 요청서의 발송일(KST)+7일이 지나도록 답이 없으면(해결 기록·H9 응답·정정·해결 이용권 제외) tick이 이벤트를 만들고 알림함에 `N27`(\"가게 답변이 아직 없어요\")으로 보인다
- `POST /api/cases/{case_id}/re-request`: 보낸 요청서(모의 발송함) 본문의 날짜(ISO·점·슬래시·한글 날짜)만 오늘(KST)로 바꿔 새 초안을 만든다. 본문에 날짜가 없으면 `요청일: YYYY-MM-DD`를 덧붙인다. N25 알림을 남기고 원래 보낸 초안은 모의 발송 기록으로 남는다

### 스키마
- `cd backend && uv run python -m app.schemas.export` 실행 (`RefundCheck`·`RefundFollowUp`·`RefundResponseRecord`·`PushSubscription` 추가, `EventEnvelope`에 `prepay_followup`·`prepay_refund_check` 이벤트 종류 추가). 프론트·API 클라이언트용 `docs/schemas/` 갱신


## Deep Agents 교차 검토 (폐업 공지 흐름)

`POST /api/notices`로 들어온 공지가 결정형 경로(분류 → 사업자 상태 → 계약 → Personal → 근거 검증 → 쿨다운)를
통과해 ACTION으로 요청서를 만들기 직전, `deep_review` 노드가 Deep Agents 메인 에이전트(하위 contract_checker ·
rules_researcher · request_writer)를 실행한다 (`app/graph/notice_graph.py`, `app/agents/main_agent.py`).

- `OPENAI_API_KEY`가 있고 `DEEP_AGENT_NOTICE_REVIEW=true`(기본)일 때만 돈다. 키가 없으면 처리 기록에 "실행하지 않았어요"만 남긴다
- 낮추기만 한다: 실패·예산 초과·빈 응답 → 요청서 없이 HOLD(`execution_failed`). 성공해도 판정·금액·인용은 바꾸지 않는다
- 검토 1회 한도: 모델+도구 호출 48번 · 토큰 100,000 · 답변 1번 2,048토큰 · 위임 5번 · 90초 (`main_agent.review_budget`). Personal 판단의 기본 한도(12번 · 20,000 · 답변 512 · 90초)는 그대로다
- 결과는 세션 문서 `deep_review`(case_id)에 위임 수·도구 호출·요약으로 남고, LangSmith 추적 메타데이터 `deep_agents`가 붙는다

## v1.5 잔여 — 음성 스트리밍(F04) · 수행 기록 PDF(E04) (2026-12-22, `feat/v15-voice-and-pdf`)

### 음성 스트리밍 (`backend/app/voice/streaming.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/agent/chat/stream` | `{message, channel?: "voice"\|"text", pass_id?}` | `text/event-stream` — `start`(stream_id·provider·tts) → 문장별 `text {index,text,final}` → 문장별 `audio {index,content_type,provider,audio_base64,duration_s}` → `done {reply,intent,tool_calls,data,goals,briefing,pending_confirmation,blocked,llm,budget,privacy,privacy_applied,chunks,audio_chunks,tts_failed,tts,truncated,cancelled}`. 예산 초과 등은 `error {code,detail,retryable,retry_after_s,budget}` 이벤트. 헤더 `X-Voice-Stream-Id` |
| `GET /api/agent/chat/stream/{stream_id}?after=N` | 같은 세션 소유자만 | N번 다음 이벤트부터 SSE로 이어 보냄. 없음/다른 세션 404 `stream_not_found` |
| `POST /api/agent/chat/stream/{stream_id}/cancel` | 같은 세션 소유자만 | `{ok,stream_id,cancelled,already}` — 남은 문장의 TTS 합성 중단. 없음/다른 세션 404 |
| `POST /api/voice/transcribe/partial` | multipart wav(≤2MB) | 로컬 provider일 때만 `200 {transcript,provider,final:false,duration_s}`. stub·openai 422 `partial_unsupported`, wav 아님 415, 실패 502 `stt_failed` |

- 한도: 응답 600자, 문장 청크 최대 6개(문장마다 `provider.synthesize` 1회), 대화 예산(`assistant.run_chat`)과 음성 시간당 한도(서버 음성 provider일 때 1회) 그대로. stub provider는 `audio` 이벤트 없이 `text`만 보낸다.
- 지원 세션(openai·local)이 아닌 stub·오디오 실패 턴은 화면이 브라우저 음성으로 대체한다. `privacy=summary`면 `text`·`reply`에서 금액→"금액", 이름→"고객님", 연락처는 마스킹한다.
- 능동 음성·스트리밍도 `/api/voice/capabilities`에 `streaming`·`vad.silero`·`vad.gate`·`limits.stream_*`로 노출된다.

### 수행 기록 PDF

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `GET /api/goals/{goal_id}/export?format=pdf` | 세션 쿠키 | `200 application/pdf`(`Content-Disposition: attachment; filename="ttedon-record-{goal_id}.pdf"`, `Cache-Control: no-store`) · 404 `goal_not_found` · 500 `pdf_font_missing` / `pdf_generation_failed` |

- 생성: `backend/app/reports/pdf.py` (fpdf2 + 번들 `backend/app/reports/fonts/NanumGothic-Regular.ttf`, OFL). `format=json|markdown|html`는 기존 그대로이며 `document` 구조화 데이터가 추가됐다.
- 내용: 요약 · 사건 정보 · 금액·날짜 · 진행 단계 · 근거 · 승인 이력 · 처리 기록 · 타임라인 · 포기 기준(있을 때). 페이지 머리글·`n/총쪽` 번호 반복, 빈 기록은 "기록이 없어요", 개인정보는 `ocr_guard.mask_deep`로 마스킹된 값만 그린다.

## G01~G05 외부 연동·운영 API (12/22 최종)

| 요청 | 성공 | 실패 / 규칙 |
|---|---|---|
| `GET /api/connectors/audit` | 200 `{items:[{action, provider, ok, at, revoked?, reason?}]}` | 연결·재인증 요구·연결 해제(권한 철회 결과) 기록. 토큰 원문 없음 |
| `DELETE /api/connectors/{provider}` | 200 `{provider, disconnected:true}` | provider 권한 철회(`revoke`)를 먼저 시도하고 결과와 무관하게 로컬 토큰 삭제. 응답 모양은 기존과 같음 |
| `PATCH /api/connectors/mcp/servers/{id}` | 200 `MCPServerView` | 보낸 필드만 수정(이름·url·transport·tools·allowlist·auth_token·clear_auth·protocol_version). 없는 서버 404, 주소·허용목록·스키마 오류 422, `updated_at` 갱신 |
| `GET /api/connectors/mcp/audit?limit=50` | 200 `{items:[{audit_id, server_id, tool, ok, is_error, error_code, provider, elapsed_ms, at, args_bytes, args_sha256}]}` | 성공·차단·인자 오류 모든 tools/call 시도. 인자 원문 없음 |
| `POST /api/connectors/mcp/{id}/call` | 200 `MCPToolCallResult`(+`audit_id`) | `input_schema` 인자 위반 422 `invalid_arguments`, 없는 프로토콜 422/502 `unsupported_protocol_version`, 일시적 네트워크 실패 1회 재시도 |
| `GET /api/public-data/status` | 200 `{sources:[{source, source_name, provider, configured, status:"connected"\|"connection_pending", mode, required_env, missing_env, cache_ttl_s, rate_limit_per_min, timeout_s, attribution, license, docs_url, note}], connected[], connection_pending[], external_pending[], cache, checked_at, policy}` | 키가 없으면 연결 대기. 가짜 응답으로 완료하지 않음 |
| `GET /api/public-data/consumer-disputes?query=&page=&per_page=` | 200 `{source:"consumer_agency", query, items[{receipt_date, region, item, claim_reason, result, sales_type, raw}], returned, total_count, page, per_page, query_filtered_client_side, provenance}` | 키·URL 없음 409 `connection_pending`, 응답 이상 502 `bad_response`, 401/403 502 `upstream_auth_failed`, 429 429 `upstream_rate_limited`, 호출 한도 429 `rate_limited`(+`Retry-After`) |
| `GET /api/public-data/local/search?query=&size=&page=&x=&y=&radius=&category_group_code=` | 200 `{source:"kakao_local", query, items[{place_id, name, category, category_group_code, phone, address, road_address, place_url, x, y, distance}], total_count, pageable_count, is_end, page, size, provenance}` | 키 없음 409 `connection_pending`, 좌표 짝·반경 오류 422 `invalid_query`, 카카오 사용량 소진 429 `upstream_rate_limited`, 카카오맵 사용 설정 꺼짐 502 `upstream_auth_failed`. 결과는 캐시·저장하지 않음(카카오 운영정책) |
| `POST /api/public-data/bizstatus/lookup` `{biz_reg_no}` | 200 `{source:"nts", biz_reg_no, lookup:{...StatusLookup}, provenance}` | 키 없음 409 `connection_pending`, 번호 오류 422 `invalid_biz_reg_no` |
| `GET /api/public-data/audit?limit=50` | 200 `{items:[{audit_id, source, action, ok, code, cached, query_sha256, elapsed_ms, at}]}` | 세션별 호출 감사 기록 |
| `GET /api/push/status` | 200 `{configured, public_key, subject, subscription_count, expired_pruned, service_worker}` | 만료 구독을 정리하고 현재 상태를 돌려준다 |
| `GET /health/ready` | 200 `{status:"ok"\|"degraded", checks:{database, scheduler, connectors, public_data, config}, checked_at}` | 비밀값 없음. DB ping 실패면 degraded |

- `POST /api/bizstatus/scan` 응답에 `provider_source`·`live_lookup` 추가(가짜 명부면 `"fake"`·`false`).
- `GET /api/connectors/status`의 Google 항목에 `reauth_reason` 추가(`needs_reauth`일 때 이유).
- MCP 도구 응답에 `input_schema`·`required_fields`, 서버 응답에 `protocol_version`·`updated_at` 추가.

## 수상 전략 핵심 흐름 — P0-02~07 · 조건부 18~20 (2026-12-22, `feat/v15-award-20-flows`)

기존 엔진(공지 그래프·우선순위 `tasks.insights.cross_priorities`·이용 속도 `p0b.prevention`·환불 확인 H9·목표 `tasks.lifecycle`·승인 `approval.service`·수행 기록 PDF `app/reports/pdf.py`)을 다시 만들지 않고 연결한 API예요. 모든 경로는 세션 저장소 안에서만 동작하고 외부 발송·결제·금액 이동이 없어요. 라우터: `backend/app/award/api.py`, 모듈: `backend/app/award/`.

### P0-02 놓친 권리·불리한 계약 조건 발견

`GET /api/award/passes/{pass_id}/contract-review?as_of=YYYY-MM-DD` (읽기 전용, 404 `pass_not_found`)

- 응답: `{pass_id, as_of, contract_version, clause_count, topics[], unfavorable_conditions[], missing_topics[], installment_defense, dispute_paths, legal_sources[], needs_more_info[], disclaimer}`
- `topics[]`: 환불·양도·휴회·연장·자동결제·해지 조항을 계약서(또는 OCR로 보존한 `pass_clauses`) 키워드로 추출 → `contract_clauses[]`(조항 quote·쪽)와 기준일 현재 시행 중인 법령·표준약관·분쟁해결기준 `basis[]`(시행 전·종료·폐지 조문은 `basis_not_in_force[]`로 분리, 근거로 쓰지 않음)을 나란히 비교. 모든 인용은 `verify.citations.validate_citations`로 원문 대조(`verified`).
- `unfavorable_conditions[]`: 패턴에 걸린 '불리할 수 있는 조건' — `level:"check"`, `reason`, `basis[]`, `uncertainty` (위법·무효 단정 아님).
- `installment_defense`: 카드 할부 남은 회차·할부가격·20만 원 기준(시행령) 사실 + `precheck`(`possible_if_service_not_provided` · `below_threshold` · `no_remaining_installment` · `not_card_installment`), `claimable: null`(단정 안 함), 근거(할부거래법 제16조·시행령 제11조·찾기쉬운생활법령), `uncertainty[]`, `needs_more_info[]`, `assertion`.
- `dispute_paths`: 기존 `GET /api/cases/{id}/dispute-routes`(`p0b.recovery.dispute_routes`) 재사용 요약. 사건이 없으면 `available:false`.

### P0-03 실행 가능한 마지막 날짜

`GET /api/award/passes/{pass_id}/deadlines?as_of=YYYY-MM-DD`

- 응답: `{pass_id, as_of, deadlines[], confirmed_count, unconfirmed_count, note}`
- `deadlines[]` 종류: `pass_expiry` · `refund_request` · `refund_followup` · `pause_apply` · `transfer_apply` · `extension_apply` · `cancellation` · `auto_debit_cancel`.
- 각 항목: `{kind, label, date|null, status, days_left, is_explicit, basis{type, clause_id, clause_title, quote, derivation}, action, reason?}`
  - `status`: `unconfirmed`(만료일 없음·조항 없음·기한 미명시·다른 기준 날짜) · `passed` · `today` · `due_soon`(≤7일) · `upcoming` · `done`/`partial`(환불 확인 기록 기준)
  - 계약서에 명시된 날짜(절대 날짜·만료일 기준 N일/주/개월 전·월일)만 계산하고, 명시되지 않았거나 기준이 결제일 등 다른 날짜면 추측하지 않고 `미확인`. 환불 후속 확인일은 `refund_check`의 사용자 기록 예정일만 씀.

`GET /api/award/passes/{pass_id}/deadline-impact?new_expires_on=YYYY-MM-DD` (미리보기, 저장 없음)

- 응답: `{change{before, after, saved:false}, deadlines[](before/after/changed), goals[](next_check_on 영향), drafts[](대기 요청서 needs_reapproval), notifications{stored, payment_reminder_schedule_before[], payment_reminder_schedule_after[]}, events[], note}`
- 만료일이 바뀌면 파생 기한·알림 예정일(7·3·0일 전 기본, 사용자 알림 설정 반영)·대기 요청서 재확인(계약 버전 상승 시 승인 409 stale 가능)을 미리 보여 줌. 실제 변경은 기존 `PATCH /api/passes/{id}`.

### P0-04 여러 이용권 통합 최적화

`GET /api/award/pass-portfolio?as_of=YYYY-MM-DD&days=30`

- 우선순위는 **기존 N05 엔진**(`tasks.insights.cross_priorities`)을 그대로 호출(`priority_engine`, `reused_priorities[]`), 이용 속도는 `p0b.prevention.predict_pace`(실측 로그 3일 이상일 때만 계산).
- 응답: `{as_of, pass_count, priority_engine, reused_priorities[], passes[], conflicts[], calendar, ics_drafts[], calendar_write:false, note}`
- `passes[]`: 잔여 횟수·기간·이용 속도·`confirmed_goal`·`priority`·`why[]`·`conflicts[]`(pace_shortfall·expired_with_remaining·expiry_day_event)·`alternatives[]`(휴회·연장·환불 — 계약서 조항이 있을 때만 제안)·`recommended_order`·`first_to_watch`
- `conflicts[]`: 이용권 만료일이 7일 내 겹침(`expiry_collision`), 소진 곤란(`pace_shortfall`), 만료일 캘린더 일정(`expiry_day_event` — 실제 Google Calendar일 때만)
- `calendar.source`: `google_calendar`(실제 연결) · `stub_not_real`(시험 대역 — 충돌 판단에 쓰지 않음) · `not_connected` · `reauth_required` · `error` — **실제 연동과 ICS 초안을 구분**
- `ics_drafts[]`: `draft_only:true`, `written_to_calendar:false` (기존 `goal_tools.build_ics` 재사용). 캘린더 쓰기 없음.

### P0-05 실제 답변 기반 후속 관리

| 요청 | 성공 | 실패 |
|---|---|---|
| `POST /api/award/gmail/links` `{thread_id, case_id?/goal_id?/pass_id?}` | 201 새 연결 · 200 같은 대상 중복(`duplicate:true`) | 422 `invalid_thread`·`link_target_required`, 404 `case_not_found`·`goal_not_found`·`pass_not_found`, 409 `thread_already_linked` |
| `GET /api/award/gmail/links` | 200 `{links[](reply_status·last_reply 포함), total}` | — |
| `GET /api/award/gmail/threads/{thread_id}` | 200 `{status, reply_count, replies[]}` (답변 없으면 `no_reply`) | 404 `thread_not_linked` |
| `POST /api/award/gmail/replies` `{message_id, thread_id, body, sender?, subject?, received_at?}` | 201 분석 결과 · 200 같은 message_id 중복(`duplicate:true`) | 404 `thread_not_linked`, 409 `link_stale`(정정으로 대체된 사건, `new_case_id`), 409 `reauth_required`(Google 연결 만료), 413 `body_too_large`, 422 |
| `GET /api/award/gmail/replies?link_id=&thread_id=` | 200 `{replies[], total}` | — |
| `POST /api/award/gmail/replies/{reply_id}/prepare-request` | 201 `{draft_id, draft_status:"pending_approval", auto_sent:false}` (기존 `prepare_re_request` 재사용) | 404 `reply_not_found`, 409 `pending_draft`·`not_needed`(수락 답변)·`no_sent_draft`·`no_case` |

- 분석: `extracted{amounts[], dates[], conditions[]}`(만 원·천 원·콤마 금액, 날짜, 위약금·수수료·양도만 등 조건) → `comparison{baseline_amount(환불 확인 남은 금액 또는 단순 환산), baseline_expected_refund_on, amount_difference, date_changed}` → `classification`: `accepted` · `partial_accept` · `rejected` · `deadline_changed` · `needs_review`.
- **자동 반영 없음**: `applied_to_refund_check:false`, `auto_sent:false`, `suggested_h9_response`/`suggested_action`은 제안만. 본문은 `ocr_guard.mask_pii`로 마스킹해 저장. 다른 세션 데이터·다른 스레드는 404/409.

### P0-06 결과 기반 개인화 개선

| 요청 | 성공 | 실패 |
|---|---|---|
| `POST /api/award/feedback` `{target_kind, target_id?, recommendation_key?, action: accepted\|rejected\|edited, reason?, edited_fields?, pass_id?, case_id?, goal_id?}` | 201 `{feedback_id, applied_for_personalization, ...}` | 422 `invalid_target`·`invalid_action`·`invalid_key`·`target_required`·`edited_fields_required`, 404 대상 없음 |
| `GET /api/award/feedback` | 200 `{items[], total, setting, note}` | — |
| `GET /api/award/personalization?pass_id=` | 200 `{setting, feedback_count, suppressed{items[]}, memories{total, confirmed}, facts_unchanged:true, note}` | 404 |
| `PUT /api/award/personalization` `{enabled: boolean}` | 200 설정 (엄격한 bool — 문자열 422) | 422 `invalid_setting` |
| `GET /api/award/passes/{pass_id}/recommendations` | 200 `{items[], shown[], suppressed[], facts_unchanged:true}` | 404 |

- 거절·수정 피드백 + 거절된 요청서(`Draft.status=rejected`)로 같은 추천 키(`route:card_company`, `topic:refund`, `deadline:refund_request` 등)를 `suppressed`로 표시하고 `shown:false`로 내림. 개인화를 끄면 `suppressed`가 비고 새 피드백은 `applied_for_personalization:false`.
- **사실 판단 불변**: 피드백은 추천 문구·순서에만 적용. 사건 `decision`·`money`·`routes`·`reasons`는 바꾸지 않음(테스트로 고정). 기억 수정·삭제는 기존 `/api/memories` 그대로. 모델 재학습 없음.

### P0-07 돈을 지킨 결과 리포트 (월간 · PDF)

`GET /api/award/result-report?month=YYYY-MM&format=json|pdf` (month 생략 시 이번 달 KST)

- 200 `application/pdf`(`Content-Disposition: attachment; filename="ttedon-result-report-YYYYMM.pdf"`, `Cache-Control: no-store`) · 422 `invalid_month`·`invalid_format` · 500 `pdf_font_missing`·`pdf_generation_failed`(빈 PDF로 대체하지 않음)
- 생성기: **#95의 `app/reports/pdf.py`(fpdf2 + 번들 NanumGothic, `ReportPdf` 상속) 재사용**. `app/award/result_report.py`.
- 데이터 분리(절대 합산·혼동 금지):
  - `confirmed_received`: 사용자가 H9 환불 확인에 응답해 확인된 실제 수령액(누적·이번 달·회차별, 근거 `H9 환불 확인 응답(사용자 확인)`). 금액 기록 없는 '받았어요'는 `unmeasured[]`로 따로.
  - `remaining_unrecovered`: 환불 확인 기록의 남은 미회수액 합계.
  - `potential_prevention`: 위험 알림·요청서 초안·환불 확인 등 건수만. `monetary_value:null`, `counted_in_money_totals:false`, "금액으로 환산하지 않아요".
  - `expected_unconfirmed`: 환불 확인 전 단순 환산액 — 합계에서 제외.
  - `confirmed_repayments`: 차용 약속의 증빙 확인(`CONFIRMED`) 상환액만 별도 합계(환불 수령액과 합치지 않음), `loan_receivables`: 빌려준 돈(lender) 진행 중 약속의 확인 기준 잔액.
  - `managed_contracts` / `resolved_contracts`, `ai_work`(저장 기록에서 센 목표·단계·도구 실행·재계획·요청서·모의 발송함·모델 호출 수), `approval_history`(승인·거절·무효·수정·모의 발송·재계획·중단·완료), `data_sources`, `privacy`(마스킹).

### 조건부 18~20 범위 분리

`GET /api/award/conditional-scope` · `GET /api/award/passes/{pass_id}/transfer-review?as_of=`

- 18 중고 양수 안전 검토: `status:"read_only_review_available"`, `mode:"read_only"` — 내 이용권의 양도 조항·남은 횟수·만료일·양도 신청 기한만 읽기 전용 체크리스트. 거래 연결·타인 정보 열람·계약 변경·대금 이동 없음(`write_actions:[]`, `other_user_data_access:false`).
- 19 주변 시세 비교: `status:"not_implemented_until_real_data"`, `implemented:false`, `guarantees.synthetic_prices:false` — 실데이터 출처·라이선스 확보 전 미구현, 임의 시세 없음.
- 20 가족 간 이용권 관리: `status:"blocked_until_consent_policy"`, `implemented:false`, `guarantees.other_user_data_access:false` — 동의·권한·개인정보 분리 정책 전 차단.
- 상세 범위: `docs/award/P0_18_20_SCOPE.md`

## v1.5 최종 고도화 — B~H 백엔드 (2026-12-22, `feat/v15-backend-bcdefgh`)

모든 경로는 세션 저장소 안에서만 동작한다(다른 세션 404/빈 목록). 외부 발송·결제·금전 이동 없음.
구현: `backend/app/v15/*`, 라우터: `backend/app/api/v15.py`, 월간 PDF: `backend/app/reports/monthly_pdf.py`.

### B. 증빙 자동 연결 (`app/v15/evidence_links.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/evidence-items` | `{intake_id?}` 또는 `{kind?, identifiers?, filename?, text?, source?}` | 201 증빙 + 후보 연결. 같은 내용(논리 키: 종류+업체명+계약일+금액)이면 `duplicate:true` |
| `GET /api/evidence-items?pass_id=` | — | `{items, count}` (근거 `basis`·`confidence`·`conflicts`·`candidates`·`history` 포함) |
| `GET /api/evidence-items/{id}` | — | 증빙 1건 (404 `evidence_not_found`) |
| `POST /api/evidence-items/{id}/confirm` | `{pass_id?, case_id?}` | 대기 연결 확정 또는 이용권 지정 연결 (`linked_by:"user"`) |
| `POST /api/evidence-items/{id}/relink` | `{pass_id, case_id?}` | 다른 이용권으로 수정 연결 (404 `pass_not_found`) |
| `POST /api/evidence-items/{id}/unlink` | — | 해제 (`status:"unlinked"`, 이력 보존) |
| `GET /api/passes/{id}/evidence` | — | `{items, count, linked_count, pending_confirmation_count, conflict_count, recheck}` |
| `GET /api/passes/{id}/evidence-recheck` | — | 증빙 변경으로 다시 검증할 `drafts`·`goals`·`refund_checks`·`events` |

- 영수증·계약서 업로드(`POST /api/passes/intake/uploads`)와 Drive 가져오기(`POST /api/connectors/drive/import`)는 원본 저장 없이 같은 증빙 구조로 자동 등록된다. 새 이용권이 확정되면 연결되지 않은 증빙을 자동으로 다시 평가한다.
- 상태: `linked`(신뢰도 ≥ 0.75, 충돌 없음) · `needs_confirmation`(후보 있음, 신뢰도 낮음·동점·충돌) · `unmatched` · `unlinked`.
- 충돌: 금액·계약일·총 횟수·사용 횟수·사업자번호. 증빙 변경 시 관련 대기 요청서·맡긴 일·환불 확인을 `evidence_recheck`에 표시한다(자동 승인·자동 무효화 없음).
- 다중 페이지 유료 OCR: 실제로 읽은 쪽 수만큼 한도 차감(남은 한도보다 많으면 429 `ocr_budget_exceeded`, 저장 없음).

### C. 계약 기반 예방 관리 (`app/v15/contract_ops.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/prepay/contract-review` | `{text?|clauses?, business_name?, price?, method?, months?, paid_count?, signed_on?, expires_on?, as_of?}` | 201 체결 전 검토(`flow:"pre_contract"`, 저장 doc `contract_review`) · 422 `empty_contract` |
| `GET /api/passes/{id}/prevention-plan?as_of=&grounds=` | — | 등록 이용권 관리(`flow:"registered_pass"`): `clauses`, `clauses_by_category`, `unfavorable_clauses`, `deadlines`, `upcoming_deadlines`, `risks`, `legal_basis`, `installment_defense`, `pace` |
| `POST /api/passes/{id}/prevention-plan/recompute` | `{as_of?, notify?, grounds?}` | 바뀐 경우만 재계산 `{changed, changed_fields, notifications, ...plan}`. 알림은 notification_id로 중복 방지 |

- 마감일은 계약의 실제 날짜(만료일·다음 청구일)와 조항의 "N일 전"이 모두 있을 때만 계산한다. 날짜가 없으면 `date:null, computed:false, reason`으로 남긴다.
- 법령 연결은 `data/sources` 코퍼스를 기준일(`as_of`) 시행 판본으로 대조한다(시행 전·폐지 판본은 `in_force:false`, 근거로 쓰지 않음). 자동결제 조항은 근거 자료가 없어 연결하지 않는다고 밝힌다.
- 할부 항변: 카드 할부·20만 원 이상·남은 할부금·법정 사유(제16조 제1항 각 호)를 모두 확인해야 `eligible:"confirmed"`. 사유를 모르면 `needs_info`.

### D. 여러 이용권 + 개인 일정 통합 (`app/v15/portfolio.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/portfolio` | `{as_of?, calendar_events?: [{title,start,end}], availability?: [{weekday, slots, confirmed}], save?}` | `{items(우선순위), recommendations, hidden_recommendations, confirmed_patterns, calendar{events_read, written_to_calendar:false}, changed, changed_fields}` |
| `GET /api/portfolio` | — | 저장된 마지막 계산(없으면 일정 입력 없이 계산) |

- 만료 위험 우선순위 → 확인된 가용 시간·Calendar 일정과 비교한 소진 가능성(`feasibility`), 마감일과 겹치는 개인 일정(`schedule_conflicts`), 대안 4종(`pause`·`extension`·`transfer`·`refund`) 비교. 외부 Calendar에 일정을 쓰지 않는다.

### E. 상대방 답변 기반 후속 관리 (`app/v15/replies.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/replies/threads` | `{thread_id, case_id?|pass_id?|goal_id?}` | 스레드↔사건 연결(409 `thread_already_linked`) |
| `GET /api/replies/threads/{thread_id}` | — | 연결 정보(404 `thread_not_linked`) |
| `POST /api/replies` | `{message_id, thread_id?, case_id?, sender?, authentication_results?, text, source_trust?:"user_confirmed"}` | 답변 평가: `classification`(no_reply·full_accept·partial_accept·rejection·deadline_change·unclear), `extracted`, `comparison`, `trusted`, `status`, `warnings`. 같은 `message_id`는 `duplicate:true` |
| `GET /api/replies?case_id=` · `GET /api/replies/{message_id}` | — | 목록·단건 |
| `POST /api/replies/{message_id}/confirm` | `{confirm, amount?, new_date?}` | 사용자 확인 뒤에만 반영. 일부 지급 약속은 `reply_settlement`(기준 금액 유지), 기한 변경은 H9 예정일 변경. 출처 미확인 409 `untrusted_source` |
| `POST /api/cases/{id}/followup-request` | — | 남은 금액 기준 후속 요청서를 **승인 대기 초안**으로만 준비(`outbox_written:false`) |
| `GET /api/cases/{id}/settlement` | — | 재계획 기준: `target_amount`·`received_amount`·`remaining_amount`·`promised_amount` |
| `GET /api/replies/connector-status` | — | Google 토큰 만료·철회 시 `needs_reauth:true` + `reconnect_url:"/api/connectors/google/connect"` |

### F. 사용자 피드백 개인화 (`app/v15/feedback.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/recommendations/feedback` | `{recommendation_id, pass_id, kind?, action: accepted|rejected|edited, edited_value?, note?}` | 이력 저장. 거절 1회 7일 → 2회 연속 30일 → 3회 이상 조건 변경까지 숨김 |
| `GET /api/recommendations/feedback` · `/{id}` | — | 요약·단건 |
| `GET /api/personalization` · `PUT /api/personalization` | `{enabled}` | 개인화 중단·복구(중단 시 기억·선호를 추천에 쓰지 않음) |

- 기억 수정·삭제는 기존 `/api/memories` 그대로이며 삭제 즉시 빠진다. 피드백·수정값을 기억으로 자동 학습하지 않는다. 현재 확인된 사실(해결 기록)이 과거 확인 선호보다 먼저다.

### G. 월간 돈 약속 리포트 (`app/v15/monthly_report.py`, `app/reports/monthly_pdf.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/reports/monthly/generate` | `{month?: "YYYY-MM", as_of?}` | 201 월간 리포트(저장 doc `monthly_report:{month}`) · 422 `invalid_month` |
| `GET /api/reports/monthly` | — | `{items:[{month, totals, generated_at, as_of}], count}` |
| `GET /api/reports/monthly/{month}` | — | 저장된 리포트(없으면 만들어 저장) |
| `GET /api/reports/monthly/{month}/pdf` | — | `200 application/pdf` (`ttedon-monthly-{month}.pdf`, `Cache-Control: no-store`) |

- `totals`는 `{expected, actual, prevented_potential}`로 **합산하지 않는다**. `actual`은 사용자가 확인한 입금(H9 부분·완료 이력, 증빙 확인 차용 상환)만 중복 없이, `expected`는 아직 받지 못한 기준 금액, `prevented_potential`은 예방 관리 알림이 있었던 만료 위험 이용권의 추정 금액(`confirmed:false`).

### H. 중고 이용권 양수 검토 (`app/v15/transfer_review.py`)

| 엔드포인트 | 요청 | 응답 |
|---|---|---|
| `POST /api/transfer-reviews` | `{pass_id? | payload{...}, seller_name?, seller_is_contract_member?, business_consent_confirmed?, as_of?}` | 201 읽기 전용 검토(`read_only:true`, `actions_performed:[]`): `transferability`, `remaining`, `transfer_fee`, `business_status`, `contract_succession`, `additional_checks`, `warnings`, `roadmap` |
| `GET /api/transfer-reviews` · `/{id}` | — | 목록·단건 |

- 양도·결제·송금·계약 변경을 하지 않는다. 사업자 상태는 기존 `bizstatus` 조회기(가짜 명부/국세청)를 쓴다. 시세 비교·가족 관리는 로드맵(`available:false`).

## RC3 단일화 — #101 `/api/award/*` 호환 별칭과 canonical `/api/*`(v15) (2026-12-22)

`#101`(`app/award/*`)과 `#104`(B~H, `app/v15/*`)에 겹치던 판단·저장 로직을 **`app/v15/` 단일 규칙**으로 합치고 `/api/award/*`는 호환 어댑터로 남겼다. 응답 모양·기존 테스트는 그대로다(자세한 계약 비교표는 `docs/pm/UI_API_CONTRACT_V15.md` §16).

| 영역 | canonical (`app/v15/*` 저장 문서) | 호환 별칭 (`app/award/*` 어댑터) |
|---|---|---|
| 계약 검토·불리 표시 | `contract_ops.analyze_clauses` | `GET /api/award/passes/{id}/contract-review` (`contract_terms.py`) |
| 행동 기한 | `contract_ops.action_deadlines` | `GET /api/award/passes/{id}/deadlines`·`/deadline-impact` (`deadlines.py`) |
| 포트폴리오 | `portfolio.analyze` (`portfolio_state`) | `GET /api/award/pass-portfolio` (`portfolio.py`) |
| 답변 후속 | `replies.*` (`gmail_thread_link`·`counterparty_reply`·`reply_settlement`) | `/api/award/gmail/*` (`replies.py`) |
| 피드백·개인화 | `feedback.*` (`recommendation_feedback`·`personalization_setting`) | `/api/award/feedback`·`/personalization`·`/passes/{id}/recommendations` (`feedback.py`) |
| 월간 리포트 | `monthly_report.*` (`monthly_report`) | `GET /api/award/result-report` (`result_report.py`) |
| 양수 검토 | `transfer_review.review` (`transfer_review`) | `GET /api/award/passes/{id}/transfer-review` (`scope.py`) |

- 더 이상 쓰지 않는 #101 단독 저장 문서: `award_feedback`·`award_personalization`·`award_gmail_link`·`award_gmail_reply`.
- 회귀: `backend/tests/test_v15_unification_rc3.py` (같은 저장소·집계 1회·초안 1건·알림 미생성 확인).
- 승인 만료·재검증은 `#106` 계약(`Draft.verified_at`, 409 `approval_expired`, `POST /api/drafts/{id}/reverify`, 409 `stale`의 `reverify_issues`)을 따른다.

## 장터 두 사람 거래 (2026-12-23, `feat/market-two-party-deals`)

세션마다 따로 있던 장터 데이터를 공용 저장소(`app/market/registry.py`, 표 `market_store`)로 옮겼다. 한 사람이 판매자와 구매자를 모두 하던 예전 계약과 **호환되지 않는다**.

- **역할은 서버가 정한다.** 매물 주인이 판매자, 신청한 사람이 구매자다. 응답의 `my_role`·`is_mine`으로 알린다. 요청의 `party`·`sender`는 선택이며 내 역할과 다르면 403 `party_mismatch`.
- **공개 범위.** 동의해 공개한 매물·구해요 조건만 다른 사람에게 보인다. 신청·대화·협의·인계는 두 당사자만 읽는다. 남의 자료는 404로 답한다. 응답에 세션·계정 식별자를 넣지 않는다.
- **순서.** 신청 → 판매자 수락 → 대화·가격 협의(구매자가 시작) → 양쪽 승인 → 인계 → 양쪽 확인. 승인할 때 매물 상태·희망가·차단·다른 합의를 다시 확인한다.
- **연락처.** 전화번호 등은 가리고, 안전하게 가릴 수 없으면 422 `masking_failed`로 저장하지 않는다.
- **삭제.** 세션 삭제·비회원 로그아웃·계정 삭제 때 그 사람의 장터 자료를 함께 정리한다. 계정 삭제 응답에 `market` 요약이 붙는다.
- **문의·신고 삭제.** 계정 삭제·세션 삭제·비회원 로그아웃·게스트 만료 때 그 사람이 낸 문의·신고는 접수 번호·분류·처리 상태·시각만 남고 식별자와 내용(신고 대상·답변·처리 결과 포함)은 지워진다. 계정 삭제 응답에 `support` 요약(`tickets_anonymized`·`reports_anonymized`)이 붙는다. 게스트로 낸 접수 건은 로그인하면 그 계정으로 옮겨진다.

| 엔드포인트 | 바뀐 점 |
|---|---|
| `POST /api/market/listings/{id}/close` · `/wanted/{id}/close` | 신규. 내 글만 내린다 |
| `POST /api/market/negotiations` | `application_id` 추가. 수락된 신청이 있어야 한다 |
| `POST /api/market/negotiations/{id}/approve` · `/handover/{id}/confirm` | 내 몫만 처리한다 |
| `GET /api/market/matches` | 나와 다른 사람 사이의 짝만, 양쪽이 동의한 것만 |

- 알림 코드: `MARKET_APPLICATION`·`MARKET_MESSAGE`·`MARKET_NEGOTIATION`·`MARKET_HANDOVER`·`MARKET_MATCH` (앱 안 알림만, 외부 발송 없음).
- 이전 자료: 예전 세션별 매물은 비공개 초안으로 옮긴다. 혼자 만든 신청·대화는 옮기지 않는다.
- 한계: 시세 표본·신고·가격 알림은 아직 세션별이다. 만료된 비회원의 행은 숨겨지지만 자동으로 지워지지 않는다. 문의·신고 처리는 담당자 화면에서 한다(아래).

## 문의·신고 담당자 화면 (2026-12-23, `feat/support-admin`)

- `GET /api/admin/support` 신규. 헤더 `x-admin-token`이 서버의 `USAGE_ADMIN_TOKEN`과 같아야 한다. 키가 서버에 없으면 503 `admin_not_configured`, 틀리면 403 `admin_required`.
- 응답은 `open`(답할 일, 기한이 급한 순)·`done`(끝난 일, 최근 50건)·`done_total`. 작성자의 계정·세션 번호는 싣지 않고 `owner_kind`(`user`·`guest`·`deleted`)만 준다.
- `POST /api/support/tickets/{id}/status`·`/api/reports/{id}/status`: 작성자가 지운 접수 건은 409 `record_anonymized`. 답변을 저장하는 사이 삭제가 겹쳐도 지운 내용이 되살아나지 않게 읽기와 저장을 함께 잠근다. 이 잠금은 서버 프로세스 하나 안에서만 지켜진다.
- 화면: `/admin/support`. 키는 화면 메모리에만 두고 저장하지 않는다.

## 출시 보완 — 프록시 신뢰 · 가족 그룹 해체 · 장터 위치/매칭 정확도 · 점검 공유 링크 파기 (2026-12-23, `feat/launch-hardening-privacy-proxy`)

- **프록시 신뢰(S-07)**: `deploy/aws/compose.yml`의 기본 망을 `TTEDON_SUBNET`(기본 `172.30.0.0/24`)으로 고정하고, `setup.sh`가 `/opt/ttedon/.env`에 `TRUSTED_PROXY_HOPS=1`·`TRUSTED_PROXY_CIDRS=["172.30.0.0/24"]`·`SESSION_CREATE_LIMIT=10`을 넣는다. `Caddyfile`은 들어오는 `X-Forwarded-For`·`X-Forwarded-Proto`를 버리고 실제 연결 주소로 다시 채운다(`header_up`). 기존 서버는 `deploy/aws/README.md`의 "프록시 신뢰 설정"대로 `.env`에 같은 두 값을 넣고 `sudo ttedon up -d`.
- **가족 감사 로그 보관(S-10)**: `GET /api/internal/tick`을 실행할 때 `family_service.purge_expired_audits`가 보관 기간(`AUDIT_RETENTION_DAYS=365`)이 지난 가족 감사 로그를 지운다. 응답에 `family_audits_purged`(지운 건수)가 붙는다. `at`을 읽을 수 없는 기록은 지우지 않는다.
- **가족 그룹 해체(S-11)**: `DELETE /api/family/groups/{family_id}`(별칭 `POST /api/family/groups/{family_id}/dissolve`). 대표만 가능(그 외 403 `forbidden`). 진행 중 공유는 즉시 철회(`group_dissolved`), 초대 토큰은 삭제, 구성원은 제거 상태로 바꾸고 별칭·관계·계정 연결을 지운다. 감사 로그는 행위자·자유 입력만 익명화해 남긴다. 계정과 다른 가족은 그대로다. 응답 `{family_id, dissolved, dissolved_at, revoked_share_ids, invites_removed, members_removed, audits_scrubbed, account_deleted:false, effective:"immediate"}`. 화면 `/family`에 대표용 "가족 그룹 해체" 버튼(확인 창).
- **내 위치 반경 검색(F06-03)**: `POST /api/market/listings`에 선택 `lat`·`lng`를 더한다(둘 다 필요, 소수 둘째 자리 ≈1km 격자로 반올림 저장, 응답 `approx_lat`·`approx_lng`·`location_precision:"approx_0.01deg"`). `GET /api/market/listings?lat=&lng=&radius_km=`(기본 5km, 0~50km)는 하버사인 거리로 가까운 순 정렬하고 `distance_km`(소수 첫째 자리)를 붙인다. 위치가 없는 매물은 반경 검색에서 빠진다. `location_filtered`·`location`·`location_note` 응답. 화면 `/market`에 "내 위치로 찾기"·반경 선택(1/3/5/10km).
- **매칭 정확도 기록(F06-04)**: 성립한 매칭 쌍을 `market_match_log`(`listing_id|wanted_id` 결정형 키)에 1건으로 기록한다(점수·내역·시각·결과만). `POST /api/market/matches/feedback` `{listing_id, wanted_id, outcome: interested|not_interested|deal_agreed}` — 내가 당사자이고 양쪽 동의가 살아 있는 매칭만(아니면 404 `match_not_found`, 동의가 닫혔으면 409 `match_not_consented`). 양쪽 합의가 확정(`approve`)되면 `negotiation_agreed`로 `deal_agreed`가 자동 기록된다. `GET /api/market/matches/accuracy`는 개인 식별자 없이 `total_matches`·`decided`·`unrated`·`outcomes`·`positive_rate`·`deal_rate`·평균 점수·`sample_sufficient`(응답 5건 미만이면 비율 `null`)를 돌려준다. 매물·희망 삭제 시 그 매칭 기록도 지운다.
- **점검 공유 링크 즉시 파기(S-16 잔여)**: `POST /api/check/{id}/share`가 만든 점검 공유 링크(`/api/r/{token}`)는 계정 삭제·세션 삭제·게스트 로그아웃·게스트 세션 만료·비회원 점검 TTL 만료 때 즉시 삭제된다(응답 캐시도 무효화). 게스트로 만든 링크는 로그인하면 그 계정으로 옮겨진다. 계정 삭제 응답에 `check_shares.links_deleted`가 붙는다. 비회원 링크의 `expires_at`은 점검이 정리되는 시각(임시 보관 종료 + 1시간)이고 `ttl_days`는 0이다. 점검을 계정에 저장(`claim`)하면 만든 날부터 30일로 늘어난다.

## 점검·장터 보완 (2026-12-23, `fix/review-findings-2`)

- `POST /api/check/{check_id}/listing` `{vendor?, amount?, remaining?}`: 매물에서 빠진 칸을 **같은 점검**에 채운다. 응답은 점검 조회와 같다. 점검 번호·결제·공유 링크와 먼저 채운 칸은 그대로다. 금액을 읽지 못하면 `listing.override_errors.amount`. 소유자가 아니면 404, 보관이 끝났으면 410.
- `GET /api/market/listings` 반경 검색 응답에 `without_location_count`(위치가 없어 빠진 매물 수)를 더한다. 반경 검색이 아니면 `null`.
- 사업자 상태가 연습용 명부(`source: "fake"`)에서 나왔으면 문구에 국세청 결과라고 적지 않는다. 명부에 없는 번호의 `label`은 "확인하지 못했어요"다. `status`·판정 값은 그대로다.

## 환불 규칙·자동 수집 한도·보관 기간 (2026-12-23, `fix/review-findings-3`)

- **유료 열람 기록**: 유료 항목을 실제로 내려 주는 모든 응답을 열람으로 남긴다. 점검 조회·칸 채우기·계정으로 옮기기(`check_view`), PDF(`report_pdf`), 목표 초안(`goal_draft`), 유료 공유 링크(`share_view`). 열람한 결제는 환불할 수 없다.
- **`POST /api/check/{check_id}/unlock` 응답 변경**: `payment_id`로 연 경우 `paid: true`, `preview: true`이고 유료 항목은 싣지 않는다. 내용은 `GET /api/check/{check_id}`로 읽는다. 결제 없는 테스트 모드 해제는 전과 같다. 선택 값 `share_token`·`visitor_id`를 받는다.
- **`POST /api/r/{token}/events`**: `stage: "paid"`는 422 `paid_stage_server_only`. 공유 링크를 연 방문자가 자기 점검을 결제로 열 때 서버가 센다. 집계는 `source: "unlock"`인 paid만 센다(예전 기록은 지우지 않고 제외).
- **`POST /api/ingest/tokens`**: 쓰는 토큰 5개까지(409 `too_many_tokens`), 하루 10개까지(429 `token_daily_limit`). 이벤트 수신은 한 사람의 토큰을 모두 합쳐 하루 500건까지(429 `owner_daily_limit_exceeded`).
- **보관 기간**: 받은 알림·중복표·폐기한 토큰 90일, 사람별 기록 1년(마지막 변경 기준, 1년 지난 항목은 먼저 삭제). 서버 시작 때, `POST /api/internal/tick` 때, 앱 안 스케줄러가 켜져 있으면 한 시간마다 지운다. tick 응답에 `ingest_purged`가 붙는다. 가족 감사 로그 정리도 앱 안 스케줄러에서 함께 돈다.
- **`POST /api/loans/read-capture`** (multipart `file`, `consent_external`): 카톡 캡처에서 글자만 읽어 `{text, saved: false}`로 돌려준다. 원본과 읽은 글은 저장하지 않는다. 415·422·428·429.
- 차용 응답에 `relation_label`, 이용권 묶음 응답에 `unusable_reason`(`closed`·`all_used`·`expired`)을 더한다.
