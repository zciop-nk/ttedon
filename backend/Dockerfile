# 빌드 컨텍스트는 레포 루트 (render.yaml dockerContext: .) — 법·규정 원문(data/sources)도 넣기 위해
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
# 내려받은 꾸러미 사본을 이미지에 남기지 않는다 (작은 서버의 디스크)
RUN uv sync --frozen --no-install-project --no-cache

COPY backend/ .
# 근거 검색·인용 검증이 읽는 법·규정 원문 (app/graph/evidence.py)
COPY data/sources /app/data/sources
ENV RAG_SOURCES_DIR=/app/data/sources
# 가상 사용자 A·B·C·D 데모 이용권 (#35). 실제 개인정보 없음
COPY data/fixtures /app/data/fixtures
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
