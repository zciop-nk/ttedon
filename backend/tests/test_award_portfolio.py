"""P0-04 여러 이용권 통합 최적화 — 기존 우선순위·이용 속도 엔진 재사용, Calendar vs ICS 구분."""

from datetime import date

import pytest

from app.api.deps import get_store
from app.award import portfolio
from app.p0b import prevention
from app.schemas import DraftStatus
from scripts.p0_repro._common import CLOSURE, notice
from scripts.p0_repro._common import client as award_client
from tests.test_flow import client as _flow_client_fixture  # noqa: F401 — 4개 이용권 저장소


@pytest.fixture
def flow_client(_flow_client_fixture):  # noqa: F811
    return _flow_client_fixture


def _with_expiry(store, pass_id, day):
    p = store.get_pass(pass_id)
    store.save_pass(
        p.model_copy(update={"contract": p.contract.model_copy(update={"expires_on": day})})
    )


def test_portfolio_reuses_priorities_and_ranks_expiry_risk(flow_client):
    store = flow_client.app.dependency_overrides[get_store]()
    _with_expiry(store, "pass-a", date(2027, 1, 10))
    _with_expiry(store, "pass-b", date(2027, 1, 14))
    case = notice(flow_client, CLOSURE)
    g = flow_client.post("/api/goals", json={"case_id": case["case_id"]}).json()
    assert g["goal_id"]

    r = flow_client.get("/api/award/pass-portfolio?as_of=2026-12-22")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["priority_engine"] == "tasks.insights.cross_priorities"
    assert out["reused_priorities"] and out["reused_priorities"][0]["kind"] == "pass_goal"
    assert out["pass_count"] == 4
    first = out["passes"][0]
    assert first["pass_id"] == "pass-a" and first["first_to_watch"] is True
    assert first["priority"]["rank"] == 1
    assert out["passes"][0]["recommended_order"] == 1

    # 만료일이 7일 안에 겹치는 두 이용권
    coll = [c for c in out["conflicts"] if c["type"] == "expiry_collision"]
    assert coll and set(coll[0]["pass_ids"]) == {"pass-a", "pass-b"}

    # 대안은 계약서 조항에서만 근거를 찾는다
    alts = {a["kind"]: a for a in first["alternatives"]}
    assert alts["refund"]["contract_clause_found"] is True
    assert alts["refund"]["estimated_value"] == 1_920_000
    assert "단순 환산" in alts["refund"]["estimate_note"]
    assert alts["pause"]["contract_clause_found"] is False

    # Calendar 미연결 → 충돌 확인 못 함, ICS는 초안만
    cal = out["calendar"]
    assert cal["source"] == "not_connected" and cal["real_google_calendar"] is False
    assert "연결되지 않아" in cal["note"]
    assert out["calendar_write"] is False
    assert out["ics_drafts"]
    draft = out["ics_drafts"][0]
    assert draft["draft_only"] is True and draft["written_to_calendar"] is False
    assert draft["ics"].startswith("BEGIN:VCALENDAR") and draft["ics_sha256"]


def test_pace_shortfall_detected_from_real_usage_logs():
    with award_client({"contract": {"expires_on": "2027-01-10"}}) as (c, store):
        prevention.log_usage(store, "pass-a", 8, date(2026, 11, 20))
        prevention.log_usage(store, "pass-a", 9, date(2026, 12, 10))
        out = c.get("/api/award/pass-portfolio?as_of=2026-12-22").json()
        p = next(x for x in out["passes"] if x["pass_id"] == "pass-a")
        assert p["usage_pace"]["status"] == "likely_unused"
        short = [x for x in p["conflicts"] if x["type"] == "pace_shortfall"]
        assert short and short[0]["projected_unused_sessions"] > 0
        assert short[0]["projected_unused_value"] > 0
        assert "소진하지 못할" in short[0]["message"]
        assert any("만료일까지" in w for w in p["why"])
        # 소진 계획 점검 ICS 초안도 만료 7일 전 날짜로 만들어진다
        kinds = {d["kind"] for d in out["ics_drafts"] if d["pass_id"] == "pass-a"}
        assert {"pass_expiry", "pace_check"} <= kinds


def test_calendar_source_distinguishes_real_google_stub_and_not_connected():
    with award_client({"contract": {"expires_on": "2027-01-10"}}) as (_c, store):
        event = {
            "event_id": "ev-1",
            "title": "필라테스 수업",
            "start": "2027-01-10T10:00:00+09:00",
            "source": "google_calendar",
        }
        real = portfolio.optimize(
            store,
            as_of=date(2026, 12, 22),
            calendar_source="google_calendar",
            calendar_events=[event],
        )
        assert real["calendar"]["real_google_calendar"] is True
        conflicts = [x["type"] for x in real["conflicts"]]
        assert "expiry_day_event" in conflicts

        stub = portfolio.optimize(
            store,
            as_of=date(2026, 12, 22),
            calendar_source="stub_not_real",
            calendar_events=[event],
        )
        assert stub["calendar"]["stub_is_not_real"] is True
        assert stub["calendar"]["real_google_calendar"] is False
        assert "expiry_day_event" not in [x["type"] for x in stub["conflicts"]]
        assert "시험용" in stub["calendar"]["note"]

        none = portfolio.optimize(store, as_of=date(2026, 12, 22), calendar_source="not_connected")
        assert none["calendar"]["events_checked"] == 0
        assert "expiry_day_event" not in [x["type"] for x in none["conflicts"]]


def _set_effective(store, day):
    c = store.list_cases()[0]
    cls = c.classification.model_copy(update={"effective_on": day})
    store.save_case(c.model_copy(update={"classification": cls}))


def test_unusable_passes_are_not_recommended_first(flow_client):
    store = flow_client.app.dependency_overrides[get_store]()
    _with_expiry(store, "pass-a", date(2027, 3, 1))
    _with_expiry(store, "pass-b", date(2027, 1, 14))
    _with_expiry(store, "pass-d", date(2026, 12, 25))  # 다 쓴 이용권
    _with_expiry(store, "pass-x", date(2026, 12, 1))  # 만료
    case = notice(flow_client, CLOSURE)  # pass-a
    flow_client.post("/api/goals", json={"case_id": case["case_id"]})
    _set_effective(store, date(2026, 12, 15))

    before = portfolio.optimize(store, as_of=date(2026, 12, 14))["passes"]
    assert before[0]["pass_id"] == "pass-a" and before[0]["unusable_reason"] is None

    out = portfolio.optimize(store, as_of=date(2026, 12, 15))
    assert out["passes"][0]["pass_id"] == "pass-b" and out["passes"][0]["first_to_watch"]
    assert {r["pass_id"]: r["unusable_reason"] for r in out["passes"]} == {
        "pass-a": "closed",
        "pass-b": None,
        "pass-d": "all_used",
        "pass-x": "expired",
    }
    assert "pass-a" not in {d["pass_id"] for d in out["ics_drafts"]}


def test_closure_without_date_is_dropped_after_the_request_is_approved(flow_client):
    store = flow_client.app.dependency_overrides[get_store]()
    notice(flow_client, CLOSURE)
    _set_effective(store, None)

    def reason():
        rows = portfolio.optimize(store, as_of=date(2026, 12, 22))["passes"]
        return next(r["unusable_reason"] for r in rows if r["pass_id"] == "pass-a")

    assert reason() is None
    d = store.drafts_of(store.list_cases()[0])[0]
    store.save_draft(d.model_copy(update={"status": DraftStatus.MOCK_SENT}))
    assert reason() == "closed"
