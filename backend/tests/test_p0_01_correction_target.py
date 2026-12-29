"""S03: explicit correction must target the original incident."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from app.approval.store import InMemoryStore
from app.graph import notice_graph as graph


def test_explicit_correction_prefers_original_case(monkeypatch):
    store = Mock()
    store.lock = nullcontext()
    store.is_latest_relevant.return_value = True
    store.prior_notice_case_id.return_value = "original-case"
    notice = SimpleNamespace(corrects_notice_id="original-notice", body="정정")
    monkeypatch.setattr(graph, "_deps", lambda _: SimpleNamespace(store=store))
    monkeypatch.setattr(graph, "_notice", lambda *_: notice)
    monkeypatch.setattr(graph, "_lower_than_relevant", lambda *_: None)
    invalidate = Mock(return_value="unrelated-pending-case")
    monkeypatch.setattr(graph, "_invalidate_pending", invalidate)
    state = {
        "pass_id": "pass",
        "notice_id": "correction",
        "cls": SimpleNamespace(notice_type=graph.NoticeType.OTHER),
    }
    result = asyncio.run(graph.order(state, {}))
    assert result["superseded"] == "original-case"
    assert result["correction"] == [graph.ReasonCode.CORRECTION_RECEIVED]
    invalidate.assert_called_once_with(store, "pass", "correction")
    store.prior_notice_case_id.assert_called_once_with("pass", "original-notice", "correction")


def test_correction_without_valid_original_preserves_pending_target(monkeypatch):
    store = Mock()
    store.lock = nullcontext()
    store.is_latest_relevant.return_value = True
    store.prior_notice_case_id.return_value = None
    notice = SimpleNamespace(corrects_notice_id="missing-notice", body="정정")
    monkeypatch.setattr(graph, "_deps", lambda _: SimpleNamespace(store=store))
    monkeypatch.setattr(graph, "_notice", lambda *_: notice)
    monkeypatch.setattr(graph, "_lower_than_relevant", lambda *_: None)
    monkeypatch.setattr(graph, "_invalidate_pending", lambda *_: "pending-case")
    state = {
        "pass_id": "pass",
        "notice_id": "correction",
        "cls": SimpleNamespace(notice_type=graph.NoticeType.OTHER),
    }
    result = asyncio.run(graph.order(state, {}))
    assert result["superseded"] == "pending-case"


def test_original_case_lookup_rejects_cross_pass_and_future_notices():
    store = InMemoryStore()
    store.notice_acceptance.update(
        {
            "original": ("pass", "original-case"),
            "current": ("pass", "current-case"),
            "foreign": ("other-pass", "foreign-case"),
            "future": ("pass", "future-case"),
        }
    )
    store.notice_seq.update({"original": 1, "foreign": 2, "current": 3, "future": 4})
    assert store.prior_notice_case_id("pass", "original", "current") == "original-case"
    assert store.prior_notice_case_id("pass", "foreign", "current") is None
    assert store.prior_notice_case_id("pass", "future", "current") is None
    assert store.prior_notice_case_id("pass", "current", "current") is None
