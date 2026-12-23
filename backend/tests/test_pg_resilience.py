"""PostgreSQL 커넥션 풀 stale 연결 복구 (평가 2.3: PG 재시작 직후 첫 요청 500 회귀 방지).

평가 2.3의 실제 PG 16 재시작 검증에서, PostgreSQL을 fast restart 한 직후 첫 요청 1회가 풀에 남은
끊긴 연결(AdminShutdown, 57P01)로 500이 났고 재시도부터 200이 됐다. ``open_pool``이
``check=ConnectionPool.check_connection``으로 풀에서 꺼낸 연결을 검사해 그 연결을 버리고 새 연결로
요청을 처리하는지 확인한다.

TEST_DATABASE_URL이 있을 때만 실행된다(없으면 conftest의 pg_pool이 skip).
'PG 재시작'은 이 DB의 다른 백엔드를 pg_terminate_backend로 끊어 재현한다 — 재시작이 풀의 유휴
연결에 떨어뜨리는 것과 같은 종류의 연결 끊김이다.
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from app.approval.pg_store import open_pool
from app.main import app
from app.session import PgSessionRegistry, SessionCreateLimiter

FIX = Path(__file__).parent / "fixtures"


def _terminate_other_backends(url: str) -> int:
    """이 DB에 붙은 다른 백엔드(풀의 유휴 연결 포함)를 서버 쪽에서 끊는다. 끊은 수를 돌려준다."""
    with psycopg.connect(url, autocommit=True) as admin:
        rows = admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE datname = current_database() AND pid <> pg_backend_pid()"
        ).fetchall()
    return sum(1 for r in rows if r and r[0])


def test_open_pool_enables_connection_health_check(pg_pool):
    """풀은 꺼내기 전에 연결 헬스체크(check)를 건다."""
    url = os.environ["TEST_DATABASE_URL"]
    pool = open_pool(url, max_size=2)
    try:
        # psycopg_pool은 check 콜백을 _check에 둔다 (pool.check()는 전체 점검 메서드)
        assert pool._check is ConnectionPool.check_connection
    finally:
        pool.close()


def test_pool_hands_out_live_connection_after_backends_are_terminated(pg_pool):
    """유휴 연결이 전부 끊긴 직후에도 첫 연결이 살아 있는 새 연결로 온다 (재시도 없이 1회 성공)."""
    url = os.environ["TEST_DATABASE_URL"]
    pool = open_pool(url, max_size=2)
    try:
        with pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
        # 풀 안의 유휴 연결을 서버 쪽에서 끊는다 (= PG 재시작이 남긴 stale 연결)
        killed = _terminate_other_backends(url)
        assert killed >= 1
        # 첫 연결부터 성공해야 한다 — check가 없으면 여기서 57P01 AdminShutdown이 난다
        with pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
        # 다음 연결도 정상
        with pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        pool.close()


def test_first_api_request_after_pg_disconnect_is_200(pg_pool):
    """PG 연결이 끊긴 직후 같은 쿠키의 첫 요청이 500이 아니라 200으로 복구된다."""
    st = app.state
    old = (st.sessions, st.session_limiter)
    st.sessions = PgSessionRegistry(pg_pool, FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    st.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    try:
        client = TestClient(app)
        assert client.post("/api/session").status_code == 201
        assert client.get("/api/records").status_code == 200

        killed = _terminate_other_backends(os.environ["TEST_DATABASE_URL"])
        assert killed >= 1

        first = client.get("/api/records")
        assert first.status_code == 200, first.text
        assert client.get("/api/records").status_code == 200
    finally:
        st.sessions, st.session_limiter = old
