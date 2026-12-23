# 자동 수집(받아 적기) — iOS 단축어 · Android 알림 리스너

OS가 허락한 통로로 들어온 돈 얘기를 사람별 누적 타임라인에 쌓는다.
비공식 카카오톡 스크래핑·계정 접근은 하지 않고, 외부 유료 API·LLM 호출도 없다(결정형 규칙만).

- 화면: `/settings/automation` (`frontend/app/settings/automation/`)
- 코드: `backend/app/ingest/` (`store.py` · `masking.py` · `classify.py` · `timeline.py` · `service.py`), `backend/app/api/ingest.py`

## API

| 메서드 | 경로 | 인증 | 하는 일 |
| --- | --- | --- | --- |
| POST | `/api/ingest/tokens` | 세션 쿠키 | 수신 토큰 발급. 원문(`tdi_…`)은 이 응답에서 **한 번만** 보이고 저장소에는 SHA-256 해시만 남는다 |
| GET | `/api/ingest/tokens` | 세션 쿠키 | 내 토큰 목록(원문 없음) · 오늘 사용량 `used_today / daily_limit` |
| DELETE | `/api/ingest/tokens/{token_id}` | 세션 쿠키 | 토큰 폐기(즉시 401 `token_revoked`) |
| POST | `/api/ingest/event` | `Authorization: Bearer <토큰>` (또는 `X-Ingest-Token`) | 이벤트 하나 받기. 세션 쿠키 없이 호출 |
| GET | `/api/ingest/events?limit=20` | 세션 쿠키 | 최근 받은 이벤트(마스킹된 근거만) |
| GET | `/api/ingest/timelines` | 세션 쿠키 | 사람별 누적 타임라인 |

### 토큰
- `daily_limit` 1~500(기본 100), `label` 40자 이하. `token_id`(`itk-…`)는 목록·폐기에 쓴다.
- 게스트 세션은 24시간 뒤, 로그인 계정은 계정을 지울 때까지. 게스트로 만들고 로그인하면 계정 소유로 승계된다.
- 계정 삭제(`DELETE /api/account`)·세션 삭제(`DELETE /api/session`)·게스트 로그아웃·게스트 만료 시
  그 소유자의 토큰·이벤트·타임라인·중복표를 바로 파기한다(`purge_owner`).

### 이벤트 요청 (`POST /api/ingest/event`)
```json
{
  "source": "ios_sms",
  "sender_name": "김민수",
  "text": "50만 원 빌려줄 수 있어?",
  "occurred_at": "2026-12-23T09:00:00+09:00",
  "external_id": "msg-0001"
}
```
- `source`: `ios_sms` | `ios_email` | `ios_share` | `android_notification` (그 밖은 422)
- `sender_name`·`occurred_at`·`external_id`는 선택. 4000자 넘는 `text`, 여분 필드는 422.
- **멱등성**: 같은 소유자·source·`external_id`가 다시 오면 200 `duplicate: true`로 기존 결과를 돌려주고
  새로 쌓지 않는다(하루 한도도 차감하지 않는다). `external_id`가 없으면 source·이름·시각·본문 해시로 판별한다.
  시각도 없으면 같은 사람의 같은 내용이 10분 안에 다시 올 때 다시 보낸 것으로 본다.
- **하루 한도**: 토큰별 KST 하루 기준. 넘으면 429 `daily_limit_exceeded` + `limit`·`used`·`retry_after_s`.

### 원문 최소화
- 분류는 들어온 원문으로 하되, 저장·응답에는 `masking.mask_text()`를 거친 **마스킹 근거 한 줄(300자)** 만 쓴다.
- 가리는 것: 주민번호, 카드번호, 전화번호, 이메일, 계좌번호(하이픈 묶음·10자리 이상 숫자). 금액(`500,000원`)은 그대로 둔다.
- `general_ignore`(광고·날씨·인증번호·무관) 이벤트는 **보낸 사람과 텍스트를 저장하지 않는다**(받은 시각·통로·분류만, 목록에는 '무시'로 표시).
- 보낸 사람 자리에 전화번호·이메일이 오면 `번호 끝 1234`·`***@example.com`으로 바꿔 저장하고, 사람은 해시 키로 묶는다.

### 결정형 1차 분류 (`classify.py`)
| 카테고리 | 의도 | 예 |
| --- | --- | --- |
| `pass_payment` | `pass_payment` | `500,000원 일시불 승인 12/23 09:41 - 헬스장` → 금액 500000 · 업체 헬스장 |
| `refund_closure` | `refund_closure` | `운영을 종료합니다`, `160,000원 환불 예정` |
| `loan` | `loan_request` | `50만 원 빌려줄 수 있어?` → 500000 |
| `loan` | `loan_request` | `50만원만 빌려줘 다음 달 10일에 갚을게` → 500000 · 기한 2027-01-10 |
| `loan` | `loan_due_update` | `다음 달 15일까지 갚을게` → 기한 2027-01-15 |
| `loan` | `loan_repayment` | `30만 원 보냈어`, `20만 원 입금했어` |
| `general_ignore` | `ignored` | `(광고)`, `날씨`, `인증번호`, 잡담 |

금액은 `원/만/천` 단위가 붙은 숫자만(가장 큰 값) 본다. 기한은 `다음 달 N일`·`이번 달 N일`·`N월 N일`·`N일`·`내일/모레`를
메시지 날짜(KST) 기준으로 해석한다.

### 사람별 누적 타임라인 (`timeline.py`)
`sender_name`을 공백·대소문자만 다듬은 키로 묶어 한 사람의 타임라인에 항목을 쌓는다.

- `loan_request` → `loan_candidate`(원금·잔액=금액, 상태 `candidate`)
- `loan_due_update` → `loan_due_update`(기한 갱신, 상태 `active`)
- `loan_repayment` → `loan_repayment`(갚은 돈 누적, 잔액 = max(원금−갚은 돈, 0), 0이면 `repaid`)
- 남은 잔액이 있는데 또 `loan_request` → `loan_reask_warning`(경고만, 원금은 늘리지 않음, `follow_up.status = awaiting_approval`)

각 항목에는 `evidence`(마스킹 근거 한 줄) · `requires_approval: true` · `auto_executed: false`가 붙는다.
**타임라인 업데이트만 자동**이고 답장·송금·상대에게 요청은 사용자가 승인하기 전에는 아무것도 실행하지 않는다(outbox 0건).

## iOS 단축어 3스텝 (화면 안내와 같은 내용)
1. **연결**: 단축어 앱 > 떼돈 > 내 단축어에서 `URL의 콘텐츠 가져오기` 동작 하나로 `POST {화면 주소}/api/ingest/event`,
   헤더 `Authorization: Bearer <수신 토큰>`, 본문 JSON에 `source`·`sender_name`·`text`·`occurred_at`·`external_id`.
2. **트리거**: 메시지 수신 시(보낸 사람 지정) / 이메일 수신 시 / 뒷면 이중 탭·공유 시트.
   카톡 앱 알림은 iOS 단축어 트리거로 열 수 없어 대화 화면 캡처 + 공유 시트를 권한다.
3. **연결 확인**: 화면의 ‘이 토큰으로 연결 확인’(샘플 이벤트, 토큰마다 고정 `external_id`) 또는 단축어 한 번 실행.

## Android 알림 리스너 (예정 · 3단계)
- 준비물: 네이티브 앱(WebView 껍데기 가능) + `NotificationListenerService`, Google Play 민감 권한 심사,
  기기 안 1차 필터(돈 키워드·금액만 통과), 삼성 절전 해제 안내.
- 받지 못하는 때: 무음·알림 끄기, 실시간 대화 열람 중, 미리보기 꺼짐.
- 수신 주소는 iOS와 같은 `POST /api/ingest/event` (`source: android_notification`).
