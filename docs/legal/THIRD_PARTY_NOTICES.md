# PDF 처리 경로 제3자 라이선스 고지

- 작성일: 2026-12-23
- 기준: `zciop-nk/ttedon` `feat/replace-pymupdf-permissive` (base `main` `ad5e313`)
- 이 문서는 설치된 패키지 메타데이터와 배포판에 포함된 라이선스 파일을 확인해 정리한 **사실 기록**이며
  법률 자문이 아니다. 상용 배포·계약 전에는 법무·전문가의 확인이 필요하다.

## 1. 이번에 바뀐 점

| 항목 | 이전 | 이후 |
|---|---|---|
| PDF 열기·텍스트·래스터화 | `pymupdf>=2.3` (AGPL-3.0 또는 Artifex 상용 이중 라이선스) | `pypdf>=7.4.2`(BSD-3-Clause) + `pypdfium2>=5.14.0`(Apache-2.0/BSD-3-Clause, PDFium 포함) |
| `backend/uv.lock` | `pymupdf`, `pymupdf-layout`, `pymupdf4llm` 및 전이 의존성(`onnxruntime`, `networkx`, `flatbuffers`, `protobuf`, `psutil`, `tabulate`) 잠금 | 모두 제거. `pypdfium2 5.16.0`만 추가(전이 의존성 없음) |
| 런타임 의존성 선언 | `backend/pyproject.toml` `"pymupdf>=2.3"` | `"pypdf>=7.4.2"`, `"pypdfium2>=5.14.0"` (dev에만 있던 pypdf를 런타임으로 올림) |

PyMuPDF는 이제 런타임 코드·테스트 의존성·lockfile 어디에도 없다. 이 프로젝트와 함께 배포되던
AGPL-3.0 코드는 없다. (역사적 조사·QA 기록 문서 `docs/legal/PYMUPDF_AGPL_REPLACEMENT_PLAN.md`,
`docs/pm/qa/ocr-1222/verify.py`의 문자열은 코드가 아니라 기록이다.)

## 2. 런타임에 남은 관련 구성요소와 라이선스

| 구성요소 | 버전 | 라이선스(패키지 메타데이터) | 사용처 | 고지·이행 메모 |
|---|---|---|---|---|
| `pypdf` | 7.4.2 | `BSD-3-Clause` | PDF 열기·암호 판별·쪽 수 (`app/passes/pdf_ocr.py`) | 라이선스 사본(`dist-info/licenses/LICENSE`)과 저작권 고지를 배포물에 포함 |
| `pypdfium2` | 5.16.0 | 메타데이터 `License: BSD-3-Clause, Apache-2.0, dependency licenses`. 배포판에 `LICENSES/Apache-2.0.txt`, `LICENSES/BSD-3-Clause.txt`, `LICENSES/CC-BY-4.0.txt` 및 `BUILD_LICENSES/`(PDFium·libjpeg·libpng·ICU·FreeType 등) 포함 | 쪽별 텍스트·문자 좌표 추출, 스캔 쪽 PNG 래스터화 (`app/passes/pdf_ocr.py`) | Apache-2.0 제9조에 따라 라이선스 사본·NOTICE 성격의 고지와 변경 사실(없음) 표시. 바이너리 휠에 PDFium 및 제3자 빌드 라이선스가 함께 들어오므로 `dist-info/licenses/`를 그대로 재배포하거나 고지 문서에 첨부 |
| `pillow` | 13.0.0 | `MIT-CMU` | 래스터 PNG 인코딩, 이미지 전처리 | 저작권·허가 고지 포함 |
| `fpdf2` | 2.9.0 | `LGPL-3.0-only` | 수행 기록·결과 리포트 **PDF 생성** (`app/reports/pdf.py`, `app/award/result_report.py`). 읽기·렌더링에는 쓰지 않음 | 아래 3장 참고 |
| NanumGothic-Regular.ttf (번들 폰트) | — | SIL Open Font License 1.1 (`app/reports/fonts/OFL.txt`) | 리포트 PDF에 임베드 | `OFL.txt`를 폰트와 함께 배포. 폰트 자체 판매 금지·예약 폰트 이름 조건 유지 |

## 3. `fpdf2`(LGPL-3.0-only) 고지·이행 점검

확인한 사실:

- `backend/pyproject.toml`의 런타임 의존성 `fpdf2>=2.9.0`. 설치본 2.9.0 메타데이터는 `LGPL-3.0-only`.
- 수정하지 않은 PyPI 배포판을 별도 패키지로 설치해 `from fpdf import FPDF`로 동적 import한다.
  fpdf2 코드를 이 저장소에 복사·수정하거나 정적 링크하지 않는다.
- `backend/Dockerfile`은 `uv sync --frozen --no-install-project`로 가상환경 `/opt/venv`에 패키지를
  그대로 설치하고, 배포판의 `fpdf2-2.9.0.dist-info/licenses/LICENSE`를 함께 담는다.

LGPL-3.0 일반 의무(법률 자문 아님 — 확인 필요):

1. **고지**: 소프트웨어에 LGPL-3.0-only 구성요소(`fpdf2 2.9.0`)가 포함됨을 알리고 라이선스 사본을
   함께 제공한다(LGPL-3.0 §4(a)).
2. **대응 소스 제공**: 수정하지 않은 fpdf2 2.9.0의 소스(PyPI sdist 또는 업스트림 저장소)에 접근할 수
   있게 한다. 자체 수정이 생기면 수정본 소스도 제공해야 한다(LGPL-3.0 §4(b)).
3. **재결합 가능성**: LGPL은 이용자가 해당 라이브러리를 교체·재링크할 수 있게 해야 한다
   (LGPL-3.0 §4(d)). Python 패키지를 `.venv`/`/opt/venv`에 별도 파일로 두고 import하는 현재 방식은
   바이너리 재링크가 아니라 라이브러리 교체(같은 디렉터리의 패키지 교체)로 대응되지만, 도커 이미지
   형태로 배포한다면 이미지 안에서 fpdf2를 교체할 수 있다는 점과 라이선스·소스 위치를 문서화하는 것이
   안전하다.
4. **AGPL과의 차이**: fpdf2는 서비스 제공 자체로 전체 소스 공개를 요구하는 AGPL 계열이 아니다.
   다만 도커 이미지·설치 파일을 제3자에게 배포하면 LGPL 고지·소스 의무가 적용된다.

조치(이번 PR):

- 이 문서로 고지 대상·라이선스 사본 위치·소스 위치를 기록했다.
- 의존성·잠금·런타임 코드에서 PyMuPDF를 제거했다(위 1장).
- fpdf2 사용처를 `app/reports/pdf.py`(생성 전용)로 유지했다. 읽기·렌더링은 pypdf·pypdfium2만 쓴다.

남은 권고(코드 변경 아님): 외부 배포 전 법무 검토, 도커 이미지에 라이선스 사본 고지 섹션 추가,
fpdf2 업스트림 대응 소스 URL 확정.

## 4. 근거

- `backend/uv.lock`: `pypdfium2 5.16.0` 항목, `pymupdf*` 항목 0건.
- `backend/pyproject.toml`: 런타임 의존성 목록.
- 설치 패키지 메타데이터(`importlib.metadata`, 2026-12-23 이 환경): `pypdf 7.4.2`(BSD-3-Clause),
  `pypdfium2 5.16.0`(BSD-3-Clause, Apache-2.0, dependency licenses), `fpdf2 2.9.0`(LGPL-3.0-only),
  `pillow 13.0.0`(MIT-CMU).
- `backend/app/reports/fonts/OFL.txt`: NanumGothic 폰트 라이선스 원문.
