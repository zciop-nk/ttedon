"""디지털 트윈·미래 손실 확장 테스트 (F02-01·04·06·07·08 · F11-06)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.api.deps import get_store
from app.approval.store import InMemoryStore
from app.main import app
from app.p0b import prevention
from app.twin import extensions as ext
from app.twin import service as twin
from tests.test_flow import user

KST = timezone(timedelta(hours=9))


@contextmanager
def _client_for_store(store: InMemoryStore):
    old = app.dependency_overrides.get(get_store)
    app.dependency_overrides[get_store] = lambda: store
    try:
        with TestClient(app) as c:
            yield c
    finally:
        if old is None:
            app.dependency_overrides.pop(get_store, None)
        else:
            app.dependency_overrides[get_store] = old


def _pass_with_logs(pass_id="pass-a", *, start=date(2026, 11, 1), days=20, used0=8, weekly=2.0):
    """시작일부터 days일 동안 격일로 사용 로그를 남긴 이용권 + 저장소."""
    p = user(
        pass_id,
        contract__expires_on=date(2027, 1, 15),
        usage__used_sessions=used0,
        usage__last_used_on=None,
    )
    store = InMemoryStore()
    store.save_pass(p)
    used = used0
    for i in range(days):
        day = start + timedelta(days=i)
        if i % 3 == 0:  # 3일에 1회 사용 → 주 2회 남짓
            used += 1
            at = datetime(day.year, day.month, day.day, 19, 30, tzinfo=KST)
            prevention.log_usage(store, pass_id, used, day, used_at=at.isoformat())
    store.save_pass(
        p.model_copy(update={"usage": p.usage.model_copy(update={"used_sessions": used})})
    )
    return store, used


# ---------------------------------------------------------------- F02-01 패턴


def test_usage_pattern_unknown_under_14_days():
    store, _ = _pass_with_logs(days=5, start=date(2026, 12, 10))
    out = ext.usage_pattern(store, pass_id="pass-a", as_of=date(2026, 12, 14))
    assert out["status"] == "unknown"
    assert out["reason"] == "insufficient_history"
    assert "14일 미만" in out["message"]
    assert out["by_weekday"] is None and out["peak"] is None


def test_usage_pattern_aggregates_weekday_and_hour_band():
    store, _ = _pass_with_logs(days=20, start=date(2026, 11, 1))
    out = ext.usage_pattern(store, pass_id="pass-a", as_of=date(2026, 11, 25))
    assert out["status"] == "ok"
    assert out["event_count"] >= 6
    assert out["span_days"] >= 14
    assert len(out["by_weekday"]) == 7
    assert sum(w["count"] for w in out["by_weekday"]) == out["event_count"]
    assert sum(b["count"] for b in out["by_hour_band"]) == out["event_count"]
    # 모든 로그가 19:30 → 저녁 시간대
    evening = next(b for b in out["by_hour_band"] if b["band"] == "evening")
    assert evening["count"] == out["event_count"]
    assert out["peak"]["hour"] == 19
    # 3일 간격 기록 → 요일이 고르게 흩어지고, 합계는 이벤트 수와 같다
    top = max(out["by_weekday"], key=lambda w: w["count"])
    assert top["count"] >= 1
    assert out["event_count"] == 7


def test_usage_pattern_api_returns_unknown_and_ok():
    store, _ = _pass_with_logs(days=5, start=date(2026, 12, 10))
    with _client_for_store(store) as c:
        r = c.get("/api/twin/usage-pattern?pass_id=pass-a&as_of=2026-12-14")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "unknown"
        missing = c.get("/api/twin/usage-pattern?pass_id=nope")
        assert missing.status_code == 404
    store2, _ = _pass_with_logs(days=20, start=date(2026, 11, 1))
    with _client_for_store(store2) as c:
        r = c.get("/api/twin/usage-pattern?pass_id=pass-a&as_of=2026-11-25")
        assert r.json()["status"] == "ok"


def test_record_usage_with_used_at_is_stored_in_log():
    p = user("pass-a", contract__expires_on=date(2027, 1, 15))
    store = InMemoryStore()
    store.save_pass(p)
    with _client_for_store(store) as c:
        r = c.post(
            "/api/passes/pass-a/usage",
            json={"delta": 1, "used_at": "2026-12-20T18:15:00+09:00"},
        )
        assert r.status_code == 200, r.text
    logs = prevention.usage_logs(store, "pass-a")
    assert logs and logs[-1]["used_at"] == "2026-12-20T18:15:00+09:00"
    assert logs[-1]["on"] == "2026-12-20"


# ---------------------------------------------------------------- F02-04 생활 변화


def test_life_scenarios_two_changes_recalculates_30_60_90():
    store, _ = _pass_with_logs(days=20, start=date(2026, 11, 1))
    out = ext.life_scenarios(
        store,
        pass_id="pass-a",
        as_of=date(2026, 11, 25),
        changes=[{"kind": "job_change"}, {"kind": "relocation"}],
    )
    assert out["status"] == "ok"
    assert len(out["changes"]) == 2
    assert out["combined_weekly_factor"] == round(0.7 * 0.8, 4)
    assert out["horizons"] == [30, 60, 90]
    assert set(out["comparison"]) == {"30", "60", "90"}
    base_90 = out["comparison"]["90"]["baseline"]
    chg_90 = out["comparison"]["90"]["changed"]
    assert chg_90["weekly_uses"] <= base_90["weekly_uses"]
    assert out["comparison"]["90"]["delta_unused_expiry_value_krw"] >= 0
    assert out["comparison"]["90"]["direction"] in ("more_loss", "same")


def test_life_scenarios_override_pace_and_errors():
    out = ext.life_scenarios(
        InMemoryStore(),
        as_of=date(2026, 12, 22),
        current_weekly_uses=2,
        changes=[{"kind": "vacation"}],
    )
    assert out["count"] == 0  # 이용권이 없으면 결과 0건(지어내지 않음)
    p = user("pass-a", contract__expires_on=date(2027, 1, 15))
    store = InMemoryStore()
    store.save_pass(p)
    one = ext.life_scenarios(
        store,
        pass_id="pass-a",
        as_of=date(2026, 12, 22),
        current_weekly_uses=2,
        changes=[{"kind": "vacation"}],
        horizons=[30, 60, 90],
    )
    assert one["status"] == "ok"
    assert one["changes_weekly_uses"] == 2.6
    assert one["comparison"]["90"]["changed"]["weekly_uses"] == 2.6
    try:
        ext.life_scenarios(
            store,
            pass_id="pass-a",
            as_of=date(2026, 12, 22),
            current_weekly_uses=2,
            changes=[{"kind": "nope"}],
        )
        raise AssertionError("unknown kind should fail")
    except twin.TwinError as e:
        assert e.code == "unknown_change" and e.status == 422


def test_life_scenarios_api_two_changes():
    store = InMemoryStore()
    store.save_pass(user("pass-a", contract__expires_on=date(2027, 1, 15)))
    with _client_for_store(store) as c:
        r = c.post(
            "/api/twin/life-scenarios",
            json={
                "pass_id": "pass-a",
                "as_of": "2026-12-22",
                "current_weekly_uses": 2,
                "changes": [{"kind": "injury"}, {"kind": "childcare"}],
            },
        )
        assert r.status_code == 200, r.text
        b = r.json()
        assert set(b["comparison"]) == {"30", "60", "90"}
        assert b["combined_weekly_factor"] == 0.18
        bad = c.post(
            "/api/twin/life-scenarios",
            json={"pass_id": "pass-a", "changes": [{"kind": "??"}]},
        )
        assert bad.status_code == 422 and bad.json()["error"] == "unknown_change"
        empty = c.post("/api/twin/life-scenarios", json={"pass_id": "pass-a", "changes": []})
        assert empty.status_code == 422


# ---------------------------------------------------------------- F02-07 과다 지출


def test_prepurchase_warning_warns_when_past_pace_below_required():
    store, _ = _pass_with_logs(days=20, start=date(2026, 11, 1))  # 주 2회 남짓
    out = ext.prepurchase_warning(
        store,
        price=1_200_000,
        total_sessions=20,
        expires_on=date(2027, 1, 15),
        as_of=date(2026, 12, 22),
    )
    assert out["level"] == "warn"
    assert out["warning"] is True
    assert "pace_below_required" in out["rules"]
    assert out["figures"]["weekly_uses_required"] > out["figures"]["past_weekly_uses"]
    assert out["figures"]["projected_unused_value_krw"] > 0
    assert out["past_pace"]["pass_id"] == "pass-a"


def test_prepurchase_warning_ok_when_pace_high_and_unknown_without_history():
    store = InMemoryStore()
    store.save_pass(user("pass-a", contract__expires_on=date(2027, 3, 1), usage__last_used_on=None))
    unknown = ext.prepurchase_warning(
        store,
        price=300_000,
        total_sessions=10,
        expires_on=date(2027, 1, 30),
        as_of=date(2026, 12, 22),
    )
    assert unknown["level"] == "unknown" and unknown["warning"] is False
    ok = ext.prepurchase_warning(
        store,
        price=300_000,
        total_sessions=10,
        expires_on=date(2027, 1, 30),
        as_of=date(2026, 12, 22),
        weekly_uses=3,
    )
    assert ok["level"] == "ok" and ok["warning"] is False


def test_spend_warnings_lists_likely_unused_passes():
    p = user("pass-a", contract__expires_on=date(2027, 1, 15), usage__used_sessions=8)
    store = InMemoryStore()
    store.save_pass(p)
    # 11-01~11-20 사이 3일에 1회만 썼다 → 만료까지 남을 것으로 예측
    used = 8
    for i in range(20):
        day = date(2026, 11, 1) + timedelta(days=i)
        if i % 3 == 0:
            used += 1
            prevention.log_usage(store, p.pass_id, used, day)
    store.save_pass(
        p.model_copy(update={"usage": p.usage.model_copy(update={"used_sessions": used})})
    )
    out = ext.spend_warnings(store, as_of=date(2026, 12, 22))
    assert out["warning_count"] >= 1
    w = out["warnings"][0]
    assert w["rule"] == "pace_below_required"
    assert w["pass_id"] == "pass-a"


# ---------------------------------------------------------------- F02-08 예측 ↔ 실제


def test_prediction_snapshot_saved_and_matched_against_actual():
    p = user("pass-a", contract__expires_on=date(2027, 3, 1), usage__used_sessions=8)
    store = InMemoryStore()
    store.save_pass(p)
    with _client_for_store(store) as c:
        saved = c.post(
            "/api/twin/predictions",
            json={
                "pass_id": "pass-a",
                "as_of": "2026-12-01",
                "horizon_days": 30,
                "current_weekly_uses": 2,
            },
        )
        assert saved.status_code == 201, saved.text
        snap = saved.json()
        assert snap["predicted_used_sessions"] == 8.57
        assert snap["target_on"] == "2026-12-31"
        # 아직 기간 안 → pending
        pending = c.get("/api/twin/predictions/match?as_of=2026-12-15").json()
        assert pending["pending_count"] == 1 and pending["matched_count"] == 0
        # 실제로 9회 더 썼다 → 총 17회 (예측 8.57회)
        p2 = store.get_pass("pass-a").model_copy(
            update={"usage": p.usage.model_copy(update={"used_sessions": 17})}
        )
        store.save_pass(p2)
        matched = c.get("/api/twin/predictions/match?as_of=2027-01-02").json()
        assert matched["matched_count"] == 1
        item = matched["items"][0]
        assert item["status"] == "matched"
        assert item["actual_used_sessions"] == 9
        assert item["error_sessions"] == 0.43
        assert item["hit"] is True
        assert matched["hit_rate"] == 1.0
        assert matched["mean_abs_error_sessions"] == 0.43


def test_prediction_unknown_pace_refuses_to_invent():
    store = InMemoryStore()
    store.save_pass(user("pass-a", contract__expires_on=date(2027, 3, 1), usage__last_used_on=None))
    with _client_for_store(store) as c:
        r = c.post("/api/twin/predictions", json={"pass_id": "pass-a", "as_of": "2026-12-01"})
        assert r.status_code == 422
        assert r.json()["error"] == "insufficient_data"


# ---------------------------------------------------------------- F02-06 일정·ics·승인


def test_schedule_plan_ics_and_approval_writes_once():
    store = InMemoryStore()
    store.save_pass(user("pass-a", contract__expires_on=date(2027, 1, 15), usage__used_sessions=8))
    with _client_for_store(store) as c:
        r = c.post(
            "/api/twin/schedule",
            json={"as_of": "2026-12-22", "current_weekly_uses": 2, "horizon_days": 30},
        )
        assert r.status_code == 200, r.text
        plan = r.json()
        assert plan["approval_required"] is True
        assert plan["written_to_calendar"] is False
        assert plan["event_count"] >= 1
        assert plan["events"][0]["date"] >= "2026-12-23"
        assert "BEGIN:VCALENDAR" in plan["ics"]
        assert plan["ics"].count("BEGIN:VEVENT") == plan["event_count"]
        plan_id = plan["plan_id"]
        # 승인 전에는 달력 장부 0건
        assert c.get("/api/twin/calendar-writes").json()["count"] == 0
        ics = c.get(f"/api/twin/schedule/{plan_id}.ics")
        assert ics.status_code == 200
        assert ics.headers["content-type"].startswith("text/calendar")
        assert "BEGIN:VEVENT" in ics.text
        # 승인 → 기록 1건, 두 번째 승인도 기록 1건(멱등)
        a1 = c.post(f"/api/twin/schedule/{plan_id}/approve")
        assert a1.status_code == 201, a1.text
        assert a1.json()["written_to_calendar"] is True
        assert a1.json()["target"] == "local_calendar"
        a2 = c.post(f"/api/twin/schedule/{plan_id}/approve")
        assert a2.status_code == 200
        assert a2.json()["duplicate"] is True
        writes = c.get("/api/twin/calendar-writes").json()
        assert writes["count"] == 1
        assert writes["writes"][0]["plan_id"] == plan_id
        assert writes["writes"][0]["event_count"] == plan["event_count"]
        # 없는 초안은 404
        assert c.post("/api/twin/schedule/nope/approve").status_code == 404


def test_schedule_reject_writes_nothing():
    store = InMemoryStore()
    store.save_pass(user("pass-a", contract__expires_on=date(2027, 1, 15)))
    with _client_for_store(store) as c:
        plan = c.post(
            "/api/twin/schedule", json={"as_of": "2026-12-22", "current_weekly_uses": 2}
        ).json()
        rej = c.post(f"/api/twin/schedule/{plan['plan_id']}/approve", json={"approved": False})
        assert rej.status_code == 200
        assert rej.json()["written_to_calendar"] is False
        assert c.get("/api/twin/calendar-writes").json()["count"] == 0


# ---------------------------------------------------------------- F11-06 음성 목표


def test_goal_from_voice_parses_amount_and_period():
    out = ext.parse_goal_utterance("3개월 동안 50만원 모으고 싶어")
    assert out["complete"] is True
    assert out["amount_krw"] == 500_000
    assert out["period_days"] == 90
    assert out["required"]["monthly_krw"] == 166_667
    assert out["required"]["weekly_krw"] == 38_889
    assert out["required"]["daily_krw"] == 5_556

    out2 = ext.parse_goal_utterance("50만원 3개월")
    assert out2["complete"] is True and out2["amount_krw"] == 500_000 and out2["period_days"] == 90

    out3 = ext.parse_goal_utterance("300,000원 6주")
    assert out3["amount_krw"] == 300_000 and out3["period_days"] == 42

    partial = ext.parse_goal_utterance("50만원을 모으고 싶어")
    assert partial["complete"] is False
    assert "period" in partial["missing"]


def test_goal_from_voice_api():
    with TestClient(app) as c:
        r = c.post("/api/twin/goal-from-voice", json={"text": "두 달 동안 120만원"})
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["complete"] is True
        assert b["amount_krw"] == 1_200_000
        assert b["period_days"] == 60
        assert b["required"]["monthly_krw"] == 600_000


def test_goal_from_voice_sessions_price_and_loss():
    out = ext.parse_goal_utterance("30회 180만원 6개월", current_weekly_uses=2)
    assert out["sessions"] == 30
    assert out["amount_krw"] == 1_800_000
    assert out["price_per_session_krw"] == 60_000
    assert out["period_days"] == 180
    assert out["required_weekly_uses"] == 1.17  # 30회 ÷ (180/7)주
    assert out["loss"]["projected_used_sessions"] == 30.0
    assert out["loss"]["projected_unused_sessions"] == 0.0
    slower = ext.parse_goal_utterance("30회 180만원 3개월", current_weekly_uses=1)
    assert slower["loss"]["projected_used_sessions"] == 12.86
    assert slower["loss"]["projected_unused_sessions"] == 17.14
    assert slower["loss"]["projected_unused_value_krw"] == 1_028_571
    with TestClient(app) as c:
        r = c.post(
            "/api/twin/goal-from-voice",
            json={"text": "30회 180만원 3개월", "current_weekly_uses": 1},
        )
        assert r.status_code == 200
        assert r.json()["loss"]["projected_unused_value_krw"] == 1_028_571


def test_new_life_change_kinds_available():
    assert "business_trip" in ext.LIFE_CHANGES
    assert "childbirth" in ext.LIFE_CHANGES
    out = ext.life_scenarios(
        InMemoryStore(),
        as_of=date(2026, 12, 22),
        current_weekly_uses=2,
        changes=[{"kind": "business_trip"}, {"kind": "injury"}],
    )
    assert out["combined_weekly_factor"] == 0.15


def test_usage_pattern_message_never_leaks_codes_or_claims_ties():
    band = {"night": 0, "morning": 0, "afternoon": 0, "evening": 7}
    # 요일이 모두 같으면 요일은 말하지 않고, 시간대는 한국어 이름으로 말한다
    assert ext._pattern_message([1] * 7, band) == "저녁 시간대에 가장 많이 이용했어요"
    assert ext._pattern_message([3, 1, 0, 0, 0, 0, 3], band) == "저녁 시간대에 가장 많이 이용했어요"
    assert (
        ext._pattern_message([3, 1, 0, 0, 0, 0, 0], band)
        == "월요일, 저녁 시간대에 가장 많이 이용했어요"
    )
    tied = {"night": 0, "morning": 2, "afternoon": 0, "evening": 2}
    assert "없어요" in ext._pattern_message([2, 2, 0, 0, 0, 0, 0], tied)
