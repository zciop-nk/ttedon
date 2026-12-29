"""Read-only pilot metrics and work-package eligibility. Never charges or starts jobs."""

import hashlib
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


def eligible(reg, principal, payment_id, at):
    from app.billing.service import BillingError, entitlement_status

    try:
        ent = entitlement_status(reg, principal=principal, payment_id=payment_id, require_real=True)
    except BillingError:
        return False
    return work_window(ent, at)["eligible"]


def may_advance(reg, goal, at):
    key = goal.get("work_payment_id")
    if not key:
        return True
    if reg is None or goal.get("work_revoked"):
        return False
    grant = reg.get("work_grant", key)
    if not grant or grant["goal_id"] != goal["goal_id"]:
        return False
    if grant["case_id"] != goal["case_ids"][0]:
        return False
    return eligible(reg, grant["owner_principal"], key, at)


def visit_key(day, owner):
    return hashlib.sha256(f"pilot:{day}:{owner}".encode()).hexdigest()


def acquisition(visits, payments, day, spend):
    """Opt-in same-day, same-principal conversion; CAC requires cohort-matched spend."""
    members = {v["key"]: v["at"] for v in visits if v.get("day") == day}
    first = {}
    for row in payments:
        owner = row.get("owner_principal")
        if not owner or row.get("plan_id") not in ("report_single", "work_package"):
            continue
        price = 2900 if row["plan_id"] == "report_single" else 9900
        if (
            row.get("test_mode") is not False
            or row.get("real_payment") is not True
            or row.get("status") != "paid"
            or row.get("amount_krw") != price
            or row.get("pg_provider") not in ("toss", "portone")
            or not str(row.get("pg_tx_id") or "").strip()
            or row.get("refunded_krw", 0) != 0
        ):
            continue
        try:
            paid = datetime.fromisoformat(row["paid_at"])
            if paid.tzinfo is None:
                continue
            paid = paid.astimezone(KST)
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        key = visit_key(day, owner)
        if key in members:
            first[key] = min(paid, first.get(key, paid))
    buyers = sum(
        paid.date().isoformat() == day and paid.timestamp() >= members[key]
        for key, paid in first.items()
    )
    return {
        "day": day,
        "opted_in_visitors": len(members),
        "first_buyers": buyers,
        "visit_to_first_payment": buyers / len(members) if members else None,
        "cohort_spend_krw": spend,
        "cac_krw": spend / buyers if spend is not None and buyers else None,
    }
