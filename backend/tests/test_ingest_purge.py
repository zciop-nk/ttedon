"""세션·계정이 지워지면 자동 수집 데이터(수신 토큰·이벤트·타임라인·중복표)도 즉시 파기된다.

메모리 + Postgres 같은 규칙. 게스트 세션 삭제·게스트 로그아웃·게스트 만료·계정 삭제·
게스트로 만든 뒤 로그인(소유 승계)을 확인한다. 다른 사용자의 기록은 남는다.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.ingest import service as ingest_service
from app.ingest.store import COLLECTIONS, IngestRegistry
from app.main import app
from app.scheduler.housekeeping import run_housekeeping
from app.scheduler.runner import scheduler_loop
from app.session import (
    COOKIE,
    PgSessionRegistry,
    SessionCreateLimiter,
    SessionRegistry,
)

FIX = app.state.settings.fixtures_dir


@pytest.fixture(params=["memory", "postgres"])
def ingest_env(request):
    pool = None
    if request.param == "postgres":
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
    kw = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    reg = IngestRegistry(pool)
    reg.clear()
    sessions = PgSessionRegistry(pool, FIX, **kw) if pool else SessionRegistry(FIX, **kw)
    sessions.on_guest_expired = lambda ids: ingest_service.purge_owner(reg, session_ids=ids)
    values = {
        "sessions": sessions,
        "ingest_registry": reg,
        "session_limiter": SessionCreateLimiter(limit=1000, window_s=600),
        "oauth_provider": StubOAuthProvider(),
    }
    old = {k: getattr(app.state, k, None) for k in values}
    for k, v in values.items():
        setattr(app.state, k, v)
    try:
        yield reg, sessions
    finally:
        for k, v in old.items():
            setattr(app.state, k, v)
        reg.clear()


def _guest() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code == 201, r.text
    return c


def _login(c: TestClient, subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    r = c.get("/api/auth/google/login", follow_redirects=True)
    assert r.status_code == 200, r.text
    return c


def _sid(c: TestClient) -> str:
    return app.state.sessions.session_id_for_cookie(c.cookies.get(COOKIE))


def _token(c: TestClient, label: str = "테스트 기기") -> dict:
    r = c.post("/api/ingest/tokens", json={"label": label})
    assert r.status_code == 201, r.text
    return r.json()


def _send(token: str, text: str, external_id: str, sender: str = "김민수"):
    return TestClient(app).post(
        "/api/ingest/event",
        json={"source": "ios_sms", "sender_name": sender, "text": text, "external_id": external_id},
        headers={"Authorization": f"Bearer {token}"},
    )


def _seed(c: TestClient, tag: str) -> str:
    token = _token(c, f"토큰 {tag}")["token"]
    first = _send(token, "50만 원 빌려줄 수 있어?", f"{tag}-1")
    assert first.status_code == 201, first.text
    second = _send(token, "30만 원 보냈어", f"{tag}-2")
    assert second.status_code == 201, second.text
    return token


def _total(reg: IngestRegistry) -> int:
    return sum(len(reg.list(c)) for c in COLLECTIONS)


def test_delete_session_purges_guest_ingest_data(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    token = _seed(c, "guest")
    assert _total(reg) == 6  # token 1·event 2·timeline 1·dedupe 2

    res = c.delete("/api/session")
    assert res.status_code == 204
    assert _total(reg) == 0
    # 지운 토큰으로는 바로 거절
    rejected = _send(token, "10만 원 빌려줄 수 있어?", "after-delete")
    assert rejected.status_code == 401 and rejected.json()["error"] == "invalid_ingest_token"


def test_guest_logout_purges_ingest_data(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    _seed(c, "logout")
    assert _total(reg) == 6
    assert c.post("/api/auth/logout").status_code == 200
    assert _total(reg) == 0


def test_delete_account_purges_ingest_data_and_keeps_others(ingest_env):
    reg, _sessions = ingest_env
    a = _guest()
    a_token = _seed(a, "alice")
    a = _login(a, "alice")
    uid_a = a.get("/api/me").json()["user_id"]

    b = _guest()
    b_token = _seed(b, "bob")
    b = _login(b, "bob")
    uid_b = b.get("/api/me").json()["user_id"]
    assert uid_a != uid_b

    res = a.delete("/api/account")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["deleted"] is True
    assert body["ingest"]["total"] == 6  # token 1·event 2·timeline 1·dedupe 2
    assert body["ingest"]["token"] == 1 and body["ingest"]["timeline"] == 1
    # 남은 것은 B의 기록뿐이다 (6건)
    assert _total(reg) == 6
    assert all(e.get("owner_user_id") == uid_b for e in reg.list("token"))
    assert _send(a_token, "50만 원 빌려줄 수 있어?", "alice-after").status_code == 401
    assert _send(b_token, "10만 원 빌려줄 수 있어?", "bob-after").status_code == 201

    b.delete("/api/account")
    assert _total(reg) == 0


def test_guest_login_transfers_ingest_ownership(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    token = _seed(c, "carry")  # 게스트로 토큰·이벤트·타임라인 생성
    c = _login(c, "carry-user")
    uid = c.get("/api/me").json()["user_id"]
    sid = _sid(c)

    for coll in ("token", "event", "timeline", "dedupe"):
        rows = reg.list(coll)
        assert rows, coll
        assert all(r.get("owner_user_id") == uid for r in rows), coll
        assert all(r.get("owner_session_id") == sid for r in rows), coll

    # 로그인 뒤에도 같은 토큰이 그대로 동작하고, 같은 사람 타임라인에 이어진다
    more = _send(token, "다음 달 15일까지 갚을게", "carry-3")
    assert more.status_code == 201, more.text
    timelines = c.get("/api/ingest/timelines").json()["timelines"]
    assert len(timelines) == 1 and len(timelines[0]["entries"]) == 3
    assert c.get("/api/ingest/tokens").json()["tokens"][0]["used_today"] == 3


def test_guest_session_expiry_purges_ingest_data():
    reg = IngestRegistry(None)
    clock = [1000.0]
    sessions = SessionRegistry(
        FIX, ttl_s=10, max_sessions=10, seed_fixtures=False, clock=lambda: clock[0]
    )
    sessions.on_guest_expired = lambda ids: ingest_service.purge_owner(reg, session_ids=ids)
    old = {
        k: getattr(app.state, k, None) for k in ("sessions", "ingest_registry", "session_limiter")
    }
    app.state.sessions = sessions
    app.state.ingest_registry = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    try:
        c = _guest()
        _seed(c, "expire")
        assert _total(reg) == 6
        clock[0] += 11  # 마지막 사용 뒤 TTL이 지났다
        assert c.get("/api/ingest/tokens").status_code == 401
        assert _total(reg) == 0
    finally:
        for k, v in old.items():
            setattr(app.state, k, v)


# --- 토큰 수·하루 한도, 보관 기간 ---
NOW = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)


def _issue(reg, sid="ses-a", user=None, now=NOW, **kw):
    made = ingest_service.issue_token(reg, user_id=user, session_id=sid, now=now, **kw)
    return ingest_service.authenticate(reg, made["token"])[0], made["token_id"]


def _feed(reg, key, text, now=NOW, ext=None, who="하린"):
    return ingest_service.ingest_event(
        reg,
        token_key=key,
        token={},
        source="ios_shortcut",
        sender_name=who,
        text=text,
        external_id=ext,
        now=now,
    )


def test_one_person_cannot_make_endless_tokens(ingest_env):
    reg, _sessions = ingest_env
    ids = [_issue(reg)[1] for _ in range(ingest_service.MAX_ACTIVE_TOKENS)]
    with pytest.raises(ingest_service.IngestError) as full:
        _issue(reg)
    assert (full.value.status, full.value.code) == (409, "too_many_tokens")
    _issue(reg, sid="ses-b")  # 다른 사람은 만들 수 있다
    # 폐기하고 다시 만들기를 되풀이해도 하루 한도에서 멈춘다
    for n in range(ingest_service.MAX_TOKENS_PER_DAY - len(ids)):
        ingest_service.revoke_token(reg, user_id=None, session_id="ses-a", token_id=ids[n], now=NOW)
        ids.append(_issue(reg)[1])
    ingest_service.revoke_token(reg, user_id=None, session_id="ses-a", token_id=ids[-1], now=NOW)
    with pytest.raises(ingest_service.IngestError) as daily:
        _issue(reg)
    assert (daily.value.status, daily.value.code) == (429, "token_daily_limit")
    _issue(reg, now=NOW + timedelta(days=1))


def test_token_limit_answers_with_reason(ingest_env):
    c = _guest()
    for _ in range(ingest_service.MAX_ACTIVE_TOKENS):
        assert c.post("/api/ingest/tokens", json={}).status_code == 201
    r = c.post("/api/ingest/tokens", json={})
    assert r.status_code == 409 and r.json()["error"] == "too_many_tokens"
    assert "연결을 끊고" in r.json()["detail"]


def test_daily_events_are_capped_across_tokens(ingest_env, monkeypatch):
    reg, _sessions = ingest_env
    monkeypatch.setattr(ingest_service, "MAX_OWNER_DAILY_EVENTS", 3)
    first, second = _issue(reg)[0], _issue(reg)[0]
    for n in range(3):
        _feed(reg, first if n % 2 else second, "점심 먹자", ext=f"m-{n}")
    with pytest.raises(ingest_service.IngestError) as over:
        _feed(reg, second, "점심 먹자", ext="m-9")
    assert over.value.code == "owner_daily_limit_exceeded"
    _feed(reg, _issue(reg, sid="ses-b")[0], "점심 먹자", ext="m-9")
    _feed(reg, first, "점심 먹자", ext="m-9", now=NOW + timedelta(days=1))


def test_old_records_are_deleted_and_current_ones_stay(ingest_env):
    reg, _sessions = ingest_env
    days = lambda n: NOW - timedelta(days=n)  # noqa: E731
    live = _issue(reg, now=days(500))[0]
    _dead, dead_id = _issue(reg, now=days(500))
    ingest_service.revoke_token(
        reg, user_id=None, session_id="ses-a", token_id=dead_id, now=days(91)
    )
    _feed(reg, live, "30만원만 빌려줘", now=days(400), ext="old", who="지난사람")
    _feed(reg, live, "50만원만 빌려줘", now=days(400), ext="a", who="하린")
    _feed(reg, live, "20만원 갚았어", now=days(91), ext="b", who="하린")
    _feed(reg, live, "10만원 갚았어", now=days(89), ext="c", who="하린")

    counts = ingest_service.purge_expired(reg, now=NOW)
    assert counts == {"event": 3, "dedupe": 3, "token": 1, "timeline": 1, "timeline_entry": 1}
    assert len(reg.list("token")) == 1 and len(reg.list("event")) == 1
    [tl] = reg.list("timeline")
    assert tl["sender_name"] == "하린" and len(tl["entries"]) == 2
    assert tl["loan"]["balance"] == 200_000  # 오래된 항목이 빠져도 잔액은 그대로
    assert not any(ingest_service.purge_expired(reg, now=NOW).values())


def test_housekeeping_runs_from_the_built_in_scheduler(ingest_env):
    reg, _sessions = ingest_env
    key = _issue(reg, now=NOW - timedelta(days=500))[0]
    _feed(reg, key, "점심 먹자", now=datetime.now(UTC) - timedelta(days=200))
    assert len(reg.list("event")) == 1

    class Runner:
        def run_once(self):
            raise RuntimeError("tick 실패")  # tick이 실패해도 정리는 돈다

    asyncio.run(
        scheduler_loop(Runner(), 1, max_runs=1, housekeeping=lambda: run_housekeeping(app.state))
    )
    assert reg.list("event") == [] and len(reg.list("token")) == 1
