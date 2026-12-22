import os

import pytest

from app.config import get_settings
from app.connectors.google import StubWorkspaceProvider
from app.graph.classify import rule_classifier
from app.graph.drafting import rule_writer
from app.graph.evidence import EvidenceFinder
from app.main import app
from app.voice.provider import StubVoiceProvider
from tests.test_flow import client  # noqa: F401 — test_graph.py도 같은 client fixture를 쓴다

# 근거 검색은 실제 data/sources로, 임베딩 없이 BM25만 (키·네트워크 없이 결정적). 색인은 한 번만
EVIDENCE = EvidenceFinder(get_settings().rag_sources_dir, embedder=None)


@pytest.fixture(scope="session")
def _pg_pool_once():
    """TEST_DATABASE_URL이 있을 때만. 그 DB의 저장소 테이블은 테스트마다 비운다 (운영 DB 금지)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음: Postgres 테스트 건너뜀")
    from app.approval.pg_store import init_db, open_pool

    pool = open_pool(url, max_size=20)
    init_db(pool)
    yield pool
    pool.close()


@pytest.fixture
def pg_pool(_pg_pool_once):
    with _pg_pool_once.connection() as conn:
        conn.execute("TRUNCATE sessions CASCADE")
        conn.execute("TRUNCATE workers")
    from app.approval.pg_store import beat

    beat(_pg_pool_once)  # 이 프로세스(워커)는 살아 있음
    return _pg_pool_once


@pytest.fixture
def new_pg_store(pg_pool):
    """세션 행을 만들고 그 세션의 PgStore를 돌려주는 함수. 같은 ID면 '재시작 뒤' 새 객체."""
    from app.approval.pg_store import PgStore

    def make(session_id: str = "s-test") -> PgStore:
        with pg_pool.connection() as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, created_at, last_seen) VALUES (%s, 0, 0)"
                " ON CONFLICT DO NOTHING",
                (session_id,),
            )
        return PgStore(pg_pool, session_id)

    return make


@pytest.fixture(autouse=True)
def _no_real_model():
    """테스트는 .env에 키가 있어도 실제 모델을 부르지 않는다 (유료·비결정)."""
    st = app.state
    keys = (
        "classifier",
        "writer",
        "evidence",
        "voice_provider",
        "workspace_provider",
    )
    before = tuple(getattr(st, k, None) for k in keys)
    st.classifier, st.writer, st.evidence = rule_classifier, rule_writer, EVIDENCE
    st.voice_provider, st.workspace_provider = StubVoiceProvider(), StubWorkspaceProvider()
    yield
    for key, value in zip(keys, before, strict=True):
        setattr(st, key, value)


@pytest.fixture(autouse=True)
def _reset_check_analyze_limiter():
    """프로세스 전역 /api/check/analyze 레이트리밋 카운터가 테스트 사이에 쌓이지 않게 한다.

    제품 동작은 워커 프로세스당 슬라이딩 윈도(기본 20/분) 그대로이고, 테스트만 매 테스트
    시작을 빈 한도로 격리한다(한 테스트 안에서 연속 호출 신호는 그대로 검증된다).
    """
    before = getattr(app.state, "check_analyze_limiter", None)
    app.state.check_analyze_limiter = None
    yield
    app.state.check_analyze_limiter = before
