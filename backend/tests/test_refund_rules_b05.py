"""B05·P-11 환불 규칙 코드 강제 — 열람 뒤 PG 취소 차단 · 5분 창 · 환불 신청 API.

실제 PG 서버 호출은 0건이다. 토스는 ``httpx.MockTransport``로 가로채고, 호출 횟수를 세어
차단된 요청이 PG 취소 API를 부르지 않았는지 확인한다.
"""
# ruff: noqa: F811 — pytest 픽스처 이름(checkout_env)을 테스트 인자로 그대로 쓴다

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import pytest
from test_checkout_pg_unlock_gate import (  # noqa: F401
    _analyze,
    _guest,
    _pay_real,
    _toss_handler,
    _use_toss,
    checkout_env,
)

from app.billing import refund_rules
from app.config import get_settings
from app.v15.common import KST, now_kst


def _counting(handler, calls):
    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return handler(request)

    return wrapped


def _payment(*, status="paid", paid_at, viewed_at=None, refunded=0, amount=2900):
    return {
        "payment_id": "pay-unit",
        "plan_id": "report_single",
        "status": status,
        "amount_krw": amount,
        "refunded_krw": refunded,
        "paid_at": paid_at.isoformat() if isinstance(paid_at, datetime) else paid_at,
        "test_mode": False,
        "real_payment": True,
        "content": {
            "kind": "check_report",
            "content_id": "chk-1",
            "linked_at": paid_at.isoformat() if isinstance(paid_at, datetime) else paid_at,
            "viewed_at": viewed_at.isoformat() if isinstance(viewed_at, datetime) else viewed_at,
            "views": 1 if viewed_at else 0,
        },
    }


# ---------------------------------------------------------------- 규칙 판정 단위


def test_refund_rule_allows_full_refund_only_before_view_within_five_minutes():
    paid = datetime(2026, 12, 23, 12, 0, tzinfo=KST)
    allowed = refund_rules.evaluate_refund(_payment(paid_at=paid), now=paid + timedelta(minutes=2))
    assert allowed["allowed"] is True and allowed["decision"] == "full_refund_allowed"
    assert allowed["refund_amount_krw"] == 2900 and allowed["seconds_remaining"] == 180
    assert allowed["window_minutes"] == 5 and allowed["policy"]["enforced"] is True
    assert allowed["content"]["viewed"] is False

    # 5분이 지나면 미열람이어도 자동 환불 창이 닫힌다
    expired = refund_rules.evaluate_refund(
        _payment(paid_at=paid), now=paid + timedelta(minutes=5, seconds=1)
    )
    assert expired["allowed"] is False
    assert expired["decision"] == "blocked_window_expired"
    assert expired["reason_code"] == "refund_window_expired"
    assert expired["http_status"] == 409 and expired["refundable_krw"] == 2900


def test_refund_rule_blocks_after_view_even_inside_window_and_by_owner():
    paid = datetime(2026, 12, 23, 12, 0, tzinfo=KST)
    viewed = paid + timedelta(seconds=40)
    blocked = refund_rules.evaluate_refund(
        _payment(paid_at=paid, viewed_at=viewed), now=paid + timedelta(seconds=60)
    )
    assert blocked["allowed"] is False
    assert blocked["decision"] == "blocked_after_view"
    assert blocked["reason_code"] == "refund_blocked_after_view"
    assert blocked["http_status"] == 409
    assert "열람" in blocked["reason"] and "청약철회" in blocked["reason"]
    assert blocked["content"]["viewed_at"] == viewed.isoformat()
    assert blocked["refund_amount_krw"] == 0

    # 부분 환불 뒤에도 열람했으면 남은 금액을 더 돌려줄 수 없다
    partial = _payment(status="partially_refunded", paid_at=paid, viewed_at=viewed, refunded=1000)
    verdict = refund_rules.evaluate_refund(partial, now=paid + timedelta(seconds=60))
    assert verdict["allowed"] is False and verdict["decision"] == "blocked_after_view"


def test_refund_rule_status_cases():
    paid = datetime(2026, 12, 23, 12, 0, tzinfo=KST)
    now = paid + timedelta(seconds=10)
    for status, code in (
        ("pending", "payment_not_paid"),
        ("failed", "payment_failed"),
        ("cancelled", "payment_cancelled"),
        ("refunded", "already_refunded"),
    ):
        verdict = refund_rules.evaluate_refund(_payment(status=status, paid_at=paid), now=now)
        assert verdict["allowed"] is False and verdict["reason_code"] == code
        assert verdict["http_status"] == 409
    # 승인 시각이 없는 유료 결제는 창을 계산할 수 없어 막는다(fail-closed)
    missing = refund_rules.evaluate_refund(_payment(paid_at=None), now=now)
    assert missing["allowed"] is False and missing["reason_code"] == "refund_window_unknown"


def test_plan_catalog_exposes_code_enforced_refund_policy():
    c = _guest()
    body = c.get("/api/billing/plans").json()
    assert body["refund_policy_hypothesis"]["hypothesis"] is True
    enforced = body["refund_policy_enforced"]
    assert enforced["enforced"] is True and enforced["hypothesis"] is True
    assert enforced["full_refund_window_minutes"] == 5 and enforced["max_days"] == 14


# ---------------------------------------------------------------- 실결제(PG 모의) 흐름


def test_pg_cancel_blocked_after_paid_report_viewed_and_pg_not_called(checkout_env, monkeypatch):
    calls: list[tuple[str, str]] = []
    _use_toss(monkeypatch, _counting(_toss_handler(), calls))
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "p11-view-check")

    # 결제 직후 아직 열람 전: 5분 안이라 환불 가능
    before = c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()
    assert before["allowed"] is True and before["decision"] == "full_refund_allowed"
    assert before["content"]["viewed"] is False

    # 잠금 해제만 한 상태: 결제에 점검 리포트가 묶이고, 아직 열람 전이다
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200
    linked = reg.get("payment", pid)["content"]
    assert linked["content_id"] == cid and linked["viewed_at"] is None
    unlocked = c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()
    assert unlocked["allowed"] is True and unlocked["content"]["content_id"] == cid

    # 유료 리포트를 연다(GET /api/check/{id}) → 열람 기록
    assert c.get(f"/api/check/{cid}").json()["paid"] is True
    viewed = reg.get("payment", pid)["content"]
    assert viewed["viewed_at"] is not None and viewed["views"] == 1
    second = c.get(f"/api/check/{cid}")
    assert second.status_code == 200
    again = reg.get("payment", pid)["content"]
    assert again["views"] == 2 and again["viewed_at"] == viewed["viewed_at"]

    after = c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()
    assert after["allowed"] is False and after["decision"] == "blocked_after_view"
    assert after["content"]["viewed"] is True
    assert after["reason_code"] == "refund_blocked_after_view"

    # 결제한 본인이어도 PG 취소 API는 부를 수 없다 — 409 + 사유, PG 호출 0
    blocked = c.post(
        f"/api/billing/payments/{pid}/pg-cancel",
        json={"reason": "단순 변심", "idempotency_key": "p11-cancel-1"},
    )
    assert blocked.status_code == 409
    body = blocked.json()
    assert body["error"] == "refund_blocked_after_view"
    assert "열람" in body["detail"] and body["viewed"] is True
    assert body["viewed_at"] == viewed["viewed_at"]
    assert body["decision"] == "blocked_after_view"
    # 환불 신청 API도 같은 규칙으로 막는다
    request_blocked = c.post(
        f"/api/billing/payments/{pid}/refund-request",
        json={"reason": "단순 변심", "idempotency_key": "p11-req-1"},
    )
    assert request_blocked.status_code == 409
    assert request_blocked.json()["error"] == "refund_blocked_after_view"

    assert calls == [
        ("POST", "/v1/payments/confirm")
    ]  # 취소 API 호출 0 — 승인 확인 뒤 아무것도 안 불렀다
    stored = reg.get("payment", pid)
    assert stored["status"] == "paid" and stored["refunded_krw"] == 0


def test_report_pdf_download_counts_as_view(checkout_env, monkeypatch):
    calls: list[tuple[str, str]] = []
    _use_toss(monkeypatch, _counting(_toss_handler(), calls))
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "p11-pdf-view")
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200
    assert c.get(f"/api/check/{cid}/report.pdf").status_code == 200
    content = reg.get("payment", pid)["content"]
    assert content["viewed_at"] is not None
    assert content["view_channels"][-1]["channel"] == "report_pdf"
    blocked = c.post(f"/api/billing/payments/{pid}/pg-cancel", json={})
    assert blocked.status_code == 409 and blocked.json()["error"] == "refund_blocked_after_view"
    assert [p for _m, p in calls if p.endswith("/cancel")] == []


def test_refund_request_allowed_before_view_calls_pg_cancel_and_revokes_access(
    checkout_env, monkeypatch
):
    calls: list[tuple[str, str]] = []
    _use_toss(monkeypatch, _counting(_toss_handler(), calls))
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "p11-refund-ok")
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200

    out = c.post(
        f"/api/billing/payments/{pid}/refund-request",
        json={"reason": "결제 실수", "idempotency_key": "p11-refund-req-1"},
    )
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["status"] == "refunded" and body["refunded_krw"] == 2900
    assert body["last_refund"]["real_refund"] is True
    assert body["last_refund"]["provider_cancel_id"] == "tx-cancel-1"
    assert body["refund_request"]["allowed"] is True
    assert body["refund_request"]["real_refund"] is True
    assert [p for _m, p in calls].count("/v1/payments/pk_checkout_1/cancel") == 1

    after = c.get(f"/api/check/{cid}").json()
    assert after["paid"] is False and after["access"]["reason"] == "payment_refunded"
    again = c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()
    assert again["allowed"] is False and again["reason_code"] == "already_refunded"
    twice = c.post(f"/api/billing/payments/{pid}/refund-request", json={})
    assert twice.status_code == 409
    # 같은 멱등키로 다시 신청하면 같은 결과(이중 환불·PG 재호출 0)
    replay = c.post(
        f"/api/billing/payments/{pid}/refund-request",
        json={"reason": "결제 실수", "idempotency_key": "p11-refund-req-1"},
    )
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    assert replay.json()["refund_request"]["idempotent_replay"] is True
    assert [p for _m, p in calls].count("/v1/payments/pk_checkout_1/cancel") == 1
    assert reg.get("payment", pid)["status"] == "refunded"


def test_refund_window_expired_blocks_pg_cancel_and_refund_request(checkout_env, monkeypatch):
    calls: list[tuple[str, str]] = []
    _use_toss(monkeypatch, _counting(_toss_handler(), calls))
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "p11-expired")
    record = reg.get("payment", pid)
    record["paid_at"] = (now_kst() - timedelta(minutes=10)).isoformat()
    reg.put("payment", pid, record)

    eligibility = c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()
    assert eligibility["allowed"] is False
    assert eligibility["reason_code"] == "refund_window_expired"
    assert eligibility["seconds_remaining"] == 0

    blocked = c.post(f"/api/billing/payments/{pid}/pg-cancel", json={})
    assert blocked.status_code == 409 and blocked.json()["error"] == "refund_window_expired"
    request_blocked = c.post(f"/api/billing/payments/{pid}/refund-request", json={})
    assert request_blocked.status_code == 409
    assert request_blocked.json()["error"] == "refund_window_expired"
    assert [p for _m, p in calls if p.endswith("/cancel")] == []
    assert c.get(f"/api/check/{cid}").json()["paid"] is False


def test_only_owner_can_read_eligibility_or_request_refund(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "p11-owner")
    other = _guest()
    assert other.get(f"/api/billing/payments/{pid}/refund-eligibility").status_code == 403
    r = other.post(f"/api/billing/payments/{pid}/refund-request", json={})
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    assert cid  # 점검은 결제 소유자 것


# ---------------------------------------------------------------- 테스트 모드(모의 결제)


def test_mock_refund_request_allowed_before_view_and_blocked_after_view(monkeypatch):
    from fastapi.testclient import TestClient

    from app.billing.store import BillingRegistry
    from app.check.store import CheckRegistry
    from app.main import app

    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    monkeypatch.setitem(app.state._state, "billing_registry", BillingRegistry())
    monkeypatch.setitem(app.state._state, "check_registry", CheckRegistry())
    c = TestClient(app)
    assert c.post("/api/session").status_code in (200, 201)

    # 결제·승인만 하고 열람 전 → 환불 신청 허용(모의 환불)
    created = c.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "b05-mock-1"}
    )
    pid = created.json()["payment_id"]
    assert c.post(f"/api/billing/payments/{pid}/approve").status_code == 200
    ok = c.post(f"/api/billing/payments/{pid}/refund-request", json={"reason": "실수"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "refunded"
    assert ok.json()["refund_request"]["real_refund"] is False

    # 다른 결제는 잠금 해제 → 열람 → 환불 신청 차단
    analyzed = c.post("/api/check/analyze", json={"text": "제1조 위험 조항."}).json()
    cid2 = analyzed["check_id"]
    created2 = c.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "b05-mock-2"}
    )
    pid2 = created2.json()["payment_id"]
    assert c.post(f"/api/billing/payments/{pid2}/approve").status_code == 200
    assert c.post(f"/api/check/{cid2}/unlock", json={"payment_id": pid2}).status_code == 200
    assert c.get(f"/api/check/{cid2}").status_code == 200  # 열람
    blocked = c.post(f"/api/billing/payments/{pid2}/refund-request", json={})
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "refund_blocked_after_view"
    assert blocked.json()["viewed"] is True


def _unlocked(c, key):
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, key)
    r = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert r.status_code == 200, r.text
    return cid, pid, r.json()


def _refund_blocked(c, pid):
    return c.get(f"/api/billing/payments/{pid}/refund-eligibility").json()["reason_code"] == (
        "refund_blocked_after_view"
    )


def test_unlock_answer_has_no_paid_content_so_it_is_not_a_view(checkout_env, monkeypatch):
    """잠금 해제 응답만 받아 두고 환불하는 우회를 막는다: 응답에 유료 항목의 근거·상세가 없다."""
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid, pid, body = _unlocked(c, "b3-unlock-only")
    assert body["paid"] is True and body["preview"] is True
    hidden = [i for i in body["items"] if i["locked"]]
    assert len(hidden) == len(body["items"]) - 1
    assert all(not i.get("evidence") and not i.get("details") for i in hidden)
    assert not _refund_blocked(c, pid)
    assert c.get(f"/api/check/{cid}").json()["preview"] is False
    assert _refund_blocked(c, pid)


def test_paid_share_link_counts_as_view_but_making_it_does_not(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid, pid, _body = _unlocked(c, "b3-share")
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    assert not _refund_blocked(c, pid)
    assert c.get(f"/api/r/{token}").json()["locked_count"] == 0
    assert _refund_blocked(c, pid)
    content = checkout_env.get("payment", pid)["content"]
    assert content["view_channels"][-1]["channel"] == "share_view"


def test_free_share_link_is_not_a_paid_view(checkout_env, monkeypatch):
    """결제 전에 만든 링크를 무료로 본 것은 열람이 아니다. 결제 뒤 그 링크가 열리면 열람이다."""
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid = _analyze(c)["check_id"]
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    pid, _paid = _pay_real(c, "b3-share-first")
    assert c.get(f"/api/r/{token}").json()["paid"] is False
    assert not _refund_blocked(c, pid)
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200
    assert not _refund_blocked(c, pid)
    assert c.get(f"/api/r/{token}").json()["paid"] is True
    assert _refund_blocked(c, pid)


@pytest.mark.parametrize(
    ("path", "body"), [("goal-draft", None), ("listing", {"vendor": "테스트 필라테스"})]
)
def test_other_paid_answers_count_as_view(checkout_env, monkeypatch, path, body):
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid, pid, _body = _unlocked(c, f"b3-{path}")
    r = c.post(f"/api/check/{cid}/{path}", json=body)
    assert r.status_code in (200, 201), r.text
    assert _refund_blocked(c, pid)


def test_paid_step_counts_only_visitors_who_paid_for_their_own_check(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    owner, visitor = _guest(), _guest()
    shared = _analyze(owner)["check_id"]
    token = owner.post(f"/api/check/{shared}/share").json()["token"]

    def paid():
        return owner.get(f"/api/check/{shared}/funnel").json()["counts"]["paid"]

    def pay(c, cid, key, who):
        pid, _p = _pay_real(c, key)
        ref = {"payment_id": pid, "share_token": token, "visitor_id": who}
        for _ in range(2):  # 다시 불러도 한 번만 센다
            assert c.post(f"/api/check/{cid}/unlock", json=ref).status_code == 200

    visitor.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v-1"})
    pay(visitor, _analyze(visitor)["check_id"], "b3-never-clicked", "v-2")
    assert paid() == 0  # 링크를 연 적 없는 방문자
    pay(owner, shared, "b3-owner", "v-1")
    assert paid() == 0  # 공유한 점검 자체의 결제
    pay(visitor, _analyze(visitor)["check_id"], "b3-visitor", "v-1")
    assert paid() == 1
