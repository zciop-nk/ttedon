"""비회원 체크·공유 확장 테스트.

B09 퍼널 · B10 A/B · B11 기기 제한 · B12 목표 초안 · 유료 질문 5개 · 공유 철회.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.check import extensions as check_ext
from app.main import app


@pytest.fixture(autouse=True)
def _many_sessions():
    """테스트가 세션을 여러 번 만들어도 IP 세션 생성 한도(기본값)에 걸리지 않게."""
    from app.session import SessionCreateLimiter

    old = getattr(app.state, "session_limiter", None)
    app.state.session_limiter = SessionCreateLimiter(limit=100_000, window_s=600)
    yield
    app.state.session_limiter = (
        old if old is not None else SessionCreateLimiter(limit=20, window_s=600)
    )


CONTRACT = (
    "계약서\n"
    "상호: 필라테스 하늘점\n"
    "회원권 이용약관\n"
    "제1조 환불: 수업 시작 전 해지 시 결제금액의 10%를 위약금으로 공제한다.\n"
    "제2조 양도: 회원은 사업자 동의를 받아 양도할 수 있다.\n"
    "제3조 자동결제: 동의 없이 자동 결제하지 않는다.\n"
    "제4조 휴회: 1회 최대 4주 휴회할 수 있다.\n"
    "제5조 유효기간: 유효기간이 지나면 남은 횟수는 소멸한다.\n"
)


def _guest():
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code in (200, 201), r.text
    return c


def _analyze(c):
    r = c.post("/api/check/analyze", json={"text": CONTRACT, "as_of": "2026-12-18"})
    assert r.status_code == 201, r.text
    return r.json()


def _openapi_paths():
    return set(app.openapi().get("paths", {}).keys())


def test_report_view_has_five_questions_and_persists_on_get():
    c = _guest()
    body = _analyze(c)
    qs = body["questions"]
    assert len(qs) == 5
    assert all(q["question"] for q in qs)
    got = c.get(f"/api/check/{body['check_id']}").json()
    assert len(got["questions"]) == 5
    assert [q["id"] for q in got["questions"]] == [q["id"] for q in qs]


def test_questions_ask_the_vendor_and_do_not_reveal_whether_clause_was_found():
    """질문은 항목별로 다르고, 조항이 있을 때와 없을 때가 같다(잠긴 결론을 드러내지 않는다)."""
    found = _analyze(_guest())
    missing = _guest().post("/api/check/analyze", json={"text": "연락 주세요"}).json()

    def by_item(view):
        return {q["related_item_id"]: q["question"] for q in view["questions"]}

    asked = by_item(found)
    assert set(asked) == {it["id"] for it in found["items"]}
    assert len(set(asked.values())) == 5
    assert asked == by_item(missing)
    assert not [q for q in asked.values() if "적힌 그대로" in q]


def test_share_revoke_makes_link_404_and_invalidates_cache():
    c = _guest()
    cid = _analyze(c)["check_id"]
    share = c.post(f"/api/check/{cid}/share").json()
    token = share["token"]
    first = c.get(f"/api/r/{token}")
    assert first.status_code == 200, first.text
    assert first.headers.get("cache-control") == "no-store"  # 캐시에 남기지 않음
    again = c.get(f"/api/r/{token}")
    assert again.status_code == 200  # 렌더 캐시 사용
    # 소유자 철회 → 캐시 무효 → 404
    rev = c.post(f"/api/check/{cid}/share/revoke")
    assert rev.status_code == 200, rev.text
    assert rev.json()["revoked"] is True
    gone = c.get(f"/api/r/{token}")
    assert gone.status_code == 404
    assert gone.json()["error"] == "share_not_found"
    # 멱등: 두 번째 철회도 200
    assert c.post(f"/api/check/{cid}/share/revoke").status_code == 200


def test_delete_share_by_token_then_404_and_events_blocked():
    c = _guest()
    cid = _analyze(c)["check_id"]
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    assert (
        c.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v1"}).status_code
        == 201
    )
    d = c.delete(f"/api/r/{token}")
    assert d.status_code == 200 and d.json()["revoked"] is True
    assert c.get(f"/api/r/{token}").status_code == 404
    assert (
        c.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v2"}).status_code
        == 404
    )
    assert c.delete("/api/r/nope").status_code == 404


def test_share_funnel_counts_and_dedup():
    c = _guest()
    cid = _analyze(c)["check_id"]
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    r1 = c.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v1"})
    assert r1.status_code == 201 and r1.json()["created"] is True
    dup = c.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v1"})
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert (
        c.post(f"/api/r/{token}/events", json={"stage": "click", "visitor_id": "v2"}).status_code
        == 201
    )
    assert (
        c.post(f"/api/r/{token}/events", json={"stage": "free", "visitor_id": "v1"}).status_code
        == 201
    )
    # 유료 단계는 브라우저가 보낼 수 없고, 방문자가 자기 점검을 결제로 열 때만 서버가 센다
    refused = c.post(f"/api/r/{token}/events", json={"stage": "paid", "visitor_id": "v1"})
    assert refused.status_code == 422 and refused.json()["error"] == "paid_stage_server_only"
    reg = app.state.check_registry
    assert (
        check_ext.record_paid_conversion(reg, token, visitor_id="v1", unlocked_check_id="chk-mine")
        is not None
    )
    funnel = c.get(f"/api/check/{cid}/funnel").json()
    assert funnel["counts"] == {"click": 2, "free": 1, "paid": 1}
    assert funnel["conversion"]["click_to_free"] == 0.5
    assert funnel["conversion"]["free_to_paid"] == 1.0
    assert funnel["conversion"]["click_to_paid"] == 0.5
    # 이벤트 총합 = 중복 제거된 4건
    assert funnel["event_count"] == 4
    bad = c.post(f"/api/r/{token}/events", json={"stage": "unknown", "visitor_id": "v1"})
    assert bad.status_code == 422


def test_ab_assignment_is_sticky_exposure_idempotent_and_metrics():
    c = _guest()
    e = "check_report_cta"
    a1 = c.get(f"/api/experiments/{e}/assignment?subject_id=user-1").json()
    a2 = c.get(f"/api/experiments/{e}/assignment?subject_id=user-1").json()
    assert a1["variant"] == a2["variant"]
    assert a1["sticky"] is True and a2["created"] is False
    # 결정형: 같은 대상은 언제나 같은 군
    from app.check.extensions import assign_variant

    assert a1["variant"] == assign_variant(e, "user-1")

    x1 = c.post(f"/api/experiments/{e}/exposures", json={"subject_id": "user-1"})
    assert x1.status_code == 201 and x1.json()["created"] is True
    x2 = c.post(f"/api/experiments/{e}/exposures", json={"subject_id": "user-1"})
    assert x2.status_code == 200 and x2.json()["duplicate"] is True
    c.post(f"/api/experiments/{e}/assignment?subject_id=user-2")
    c.post(f"/api/experiments/{e}/exposures", json={"subject_id": "user-2"})
    conv = c.post(f"/api/experiments/{e}/conversions", json={"subject_id": "user-1"})
    assert conv.status_code == 201 and conv.json()["converted"] is True
    m = c.get(f"/api/experiments/{e}/metrics").json()
    assert m["total_assigned"] == 2 and m["total_exposed"] == 2 and m["total_converted"] == 1
    assert sum(g["converted"] for g in m["groups"]) == 1
    for g in m["groups"]:
        if g["assigned"]:
            assert g["conversion_rate"] == round(g["converted"] / g["assigned"], 4)


def test_guest_device_key_is_part_of_rate_limit_keys():
    c = _guest()
    r = c.post(
        "/api/check/analyze",
        json={"text": CONTRACT, "as_of": "2026-12-18"},
        headers={"X-Device-Id": "device-abc"},
    )
    assert r.status_code == 201
    keys = app.state.check_analyze_limiter._hits.keys()
    assert any(str(k).startswith("device:") for k in keys)
    assert any(str(k).startswith("ip:") for k in keys)


def test_guest_device_limit_blocks_after_limit(monkeypatch):
    from app.check.limiter import CheckAnalyzeRateLimiter
    from app.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "check_analyze_rate_limit_per_min", 2)
    monkeypatch.setattr(s, "check_analyze_rate_limit_per_hour", 100)
    old_limiter = app.state.check_analyze_limiter
    limiter = CheckAnalyzeRateLimiter()
    app.state.check_analyze_limiter = limiter
    try:
        c = _guest()
        hdr = {"X-Device-Id": "device-block-test"}
        assert c.post("/api/check/analyze", json={"text": CONTRACT}, headers=hdr).status_code == 201
        assert c.post("/api/check/analyze", json={"text": CONTRACT}, headers=hdr).status_code == 201
        blocked = c.post("/api/check/analyze", json={"text": CONTRACT}, headers=hdr)
        assert blocked.status_code == 429
        assert blocked.json()["error"] == "rate_limited"
        # 같은 기기는 다른 세션(쿠키)으로도 막힌다 — 기기 키가 따로 세기 때문
        other = TestClient(app)
        other.post("/api/session")
        again = other.post("/api/check/analyze", json={"text": CONTRACT}, headers=hdr)
        assert again.status_code == 429
    finally:
        app.state.check_analyze_limiter = old_limiter


def test_check_goal_draft_is_idempotent_and_shaped_for_goal_link():
    c = _guest()
    cid = _analyze(c)["check_id"]
    r1 = c.post(f"/api/check/{cid}/goal-draft")
    assert r1.status_code == 201, r1.text
    d = r1.json()
    assert d["check_id"] == cid
    assert d["goal"]["candidate_endpoint"] == "/api/goals"
    assert d["goal"]["steps"]
    assert d["request_draft"]["body"]
    r2 = c.post(f"/api/check/{cid}/goal-draft")
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r2.json()["draft_id"] == d["draft_id"]


@pytest.fixture
def mock_billing(monkeypatch):
    """모의 결제(PAYMENT_TEST_MODE)와 빈 저장소. 실제 PG 호출은 없다.

    app.state는 setattr로 바꾸면 되돌릴 때 값이 지워져서 setitem을 쓴다.
    """
    from app.billing.store import BillingRegistry
    from app.check.store import CheckRegistry
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    monkeypatch.setitem(app.state._state, "billing_registry", BillingRegistry())
    registry = CheckRegistry()
    monkeypatch.setitem(app.state._state, "check_registry", registry)
    return registry


def _pay_and_unlock(c, cid, key):
    created = c.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": key}
    )
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    assert c.post(f"/api/billing/payments/{pid}/approve").status_code == 200
    unlocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert unlocked.status_code == 200, unlocked.text
    opened = c.get(f"/api/check/{cid}")  # 유료 항목은 잠금 해제 응답이 아니라 리포트에서 열린다
    return pid, [it["headline"] for it in opened.json()["items"]]


def _refund(c, pid):
    r = c.post(f"/api/billing/payments/{pid}/refund", json={"reason": "회귀 테스트"})
    assert r.status_code == 200, r.text


def _assert_draft_locked(res, headlines):
    steps = res.json()["goal"]["steps"]
    assert len(steps) == len(headlines) > 1
    assert steps[0]["detail"] == headlines[0] and steps[0]["locked"] is False
    for step in steps[1:]:
        assert step["title"]  # 라벨은 남는다
        assert step["detail"] is None and step["locked"] is True
    # 단계 설명이 아닌 다른 필드로도 잠긴 결론이 새지 않는다
    assert not [h for h in headlines[1:] if h in res.text]


def _assert_draft_open(res, headlines):
    steps = res.json()["goal"]["steps"]
    assert [s["detail"] for s in steps] == headlines
    assert all(s["locked"] is False for s in steps)


def test_goal_draft_follows_current_access_unpaid_paid_refunded(mock_billing):
    """결제 전에 만든 초안: 미결제는 잠김 → 결제하면 열림 → 환불하면 다시 잠김."""
    c = _guest()
    cid = _analyze(c)["check_id"]
    url = f"/api/check/{cid}/goal-draft"
    first = c.post(url)
    again = c.post(url)
    pid, headlines = _pay_and_unlock(c, cid, "goal-draft-before")
    paid = c.post(url)
    _refund(c, pid)
    assert c.get(f"/api/check/{cid}").json()["paid"] is False
    refunded = c.post(url)

    _assert_draft_locked(first, headlines)
    _assert_draft_locked(again, headlines)
    _assert_draft_open(paid, headlines)
    _assert_draft_locked(refunded, headlines)
    # 멱등: 권한이 바뀌어도 같은 초안 1개
    assert first.status_code == 201 and first.json()["duplicate"] is False
    for res in (again, paid, refunded):
        assert res.status_code == 200 and res.json()["duplicate"] is True
        assert res.json()["draft_id"] == first.json()["draft_id"]


def test_goal_draft_first_created_after_payment_locks_on_refund(mock_billing):
    c = _guest()
    cid = _analyze(c)["check_id"]
    url = f"/api/check/{cid}/goal-draft"
    pid, headlines = _pay_and_unlock(c, cid, "goal-draft-after")
    created = c.post(url)
    assert created.status_code == 201
    _assert_draft_open(created, headlines)
    _refund(c, pid)
    refunded = c.post(url)
    assert refunded.status_code == 200
    _assert_draft_locked(refunded, headlines)

    # 환불된 상태에서 처음 만들어도 잠긴 채로 나온다
    other = _analyze(c)["check_id"]
    pid2, headlines2 = _pay_and_unlock(c, other, "goal-draft-refunded-first")
    _refund(c, pid2)
    fresh = c.post(f"/api/check/{other}/goal-draft")
    assert fresh.status_code == 201
    _assert_draft_locked(fresh, headlines2)


def test_goal_draft_saved_before_fix_is_locked_on_read(mock_billing):
    """수정 전 코드가 저장한 초안(전체 결론, locked 키 없음)도 응답에서 잠긴다."""
    from app.check.extensions import build_goal_draft
    from app.check.store import COLLECTION_GOAL_DRAFT

    c = _guest()
    cid = _analyze(c)["check_id"]
    record = app.state.guest_check_cache.peek(cid)
    old = build_goal_draft(record)
    headlines = [it["headline"] for it in record["items"]]
    assert [s["detail"] for s in old["goal"]["steps"]] == headlines
    mock_billing.put_kv(COLLECTION_GOAL_DRAFT, cid, old)

    res = c.post(f"/api/check/{cid}/goal-draft")
    assert res.status_code == 200 and res.json()["draft_id"] == old["draft_id"]
    _assert_draft_locked(res, headlines)
    # 저장본은 그대로라 결제하면 열린다
    assert mock_billing.get_kv(COLLECTION_GOAL_DRAFT, cid) == old
    _pay_and_unlock(c, cid, "goal-draft-old")
    _assert_draft_open(c.post(f"/api/check/{cid}/goal-draft"), headlines)


def test_questions_hide_locked_summaries_until_paid_and_after_refund(mock_billing):
    c = _guest()
    analyzed = _analyze(c)
    cid = analyzed["check_id"]
    items = app.state.guest_check_cache.peek(cid)["items"]
    summaries = [it["summary"] for it in items]
    url = f"/api/check/{cid}"

    def assert_locked(view):
        assert len(view["questions"]) == 5
        assert view["questions"][0]["why"] == summaries[0]
        assert all(q["question"] and q["why"] for q in view["questions"])
        text = json.dumps(view, ensure_ascii=False)
        assert not [s for s in summaries[1:] if s in text]

    assert_locked(analyzed)
    assert_locked(c.get(url).json())
    pid, _ = _pay_and_unlock(c, cid, "questions")
    assert [q["why"] for q in c.get(url).json()["questions"]] == summaries
    _refund(c, pid)
    assert_locked(c.get(url).json())


def _assert_share(token, *, paid, headlines):
    """링크를 받은 다른 사람(세션 없음)이 보는 공유 리포트."""
    res = TestClient(app).get(f"/api/r/{token}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert "grant" not in body and "payment_id" not in res.text
    assert body["paid"] is paid
    assert body["locked_count"] == (0 if paid else len(headlines) - 1)
    leaked = [h for h in headlines[1:] if h in res.text]
    assert leaked == (headlines[1:] if paid else [])


@pytest.mark.parametrize("record_gone", [False, True])
def test_share_link_locks_after_refund(mock_billing, record_gone):
    """임시 점검 기록이 남아 있든 사라졌든(만료·계정 이관) 환불되면 공유도 잠긴다."""
    c = _guest()
    cid = _analyze(c)["check_id"]
    early = c.post(f"/api/check/{cid}/share").json()["token"]  # 결제 전에 만든 링크
    pid, headlines = _pay_and_unlock(c, cid, f"share-{record_gone}")
    late = c.post(f"/api/check/{cid}/share").json()["token"]
    if record_gone:
        app.state.guest_check_cache.delete(cid)
    for token in (early, late):
        _assert_share(token, paid=True, headlines=headlines)
    _refund(c, pid)
    for token in (early, late):
        _assert_share(token, paid=False, headlines=headlines)


def test_share_link_reopens_after_paying_again(mock_billing):
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, headlines = _pay_and_unlock(c, cid, "share-again-1")
    _refund(c, pid)
    token = c.post(f"/api/check/{cid}/share").json()["token"]  # 환불 상태에서 만든 링크
    stored = mock_billing.get_share(token)
    assert stored["report"]["paid"] is False and stored["grant"] is None
    assert not [h for h in headlines[1:] if h in json.dumps(stored, ensure_ascii=False)]
    _assert_share(token, paid=False, headlines=headlines)
    _pay_and_unlock(c, cid, "share-again-2")
    app.state.guest_check_cache.delete(cid)
    _assert_share(token, paid=True, headlines=headlines)


def test_share_link_of_account_check_locks_after_refund(mock_billing, monkeypatch):
    """계정으로 옮긴 점검을 결제한 뒤 환불. 계정 저장본은 공유 조회가 직접 읽지 못한다."""
    from app.auth.provider import StubOAuthProvider

    provider = StubOAuthProvider(subject="share-acct", email="share-acct@example.local")
    monkeypatch.setitem(app.state._state, "oauth_provider", provider)
    c = _guest()
    cid = _analyze(c)["check_id"]
    assert c.get("/api/auth/google/login", follow_redirects=True).status_code == 200
    claimed = c.post(f"/api/check/{cid}/claim")
    assert claimed.status_code == 200, claimed.text
    assert app.state.guest_check_cache.peek(cid) is None
    pid, headlines = _pay_and_unlock(c, cid, "share-account")
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    _assert_share(token, paid=True, headlines=headlines)
    _refund(c, pid)
    _assert_share(token, paid=False, headlines=headlines)


def test_share_link_of_expired_guest_check_locks_even_with_cached_report(mock_billing):
    """보관 시간이 지나고 렌더 캐시에 전체본이 남아 있어도 환불되면 잠긴다."""
    from app.check import service as check_service

    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, headlines = _pay_and_unlock(c, cid, "share-expired")
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    _assert_share(token, paid=True, headlines=headlines)
    assert check_service._SHARE_REPORT_CACHE[token]["paid"] is True
    cache = app.state.guest_check_cache
    cache._data[cid]["expires_at"] = cache.clock() - 1
    assert cache.peek(cid) is None
    _assert_share(token, paid=True, headlines=headlines)  # 결제가 유효하면 계속 열림
    _refund(c, pid)
    _assert_share(token, paid=False, headlines=headlines)


@pytest.mark.parametrize("broken", ["cancelled", "missing", "no_registry"])
def test_share_link_locks_when_payment_cancelled_or_unverifiable(mock_billing, monkeypatch, broken):
    from app.billing.store import BillingRegistry

    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, headlines = _pay_and_unlock(c, cid, f"share-{broken}")
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    _assert_share(token, paid=True, headlines=headlines)
    if broken == "cancelled":
        reg = app.state.billing_registry
        reg.put("payment", pid, {**reg.get("payment", pid), "status": "cancelled"})
    elif broken == "missing":
        monkeypatch.setitem(app.state._state, "billing_registry", BillingRegistry())
    else:
        monkeypatch.setitem(app.state._state, "billing_registry", None)
    _assert_share(token, paid=False, headlines=headlines)


def test_share_link_of_test_mode_unlock_without_payment_stays_open(mock_billing):
    c = _guest()
    cid = _analyze(c)["check_id"]
    unlocked = c.post(f"/api/check/{cid}/unlock")
    assert unlocked.status_code == 200, unlocked.text
    headlines = [it["headline"] for it in unlocked.json()["items"]]
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    _assert_share(token, paid=True, headlines=headlines)
    app.state.guest_check_cache.delete(cid)
    _assert_share(token, paid=True, headlines=headlines)


def test_share_link_without_payment_basis_is_locked(mock_billing):
    """수정 전 저장된 유료 링크는 결제를 확인할 근거가 없어, 기록이 사라지면 잠근다."""
    c = _guest()
    cid = _analyze(c)["check_id"]
    _pid, headlines = _pay_and_unlock(c, cid, "share-old")
    token = c.post(f"/api/check/{cid}/share").json()["token"]
    share = mock_billing.get_share(token)
    del share["grant"]
    mock_billing.save_share(share)
    _assert_share(token, paid=True, headlines=headlines)  # 점검 기록으로 결제를 확인
    app.state.guest_check_cache.delete(cid)
    _assert_share(token, paid=False, headlines=headlines)


def test_new_share_routes_are_registered():
    paths = _openapi_paths()
    for p in (
        "/api/r/{token}",
        "/api/check/{check_id}/share/revoke",
        "/api/check/{check_id}/funnel",
        "/api/check/{check_id}/goal-draft",
        "/api/experiments/{experiment}/assignment",
        "/api/experiments/{experiment}/exposures",
        "/api/experiments/{experiment}/metrics",
    ):
        assert p in paths, p
