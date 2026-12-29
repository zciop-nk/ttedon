"""게스트 세션 격리 (점유표 #8, 기획안 v1.4 31장 12/17 배포 조건).

세션이 없으면 401, 다른 세션의 사건·요청서·발송함은 보이지도 바뀌지도 않는다.
"""

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.approval.store import new_id
from app.graph import notice_graph
from app.main import app
from app.session import (
    COOKIE,
    CapacityFull,
    PgSessionRegistry,
    SessionCreateLimiter,
    SessionRegistry,
)

FIX = Path(__file__).parent / "fixtures"
CLOSURE = "안녕하세요 A필라테스 연남점입니다. 사정으로 12월 15일부로 운영을 종료합니다."


@pytest.fixture(params=["memory", "pg"])
def new_registry(request):
    """같은 세션 규칙을 메모리·Postgres 양쪽에서 (Postgres는 TEST_DATABASE_URL이 있을 때만)."""
    if request.param == "memory":
        return lambda ttl_s, max_sessions, **kw: SessionRegistry(FIX, ttl_s, max_sessions, **kw)
    pool = request.getfixturevalue("pg_pool")
    return lambda ttl_s, max_sessions, **kw: PgSessionRegistry(pool, FIX, ttl_s, max_sessions, **kw)


@pytest.fixture
def registry(new_registry):
    st = app.state
    old = st.sessions, st.session_limiter, st.step_delay, st.allow_incomplete
    st.sessions = new_registry(ttl_s=3600, max_sessions=10)
    st.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    st.step_delay, st.allow_incomplete = 0, True
    yield st.sessions
    st.sessions, st.session_limiter, st.step_delay, st.allow_incomplete = old


def guest() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code == 201 and r.json()["created"] is True
    return c


def finished_case(c: TestClient) -> dict:
    payload = {"pass_id": "pass-a", "body": CLOSURE, "source_trust": "official"}
    acc = c.post("/api/notices", json=payload).json()
    case = c.get(acc["case_url"])
    assert case.status_code == 200, case.text
    return case.json()


PROTECTED = [
    ("get", "/api/personal/money-graph"),
    ("get", "/api/personal/money-summary"),
    ("get", "/api/passes"),
    ("post", "/api/notices"),
    ("get", "/api/cases/x"),
    ("get", "/api/cases/x/drafts"),
    ("get", "/api/cases/x/stream"),
    ("get", "/api/drafts/x"),
    ("post", "/api/drafts/x/approve"),
    ("post", "/api/drafts/x/reject"),
    ("put", "/api/drafts/x"),
    ("get", "/api/outbox"),
    ("get", "/api/records"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_no_session_is_401_before_anything_else(registry, method, path):
    r = getattr(TestClient(app), method)(path)
    assert r.status_code == 401, (path, r.status_code)


def test_forged_cookie_is_401(registry):
    c = TestClient(app, cookies={COOKIE: "made-up"})
    assert c.get("/api/passes").status_code == 401


def test_health_and_session_start_are_public(registry):
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    assert c.post("/api/session").status_code == 201


def test_cookie_is_httponly_and_session_is_reused(registry):
    c = TestClient(app)
    r = c.post("/api/session")
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=lax" in header
    # 리뷰 006-2: 쿠키 수명은 브라우저 세션, 만료는 서버가 마지막 사용 기준으로만 정함
    assert "max-age" not in header and "expires" not in header
    again = c.post("/api/session")
    assert again.status_code == 200 and again.json()["created"] is False
    assert len(registry) == 1


def test_new_session_starts_with_example_passes(registry):
    passes = guest().get("/api/passes").json()
    assert "pass-a" in {p["pass_id"] for p in passes}


def test_sessions_cannot_see_or_touch_each_other(registry):
    a, b = guest(), guest()
    case = finished_case(a)
    draft_id = case["draft_ids"][0]

    assert b.get(f"/api/cases/{case['case_id']}").status_code == 404
    assert b.get(f"/api/cases/{case['case_id']}/drafts").status_code == 404
    assert b.get(f"/api/cases/{case['case_id']}/stream").status_code == 404
    assert b.get(f"/api/drafts/{draft_id}").status_code == 404
    for verb in ("approve", "reject"):
        assert b.post(f"/api/drafts/{draft_id}/{verb}").status_code == 404
    assert b.put(f"/api/drafts/{draft_id}", json={"body": "바꿈"}).status_code == 404
    assert b.get("/api/records").json() == []

    # A의 요청서는 그대로이고, A가 승인해도 B의 발송함은 비어 있음
    assert a.get(f"/api/drafts/{draft_id}").json()["status"] == "pending_approval"
    assert a.post(f"/api/drafts/{draft_id}/approve").status_code == 200
    assert len(a.get("/api/outbox").json()) == 1
    assert b.get("/api/outbox").json() == []


def test_same_pass_id_in_two_sessions_is_separate_data(registry):
    a, b = guest(), guest()
    finished_case(a)
    assert a.get("/api/records").json() and b.get("/api/records").json() == []


def test_end_session_deletes_data_and_cookie(registry):
    c = guest()
    finished_case(c)
    r = c.delete("/api/session")
    assert r.status_code == 204 and len(registry) == 0
    assert c.get("/api/passes").status_code == 401
    assert c.delete("/api/session").status_code == 204  # 다시 불러도 괜찮음


def test_expired_session_is_401(registry, new_registry):
    t = [0.0]
    app.state.sessions = new_registry(ttl_s=60, max_sessions=10, clock=lambda: t[0])
    c = guest()
    t[0] = 59
    assert c.get("/api/passes").status_code == 200  # 사용하면 연장
    t[0] = 59 + 61
    assert c.get("/api/passes").status_code == 401
    assert len(app.state.sessions) == 0


def test_full_registry_refuses_new_session_without_evicting_users(registry, new_registry):
    """리뷰 006-1 반례: 반복 생성으로 기존 사용자 세션이 밀려나면 안 된다."""
    app.state.sessions = new_registry(ttl_s=3600, max_sessions=2)
    victim = guest()
    victim.get("/api/passes")
    guest()
    for _ in range(5):
        r = TestClient(app).post("/api/session")
        assert r.status_code == 503 and r.headers["retry-after"]
    assert victim.get("/api/passes").status_code == 200
    assert len(app.state.sessions) == 2


def test_registry_level_repro_victim_survives(registry, new_registry):
    reg = new_registry(ttl_s=3600, max_sessions=2)
    victim, _ = reg.create()
    reg.get(victim)
    reg.create()
    with pytest.raises(CapacityFull):
        reg.create()
    assert reg.get(victim) is not None


def test_unused_new_sessions_expire_fast_used_ones_stay(registry, new_registry):
    t = [0.0]
    app.state.sessions = new_registry(
        ttl_s=3600, max_sessions=2, fresh_ttl_s=60, clock=lambda: t[0]
    )
    user = guest()
    user.get("/api/passes")  # 씀
    guest()  # 만들고 안 씀
    assert TestClient(app).post("/api/session").status_code == 503
    t[0] = 61
    assert TestClient(app).post("/api/session").status_code == 201  # 안 쓴 자리만 비워짐
    assert user.get("/api/passes").status_code == 200


def test_too_many_creations_from_one_client_is_429(registry):
    t = [0.0]
    app.state.session_limiter = SessionCreateLimiter(limit=3, window_s=600, clock=lambda: t[0])
    for _ in range(3):
        assert TestClient(app).post("/api/session").status_code == 201
    r = TestClient(app).post("/api/session")
    assert r.status_code == 429 and r.headers["retry-after"]
    t[0] = 601
    assert TestClient(app).post("/api/session").status_code == 201


def test_existing_session_reuse_is_not_rate_limited(registry):
    app.state.session_limiter = SessionCreateLimiter(limit=1, window_s=600)
    c = guest()
    for _ in range(5):
        assert c.post("/api/session").status_code == 200


PROXY = ("10.0.0.1", 50000)  # 믿는 프록시 대역 안의 접속 주소
DIRECT = ("198.51.100.200", 50000)  # 앱에 직접 접속한 클라이언트


def _hops(monkeypatch, n: int, cidrs: list[str] | None = None) -> None:
    from app.api import session as session_api

    class S:
        trusted_proxy_hops = n
        trusted_proxy_cidrs = ["10.0.0.0/8"] if cidrs is None else cidrs
        session_cookie_samesite, session_cookie_secure = "lax", False

    monkeypatch.setattr(session_api, "get_settings", lambda: S)
    app.state.session_limiter = SessionCreateLimiter(limit=1, window_s=600)


def post(xff: str, peer: tuple[str, int] = PROXY) -> int:
    c = TestClient(app, client=peer)
    return c.post("/api/session", headers={"x-forwarded-for": xff}).status_code


def test_forwarded_for_is_ignored_without_proxy(registry, monkeypatch):
    _hops(monkeypatch, 0)
    assert post("203.0.113.1") == 201
    assert post("198.51.100.7") == 429  # 헤더를 바꿔도 같은 접속 IP


def test_spoofed_left_values_cannot_bypass_limit_behind_one_proxy(registry, monkeypatch):
    """리뷰 006 라운드 2 반례: 프록시가 덧붙인 오른쪽 값만 믿는다."""
    _hops(monkeypatch, 1)
    assert post("1.1.1.1, 203.0.113.9") == 201
    assert post("2.2.2.2, 203.0.113.9") == 429  # 왼쪽 위조값만 바꿔서는 우회 불가
    assert post("198.51.100.7") == 201  # 진짜 다른 클라이언트는 따로


def test_overstated_hops_still_stops_at_first_untrusted(registry, monkeypatch):
    """리뷰 006 라운드 3 반례: 실제 프록시 1개인데 hops=2여도 위조 왼쪽 값까지 가지 않는다."""
    _hops(monkeypatch, 2)
    assert post("1.1.1.1, 203.0.113.9") == 201
    assert post("2.2.2.2, 203.0.113.9") == 429


def test_two_real_proxies_skip_inner_proxy_address(registry, monkeypatch):
    _hops(monkeypatch, 2)
    assert post("9.9.9.9, 203.0.113.9, 10.0.0.5") == 201  # 10.0.0.5 = 안쪽 프록시
    assert post("8.8.8.8, 203.0.113.9, 10.0.0.6") == 429


def test_direct_connection_ignores_forwarded_header(registry, monkeypatch):
    """리뷰 006 라운드 3: 프록시를 거치지 않고 앱에 직접 접속하면 헤더를 믿지 않는다."""
    _hops(monkeypatch, 1)
    assert post("1.1.1.1", peer=DIRECT) == 201
    assert post("2.2.2.2", peer=DIRECT) == 429


def test_hops_without_trusted_cidrs_fails_at_startup(monkeypatch):
    from pydantic import ValidationError

    from app.config import Settings

    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_CIDRS"):
        Settings()
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", '["10.0.0.0/8"]')
    assert Settings().trusted_proxy_hops == 1


def test_deleted_session_stops_running_pipeline(registry):
    """리뷰 006-4: 세션을 지우면 진행 중인 처리가 닫힌 저장소에 결과를 쓰지 않는다."""
    reg = app.state.sessions
    sid, store = reg.create()
    case_id = new_id("case")

    async def scenario():
        from app.schemas import Notice

        n = Notice(
            notice_id=new_id("notice"),
            channel="group_chat",
            received_at="2026-12-16T09:00:00+09:00",
            body=CLOSURE,
        )
        with store.lock:
            store.accept_notice(n, "pass-a")
        task = asyncio.create_task(notice_graph.run(store, case_id, n.notice_id, "pass-a", 0.05))
        await asyncio.sleep(0.07)
        reg.drop(sid)
        await task

    asyncio.run(scenario())
    assert store.closed
    assert store.get_case(case_id) is None and store.pending_drafts_for_pass("pass-a") == []
    assert (store.run_status(case_id) or ("running",))[0] != "error"


def test_sse_ends_when_session_is_deleted(registry):
    c = guest()
    store = app.state.sessions.get(c.cookies.get(COOKIE))
    store.set_run("case-x", "running")
    from app.api.stream import stream

    async def drain():
        resp = await stream("case-x", store)
        app.state.sessions.drop(c.cookies.get(COOKIE))  # 스트림을 연 뒤 지움
        return [chunk async for chunk in resp.body_iterator]

    chunks = asyncio.run(asyncio.wait_for(drain(), timeout=2))
    assert all("case.done" not in x for x in chunks)


def test_session_ids_are_unguessable(registry, new_registry):
    reg = new_registry(ttl_s=60, max_sessions=30)
    ids = {reg.create()[0] for _ in range(20)}
    assert len(ids) == 20 and all(len(i) >= 40 for i in ids)


def test_voice_preferences_isolated_between_sessions(registry):
    """V3-06: 목소리·능동 음성 동의는 세션(사용자)별. 다른 세션의 설정이 보이지 않는다."""
    a, b = guest(), guest()
    r = a.patch(
        "/api/voice/preferences",
        json={"voice": "coral", "proactive_voice": True, "expected_version": 0},
    )
    assert r.status_code == 200
    assert a.get("/api/voice/preferences").json()["voice"] == "coral"
    other = b.get("/api/voice/preferences").json()
    assert other["voice"] == "alloy" and other["proactive_voice"] is False and other["version"] == 0


def test_personal_money_http_isolation_and_revocation(registry):
    from app.v15 import evidence_links
    from tests.test_flow import user

    owner, other = guest(), guest()
    sid = owner.cookies[COOKIE]
    store = registry.get(sid)
    graph = "/api/personal/money-graph"
    summary = "/api/personal/money-summary"
    before = other.get(summary)
    assert before.status_code == 200
    assert "no-store" in before.headers["cache-control"]
    with store.lock:
        store.save_pass(user("pass-private"))
        data = {
            "pass_id": "pass-private",
            "evidence_id": "ev-private",
            "status": "linked",
            "text": "PRIVATE-OCR-TEXT",
        }
        for kind in (evidence_links.EVIDENCE, evidence_links.LINK):
            store.put_doc(kind, "ev-private", data)

    result = owner.get(graph)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    assert "PRIVATE-OCR-TEXT" not in result.text
    rows = {row["pass_id"]: row for row in result.json()["passes"]}
    assert rows["pass-private"]["evidence_ids"] == ["ev-private"]
    unrelated = other.get(graph)
    assert unrelated.status_code == 200
    assert "pass-private" not in unrelated.text
    assert "ev-private" not in unrelated.text
    assert other.get(summary).json() == before.json()
    assert owner.get(summary).json()["unused_pass_value"] > before.json()["unused_pass_value"]

    assert registry.drop(sid)
    assert owner.get(graph).status_code == 401
    assert owner.get(summary).status_code == 401
    assert other.get(summary).json() == before.json()
