# WORKLOG — PRD 129 Track A · 이용권·증빙·업체 비교·검색

- 날짜: 2026-12-23
- 브랜치: `feat/prd129-a-pass-evidence-compare` (base `main` `233179d`)
- 범위: PRD 129 중 서버·화면·테스트가 비어 있던 6건. 외부 유료 API 호출 0, `main` 직접 push 없음, `.github/workflows/` 변경 없음.

## 담당 요구사항과 구현

| 번호 | 요구사항 | 서버 | 화면 | 테스트 |
|---|---|---|---|---|
| F01-04 | 복합 이용권(횟수+기간) 전용 잔여·소멸 계산·표시 규칙 | `app/passes/composite.py` · `GET /api/passes/{id}/balance` · `GET /api/hybrid-balances` | `/passes/[id]/balance` · 이용권 상세의 「복합 이용권 계산」 접힘 | `tests/test_prd129_a_pass_tools.py` · `lib/pass-tools.test.ts` |
| F01-07 | 휴회·연장 상태·기간 이력 저장 | `app/passes/pauses.py` · `GET·POST /api/passes/{id}/pauses` · `POST /api/passes/{id}/pauses/{pause_id}/end` | `/passes/[id]/pause` 재작성(기록·이력·중도 종료) | `tests/test_prd129_a_pass_tools.py` · `lib/pass-tools.test.ts` |
| F03-07 | 같은 업종 업체 나란히 비교 | `app/market/vendor_compare.py` · `GET /api/market/vendors/compare` | `/market/vendors/compare` · `/market/prices`에서 입구 연결 | `tests/test_prd129_a_pass_tools.py` · `lib/pass-tools.test.ts` |
| F04-08 | 사건·이용권 증빙을 ZIP 한 파일로 | `app/v15/evidence_bundle.py` · `POST·GET /api/evidence-bundles` · `GET /api/evidence-bundles/{id}/download` | 사건 화면「이 사건 증빙 ZIP으로 받기」·이용권 증빙 패널·`/evidence` | `tests/test_prd129_a_pass_tools.py` |
| F09-07 | 증빙 묶음(승인 문서 묶음 외 증빙 ZIP) | 위 `evidence_bundle.py`와 같은 API | 위와 같은 화면 | 위와 같은 테스트 |
| F09-06 | 증빙 원문 키워드 검색 | `app/v15/evidence_search.py` · `GET /api/evidence-items/search` | `/evidence` 검색 화면 | `tests/test_prd129_a_pass_tools.py` |

### F01-04 복합 이용권 계산 규칙
- 종류: `hybrid`(total_sessions + expires_on) · `count` · `period` · `unknown`.
- 남은 횟수 = total − used(0 미만 없음), 남은 기간 = (expires_on − as_of).days.
- 먼저 끝나는 조건(`limiting.factor`): 남은 횟수 0 → `count`, 만료 지남 → `period`, 아니면 기존 `prevention.predict_pace`(또는 입력한 `pace_per_week`)로 다 쓰는 날(`exhaust_on`)과 만료일을 비교. 기록이 부족하면 `unknown`으로 두고 단정하지 않음.
- 상태: `active` · `paused` · `exhausted` · `expired_with_remaining` · `done` · `unknown`, 충돌(`count_exhausted_with_period_left`, `expired_with_remaining`)과 표시 규칙 4줄(`rules`)을 함께 내려줌.
- 휴회 중이면 기간이 멈춘 상태로 표시하고 `active_days_left`(휴회 종료 다음 날부터 만료일까지)를 따로 계산.

### F01-07 휴회·연장 이력
- 저장: `pass_pause` 문서(doc_id = `pause_id`). 상태는 저장하지 않고 오늘 날짜로 계산(`scheduled` · `active` · `ended` · `canceled` · `applied`).
- 기록 시 같은 lock 안에서 `contract.expires_on`을 `days`만큼 미루고 `contract.version` +1. `expected_version`이 다르면 409 `stale`.
- 휴회는 `starts_on` + `days`(양끝 포함) 또는 `ends_on`. 겹치는 휴회는 409 `pause_overlap`. 만료일 없는 이용권은 422 `expires_on_required`.
- 중도 종료: 남은 날수만큼 만료일을 되돌리고 `returned_days` 기록. 끝난 기록은 이력에 남음.

### F03-07 업체 비교
- 입력: `vendor_ids`(최대 4, 같은 업종만 — 다르면 422 `mixed_industries`) 또는 `industry`(+region/district/neighborhood, 최대 8).
- 비교 항목 6개: 사업자 상태 · 가격 표본 · 희망가 중앙값 · 회당 중앙값 · 양도 매물 · 내 이용권.
- 가격 표본(공개 표본 + 검증된 제보)이 3건 미만이면 중앙값만 보여 주고 순위에서 제외(`rankable=false`).
- 요약: `cheapest`, `cheapest_per_session`, `most_samples`, `most_listings`, `highlights`. 없는 값을 지어내지 않음.

### F04-08 · F09-07 증빙 묶음(ZIP)
- `POST /api/evidence-bundles {pass_id | case_id | evidence_ids, title?}` → `bundle_id` · `download_url` · `items[]` 기록.
- `GET /api/evidence-bundles/{id}/download` → `application/zip`, `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`.
- ZIP 구성: `README.txt`, `manifest.json`(원본 파일 미보관 `has_original_files=false`), `pass_summary.txt`, `case_summary.txt`, `evidence/NN_<안전한 이름>_<id>.txt`(마스킹 원문·핵심 정보·충돌). 파일 이름은 경로 구분자·`..` 제거.
- 원본 사진·PDF는 저장하지 않으므로 마스킹 원문(`pass_intake.source_text_masked` · 수동 증빙 `evidence_text` · 300자 `text_excerpt`)을 담는다. 없는 원본을 있는 척 채우지 않음.

### F09-06 증빙 검색
- `GET /api/evidence-items/search?q=&pass_id=&kind=&status=&limit=`.
- 검색 대상: 업로드 문서의 마스킹 원문 전체(`pass_intake`), 수동 증빙의 마스킹 원문(`evidence_text`, `evidence_links.register_evidence`에서 300자 초과 시 PII 마스킹해 보관), 파일 이름, 핵심 정보. `text_source`로 무엇을 검색했는지 밝힘.
- 키워드 여러 개는 AND. 띄어쓰기를 뺀 형태로도 한 번 더 비교. 스니펫과 강조 구간(`highlights`) 반환.
- 라우터 등록: `pass_tools.router`를 `v15.router` 앞에 두어 `/api/evidence-items/search`가 `/api/evidence-items/{evidence_id}`에 먹히지 않게 함.

## 바뀐 파일
- 서버: `backend/app/api/pass_tools.py`(새 라우터), `backend/app/passes/composite.py`, `backend/app/passes/pauses.py`, `backend/app/market/vendor_compare.py`, `backend/app/v15/evidence_bundle.py`, `backend/app/v15/evidence_search.py`, `backend/app/v15/evidence_links.py`(검색용 원문 보관 1곳 추가), `backend/app/main.py`(라우터 등록).
- 화면: `frontend/components/pass-balance.tsx`, `frontend/components/evidence-bundle-button.tsx`, `frontend/app/passes/[id]/balance/*`, `frontend/app/passes/[id]/pause/pause-client.tsx`, `frontend/app/market/vendors/compare/*`, `frontend/app/evidence/*`, `frontend/app/passes/[id]/pass-view.tsx`, `frontend/app/passes/page.tsx`, `frontend/components/evidence-panel.tsx`, `frontend/components/case-screen.tsx`, `frontend/app/market/prices/price-tools-client.tsx`, `frontend/lib/api.ts`, `frontend/lib/pass-tools.ts`, `frontend/styles/pass-tools.css`, `frontend/app/globals.css`.
- 테스트: `backend/tests/test_prd129_a_pass_tools.py`(16건), `frontend/lib/pass-tools.test.ts`(6건).

## 검증
- `ruff check .` · `ruff format --check .` 통과(backend).
- `pytest -q tests/test_prd129_a_pass_tools.py` → 16 passed.
- `pytest -q` 전체 → 3428 passed, 213 skipped. 1건(`test_voice_hardening.py::test_concurrent_requests_never_exceed_budget`)은 이 작업 환경의 스레드 한도(`RuntimeError: can't start new thread`)로 실패했고 단독 재실행에서는 통과함.
- 93-case 평가 러너 + `regression_gate.py`: 변경 전후 출력이 같음(`counts 54/28/0/11`, 기존 `EXEC-02` 회귀는 `main`에서도 동일하게 재현됨).
- `npm ci` · `npm run lint` · `npm test`(276 passed) · `npm run build` 통과(새 경로 `/evidence`, `/market/vendors/compare`, `/passes/[id]/balance` 생성 확인).
- CI(`backend`, `frontend`, `final-integration`)는 Draft PR 생성 뒤 확인.
