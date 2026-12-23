# 업무일지 — PRD129 마지막 3건: F11-05 음성 등록 · B02 외부 매물 입력 · E03 모델 라우팅 · 12/23

- 브랜치 `feat/prd129-last3-voice-b02-routing`, 기준 `main` `62bbb44`(PR #35 머지 뒤).
- 외부 유료 API 호출 0, `voice-model-v1`/`seastar105` 연결 없음, `.github/workflows/` 변경 없음.
- S 시나리오 기대값과 필수 안전 사례는 바꾸지 않았다.

## 항목별 결과

| 항목 | 서버 | 화면 | 테스트 | 내용 |
|---|:-:|:-:|:-:|---|
| F11-05 음성 등록 | 🟡 | ✅ | ✅ | `GET/POST /api/voice/registrations`, `DELETE /api/voice/registrations/{id}`. 동의 필수(422 `consent_required`), 샘플 형식·크기·매직 바이트·길이 검증, 동의 기록(버전·시각·범위·안내문 해시)과 샘플 메타(형식·크기·길이·sha256)만 저장(원본 파일 미보관). 상태는 정직하게 `external_pending`·`synthesis_ready=false`, 모델 호출 없음. 계정 삭제 응답에 `voice_registrations.deleted`를 남기고 세션 저장소와 함께 파기. 설정 화면에 신청·동의·목록·철회/삭제 UI 추가. 서버 🟡는 실제 복제·합성 모델 연결이 법무 확인 전이기 때문 |
| B02 외부 매물 입력 | ✅ | ✅ | ✅ | `backend/app/check/listing.py` 결정형 추출(업체·금액·양도비·남은 횟수·유효기간), `record['listing']`으로 `analyze`·`GET /api/check/{id}` 응답에 포함. 빠진 칸(`vendor/amount/remaining`)은 질문(`asks`)으로 물어보고 사용자가 채운 값을 `listing`으로 다시 보내 재점검(글·업로드 파일 모두). 외부 링크는 열지 않고 감지만(`external_link_opened=false`). 화면은 `/check`·`/check/listing` 결과에 `CheckListingIntake` 추가 |
| E03 모델 라우팅 | ✅ | – | ✅ | `backend/app/llm_routing.py` 결정형 난도 규칙(글 길이·조항/줄 수·복합 신호 낱말·이전 대화 턴) → simple/standard/complex. env `OPENAI_MODEL_SIMPLE/STANDARD/COMPLEX` 미설정 시 `OPENAI_MODEL` 단일 모델로 폴백. 공지 분류기·Personal·음성 대화(Luna)·요청서 작성기·메인 에이전트·goals에 연결, 매 호출 `llm_route` 로그(본문·개인정보 미포함) |

- `docs/pm/PRD_129_STATUS.md`: **115 / 129 = 89.15%** (직전 113/129=87.60%에서 B02·E03 +2). 실환경 0/129 그대로.
- F11-05는 서버 🟡를 유지해 코드 완료 수에 넣지 않았다.

## 검증

| 증거 종류 | 확인한 것 | 결과 |
|---|---|---|
| 백엔드 정적 | `uv run ruff check .` · `ruff format --check .` | 통과 |
| 백엔드 테스트(신규·관련) | `test_llm_routing.py`(17), `test_check_listing_b02.py`(14), `test_voice_registration.py`(17, 16 passed + 1 skip), 기존 `test_check_api`·`test_check_extensions_1223`·`test_env_example_contract`·`test_voice_api`·`test_voice_luna_chat`·`test_live_model_request`·`test_graph`·`test_account_delete`·`test_personal_host` | 289 passed, 7 skipped(로컬 Postgres 없음) |
| 백엔드 전체 | `pytest -q` | 3,544 passed, 224 skipped, 1 failed(`test_voice_hardening.py::test_concurrent_requests_never_exceed_budget` — 실행 환경 `can't start new thread`, 단독 재실행 1 passed) |
| 프런트 | `npm test` · `npm run lint` · `npm run build` | 339 passed · 오류 없음 · 빌드 성공 |
| CI (PR #36) | backend · frontend(lint·build) · final-integration · validate · Vercel | 통과 — 백엔드 **3,766 passed·3 skipped**, PM 128 passed, browser skipped |
| 브라우저·LIVE | 실행하지 않음 | 유료 호출·실배포·음성 복제 모델 호출 0 |

## 한계

- 실제 음성 복제·합성 모델 추론은 법무 확인 전이라 하지 않았다. F11-05는 등록 신청·동의·메타 검증·철회/삭제까지다.
- B02는 글·PDF·사진 점검 경로에서 추출·빠진 칸 묻기·재점검을 테스트로 확인했다. 실제 외부 마켓 링크를 여는 기능은 외부 접근 정책 승인 전이라 넣지 않았다.
- E03은 난도별 모델이 실제로 다른 모델일 때 선택되는 것을 가짜 ChatOpenAI로 확인했다. 실제 유료 모델 호출 비교는 하지 않았다.
