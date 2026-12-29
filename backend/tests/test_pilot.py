from datetime import datetime, timedelta

from app.billing.pilot import KST, pilot_metrics, work_window


def test_window_boundaries():
    start = datetime(2027, 1, 31, 12, tzinfo=KST)
    ent = dict(
        plan_id="work_package",
        amount_krw=9900,
        real_payment=True,
        require_real=True,
        has_access=True,
        refunded_krw=0,
        status="paid",
        paid_at=start.isoformat(),
    )
    assert work_window(ent, start)["eligible"]
    assert not work_window(ent, start - timedelta(seconds=1))["eligible"]
    assert not work_window(ent, start + timedelta(days=30))["eligible"]
    for change in (
        {"real_payment": False},
        {"amount_krw": 2900},
        {"refunded_krw": 1},
        {"plan_id": "report_single"},
        {"paid_at": None},
        {"withdrawn_consent_at": start.isoformat()},
        {"has_access": False},
    ):
        assert not work_window({**ent, **change}, start)["eligible"]


def test_conversion_kst_and_exclusions():
    row = dict(
        plan_id="report_single",
        amount_krw=2900,
        payment_id="p1",
        test_mode=False,
        pg_provider="toss",
        real_payment=True,
        pg_tx_id="tx",
        status="paid",
        created_at="2027-01-01T15:00:00+00:00",
    )
    result = pilot_metrics(
        [
            row,
            row,
            dict(row, payment_id="p2", test_mode=True),
            dict(row, payment_id="p3", refunded_krw=1),
            dict(row, payment_id="p4", created_at="2027-01-01T14:59:59+00:00"),
        ],
        {"day": "2027-01-02", "used": {"llm_cost_micros": 123}},
    )
    assert result["plans"]["report_single"]["order_conversion"] == 0.5
    assert result["plans"]["work_package"]["order_conversion"] is None
    assert result["service_estimated_llm_usd_micros"] == 123
    assert "p1" not in str(result)
