# PyMuPDF(AGPL-3.0) 사용처 전수 조사와 허용 라이선스 교체 설계안

- 작성일: 2026-12-23
- 기준: `zciop-nk/ttedon` `main` `73abe10` (PR #6 병합 후)
- 범위: 저장소 전체(`git grep -niE "pymupdf|fitz"`) 추적 파일 전수. 이 문서는 **조사·설계안**이며
  동작 코드·의존성은 이번 PR에서 바꾸지 않는다(이유는 6장).

## 0. 결론 요약

1. **런타임 코드에서 PyMuPDF를 부르는 곳은 `backend/app/passes/pdf_ocr.py` 한 모듈뿐**이다.
   그 밖의 호출은 모두 이 모듈을 거치는 `backend/app/passes/ocr.py`(직접 import 없음)다.
2. 나머지 참조는 ① 테스트용 PDF **생성기** 3파일, ② QA 1회용 스크립트 1파일, ③ 문서 2줄,
   ④ `backend/pyproject.toml:23`·`backend/uv.lock` 의존성 선언, ⑤ 연구용 PDF 파일 1개(코드 아님).
3. PyMuPDF 2.3의 패키지 메타데이터 라이선스는
   `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`다. AGPL-3.0이면
   네트워크로 서비스를 제공할 때(§13) 파생저작물 소스 공개 의무가 생기므로, Artifex 상용
   라이선스 계약 없이 상용 서비스에 쓰는 것은 피해야 한다.
4. 부수 비용: `pymupdf>=2.3`은 `networkx`·`numpy`·`onnxruntime`·`psutil`·`pymupdf-layout`·
   `pymupdf4llm`·`pyyaml`·`tabulate`까지 끌어오고 휠 하나가 약 67~69MB다(uv.lock).
5. 교체 대상은 `pdf_ocr.py` **내부 구현만** 바꾸면 된다. 밖으로 보이는 계약은
   `open_pdf(data) -> PdfDocument`, `PdfDocument.page_text(i)`, `PdfDocument.render_png(i, dpi)`,
   `pymupdf_available()` 4개다.
6. 권고: **pypdf(BSD-3-Clause)로 페이지 수·텍스트층, pypdfium2(Apache-2.0 / BSD-3-Clause)로
   래스터화·좌표** 조합(대안: pdfplumber(MIT) + pypdfium2). 두 개를 2단계 PR로 나눠
   실측·회귀 테스트 통과 뒤에 의존성을 제거한다.

## 1. 라이선스 사실 확인

| 항목 | 확인 내용 | 출처 |
|---|---|---|
| PyMuPDF 2.3 | `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License` | 설치된 패키지 메타데이터(`importlib.metadata`) |
| 배포 형태 | PyPI `pymupdf` 2.3 휠(리눅스 x86_64 약 69MB) + `pymupdf-layout`·`pymupdf4llm` 의존 | `backend/uv.lock` 1392~1435 |
| 선언 위치 | `backend/pyproject.toml:23` `"pymupdf>=2.3"` (런타임 의존성) | 파일 확인 |
| AGPL 의무 | 네트워크 서비스 제공 시 완전한 대응 소스 제공, 라이선스 사본 첨부. 비공개 상용 서비스와 양립하지 않음 | AGPL-3.0 조문 |
| 이미 dev에 있는 pypdf | pypdf 7.4.2 · `BSD-3-Clause` (테스트에서 생성 PDF 검증용) | 패키지 메타데이터 |
| (별건 참고) fpdf2 | fpdf2 2.9.0 · `LGPL-3.0-only` — PDF **생성** 전용(`app/reports/pdf.py`). 이번 조사 범위 아님 | 패키지 메타데이터 |

## 2. 저장소 전수 조사

`git grep -niE "pymupdf|fitz"` 결과(추적 파일, `uv.lock` 제외):

| 파일 | 참조 수 | 무엇을 하는가 | PyMuPDF 의존 | 대체 가능성 |
|---|---:|---|---|---|
| `backend/app/passes/pdf_ocr.py` | 20 | **런타임 유일 어댑터**: PDF 열기·암호 판별·쪽 수, 쪽별 텍스트층+줄 bbox, 스캔 쪽 PNG 래스터화 | **직접(핵심)** | **가능** — 이 모듈 내부만 교체 |
| `backend/app/passes/ocr.py` | 1(주석) | 3개 파서가 `pdf_ocr`를 통해 호출(402·678·972 `open_pdf`, 409·709·992 `page_text`, 727·1007 `render_png`). `pymupdf` 직접 import 없음 | 간접 | 어댑터 교체 시 자동 |
| `backend/tests/_v15_helpers.py` | 3 | 테스트용 텍스트층 PDF 생성(`make_pdf`) — 한글 폰트(`NotoSansCJKkr-Regular.ttf` 또는 내장 `korea`) | 생성기로만 | reportlab(BSD) 등으로 대체 |
| `backend/tests/test_ocr_complete.py` | 4 | 멀티페이지 텍스트/빈 쪽 PDF 생성(`_make_pdf`) | 생성기로만 | 위와 같음 |
| `backend/tests/test_pdf_rotation_boxes.py` | 3 | 회전(0/90/180/270) PDF 생성 + 렌더 픽셀로 줄 bbox 대조 | 생성+렌더 | 생성·렌더 모두 새 스택으로 다시 작성 |
| `docs/pm/qa/ocr-1222/verify.py` | 2 | 2026-12-22 QA 1회용 샘플 PDF 생성 스크립트 | 도구용 | 교체 대상 아님(문서에 명시) |
| `docs/pm/OCR_GUIDE.md` | 2 | 안내 문구(15·83줄) | 문서 | 문구만 갱신 |
| `backend/pyproject.toml` | 1 | `"pymupdf>=2.3"` 런타임 의존성 | 선언 | 제거 |
| `backend/uv.lock` | (다수) | `pymupdf`·`pymupdf-layout`·`pymupdf4llm` 및 전이 의존성 잠금 | 잠금 | 재생성 |
| `docs/research/2026-12-18/research.pdf` | (바이너리 일치) | 연구용 PDF 문서 자체(코드 아님) | 없음 | 조치 없음 |

확인 결과 **`frontend/`, `voice_server/`, `hf_space/`, `deploy/`에는 참조 0건**이다.

### 2.1 `pdf_ocr.py`가 제공하는 기능(밖으로 나가는 계약)

| 기능 | 현재 구현(PyMuPDF) | 소비처 |
|---|---|---|
| PDF 열기·쪽 수 | `pymupdf.open(stream=data, filetype="pdf")`, `doc.page_count` | `ocr.py` 3개 파서 |
| 암호 걸린 PDF 거부 | `doc.needs_pass` → `error="password_protected"` | 동일 (전용 테스트 없음 — 6장) |
| 쪽 텍스트층·줄 | `page.get_text("dict")`의 block→line→span 텍스트, `line.bbox` | `ocr.py`, `app/p0b/ocr_guard.py`(조항·필드 좌표) |
| 회전 보정 bbox | `page.rotation`이 있으면 `Rect(bbox) * page.rotation_matrix` | `tests/test_pdf_rotation_boxes.py` |
| 쪽 크기 | `page.rect.width/height` (회전 반영) | `ocr_guard`의 `page_width/page_height` |
| 스캔 쪽 래스터화 | `get_pixmap(matrix=Matrix(zoom, zoom), alpha=False).tobytes("png")` | `OpenAIVisionParser`·`PaddleOcrParser`의 스캔 쪽 OCR |
| 미설치 시 폴백 | `available=False, error="pymupdf_not_installed"` → `ocr.py`의 옛 텍스트 해석 경로 | `RuleBasedParser` 등 |

## 3. 기능별 대체 설계안

### 3.1 후보 라이브러리(허용 라이선스)

| 라이브러리 | 라이선스 | 페이지 수·암호 | 텍스트층·좌표 | 래스터화 | 비고 |
|---|---|---|---|---|---|
| `pypdf` 7.4.2 | **BSD-3-Clause** | O (`len(reader.pages)`, `reader.is_encrypted`) | O (`extract_text()`, `visitor_text`로 문자 배치 행렬) | **X** | 이미 dev 의존성. 좌표는 직접 계산·회전 보정 필요 |
| `pdfplumber`(+`pdfminer.six`) | **MIT** | O | O (`extract_text_lines()`, `extract_words()`가 단어/문자 bbox 제공) | △ (`page.to_image()`가 내부적으로 pypdfium2 사용) | 좌표 품질이 좋아 줄 bbox 이식이 가장 쉬움 |
| `pypdfium2` | **Apache-2.0 / BSD-3-Clause** (PDFium: BSD-3) | O | O (문자/사각형 단위) | **O** (`page.render(scale=dpi/72)`) | 강한 copyleft 없이 PDF를 렌더링하는 대표 라이브러리. PDFium 의존 라이선스 동봉 필요 |
| `reportlab` | BSD | — | — | — | PDF **생성**용(이미 `docs/submission/manual/build_manual.py`에서 사용). 읽기·렌더링용 아님 |
| `fpdf2` | LGPL-3.0-only | — | — | — | 런타임 **생성**용으로 이미 사용(`app/reports/pdf.py`). 읽기·렌더링용 아님 |
| `pdf2image` | MIT이지만 **poppler(GPL)** 필요 | — | — | — | GPL 유입 → 회피 |

### 3.2 권고 조합

- **1순위: `pypdf`(BSD-3) + `pypdfium2`(Apache-2.0/BSD-3)**
  - 열기·쪽 수·암호 판별·텍스트층은 pypdf(또는 텍스트 좌표 품질이 필요한 경우 `pdfplumber`(MIT)).
  - 스캔 쪽 PNG 래스터화는 pypdfium2 `page.render(scale=dpi/72).to_pil().save(..., "PNG")`.
    이미지 인코딩은 런타임 의존성인 Pillow(MIT-CMU)를 그대로 쓴다.
- **대안: `pdfplumber`(MIT) + `pypdfium2`** — 줄/단어 bbox와 회전 처리 코드를 덜 짜도 된다.

### 3.3 기능별 매핑과 위험

| `pdf_ocr` 기능 | 현재(PyMuPDF) | 대체 | 위험·검증 포인트 |
|---|---|---|---|
| 쪽 수 | `doc.page_count` | `len(PdfReader(...).pages)` / `len(pdfium.PdfDocument(data))` | 단순 치환 |
| 암호 PDF | `doc.needs_pass` | pypdf `reader.is_encrypted` | 빈 암호 PDF 통과 여부 — 전용 테스트 신설 |
| 쪽 크기 | `page.rect` (회전 반영) | 미디어박스+cropbox+`page.rotation`으로 가로·세로 교환 | 90/270°에서 width/height가 바뀌는지(현재 `test_line_box_matches_rendered_text`가 확인) |
| 텍스트층 | `get_text("dict")`의 줄·스팬 | pdfplumber `extract_text_lines()` 또는 pypdf `visitor_text` | 줄 순서, 공백, NBSP/하이픈 정규화(`_normalize_pdf_text`) 유지 |
| 줄 bbox(회전) | `line.bbox × rotation_matrix` | 문자 좌표 → 화면 방향 변환 | **`test_pdf_rotation_boxes.py`(4회전 픽셀 대조)가 기준** |
| 스캔 쪽 렌더 | `get_pixmap(matrix, alpha=False)` | pypdfium2 `render(scale=dpi/72)` → Pillow PNG | 해상도·회전·여백, Vision/Paddle 경로(`test_vision_pdf_ocrs_only_scanned_pages`) 회귀 |
| 미설치 폴백 | `pymupdf_not_installed` | `pdf_backend_unavailable` 등 기존 문자열 유지 여부 결정 | API 응답 문구 호환 |
| 다중 쪽 상한 | `ocr.py` `max_pdf_pages=20` | 그대로 | 변경 없음 |

### 3.4 이번 조사에서 직접 확인한 사실(PoC, 코드 미변경)

- 설치된 pypdf 7.4.2로 1쪽 PDF(0°·90° 회전 모두)에서 `PdfReader(...).pages` 수, `page.rotation`,
  `page.mediabox`, `page.extract_text()`가 정상 동작하고, `extract_text(visitor_text=...)`로
  문자 배치 행렬(Tm)을 받을 수 있음을 확인했다.
- pypdf에는 **래스터화 API가 없다** → 스캔 쪽 OCR을 유지하려면 pypdfium2 같은 렌더러가 반드시 필요하다.
- `pypdfium2`·`pdfplumber`는 이 환경의 오프라인 잠금(`uv.lock`)에 없어 설치·실측하지 못했다.
  (실제 교체 PR의 첫 작업이 잠금 추가·실측이다.)

## 4. 테스트·도구 교체안

| 대상 | 현재 역할 | 대체안 |
|---|---|---|
| `tests/_v15_helpers.py` `make_pdf` | 텍스트층 PDF 생성(한글 폰트) | reportlab(BSD) 또는 테스트에 번들된 NanumGothic으로 생성. 현재 CI는 PyMuPDF 내장 CJK 폰트(`fontname="korea"`)에 의존하므로 폰트 자산을 고정해야 한다 |
| `tests/test_ocr_complete.py` `_make_pdf` | 멀티페이지(텍스트/빈 쪽) 생성 | 같은 생성기로 통합 |
| `tests/test_pdf_rotation_boxes.py` | 회전 PDF 생성 + 렌더 픽셀로 bbox 대조 | 생성(회전)·렌더 모두 새 스택(pypdfium2)으로 작성. 회전은 PDF의 `/Rotate`로 지정 |
| `docs/pm/qa/ocr-1222/verify.py` | QA 샘플 PDF 생성 | 교체 대상 아님(1회성 기록). 필요 시 같은 생성기 사용 |

## 5. 단계별 실행 계획(별도 PR)

| 단계 | 내용 | 끝났다고 보는 기준 |
|---|---|---|
| P1 (이 PR) | 전수 조사·설계안 문서 | 이 문서 + `git grep` 목록 고정 |
| P2 | `pdf_ocr.py`에 새 백엔드 구현 추가(내부 선택값으로 기존과 병행) + 테스트 생성기 교체 | 기존 OCR·회전 bbox·멀티페이지·Vision/Paddle 테스트 전부 통과, 같은 입력에서 텍스트·bbox·쪽 크기·렌더 해상도 대조표 기록 |
| P3 | 기본 백엔드를 새 구현으로 전환, `pymupdf>=2.3` 삭제, `uv.lock` 재생성 | lock에서 `pymupdf`·`pymupdf-layout`·`pymupdf4llm` 0건, `git grep -niE "pymupdf\|fitz"`가 문서·이력 외 0건 |
| P4 | `docs/pm/OCR_GUIDE.md` 문구 갱신, 제3자 고지 문서 반영 | 문서-코드 일치 |

- 롤백은 `pdf_ocr.py` 한 모듈만 되돌리면 된다(호출부 무변경).
- 공수는 추정이며 실측이 아니다: P2 1~2일, P3 0.5~1일.

## 6. 이번 PR에서 하지 않은 것(의도)

- **동작 코드·의존성 변경 0.** 이 환경에는 `pypdfium2`·`pdfplumber`가 설치돼 있지 않아
  새 백엔드의 실동작·픽셀 대조 검증이 불가능하다. 검증 없이 라이브러리를 바꾸면
  스캔 쪽 OCR(Vision/Paddle)과 `ocr_guard`의 조항·필드 좌표가 조용히 틀어질 수 있다.
- "안전하게 교체 가능한 단순 페이지 수/텍스트 추출"만이라도 지금 바꿀 수 있는지 판단했다:
  `page_text`는 텍스트와 함께 **줄 bbox·쪽 크기**를 내고, 이를 `ocr_guard`가 조항·필드 좌표
  (`field_evidence.bbox`, `page_width/height`)로 쓰며, `test_pdf_rotation_boxes.py`가 회전 4종을
  렌더 픽셀로 검증한다. 페이지 수·텍스트만 떼어 바꾸더라도 이 계약을 유지해야 하므로
  2단계 PR로 분리하는 것이 안전하다고 판단해 덮어쓰지 않았다.
- 조사 중 발견한 커버리지 공백: `password_protected`·`pymupdf_not_installed` 오류 경로에는
  현재 테스트가 없다. P2에서 함께 추가한다.

## 7. 참고

- PyMuPDF 라이선스: 설치 패키지 메타데이터(`pymupdf 2.3`, `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`).
- pypdfium2 라이선스: pypdfium2 문서 "Licensing" 절(`Apache-2.0` / `BSD-3-Clause`, PDFium BSD-3).
- pdfplumber: GitHub `jsvine/pdfplumber`(MIT, `pdfminer.six` MIT 기반).
- pypdf: 패키지 메타데이터 `pypdf 7.4.2`(`BSD-3-Clause`).

## 8. 교체 실행 결과 (2026-12-23, `feat/replace-pymupdf-permissive` PR)

이 PR에서 P2~P4를 한 번에 마무리했다. 이 문서의 1~6장은 교체 전(`main` `ad5e313`) 기준의 조사 기록이다.

| 항목 | 결과 |
|---|---|
| `backend/pyproject.toml` | 런타임 `"pymupdf>=2.3"` 삭제, `"pypdf>=7.4.2"`(dev→런타임)와 `"pypdfium2>=5.14.0"` 추가 |
| `backend/uv.lock` | `pymupdf`·`pymupdf-layout`·`pymupdf4llm`·`onnxruntime`·`networkx`·`flatbuffers`·`protobuf`·`psutil`·`tabulate` 제거, `pypdfium2 5.16.0` 추가 |
| `backend/app/passes/pdf_ocr.py` | 구현을 pypdf(열기·암호·쪽 수) + pypdfium2(텍스트·문자 좌표·래스터화)로 교체. `open_pdf`, `PdfDocument.page_text`, `render_png`, 쪽당 20쪽 제한·오류 문자열(`empty`/`password_protected`) 유지 |
| 공개 헬퍼·오류 이름 | `pymupdf_available()` → `pdf_backend_available()`, `pymupdf_not_installed` → `pdf_backend_unavailable` (호출부 0건이라 호환 별칭 두지 않음) |
| 테스트 PDF 생성기 | `tests/_v15_helpers.py`·`tests/test_ocr_complete.py`의 PyMuPDF 생성기를 fpdf2 + 번들 NanumGothic으로 교체 |
| `tests/test_pdf_rotation_boxes.py` | 회전 PDF는 pypdf `/Rotate`로 지정, 픽셀 대조 렌더는 pypdfium2로 교체 |
| 오류 경로 테스트 | `tests/test_pdf_ocr_backend.py` 신설: `empty`, 손상 PDF, `password_protected`, 빈 사용자 암호, `pdf_backend_unavailable`, `render_png` DPI·RGB PNG |
| 문서 | `docs/pm/OCR_GUIDE.md` 문구 갱신, `docs/legal/THIRD_PARTY_NOTICES.md` 추가(fpdf2 LGPL-3.0-only 고지 포함) |

검증: 좌표 회전 변환은 PyMuPDF `rotation_matrix` 결과와 4회전 모두 0.2pt 이내 일치, 픽셀 대조
테스트 통과. `git grep -niE "pymupdf|fitz"` 잔여는 이 기록 문서·`docs/pm/qa/ocr-1222/verify.py`(과거 1회용 QA 기록)·`docs/research` PDF 바이너리뿐이며 런타임 코드·테스트·잠금에는 0건이다.
