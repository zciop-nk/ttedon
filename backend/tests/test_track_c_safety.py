"""Track C 운영 안전 차단: 데모 시드 스위치·유료 음성 자동 선택 차단·비용 가드."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.approval.store import InMemoryStore
from app.config import Settings, get_settings
from app.main import app
from app.rag.index import MeteredEmbeddings
from app.session import SessionCreateLimiter, SessionRegistry, make_registry
from app.usage import service_budget as sb
from app.voice import provider as vp
from app.voice.provider import OpenAIVoiceProvider, StubVoiceProvider, make_voice_provider

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _fresh_budget():
    sb.SERVICE_BUDGET.reset()
    yield
    sb.SERVICE_BUDGET.reset()


# ---------------------------------------------------------------- 데모 시드 차단


def test_demo_seed_switch_disables_pass_a_to_d_for_new_sessions():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=5, seed_fixtures=False)
    _sid, store = reg.create()
    assert store.list_passes() == []


def test_demo_seed_switch_default_still_loads_for_existing_tests():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=5)
    _sid, store = reg.create()
    assert {p.pass_id for p in store.list_passes()} >= {"pass-a"}


def test_seed_demo_fixtures_false_via_make_registry():
    settings = Settings(_env_file=None, seed_demo_fixtures=False)
    reg = make_registry(settings)
    _sid, store = reg.create()
    assert store.list_passes() == []


def test_production_mode_blocks_demo_seed_even_if_setting_true():
    settings = Settings(_env_file=None, production_mode=True, seed_demo_fixtures=True)
    assert settings.demo_fixtures_enabled is False
    assert Settings(_env_file=None, seed_demo_fixtures=True).demo_fixtures_enabled is True


def test_session_endpoint_with_seed_disabled_returns_no_demo_passes():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=5, seed_fixtures=False)
    old_reg, old_lim = app.state.sessions, app.state.session_limiter
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    try:
        c = TestClient(app)
        assert c.post("/api/session").status_code == 201
        assert c.get("/api/passes").json() == []
    finally:
        app.state.sessions, app.state.session_limiter = old_reg, old_lim


# ---------------------------------------------------------------- 유료 음성 자동 선택 차단


def test_voice_auto_never_auto_selects_paid_openai_by_default(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: False)
    settings = Settings(
        _env_file=None,
        voice_provider="auto",
        openai_api_key="sk-test-key",
        voice_allow_paid_fallback=False,
    )
    assert isinstance(make_voice_provider(settings), StubVoiceProvider)


def test_voice_paid_fallback_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: False)
    settings = Settings(
        _env_file=None,
        voice_provider="auto",
        openai_api_key="sk-test-key",
        voice_allow_paid_fallback=True,
    )
    assert isinstance(make_voice_provider(settings), OpenAIVoiceProvider)
    # 명시적 VOICE_PROVIDER=openai는 기존처럼 허용
    explicit = Settings(_env_file=None, voice_provider="openai", openai_api_key="sk-test-key")
    assert isinstance(make_voice_provider(explicit), OpenAIVoiceProvider)


def test_production_auto_without_free_voice_returns_503_not_paid_call(client, monkeypatch):
    old = app.state.voice_provider
    app.state.voice_provider = make_voice_provider(
        Settings(
            _env_file=None,
            voice_provider="auto",
            openai_api_key="sk-test-key",
            voice_allow_paid_fallback=False,
        )
    )
    monkeypatch.setattr(get_settings(), "production_mode", True)
    try:
        r = client.post("/api/voice/briefing", json={"include_audio": True})
        assert r.status_code == 503, r.text
        assert r.json()["error"] == "voice_not_configured"
    finally:
        app.state.voice_provider = old


# ---------------------------------------------------------------- 비용 가드


def test_service_budget_tracks_ocr_and_embedding_limits(monkeypatch):
    monkeypatch.setattr(get_settings(), "service_daily_ocr_calls", 1)
    monkeypatch.setattr(get_settings(), "service_daily_embedding_calls", 1)
    sb.usage_hook(None, "ocr_calls")
    with pytest.raises(sb.ServiceBudgetExceeded):
        sb.usage_hook(None, "ocr_calls")
    sb.usage_hook(None, "embedding_calls")
    with pytest.raises(sb.ServiceBudgetExceeded):
        sb.usage_hook(None, "embedding_calls")
    snap = sb.SERVICE_BUDGET.snapshot()
    assert snap["used"]["ocr_calls"] == 1
    assert snap["used"]["embedding_calls"] == 1
    assert snap["limits"]["ocr_calls"] == 1
    assert snap["limits"]["embedding_calls"] == 1


def test_user_daily_counter_is_persisted_per_store_and_day():
    store = InMemoryStore()
    sb.record_user_usage(store, "ocr_calls", 2, day=date(2026, 12, 22))
    sb.record_user_usage(store, "embedding_calls", 1, day=date(2026, 12, 22))
    today = sb.user_usage(store, day=date(2026, 12, 22))
    assert today["counts"]["ocr_calls"] == 2
    assert today["counts"]["embedding_calls"] == 1
    assert sb.user_usage(store, day=date(2026, 12, 23))["counts"]["ocr_calls"] == 0
    other = InMemoryStore()
    assert sb.user_usage(other, day=date(2026, 12, 22))["counts"]["ocr_calls"] == 0


def test_user_daily_counter_limit_blocks_without_increment():
    store = InMemoryStore()
    with pytest.raises(sb.ServiceBudgetExceeded):
        sb.record_user_usage(store, "ocr_calls", 1, limit=0)
    assert sb.user_usage(store)["counts"]["ocr_calls"] == 0


def test_openai_vision_paid_hook_blocks_before_network(monkeypatch):
    from app.passes.ocr import OpenAIVisionParser

    monkeypatch.setattr(get_settings(), "service_daily_ocr_calls", 1)
    sb.usage_hook(None, "ocr_calls")
    called: list[str] = []
    parser = OpenAIVisionParser(
        "sk-test-key",
        opener=lambda req, timeout=None: called.append(req.full_url),
    )
    with pytest.raises(sb.ServiceBudgetExceeded):
        parser._call([{"role": "user", "content": "hi"}])
    assert called == []


def test_embedding_hook_blocks_before_network(monkeypatch):
    monkeypatch.setattr(get_settings(), "service_daily_embedding_calls", 1)
    sb.usage_hook(None, "embedding_calls")

    class Inner:
        def embed_documents(self, texts):
            raise AssertionError("network must not be touched")

        def embed_query(self, text):
            raise AssertionError("network must not be touched")

    emb = MeteredEmbeddings(Inner(), "text-embedding-3-small")
    with pytest.raises(sb.ServiceBudgetExceeded):
        emb.embed_documents(["a"])
    with pytest.raises(sb.ServiceBudgetExceeded):
        emb.embed_query("a")


def test_usage_summary_self_and_admin_scopes(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=10, seed_fixtures=False)
    old_reg, old_lim = app.state.sessions, app.state.session_limiter
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    monkeypatch.setattr(get_settings(), "usage_admin_token", "admin-secret-token")
    try:
        c = TestClient(app)
        assert c.post("/api/session").status_code == 201
        sid = c.cookies.get("kch_session")
        store = reg.get(sid)
        sb.record_user_usage(store, "ocr_calls", 3, day=date(2026, 12, 22))
        sb.record_user_usage(store, "voice_calls", 1, day=date(2026, 12, 22))

        self_r = c.get("/api/usage/summary?day=2026-12-22")
        assert self_r.status_code == 200, self_r.text
        body = self_r.json()
        assert body["scope"] == "self"
        assert body["user"]["kind"] == "guest"
        assert body["user"]["counts"]["ocr_calls"] == 3
        assert body["user"]["counts"]["voice_calls"] == 1
        assert body["admin"] if "admin" in body else True

        bad = c.get("/api/usage/summary", headers={"X-Admin-Token": "wrong"})
        assert bad.status_code == 403

        admin = c.get(
            "/api/usage/summary?day=2026-12-22",
            headers={"X-Admin-Token": "admin-secret-token"},
        )
        assert admin.status_code == 200, admin.text
        ab = admin.json()
        assert ab["scope"] == "admin"
        assert ab["admin"]["account_count"] == 1
        assert ab["admin"]["totals"]["ocr_calls"] == 3
        # 게스트 쿠키 원문·이메일·이름은 응답에 없다
        assert sid not in admin.text
        assert "guest-" in ab["admin"]["accounts"][0]["subject_id"]
        assert "@" not in admin.text
    finally:
        app.state.sessions, app.state.session_limiter = old_reg, old_lim


def test_usage_summary_admin_disabled_without_token():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=10, seed_fixtures=False)
    old_reg, old_lim = app.state.sessions, app.state.session_limiter
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    try:
        c = TestClient(app)
        c.post("/api/session")
        r = c.get("/api/usage/summary", headers={"X-Admin-Token": "anything"})
        assert r.status_code == 403
    finally:
        app.state.sessions, app.state.session_limiter = old_reg, old_lim
