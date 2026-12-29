from contextvars import Context
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from app.usage import service_budget as budget


@pytest.fixture
def callback(monkeypatch):
    ledger = Mock()
    monkeypatch.setattr(budget, "SERVICE_BUDGET", ledger)
    monkeypatch.setattr(budget, "estimate_llm_cost_micros", lambda total, **kw: total * 2)
    return budget.service_callbacks(settings=SimpleNamespace())[0], ledger


def response(total):
    return SimpleNamespace(llm_output={"token_usage": {"total_tokens": total}})


def test_interleaved_idless_requests_charge_their_own_tokens_and_cost(callback):
    handler, ledger = callback
    first, second = Context(), Context()

    def start(subject):
        with budget.budget_subject_scope(subject):
            handler.on_chat_model_start({}, [])

    first.run(start, "user:a")
    second.run(start, "user:b")
    first.run(handler.on_llm_end, response(3))
    second.run(handler.on_llm_end, response(7))
    assert ledger.user_add.call_args_list == [
        call("user:a", "llm_tokens", 3),
        call("user:a", budget.COST_KIND, 6),
        call("user:b", "llm_tokens", 7),
        call("user:b", budget.COST_KIND, 14),
    ]
    assert first.run(handler._end_subject) is None
    assert second.run(handler._end_subject) is None


def test_error_releases_only_failed_run(callback):
    handler, ledger = callback
    with budget.budget_subject_scope("user:a"):
        handler.on_llm_start({}, [], run_id="failed")
    with budget.budget_subject_scope("user:b"):
        handler.on_llm_start({}, [], run_id="ok")
    handler.on_llm_error(RuntimeError("private"), run_id="failed")
    assert handler._runs == {"ok": "user:b"}
    ledger.user_add.assert_not_called()
    handler.on_llm_end(response(5), run_id="ok")
    ledger.user_add.assert_any_call("user:b", "llm_tokens", 5)
    assert not handler._runs


def test_invalid_usage_releases_run_even_if_parsing_fails(callback):
    handler, ledger = callback
    with budget.budget_subject_scope("user:a"):
        handler.on_llm_start({}, [], run_id="broken")
    with pytest.raises(ValueError):
        handler.on_llm_end(response("invalid"), run_id="broken")
    assert not handler._runs
    ledger.user_add.assert_not_called()
