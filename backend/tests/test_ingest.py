"""자동 수집(수신) API — 토큰 발급·폐기, 단일 수신 엔드포인트, 사람별 누적 타임라인.

- 토큰 원문은 발급 응답에서 한 번만 보이고 저장소에는 해시만 남는다.
- 이벤트는 멱등(external_id/같은 내용), 토큰별 하루 한도, PII 마스킹, 결정형 분류를 거친다.
- 같은 사람(sender_name)의 차용 흐름이 차용 후보 → 기한 → 부분 상환 → 재요청 경고로 쌓인다.
- 답장·송금 같은 외부 동작은 자동으로 하지 않는다 (outbox에 아무것도 없다).
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.ingest import service as ingest_service
from app.ingest.classify import (
    GENERAL_IGNORE,
    LOAN,
    PASS_PAYMENT,
    REFUND_CLOSURE,
    classify,
    extract_amount,
    parse_due_date,
)
from app.ingest.masking import mask_text
from app.ingest.store import IngestRegistry
from app.main import app
from app.session import COOKIE, SessionCreateLimiter, SessionRegistry

FIX = app.state.settings.fixtures_dir


@pytest.fixture
def env():
    """테스트마다 새 세션 저장소·수신 저장소. 끝나면 원래 app.state로 되돌린다."""
    keys = ("sessions", "ingest_registry", "session_limiter", "oauth_provider")
    old = {k: getattr(app.state, k, None) for k in keys}
    reg = IngestRegistry(None)
    sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    sessions.on_guest_expired = lambda ids: ingest_service.purge_owner(reg, session_ids=ids)
    app.state.sessions = sessions
    app.state.ingest_registry = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.oauth_provider = StubOAuthProvider()
    try:
        yield reg
    finally:
        for k, v in old.items():
            setattr(app.state, k, v)


def guest() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code == 201, r.text
    return c


def login(c: TestClient, subject: str = "alice") -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    r = c.get("/api/auth/google/login", follow_redirects=True)
    assert r.status_code == 200, r.text
    return c


def sid_of(c: TestClient) -> str:
    return app.state.sessions.session_id_for_cookie(c.cookies.get(COOKIE))


def issue(c: TestClient, **body) -> dict:
    r = c.post("/api/ingest/tokens", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def send(token: str, text: str, **payload):
    body = {"source": "ios_sms", "sender_name": "김민수", "text": text, **payload}
    headers = {"Authorization": f"Bearer {token}"}
    return TestClient(app).post("/api/ingest/event", json=body, headers=headers)


# --- 분류·마스킹 단위 규칙 ---
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("500,000원 일시불 승인 12/23 09:41 - 헬스장", 500_000),
        ("헬스장 3개월권 90,000원 결제", 90_000),
        ("50만 원 빌려줄 수 있어?", 500_000),
        ("또 20만 원만 빌려줄 수 있어?", 200_000),
        ("30만 원 보냈어", 300_000),
        ("12/23 09:41 승인", None),
        ("3개월권 사용", None),
        ("5천 원", 5_000),
    ],
)
def test_extract_amount(text, expected):
    assert extract_amount(text) == expected


def test_parse_due_date_relative_and_month_day():
    base = date(2026, 12, 23)
    assert parse_due_date("다음 달 15일까지 갚을게", base) == "2027-01-15"
    assert parse_due_date("1월 15일까지 갚을게", base) == "2027-01-15"
    assert parse_due_date("12월 30일까지", base) == "2026-12-30"
    assert parse_due_date("이번 달 28일까지", base) == "2026-12-28"
    assert parse_due_date("내일까지 갚을게", base) == "2026-12-24"
    assert parse_due_date("모레 보낼게", base) == "2026-12-25"
    assert parse_due_date("25일까지 갚을게", base) == "2026-12-25"
    assert parse_due_date("5일까지 갚을게", base) == "2027-01-05"
    assert parse_due_date("2월 30일까지", base) is None
    assert parse_due_date("오늘 날씨 맑음", base) is None


@pytest.mark.parametrize(
    ("text", "category", "intent"),
    [
        ("500,000원 일시불 승인 12/23 09:41 - 헬스장", PASS_PAYMENT, "pass_payment"),
        ("헬스장 3개월권 90,000원 결제", PASS_PAYMENT, "pass_payment"),
        ("A필라테스 사정으로 12월 15일부로 운영을 종료합니다", REFUND_CLOSURE, "refund_closure"),
        ("KB국민카드 160,000원 환불 예정 안내", REFUND_CLOSURE, "refund_closure"),
        ("50만 원 빌려줄 수 있어?", LOAN, "loan_request"),
        ("50만원만 빌려줘 다음 달 10일에 갚을게", LOAN, "loan_request"),
        ("30만 원 빌려 주실 수 있어요? 25일까지 갚을게요", LOAN, "loan_request"),
        ("빌려줘서 고마워 10일까지 갚을게", LOAN, "loan_due_update"),
        ("빌려준 돈 15일까지 갚을게", LOAN, "loan_due_update"),
        ("빌려달라던 50만 원 보냈어", LOAN, "loan_repayment"),
        ("다음 달 15일까지 갚을게", LOAN, "loan_due_update"),
        ("30만 원 보냈어", LOAN, "loan_repayment"),
        ("20만 원 입금했어", LOAN, "loan_repayment"),
        ("(광고) 20% 할인 쿠폰", GENERAL_IGNORE, "ignored"),
        ("인증번호 123456 입력해 주세요", GENERAL_IGNORE, "ignored"),
        ("오늘 날씨 맑음", GENERAL_IGNORE, "ignored"),
        ("안녕 잘 지내?", GENERAL_IGNORE, "ignored"),
    ],
)
def test_classify_is_deterministic(text, category, intent):
    base = date(2026, 12, 23)
    first = classify(text, base)
    assert first == classify(text, base)
    assert (first.category, first.intent) == (category, intent)


def test_mask_text_hides_sensitive_values_but_keeps_amount():
    raw = (
        "김민수 010-1234-5678 계좌 110-123-456789 주민 990115-1234567 "
        "메일 kim@example.com 카드 1234-5678-9012-3456 500,000원 빌려줄 수 있어?"
    )
    masked = mask_text(raw)
    assert masked.count("500,000원") == 1
    for secret in (
        "010-1234-5678",
        "110-123-456789",
        "990115-1234567",
        "kim@example.com",
        "1234-5678-9012-3456",
    ):
        assert secret not in masked
    for placeholder in ("[전화번호]", "[계좌번호]", "[주민번호]", "[이메일]", "[카드번호]"):
        assert placeholder in masked
    assert mask_text("500,000원 일시불 승인") == "500,000원 일시불 승인"
    assert mask_text("가" * 500).endswith("…")
    assert len(mask_text("가" * 500)) == 300


# --- 토큰 발급·폐기 ---
def test_token_plaintext_shown_once_and_only_hash_stored(env):
    reg = env
    c = guest()
    created = issue(c, label="내 아이폰", daily_limit=3)
    token = created["token"]
    assert token.startswith("tdi_") and created["token_id"].startswith("itk")
    assert "한 번만" in created["note"]

    stored = reg.list("token")
    assert len(stored) == 1
    assert reg.keys("token") == [ingest_service.hash_token(token)]
    assert token not in json.dumps(stored, ensure_ascii=False)
    assert all("token" not in rec for rec in stored)  # 원문 필드 없음(해시 키만)

    listed = c.get("/api/ingest/tokens").json()
    assert listed["tokens"][0]["token_id"] == created["token_id"]
    assert listed["tokens"][0]["label"] == "내 아이폰"
    assert listed["tokens"][0]["used_today"] == 0 and listed["tokens"][0]["daily_limit"] == 3
    assert "token" not in listed["tokens"][0]
    assert token not in json.dumps(listed, ensure_ascii=False)
    assert listed["default_daily_limit"] == ingest_service.DEFAULT_DAILY_LIMIT
    assert listed["max_daily_limit"] == ingest_service.MAX_DAILY_LIMIT


def test_token_validation_and_isolation(env):
    a = guest()
    b = guest()
    assert a.post("/api/ingest/tokens", json={"daily_limit": 0}).status_code == 422
    assert a.post("/api/ingest/tokens", json={"daily_limit": 501}).status_code == 422
    assert a.post("/api/ingest/tokens", json={"label": "x" * 41}).status_code == 422
    created = issue(a)
    assert created["label"] == ingest_service.DEFAULT_LABEL

    # 다른 세션은 A의 토큰을 보지도, 폐기하지도 못한다
    assert b.get("/api/ingest/tokens").json()["tokens"] == []
    assert b.delete(f"/api/ingest/tokens/{created['token_id']}").status_code == 404

    revoked = a.delete(f"/api/ingest/tokens/{created['token_id']}")
    assert revoked.status_code == 200 and revoked.json()["revoked"] is True
    again = a.delete(f"/api/ingest/tokens/{created['token_id']}")
    assert again.status_code == 200 and again.json()["revoked"] is True
    left = a.get("/api/ingest/tokens").json()["tokens"][0]
    assert left["revoked_at"] is not None

    # 폐기한 토큰은 바로 거절된다
    res = send(created["token"], "50만 원 빌려줄 수 있어?")
    assert res.status_code == 401 and res.json()["error"] == "token_revoked"
    # 없는 토큰·헤더 없음
    bad = send("tdi_not-a-real-token", "50만 원 빌려줄 수 있어?")
    assert bad.status_code == 401 and bad.json()["error"] == "invalid_ingest_token"
    noauth = TestClient(app).post(
        "/api/ingest/event", json={"source": "ios_sms", "sender_name": "김민수", "text": "hi"}
    )
    assert noauth.status_code == 401 and noauth.json()["error"] == "missing_ingest_token"
    # 세션 없이 토큰 API는 401
    assert TestClient(app).get("/api/ingest/tokens").status_code == 401


def test_x_ingest_token_header_also_accepted(env):
    c = guest()
    token = issue(c)["token"]
    res = TestClient(app).post(
        "/api/ingest/event",
        json={
            "source": "android_notification",
            "sender_name": "김민수",
            "text": "50만 원 빌려줄 수 있어?",
        },
        headers={"X-Ingest-Token": token},
    )
    assert res.status_code == 201, res.text


# --- 이벤트 수신: 분류·마스킹·저장 최소화 ---
def test_event_pass_payment_and_pii_masking(env):
    reg = env
    c = guest()
    token = issue(c)["token"]

    card = send(
        token,
        "500,000원 일시불 승인 12/23 09:41 - 헬스장",
        sender_name="KB카드",
        external_id="card-1",
    )
    assert card.status_code == 201, card.text
    body = card.json()
    assert body["category"] == PASS_PAYMENT and body["intent"] == "pass_payment"
    assert body["extracted"] == {"amount": 500_000, "due_on": None, "vendor": "헬스장"}
    assert body["timeline"]["sender_name"] == "KB카드" and body["timeline"]["loan"] is None
    assert body["masked_text"] == "500,000원 일시불 승인 12/23 09:41 - 헬스장"
    assert body["auto_executed"] is False and body["approval_required"] is True

    raw = "김민수 010-1234-5678 계좌 110-123-456789로 50만 원 빌려줄 수 있어?"
    loan = send(token, raw, source="ios_share", external_id="loan-1")
    assert loan.status_code == 201, loan.text
    b = loan.json()
    assert b["category"] == LOAN and b["intent"] == "loan_request"
    assert b["extracted"]["amount"] == 500_000
    assert "[전화번호]" in b["masked_text"] and "[계좌번호]" in b["masked_text"]
    assert "010-1234-5678" not in b["masked_text"] and "110-123-456789" not in b["masked_text"]
    assert b["timeline"]["loan"] == {
        "principal": 500_000,
        "repaid": 0,
        "balance": 500_000,
        "due_on": None,
        "status": "candidate",
        "warning": False,
    }

    # 저장소 어디에도 원문(PII)은 없다: 이벤트·타임라인 모두 마스킹된 근거만
    dump = json.dumps(reg.list("event") + reg.list("timeline"), ensure_ascii=False)
    for secret in ("010-1234-5678", "110-123-456789"):
        assert secret not in dump
    timeline = next(t for t in reg.list("timeline") if t["sender_name"] == "김민수")
    assert "[전화번호]" in timeline["entries"][0]["evidence"]
    assert timeline["entries"][0]["requires_approval"] is True
    assert timeline["entries"][0]["auto_executed"] is False

    # 화면 목록(같은 세션)에서만 보이고, 다른 세션에는 없다
    events = c.get("/api/ingest/events").json()["events"]
    assert [e["event_id"] for e in events] == [b["event_id"], body["event_id"]]
    timelines = c.get("/api/ingest/timelines").json()
    assert timelines["count"] == 2
    assert {t["sender_name"] for t in timelines["timelines"]} == {"KB카드", "김민수"}
    other = guest()
    assert other.get("/api/ingest/events").json()["events"] == []
    assert other.get("/api/ingest/timelines").json()["timelines"] == []


def test_ignored_event_is_not_stored_with_text(env):
    reg = env
    c = guest()
    token = issue(c)["token"]
    res = send(
        token, "문자 · 20% 할인 광고 (광고) 수신거부", sender_name="광고", external_id="ad-1"
    )
    assert res.status_code == 201
    b = res.json()
    assert b["ignored"] is True and b["stored"] is False
    assert b["category"] == GENERAL_IGNORE and b["intent"] == "ignored"
    assert b["masked_text"] is None and b["timeline_id"] is None
    assert b["timeline"] is None and b["auto_executed"] is False

    code = send(token, "인증번호 123456 입력해 주세요", sender_name="인증", external_id="otp-1")
    assert code.status_code == 201 and code.json()["reason"] == "auth_code"
    stored = reg.list("event")
    assert all(e["masked_text"] == "" for e in stored)
    assert "123456" not in json.dumps(stored, ensure_ascii=False)
    assert reg.list("timeline") == []
    # 목록에는 남지만 내용은 없다
    listed = c.get("/api/ingest/events").json()["events"]
    assert len(listed) == 2 and all(e["masked_text"] is None for e in listed)


def test_event_body_validation(env):
    token = issue(guest())["token"]
    bad_source = send(token, "hello", source="ios_kakao")
    assert bad_source.status_code == 422
    extra = TestClient(app).post(
        "/api/ingest/event",
        json={"source": "ios_sms", "text": "hi", "raw": "no"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert extra.status_code == 422
    empty = send(token, "")
    assert empty.status_code == 422
    too_long = send(token, "가" * 4001)
    assert too_long.status_code == 422


# --- 멱등성·하루 한도 ---
def test_external_id_is_idempotent_and_duplicates_free_no_quota(env):
    reg = env
    c = guest()
    created = issue(c, daily_limit=2)
    token = created["token"]

    first = send(token, "50만 원 빌려줄 수 있어?", external_id="dup-1")
    assert first.status_code == 201 and first.json()["duplicate"] is False
    again = send(token, "50만 원 빌려줄 수 있어?", external_id="dup-1")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["event_id"] == first.json()["event_id"]
    assert again.json()["daily"] == {"used": 1, "limit": 2}
    assert len(reg.list("event")) == 1
    assert len(reg.list("timeline")[0]["entries"]) == 1

    # external_id가 없어도 같은 내용·같은 시각이면 중복으로 본다
    at = "2026-12-23T09:00:00+09:00"
    no_ext_1 = send(token, "30만 원 보냈어", occurred_at=at)
    no_ext_2 = send(token, "30만 원 보냈어", occurred_at=at)
    assert no_ext_1.status_code == 201
    assert no_ext_2.status_code == 200 and no_ext_2.json()["duplicate"] is True
    assert len(reg.list("event")) == 2

    # 한도(2)에 닿았다: 새 이벤트는 429, 이미 받은 중복은 그대로 200
    blocked = send(token, "다음 달 15일까지 갚을게", external_id="third")
    assert blocked.status_code == 429
    err = blocked.json()
    assert err["error"] == "daily_limit_exceeded" and err["limit"] == 2 and err["used"] == 2
    assert err["retry_after_s"] > 0
    dup = send(token, "50만 원 빌려줄 수 있어?", external_id="dup-1")
    assert dup.status_code == 200 and dup.json()["duplicate"] is True

    listed = c.get("/api/ingest/tokens").json()["tokens"][0]
    assert listed["used_today"] == 2 and listed["remaining_today"] == 0
    assert listed["last_used_on"] == "2026-12-23" or listed["last_used_on"] is not None
    assert listed["total_events"] == 2


# --- 사람별 누적 타임라인 ---
def test_kim_minsu_timeline_accumulates_and_never_auto_executes(env):
    c = guest()
    token = issue(c, label="민수 단축어")["token"]

    d1 = send(
        token, "50만 원 빌려줄 수 있어?", occurred_at="2026-12-23T09:00:00+09:00", external_id="k1"
    )
    assert d1.status_code == 201
    assert d1.json()["timeline_entry_id"]
    tl = d1.json()["timeline"]["loan"]
    assert (tl["principal"], tl["balance"], tl["status"]) == (500_000, 500_000, "candidate")

    d3 = send(
        token, "다음 달 15일까지 갚을게", occurred_at="2026-12-25T10:00:00+09:00", external_id="k2"
    )
    body = d3.json()
    assert body["intent"] == "loan_due_update"
    assert body["extracted"]["due_on"] == "2027-01-15"
    assert body["timeline"]["loan"]["due_on"] == "2027-01-15"
    assert body["timeline"]["loan"]["status"] == "active"
    assert body["timeline"]["entry_count"] == 2

    d15 = send(token, "30만 원 보냈어", occurred_at="2027-01-06T09:00:00+09:00", external_id="k3")
    body = d15.json()
    assert body["intent"] == "loan_repayment" and body["extracted"]["amount"] == 300_000
    loan = body["timeline"]["loan"]
    assert (loan["principal"], loan["repaid"], loan["balance"]) == (500_000, 300_000, 200_000)

    # 재요청: 잔액이 남은 상태에서 또 빌려 달라고 하면 경고만 남긴다(원금은 늘리지 않는다)
    d20 = send(
        token,
        "또 20만 원만 빌려줄 수 있어?",
        occurred_at="2027-01-11T09:00:00+09:00",
        external_id="k4",
    )
    body = d20.json()
    assert body["intent"] == "loan_request"
    loan = body["timeline"]["loan"]
    assert loan["warning"] is True and loan["balance"] == 200_000 and loan["principal"] == 500_000

    # 화면용 타임라인: 항목 순서·종류·근거 한 줄·승인 대기 표시
    got = c.get("/api/ingest/timelines").json()
    assert got["count"] == 1
    t = got["timelines"][0]
    assert t["sender_name"] == "김민수"
    kinds = [e["kind"] for e in t["entries"]]
    assert kinds == ["loan_candidate", "loan_due_update", "loan_repayment", "loan_reask_warning"]
    warning = t["entries"][-1]
    assert "20만 원" in warning["evidence"] or "20만" in warning["evidence"]
    assert warning["follow_up"]["status"] == "awaiting_approval"
    assert warning["requires_approval"] is True and warning["auto_executed"] is False
    assert "200,000원" in warning["summary"]
    assert t["entries"][2]["balance_after"] == 200_000
    assert t["entries"][1]["due_on"] == "2027-01-15"
    assert all(e["evidence"] for e in t["entries"])  # 근거 원문 1줄(마스킹)이 항목마다 있다

    # 다 갚으면 경고가 풀리고 완납 상태가 된다
    d25 = send(token, "20만 원 입금했어", occurred_at="2027-01-16T09:00:00+09:00", external_id="k5")
    loan = d25.json()["timeline"]["loan"]
    assert loan["balance"] == 0 and loan["status"] == "repaid" and loan["warning"] is False
    t = c.get("/api/ingest/timelines").json()["timelines"][0]
    assert t["entries"][-1]["summary"] == "200,000원 상환 · 다 갚았어요"

    # 답장·송금 같은 외부 동작은 자동으로 하지 않는다: outbox가 비어 있다
    assert c.get("/api/outbox").json() == []
    assert all(e["auto_executed"] is False for e in t["entries"])


def test_same_person_name_variants_share_one_timeline(env):
    c = guest()
    token = issue(c)["token"]
    send(token, "50만 원 빌려줄 수 있어?", sender_name="김 민수", external_id="v1")
    send(token, "10만 원 보냈어", sender_name="김민수", external_id="v2")
    rows = c.get("/api/ingest/timelines").json()["timelines"]
    assert len(rows) == 1
    assert rows[0]["counts"]["loan"] == 2
    assert rows[0]["loan"]["balance"] == 400_000
    # 표시 이름은 처음 이름을 유지
    assert rows[0]["sender_name"] == "김 민수"


def test_timeline_orders_loan_cycle_without_messages(env):
    c = login(guest(), "minsu-user")
    token = issue(c)["token"]
    # 기한 이야기가 먼저 와도 차용 후보가 만들어진다
    first = send(
        token,
        "다음 달 15일까지 갚을게",
        occurred_at="2026-12-23T09:00:00+09:00",
        external_id="o1",
    )
    body = first.json()
    assert body["timeline"]["loan"]["due_on"] == "2027-01-15"
    assert body["timeline"]["loan"]["principal"] is None
    # 원금을 모르는 상태에서 상환하면 금액만 기록하고 잔액은 미확인으로 둔다
    second = send(token, "30만 원 보냈어", external_id="o2")
    loan = second.json()["timeline"]["loan"]
    assert loan["repaid"] == 300_000 and loan["balance"] is None and loan["status"] == "active"
    entries = c.get("/api/ingest/timelines").json()["timelines"][0]["entries"]
    assert "남은 잔액은 원금을 확인해야" in entries[-1]["summary"]


def test_events_list_limit_validation(env):
    c = guest()
    assert c.get("/api/ingest/events?limit=0").status_code == 422
    assert c.get("/api/ingest/events?limit=51").status_code == 422
    assert c.get("/api/ingest/events").json() == {"events": [], "count": 0}


def test_loan_request_with_due_date_keeps_amount_and_date(env):
    token = issue(guest())["token"]
    loan = send(token, "50만원만 빌려줘 1월 10일에 갚을게").json()["timeline"]["loan"]
    assert (loan["principal"], loan["balance"], loan["status"]) == (500_000, 500_000, "candidate")
    assert loan["due_on"].endswith("-01-10")


def test_sender_contact_is_hidden_but_people_stay_apart(env):
    reg = env
    c = guest()
    token = issue(c)["token"]
    ask = "50만 원 빌려줄 수 있어?"
    send(token, ask, sender_name="010-0000-1234", external_id="p1")
    send(token, "10만 원 보냈어", sender_name="+82 10 0000 1234", external_id="p2")
    send(token, ask, sender_name="01011111234", external_id="p3")
    send(token, ask, sender_name="fixture@example.com", external_id="p4")
    rows = c.get("/api/ingest/timelines").json()["timelines"]
    shown = sorted((t["sender_name"], t["loan"]["balance"]) for t in rows)
    assert shown == [
        ("***@example.com", 500_000),
        ("번호 끝 1234", 400_000),
        ("번호 끝 1234", 500_000),
    ]
    stored = json.dumps([reg.list(k) for k in ("event", "timeline", "dedupe")], ensure_ascii=False)
    for secret in ("0000-1234", "0000 1234", "00001234", "11111234", "fixture@"):
        assert secret not in stored


def test_ignored_event_keeps_no_sender(env):
    reg = env
    c = guest()
    token = issue(c)["token"]
    when = "2026-12-01T03:04:05+09:00"
    body = send(token, "오늘 저녁 뭐 먹을까", sender_name="홍길동", occurred_at=when).json()
    assert body["ignored"] is True and body["sender_name"] == ""
    stored = json.dumps(reg.list("event"), ensure_ascii=False)
    assert "홍길동" not in stored and "03:04:05" not in stored
    assert c.get("/api/ingest/tokens").json()["tokens"][0]["used_today"] == 1


def test_resend_without_id_or_time_counts_once(env):
    from datetime import datetime, timedelta

    from app.ingest import service

    reg = env
    c = guest()
    token = issue(c)["token"]
    send(token, "50만 원 빌려줄 수 있어?")
    assert send(token, "20만 원 갚았어").status_code == 201
    again = send(token, "20만 원 갚았어")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    [row] = c.get("/api/ingest/timelines").json()["timelines"]
    assert row["loan"]["balance"] == 300_000

    # 시간이 지나 같은 말이 또 오면 새로 갚은 것으로 받는다
    key, rec = service.authenticate(reg, token)
    status, later = service.ingest_event(
        reg,
        token_key=key,
        token=rec,
        source="ios_sms",
        sender_name="김민수",
        text="20만 원 갚았어",
        now=datetime.now().astimezone() + timedelta(minutes=11),
    )
    assert status == 201 and later["timeline"]["loan"]["balance"] == 100_000


def test_event_does_not_revive_token_revoked_after_check(env):
    from app.ingest import service

    reg = env
    c = guest()
    made = issue(c)
    key, rec = service.authenticate(reg, made["token"])
    assert c.delete(f"/api/ingest/tokens/{made['token_id']}").status_code == 200
    with pytest.raises(service.IngestError):
        service.ingest_event(
            reg, token_key=key, token=rec, source="ios_sms", sender_name="김민수", text="안녕"
        )
    assert reg.get("token", key)["revoked_at"]
