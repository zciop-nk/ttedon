"""Read-only pilot metrics and work-package eligibility. Never charges or starts jobs."""

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def work_window(ent: dict, at: datetime) -> dict:
    denied = {"eligible": False, "expires_at": None}
    if (
        ent.get("plan_id") != "work_package"
        or ent.get("amount_krw") != 9900
        or not ent.get("require_real")
        or not ent.get("real_payment")
        or not ent.get("has_access")
        or ent.get("refunded_krw") != 0
        or ent.get("withdrawn_consent_at")
        or ent.get("status") != "paid"
    ):
        return denied
    try:
        start = datetime.fromisoformat(ent["paid_at"])
        end = start + timedelta(days=30)
        return {"eligible": start <= at < end, "expires_at": end.isoformat()}
    except (KeyError, TypeError, ValueError, OverflowError):
        return denied


def pilot_metrics(payments: list, snapshot: dict) -> dict:
    """Current order status for orders created today (KST), not visitor conversion."""
    counts = {}
    for plan, price in (("report_single", 2900), ("work_package", 9900)):
        attempts = set()
        paid = set()
        for row in payments:
            key = row.get("payment_id")
            if (
                not key
                or row.get("plan_id") != plan
                or row.get("test_mode") is not False
                or row.get("pg_provider") not in ("toss", "portone")
                or row.get("amount_krw") != price
            ):
                continue
            try:
                stamp = datetime.fromisoformat(row["created_at"])
                if stamp.tzinfo is None:
                    continue
                if stamp.astimezone(KST).date().isoformat() != snapshot["day"]:
                    continue
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            attempts.add(key)
            if (
                row.get("status") == "paid"
                and row.get("real_payment") is True
                and str(row.get("pg_tx_id") or "").strip()
                and row.get("refunded_krw", 0) == 0
            ):
                paid.add(key)
        counts[plan] = {
            "orders": len(attempts),
            "paid_without_refund": len(paid),
            "order_conversion": len(paid) / len(attempts) if attempts else None,
        }
    return {
        "day": snapshot["day"],
        "plans": counts,
        "service_estimated_llm_usd_micros": snapshot["used"].get("llm_cost_micros"),
        "counter_backend": snapshot.get("backend"),
    }
