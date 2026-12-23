"""담당자 문의·신고 화면 API (B17): 목록 권한, 정렬, 작성자 식별자 비노출, 삭제와 겹친 처리."""

from __future__ import annotations

import json
import threading

import pytest
from test_account_delete_support import ADMIN, _guest, support_env  # noqa: F401

from app.config import get_settings
from app.support import service as support_service


def _ticket(c, body="앱이 열리지 않아요"):
    r = c.post("/api/support/tickets", json={"category": "bug", "subject": "오류", "body": body})
    assert r.status_code == 201, r.text
    return r.json()["ticket_id"]


def _dispute(c):
    r = c.post(
        "/api/reports",
        json={
            "target_type": "transaction",
            "target_id": "trx-1",
            "category": "dispute",
            "reason": "조건이 달라요",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["report_id"]


def _ids(rows):
    return [r.get("ticket_id") or r.get("report_id") for r in rows]


def test_inbox_requires_the_admin_key(support_env, monkeypatch):  # noqa: F811
    c = _guest()
    _ticket(c)
    for headers in ({}, {"x-admin-token": "wrong"}, {"x-admin-token": "틀림".encode()}):
        r = c.get("/api/admin/support", headers=headers)
        assert r.status_code == 403 and r.json()["error"] == "admin_required"
    monkeypatch.setattr(get_settings(), "usage_admin_token", "")
    r = c.get("/api/admin/support", headers={"x-admin-token": ""})
    assert r.status_code == 503 and r.json()["error"] == "admin_not_configured"


def test_inbox_lists_everyone_without_owner_ids(support_env):  # noqa: F811
    first, second = _guest(), _guest()
    ticket, dispute = _ticket(first), _dispute(second)
    r = first.get("/api/admin/support", headers=ADMIN)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert set(_ids(body["open"])) == {ticket, dispute} and body["done"] == []
    assert {x["owner_kind"] for x in body["open"]} == {"guest"}
    raw = json.dumps(body)
    for row in support_env.list("ticket") + support_env.list("report"):
        assert (row.get("owner_session_id") or row.get("reporter_session_id")) not in raw


def test_answered_items_leave_the_open_list_and_urgent_comes_first(support_env):  # noqa: F811
    c = _guest()
    late, soon, done = _ticket(c), _ticket(c), _ticket(c)
    row = support_env.get("ticket", soon)
    row["sla_due_at"] = "2020-01-01T00:00:00+09:00"
    support_env.put("ticket", soon, row)
    r = c.post(
        f"/api/support/tickets/{done}/status",
        json={"status": "answered", "reply": "고쳤어요"},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    body = c.get("/api/admin/support", headers=ADMIN).json()
    assert _ids(body["open"]) == [soon, late]
    assert _ids(body["done"]) == [done] and body["done_total"] == 1


def test_erased_items_cannot_be_answered(support_env):  # noqa: F811
    c = _guest()
    ticket, dispute = _ticket(c), _dispute(c)
    assert c.delete("/api/session").status_code in (200, 204)
    for path in (f"/api/support/tickets/{ticket}/status", f"/api/reports/{dispute}/status"):
        r = c.post(path, json={"status": "resolved"}, headers=ADMIN)
        assert r.status_code == 409 and r.json()["error"] == "record_anonymized"
    body = _guest().get("/api/admin/support", headers=ADMIN).json()
    assert body["open"] == [] and all(x["anonymized"] for x in body["done"])


@pytest.mark.parametrize("kind", ["ticket", "report"])
def test_answer_overlapping_a_deletion_does_not_restore_content(support_env, monkeypatch, kind):  # noqa: F811
    """답변을 저장하는 사이 작성자가 지우면, 지운 내용이 다시 저장되지 않아야 한다."""
    c = _guest()
    key = _ticket(c, body="지워져야 할 내용") if kind == "ticket" else _dispute(c)
    field = "owner_session_id" if kind == "ticket" else "reporter_session_id"
    sid = support_env.get(kind, key)[field]
    eraser = threading.Thread(
        target=support_service.anonymize_owner, args=(support_env,), kwargs={"session_ids": [sid]}
    )
    real_put = support_env.put

    def put_while_erasing(*args):
        if eraser.ident is None:
            eraser.start()
            eraser.join(timeout=0.5)
        real_put(*args)

    monkeypatch.setattr(support_env, "put", put_while_erasing)
    update = (
        support_service.update_ticket_status
        if kind == "ticket"
        else support_service.update_report_status
    )
    update(support_env, key, payload={"status": "resolved"})
    eraser.join(timeout=10)
    row = support_env.get(kind, key)
    assert row["anonymized_at"] and row["body" if kind == "ticket" else "reason"] is None
