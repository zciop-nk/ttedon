# 계약서 OCR 보완 가이드 (2026-12-22, `feat/v15-contract-ocr-complete`)

기준: PR `#93` HEAD `c0101c60f45b59c9120e534bcacbcd85eebfd2bb` 위 독립 브랜치.
`#92`·`#93`·`#94`·`main`·`expected_cases_v1_4.json`은 수정하지 않았다.

## 1. 무엇이 바뀌었나 (요청 12항목)

| # | 요청 | 구현 | 확인 |
|---|---|---|---|
| 1 | Vision 성공 시 `text=""` 버그 | `OpenAIVisionParser`가 응답 JSON의 `text`(계약서 원문)와 `fields`를 분리해 둘 다 보존. `ParsedDocument.text`·`pages[].text`에 원문이 남고 조항 추출·마스킹·비교 UI까지 연결 | `test_vision_success_preserves_full_text_pages_and_fields`, `test_vision_text_only_response_is_kept` |
| 2 | 모바일 카메라 촬영·갤러리 선택 | `/register/upload`에 `capture="environment"` 후면 카메라 입력(`#doc-camera`)과 촬영 강제 없는 갤러리·파일 입력(`#doc`)을 분리, 고른 사진 미리보기 | 브라우저 검증 390/1280 |
| 3 | 회전·잘림·흐림 처리 | `app/passes/image_prep.py`: EXIF 방향 보정(1~8), 긴 변 2000px 리사이즈, 라플라시안 분산 흐림 점수(기준 80), 테두리 잉크 비율로 잘림 의심, 재촬영 경고 | `test_image_preprocess_exif_rotate_resize_blur_and_crop` |
| 4 | GPT-6 Luna Vision 지원 검증 구조 | `app/passes/vision_probe.py` + `scripts/ocr_vision_probe.py`(기본 dry-run, `--live`만 실제 호출). 모델 목록 + 최소 Vision 요청 둘 다 성공해야 `supported`; 키 없음/dry-run은 `unverified`. `GET /api/ocr/capability`는 항상 `verified:false`로 정직 표시 | `test_vision_probe_dry_run_and_live_contract`, `test_ocr_capability_endpoint_is_honest_about_unverified` |
| 5 | 페이지·조항·원문 영역 좌표(bbox) | `pages[].width/height`, `pages[].lines[{text,bbox,confidence,char_start,char_end}]`, 조항 `bbox`(줄 bbox 합집합), `field_evidence{page,char_start,char_end,bbox,confidence}`를 저장·API·화면(좌표 박스맵, 활성 필드 강조)에 연결 | `test_multipage_pdf_splits_text_layer_and_pending_scan`, `test_paddle_fake_installed_preserves_bbox_lines_and_low_confidence`, E2E `bbox_map_present` |
| 6 | 스캔 PDF·여러 페이지 OCR | `app/passes/pdf_ocr.py`(pypdf+pypdfium2): 쪽별 텍스트층/빈 쪽 판별. 텍스트 있는 쪽은 `text_layer`, 스캔 쪽은 렌더링 후 Vision/Paddle로만 OCR. 쪽별 `ocr_status` 추적, 실패 쪽 목록 경고, 최대 20쪽 제한 안내 | `test_multipage_pdf...`, `test_vision_pdf_ocrs_only_scanned_pages` |
| 7 | PaddleOCR 등 무료 한국어 OCR 대안 | `PaddleOcrParser`(로컬·비외부, Apache-2.0). 미설치면 `ocr_status="unavailable"` + 설치 안내만 돌려주고 성공 위장 금지. `OCR_ENGINE=paddleocr`로 선택 | `test_paddle_adapter_missing_is_unavailable_not_success`, fake 엔진 테스트 |
| 8 | 원문 ↔ 추출 필드 나란히 비교 UI | `components/ocr-compare.tsx`: 데스크톱 2단(원문/추출 항목), 모바일 전환 탭, 불확실 필드 배지·안내·목록, 필드 선택 시 원문 문자 범위 `<mark>` + bbox 박스 강조 | `lib/ocr-compare.test.ts`, E2E 390/1280 |
| 9 | 인식 실패·불확실 표시·사용자 수정·이력 | `field_meta`의 `uncertain/reason`(누락·저신뢰·규칙 추출 등), `PassFields` 강조·이유 표시, 초안 확인·PATCH 수정마다 `diff_draft`로 `edits`/`revisions` 보존(`GET /api/passes/{id}/ocr-record`) | `test_uncertain_fields_user_edits_and_ocr_record_api` |
| 10 | 외부 API 전송 전 개인정보 보호 | 외부 Vision 파서는 `consent_external=true` 없으면 428 + 호출·과금 0. 업로드 화면 동의 체크박스·차단 문구. 저장 전 마스킹(주민번호·전화·카드·이메일·계좌, 전각/비분리 하이픈 포함)과 fail-closed. 원본 파일·파일명은 외부에 보내지 않음(파일명은 요청에 안 실림) | `test_external_vision_requires_consent_before_send_and_charge`, `test_pii_masking_catches_unicode_hyphens...`, E2E gate |
| 11 | 한글 계약서 OCR 정확도 평가 하네스 | `scripts/ocr_accuracy.py` + 합성 한글 계약서 3종(`tests/fixtures/ocr/samples.json`). 원문 CER·필드 정확 일치. `real_ocr_executed`/`measured`로 실제 OCR과 샘플 기준선을 분리 표시 | `test_accuracy_harness_cer_exact_match_and_honest_flags` |
| 12 | 전체 흐름 브라우저 검증 | `docs/pm/qa/ocr-1222/verify.py` Playwright: 390·1280에서 촬영/업로드 → 정직 표시 → 비교·수정 → 등록 → AI 관리 시작(등록 알림 N01·이용권 활성·읽기 기록) | `docs/pm/qa/ocr-1222/browser-log.json` |

## 2. OCR 상태 계약 (`ocr_status`)

| 값 | 의미 | `ocr_measured` |
|---|---|---|
| `recognized` | 실제 OCR/Vision 엔진이 글자를 읽음 | true |
| `text_layer` | 디지털 PDF 텍스트층 추출 (OCR 아님) | false |
| `stub_text` | 규칙 기반 텍스트 추출 (OCR 아님) | false |
| `ocr_pending` | 실제 OCR 미실행(예: 키 없이 사진 업로드) — 필드 비움 | false |
| `unavailable` | 고른 OCR 엔진 미설치/미설정 | false |
| `failed` | 엔진 호출 실패 | false |

- 규칙 stub은 **이미지(JPG/PNG/WEBP)를 글자처럼 해석하지 않는다.** 사진 업로드 시 필드는 비어 있고 "직접 입력" 안내가 나온다.
- Drive 가져오기(`/api/connectors/drive/import`)도 같은 기록·마스킹·상태를 쓰고, 외부 Vision 파서는 동의 게이트를 거칠 수 없으므로 428로 막는다.

## 3. PaddleOCR(무료·로컬) 설치와 라이선스

- 라이선스: **Apache-2.0** (로컬 실행, 외부 전송 없음, 비용 없음).
- 설치(선택): `pip install paddleocr paddlepaddle` 후 `OCR_ENGINE=paddleocr`(또는 `auto`에서 키가 없으면 설치돼 있을 때 자동 선택).
- 미설치면 `PaddleOcrParser.parse`가 `ocr_status="unavailable"`, `measured=false`, 설치 안내 경고를 돌려준다. **성공으로 위장하지 않는다.**
- v2(`[[poly,(text,conf)]]`)·v3(`rec_texts/rec_scores/dt_polys`) 결과를 모두 줄 단위로 정규화하며, 줄 `bbox`·`confidence`를 그대로 보존한다. 0.75 미만 줄이 걸린 필드는 `low_confidence`로 표시한다.
- 다른 무료 대안: Tesseract(`pytesseract`, Apache-2.0)도 같은 `DocumentParser` 인터페이스로 추가 가능(이번 변경엔 미포함).

## 4. GPT-6 Luna Vision probe

```sh
cd backend
uv run python scripts/ocr_vision_probe.py          # dry-run: 네트워크 없음, status=unverified
OPENAI_API_KEY=... uv run python scripts/ocr_vision_probe.py --live   # 실제 확인 (미세 과금)
```

- `unverified`(키 없음/dry-run) · `supported`(모델 목록에 있고 최소 Vision JSON 응답 성공) · `unsupported`(모델 없음/거절) · `error`(인증·네트워크).
- 키 값은 출력하지 않는다. `GET /api/ocr/capability`의 `vision`은 항상 `verified:false, status:"unverified"`이며 `paddleocr.installed`, `rule_stub.is_real_ocr:false`를 함께 알려 준다.

## 5. 개인정보 보호 정책 (외부 전송 포함)

1. **동의 게이트**: 외부 Vision 파서(`external=True`)는 요청에 `consent_external=true`가 없으면 428 `external_ocr_consent_required`. 이때 네트워크 호출·OCR 호출 한도 차감 모두 0. 화면은 동의 전 업로드 버튼을 잠근다.
2. **보내는 것**: 원본 이미지 bytes만. 파일명·사용자 ID·세션 쿠키는 전송 요청에 넣지 않는다. Vision 프롬프트는 주민번호·계좌·전화·이메일을 `***`로 가려 적으라고 지시한다.
3. **저장 전 마스킹**: Vision/Paddle/규칙 모두 응답을 `mask_pii`로 가린 뒤 저장한다. 대상: 주민등록번호, 휴대전화(하이픈 유무), 카드번호, 이메일, 계좌번호. ASCII·전각·비분리(U+2010/2011/2012/2013/2014/2212) 하이픈을 모두 인식한다. 사업자등록번호는 공개 정보라 남긴다.
4. **fail-closed**: 마스킹 뒤에도 패턴이 남으면 원문·쪽·조항·필드근거를 저장하지 않는다(`intake_record_to_disk_safe`가 한 번 더 검사).
5. **원본 파일 미저장**: 업로드 원본 bytes를 디스크에 남기지 않는다.
6. **로컬 엔진**: 규칙 stub·PaddleOCR은 외부 전송이 없어 동의 게이트가 필요 없다.

## 6. 정확도 평가 하네스

```sh
cd backend
uv run python scripts/ocr_accuracy.py --engine rule_text --out /workspace/downloads/ocr-accuracy-sample-report.json
uv run python scripts/ocr_accuracy.py --engine paddleocr     # 설치돼 있을 때만 실측, 아니면 not_run
uv run python scripts/ocr_accuracy.py --engine openai_vision --live --yes-cost   # 유료 호출 명시 승인 필요
```

- 샘플: `tests/fixtures/ocr/samples.json` — **합성(가짜) 한글 계약서 3종**(`synthetic: true`).
- 지표: 원문 CER(공백 정규화 후 편집거리/기준 길이), 필드 exact match(35개 필드).
- `rule_text` 기본 결과: `real_ocr_executed=false`, `measured=false`, CER 0.0(같은 텍스트 입출력이므로 당연)·필드 35/35. **이 숫자는 OCR 성능이 아니라 샘플 텍스트 기준선**이며 보고서 `note`에 그렇게 적힌다.
- PaddleOCR 미설치 환경에서는 모든 샘플이 `status:"not_run"`이고 `real_ocr_executed=false`다.

## 7. 한계 (정직하게 남기는 것)

- 실제 GPT-6 Luna Vision 호출은 이 환경에 키가 없어 실행하지 않았다 → `unverified`. `--live`로만 확인된다.
- PaddleOCR도 미설치라 실측 OCR 정확도는 아직 없다(fake 엔진으로 어댑터·bbox·저신뢰 처리만 테스트). 실제 한국어 계약서 사진/스캔에 대한 CER·필드 정확도는 PaddleOCR 설치 후 `scripts/ocr_accuracy.py --engine paddleocr`로 측정해야 한다.
- Vision API의 이미지 응답은 줄별 bbox를 신뢰성 있게 주지 않으므로 Vision 경로의 `lines[].bbox`는 비어 있고, 필드 좌표는 원문 텍스트의 문자 범위(`char_start/char_end`)로만 남는다(bbox=null). 텍스트층 PDF(pypdfium2)·PaddleOCR 경로는 실제 bbox가 남는다.
- 멀티페이지 스캔 PDF를 Vision으로 읽을 때 OCR 호출 한도는 업로드 1건당 1회로 차감된다(쪽별 추가 차감은 하지 않음). PaddleOCR은 무료라 차감이 없다.
