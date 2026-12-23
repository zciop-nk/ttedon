"""요청별 사용자 LLM 예산 콜백 배선 검증 (2026-12-23).

PR #6은 ``service_callbacks(subject=...)``와 사용자별 일·월 한도를 만들었지만 호출부는
subject를 넘기지 않았다. 여기서는 HTTP 요청의 세션 쿠키 → ``user:{id}`` / ``guest-{hash12}``
subject가 contextvar를 통해 앱 시작 때 만든 공용 모델 콜백까지 전달되고, 서로 다른 두
사용자의 한도가 독립적으로 차감·차단되는지 확인한다.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from app.auth.models import OAuthIdentity
from app.config import get_settings
from app.session import COOKIE, SessionRegistry, token_hash
from app.usage import service_budget as sb
from app.usage.budget_store import MemoryBudgetStore
from app.usage.request_scope import UserBudgetScopeMiddleware
from app.usage.service_budget import (
    KST,
    ServiceBudget,
    ServiceBudgetExceeded,
    budget_subject,
    budget_subject_scope,
    current_budget_subject,
    service_callbacks,
    subject_for_request,
)

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def fresh(monkeypatch):
    budget = ServiceBudget(MemoryBudgetStore())
    monkeypatch.setattr(sb, "SERVICE_BUDGET", budget)
    return budget


def _limit_user_daily_calls(monkeypatch, calls: int) -> None:
    """검증용 사용자 하루 호출 한도만 조인다 (서비스 한도는 넉넉히)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "user_daily_llm_calls", calls)
    monkeypatch.setattr(settings, "user_daily_llm_tokens", 100_000)
    monkeypatch.setattr(settings, "user_daily_llm_cost_usd", 10.0)
    monkeypatch.setattr(settings, "user_monthly_llm_calls", 100)
    monkeypatch.setattr(settings, "service_daily_llm_calls", 100)
    monkeypatch.setattr(settings, "service_daily_llm_tokens", 1_000_000)
    monkeypatch.setattr(settings, "service_daily_llm_cost_usd", 100.0)


def _response(tokens: int = 0):
    return SimpleNamespace(llm_output={"token_usage": {"total_tokens": tokens}}, generations=[])


def _registry() -> SessionRegistry:
    return SessionRegistry(FIX, ttl_s=3600, max_sessions=10, seed_fixtures=False)


def _login(reg: SessionRegistry, subject: str):
    sid, _ = reg.create()
    user, token = reg.login_with_oauth(sid, OAuthIdentity(provider="stub", subject=subject))
    return user, token


def _mini_app(reg: SessionRegistry, model) -> FastAPI:
    """요청 미들웨어 + 공용 모델 콜백만 확인하는 최소 앱 (같은 model을 모든 요청이 공유)."""
    mini = FastAPI()
    mini.state.sessions = reg
    mini.add_middleware(UserBudgetScopeMiddleware)

    @mini.exception_handler(ServiceBudgetExceeded)
    def _over(_request, exc: ServiceBudgetExceeded) -> JSONResponse:
        return JSONResponse({"error": "service_budget_exceeded", "kind": exc.kind}, status_code=429)

    @mini.post("/api/probe")
    def probe():
        return {"content": model.invoke("hi").content}

    return mini


# ---------------------------------------------------------------- subject 계산


def test_subject_for_request_returns_user_or_guest_or_none():
    reg = _registry()
    assert subject_for_request(reg, None) is None
    assert subject_for_request(None, None) is None
    assert budget_subject() == "anonymous"
    assert budget_subject(user_id="usr-x") == "user:usr-x"

    guest_sid, _ = reg.create()
    assert subject_for_request(reg, guest_sid) == f"guest-{token_hash(guest_sid)[:12]}"

    user, token = _login(reg, "subj-format")
    assert subject_for_request(reg, token) == f"user:{user.user_id}"


def test_subject_for_request_returns_none_when_session_lookup_fails():
    class Broken:
        def user_for_session(self, cookie):
            raise RuntimeError("db down")

    assert subject_for_request(Broken(), "some-cookie") is None


def test_budget_subject_scope_sets_and_restores_context():
    assert current_budget_subject() is None
    with budget_subject_scope("user:usr-a"):
        assert current_budget_subject() == "user:usr-a"
        with budget_subject_scope("guest-abc"):
            assert current_budget_subject() == "guest-abc"
        assert current_budget_subject() == "user:usr-a"
    assert current_budget_subject() is None


# ---------------------------------------------------------------- 콜백 단위


def test_shared_callback_reads_request_context_for_two_users_independently(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=1)
    # 앱 시작 때 한 번 만든 공용 콜백 (subject 없음) — 요청마다 contextvar에서 주체를 읽는다
    callback = service_callbacks()[0]

    with budget_subject_scope("user:usr-a"):
        callback.on_chat_model_start(None, [])
        callback.on_llm_end(_response(120))

    # A의 하루 한도(1회) 소진 → A의 다음 호출은 서비스 카운터를 올리기 전에 막힌다
    with budget_subject_scope("user:usr-a"):
        with pytest.raises(ServiceBudgetExceeded):
            callback.on_chat_model_start(None, [])
    assert fresh.snapshot()["used"]["llm_calls"] == 1

    # B는 같은 공용 콜백을 쓰지만 자기 한도가 따로 있어 통과한다
    with budget_subject_scope("user:usr-b"):
        callback.on_chat_model_start(None, [])
        callback.on_llm_end(_response(80))

    now = datetime.now(KST)
    a = fresh.user_snapshot("user:usr-a", now=now)
    b = fresh.user_snapshot("user:usr-b", now=now)
    assert a["counts"]["llm_calls"] == 1 and a["counts"]["llm_tokens"] == 120
    assert b["counts"]["llm_calls"] == 1 and b["counts"]["llm_tokens"] == 80
    assert fresh.snapshot(now=now)["used"]["llm_calls"] == 2


def test_interleaved_runs_record_tokens_to_the_user_that_started_them(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=5)
    callback = service_callbacks()[0]
    run_a, run_b = uuid4(), uuid4()

    with budget_subject_scope("user:usr-a"):
        callback.on_chat_model_start(None, [], run_id=run_a)
    with budget_subject_scope("user:usr-b"):
        callback.on_chat_model_start(None, [], run_id=run_b)

    # 끝날 때는 요청 context가 이미 지난 뒤여도 시작 때 고른 주체에게 토큰이 붙어야 한다
    callback.on_llm_end(_response(50), run_id=run_a)
    callback.on_llm_end(_response(30), run_id=run_b)

    now = datetime.now(KST)
    assert fresh.user_snapshot("user:usr-a", now=now)["counts"]["llm_tokens"] == 50
    assert fresh.user_snapshot("user:usr-b", now=now)["counts"]["llm_tokens"] == 30


def test_callback_without_subject_or_request_context_charges_service_only(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=1)
    callback = service_callbacks()[0]
    callback.on_chat_model_start(None, [])
    callback.on_llm_end(_response(40))

    assert fresh.snapshot()["used"]["llm_calls"] == 1
    assert fresh.user_snapshot("anonymous")["counts"]["llm_calls"] == 0


def test_explicit_subject_wins_over_request_context(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=1)
    callback = service_callbacks("user:background-job")[0]
    with budget_subject_scope("user:usr-request"):
        callback.on_chat_model_start(None, [])
        callback.on_llm_end(_response(10))
    with pytest.raises(ServiceBudgetExceeded):
        callback.on_chat_model_start(None, [])

    now = datetime.now(KST)
    assert fresh.user_snapshot("user:background-job", now=now)["counts"]["llm_calls"] == 1
    assert fresh.user_snapshot("user:usr-request", now=now)["counts"]["llm_calls"] == 0


# ---------------------------------------------------------------- HTTP 미들웨어


def test_http_requests_charge_logged_in_and_guest_subjects_independently(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=1)
    reg = _registry()
    # 앱 시작 때 만든 공용 모델(요청 안에서 만들지 않는다)
    model = FakeListChatModel(responses=["ok"] * 10, callbacks=service_callbacks())
    mini = _mini_app(reg, model)

    guest_a_sid, _ = reg.create()
    guest_b_sid, _ = reg.create()
    user, user_token = _login(reg, "subj-http")
    guest_a_subject = f"guest-{token_hash(guest_a_sid)[:12]}"
    guest_b_subject = f"guest-{token_hash(guest_b_sid)[:12]}"
    user_subject = f"user:{user.user_id}"

    ca = TestClient(mini, cookies={COOKIE: guest_a_sid})
    cb = TestClient(mini, cookies={COOKIE: guest_b_sid})
    cu = TestClient(mini, cookies={COOKIE: user_token})

    assert ca.post("/api/probe").status_code == 200
    assert ca.post("/api/probe").status_code == 429  # 게스트 A 하루 한도 소진

    # 게스트 B와 로그인 사용자는 각자 자기 한도로 따로 차감된다
    assert cb.post("/api/probe").status_code == 200
    assert cu.post("/api/probe").status_code == 200
    assert cu.post("/api/probe").status_code == 429

    now = datetime.now(KST)
    assert fresh.user_snapshot(guest_a_subject, now=now)["counts"]["llm_calls"] == 1
    assert fresh.user_snapshot(guest_b_subject, now=now)["counts"]["llm_calls"] == 1
    assert fresh.user_snapshot(user_subject, now=now)["counts"]["llm_calls"] == 1
    assert fresh.snapshot(now=now)["used"]["llm_calls"] == 3


def test_http_request_without_cookie_charges_service_only(fresh, monkeypatch):
    _limit_user_daily_calls(monkeypatch, calls=1)
    reg = _registry()
    model = FakeListChatModel(responses=["ok"] * 5, callbacks=service_callbacks())
    mini = _mini_app(reg, model)
    c = TestClient(mini)

    assert c.post("/api/probe").status_code == 200
    assert fresh.snapshot()["used"]["llm_calls"] == 1
    assert fresh.user_snapshot("anonymous")["counts"]["llm_calls"] == 0
