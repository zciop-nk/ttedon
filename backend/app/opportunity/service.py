"""기회 탐색(F12-03 · E09) — 양도·환불·가격 기회를 먼저 찾아 알려 준다.

결정형 규칙만 쓴다(LLM·외부 호출 없음, 저장 외의 부작용 없음).

찾는 기회:
- 환불(refund): 환불 예정금이 아직 남은 확인 건 · 기한이 지났는데 남은 횟수가 있는 이용권
- 양도(transfer): 만료 60일 안에 남은 횟수가 3회 이상인 이용권. 챙길 일·확인할 일이 남았거나
  환불 중인 이용권은 뺀다 (남은 가치는 계약 단가 기준,
  같은 업종 공개 표본이 있으면 회당 시세도 함께 보여 준다)
- 가격(price): 목표 가격에 닿은 알림 · 같은 업종·지역 시세 중앙값보다 20% 이상 싼 공개 매물
  (횟수권은 회당, 기간권은 하루 값으로만 비교한다. 만료된 매물과 내 매물은 뺀다)

찾은 기회는 알림함에 결정형 알림 ID로 한 번만 저장한다(중복 0건).
가격 알림은 기존 evaluate_price_alerts가 이미 MARKET_PRICE_ALERT 알림을 만들므로 다시 만들지 않는다.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.approval.store import now
from app.market import community
from app.market.service import LISTING, STATUS_ACTIVE, _price_per_day, _price_per_session
from app.passes.duplicate import infer_industry
from app.passes.refund_check import list_checks
from app.schemas import Decision, RefundCheckStatus
from app.v15.common import as_date, now_kst

TRANSFER_WINDOW_DAYS = 60
TRANSFER_MIN_REMAINING = 3
CHEAP_DISCOUNT = Decimal("0.20")  # 시세 중앙값보다 20% 이상 싸면 가격 기회
MAX_CHEAP_LISTINGS = 3

CODE_BY_KIND = {"refund": "OPP_REFUND", "transfer": "OPP_TRANSFER", "price": "OPP_PRICE"}
KIND_LABEL = {"refund": "환불 기회", "transfer": "양도 기회", "price": "가격 기회"}


def _session(store):
    """장터 뷰(MarketStore)면 세션 저장소를 꺼낸다 (이용권·환불 확인은 세션에 있다)."""
    return getattr(store, "session", store)


def _passes(store) -> list:
    return list(_session(store).list_passes())


def _get_pass(store, pass_id: str):
    return _session(store).get_pass(pass_id)


def _remaining(p) -> tuple[int | None, bool]:
    total, used = p.contract.total_sessions, p.usage.used_sessions
    if total is None or used is None:
        return None, False
    return max(total - used, 0), True


def _name(p) -> str:
    return f"{p.business.name} {p.business.branch or ''}".strip()


def _remaining_value(p) -> int | None:
    """계약 단가 기준 남은 횟수의 단순 환산액. 금액·횟수를 모르면 None (지어내지 않는다)."""
    total, price = p.contract.total_sessions, p.contract.price
    remaining, known = _remaining(p)
    if total is None or total <= 0 or price is None or not known or remaining is None:
        return None
    return (price * remaining) // total


def _median(values: list[int]) -> int | None:
    if not values:
        return None
    vals = sorted(values)
    n = len(vals)
    if n % 2 == 1:
        return vals[n // 2]
    mid = (Decimal(vals[n // 2 - 1]) + Decimal(vals[n // 2])) / Decimal(2)
    return int(mid.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _item(
    *,
    kind: str,
    key: str,
    title: str,
    message: str,
    href: str,
    amount: int | None = None,
    priority: int = 2,
    score: int = 0,
    pass_id: str | None = None,
    listing_id: str | None = None,
    alert_id: str | None = None,
    case_id: str | None = None,
    basis: dict[str, Any] | None = None,
    existing_notification_id: str | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": f"opp-{kind}-{key}",
        "kind": kind,
        "label": KIND_LABEL[kind],
        "notification_code": CODE_BY_KIND[kind],
        "key": key,
        "title": title,
        "message": message,
        "amount": amount,
        "href": href,
        "priority": priority,
        "score": score,
        "pass_id": pass_id,
        "listing_id": listing_id,
        "alert_id": alert_id,
        "case_id": case_id,
        "basis": basis or {},
        "existing_notification_id": existing_notification_id,
    }


# ---------------------------------------------------------------- 환불 기회


def _refund_items(store, today: date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    # 1) 환불 예정금이 아직 남은 확인 건
    for chk in list_checks(store):
        if chk.status in (RefundCheckStatus.RECEIVED, RefundCheckStatus.SUPERSEDED):
            continue
        p = _get_pass(store, chk.pass_id)
        if p is None or p.is_settled():
            continue
        amount = (
            chk.remaining_amount if chk.remaining_amount is not None else chk.expected_refund_amount
        )
        if not amount or amount <= 0:
            continue
        name = _name(p)
        if chk.status is RefundCheckStatus.PARTIAL:
            title = f"일부만 받았어요 — 남은 환불 {amount:,}원을 챙겨요"
        else:
            title = f"환불 예정금 {amount:,}원을 아직 챙기는 중이에요"
        out.append(
            _item(
                kind="refund",
                key=f"check-{chk.case_id}",
                title=title,
                message=(
                    f"{name} {p.contract.product_name} · "
                    f"예정일 {chk.expected_refund_on.isoformat()}. 받았는지 이어서 확인해 주세요"
                ),
                href=f"/cases/{chk.case_id}/refund",
                amount=amount,
                priority=1,
                score=amount,
                pass_id=chk.pass_id,
                case_id=chk.case_id,
                basis={
                    "rule": "refund_check_open",
                    "status": chk.status.value,
                    "expected_refund_on": chk.expected_refund_on.isoformat(),
                    "expected_refund_amount": chk.expected_refund_amount,
                    "received_amount": chk.received_amount,
                    "remaining_amount": chk.remaining_amount,
                },
            )
        )
    # 2) 기한이 지났는데 남은 횟수가 있는 이용권
    for p in sorted(_passes(store), key=lambda x: x.pass_id):
        if p.is_settled():
            continue
        exp = p.contract.expires_on
        if exp is None or exp >= today:
            continue
        remaining, known = _remaining(p)
        if not known or remaining is None or remaining <= 0:
            continue
        value = _remaining_value(p)
        amount_text = f" (계약 기준 약 {value:,}원)" if value is not None else ""
        out.append(
            _item(
                kind="refund",
                key=f"expired-{p.pass_id}",
                title=f"기한이 지난 이용권에 {remaining}회가 남아 있어요",
                message=(
                    f"{_name(p)} {p.contract.product_name} · {exp.isoformat()} 만료, "
                    f"남은 {remaining}회{amount_text}. 이월·환불 조건을 확인해 보세요"
                ),
                href=f"/passes/{p.pass_id}",
                amount=value,
                priority=2,
                score=value if value is not None else remaining,
                pass_id=p.pass_id,
                basis={
                    "rule": "expired_with_remaining",
                    "expires_on": exp.isoformat(),
                    "days_past": (today - exp).days,
                    "remaining_sessions": remaining,
                    "remaining_value": value,
                },
            )
        )
    return out


# ---------------------------------------------------------------- 양도 기회


def _market_per_session(store, industry: str | None, today: date) -> tuple[int | None, int]:
    if not industry:
        return None, 0
    _per_day, per_session = community._unit_price_values(
        store, industry=industry, region=None, district=None, neighborhood=None, today=today
    )
    return _median(per_session), len(per_session)


def _open_refund_pass_ids(store) -> set[str]:
    closed = (RefundCheckStatus.RECEIVED, RefundCheckStatus.SUPERSEDED)
    return {chk.pass_id for chk in list_checks(store) if chk.status not in closed}


def _in_trouble(store, pass_id: str) -> bool:
    """폐업·환불처럼 챙길 일이 있거나 확인이 안 끝난 이용권. 남에게 넘기라고 권하지 않는다."""
    case = _session(store).latest_case_for_pass(pass_id)
    return case is not None and case.decision in (Decision.ACTION, Decision.HOLD)


def _transfer_items(store, today: date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    refunding = _open_refund_pass_ids(store)
    for p in sorted(_passes(store), key=lambda x: x.pass_id):
        if p.is_settled():
            continue
        exp = p.contract.expires_on
        if exp is None:
            continue
        days_left = (exp - today).days
        if days_left < 0 or days_left > TRANSFER_WINDOW_DAYS:
            continue
        remaining, known = _remaining(p)
        if not known or remaining is None or remaining < TRANSFER_MIN_REMAINING:
            continue
        if p.pass_id in refunding or _in_trouble(store, p.pass_id):
            continue
        value = _remaining_value(p)
        industry = infer_industry(f"{p.business.name} {p.contract.product_name}")
        median_session, sample_count = _market_per_session(store, industry, today)
        market_value = median_session * remaining if median_session is not None else None
        extra = ""
        if median_session is not None:
            extra = f" · 같은 업종 회당 시세 {median_session:,}원(표본 {sample_count}건)"
        value_text = f"계약 기준 약 {value:,}원" if value is not None else "금액 미확인"
        out.append(
            _item(
                kind="transfer",
                key=f"{p.pass_id}-{exp.isoformat()}",
                title=f"만료까지 {days_left}일, 남은 {remaining}회를 양도할 수 있어요",
                message=(
                    f"{_name(p)} {p.contract.product_name} · {exp.isoformat()} 만료, "
                    f"남은 {remaining}회({value_text}){extra}. "
                    "다 쓰지 못할 것 같으면 양도 조건을 확인해 보세요"
                ),
                href=f"/transfers?pass={p.pass_id}",
                amount=value,
                priority=1 if days_left <= 14 else 2,
                score=value if value is not None else remaining,
                pass_id=p.pass_id,
                basis={
                    "rule": "transfer_before_expiry",
                    "expires_on": exp.isoformat(),
                    "days_left": days_left,
                    "remaining_sessions": remaining,
                    "remaining_value": value,
                    "industry": industry,
                    "market_median_per_session": median_session,
                    "market_sample_count": sample_count,
                    "market_value": market_value,
                },
            )
        )
    return out


# ---------------------------------------------------------------- 가격 기회


def _price_items(store, today: date) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    out: list[dict[str, Any]] = []
    # 1) 목표 가격에 닿은 알림. evaluate_price_alerts가 도달 알림을 표시하고 알림함에도 넣는다
    evaluation = community.evaluate_price_alerts(store, as_of=today)
    alerts = community.list_price_alerts(store)["items"]
    for a in alerts:
        if a.get("status") != "triggered":
            continue
        observed = a.get("triggered_price")
        if observed is None:
            observed = a.get("last_observed_price")
        target = int(a.get("target_price") or 0)
        unit_label = "1회 가격" if a.get("unit") == "price_per_session" else "전체 가격"
        cond = "이하" if a.get("direction") == "below" else "이상"
        out.append(
            _item(
                kind="price",
                key=f"alert-{a['alert_id']}",
                title=f"목표 가격에 도달했어요 — {a.get('industry')} · {a.get('region')}",
                message=(
                    f"{unit_label} {target:,}원 {cond} 목표였는데 지금 "
                    f"{int(observed):,}원이에요(표본 {a.get('sample_count') or 0}건)"
                ),
                href="/market/prices",
                amount=int(observed) if observed is not None else None,
                priority=1,
                score=abs(target - int(observed)) if observed is not None else 0,
                alert_id=a["alert_id"],
                basis={
                    "rule": "price_alert_reached",
                    "target_price": target,
                    "observed_price": observed,
                    "unit": a.get("unit"),
                    "direction": a.get("direction"),
                    "sample_count": a.get("sample_count"),
                },
                existing_notification_id=a.get("notification_id")
                or f"ntf-market-price-alert-{a['alert_id']}",
            )
        )

    # 2) 같은 업종·지역 시세 중앙값보다 20% 이상 싼 공개 매물
    cheap: dict[str, dict[str, Any]] = {}
    rows = [
        r
        for _i, _v, r in store.list_docs(LISTING)
        if r.get("status") == STATUS_ACTIVE and r.get("publish_consent")
    ]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        price = r.get("price")
        if price is None:
            continue
        exp = as_date(r.get("expires_on"))
        days_left = (exp - today).days if exp else None
        if days_left is not None and days_left < 0:  # 이미 끝난 이용권
            continue
        sessions = r.get("remaining_sessions")
        per_session = _price_per_session(price, sessions)
        # 횟수권은 만료일이 길수록 하루 값이 싸 보인다. 하루 값은 기간권끼리만 비교한다
        per_day = _price_per_day(int(price), days_left) if sessions is None else None
        if per_session is None and per_day is None:
            continue
        groups.setdefault((str(r.get("region") or ""), str(r.get("industry") or "")), []).append(
            {
                "row": r,
                "per_session": per_session,
                "per_day": per_day,
                "days_left": days_left,
            }
        )
    for (_region, _industry), items in groups.items():
        for metric, label, unit in (
            ("per_session", "1회", "회당"),
            ("per_day", "하루", "하루"),
        ):
            values = [x[metric] for x in items if x[metric] is not None]
            if len(values) < 3:  # 표본 3건 미만이면 비교하지 않는다
                continue
            med = _median(values)
            if med is None or med <= 0:
                continue
            threshold = Decimal(med) * (Decimal(1) - CHEAP_DISCOUNT)
            for x in items:
                own = x[metric]
                r = x["row"]
                if own is None or own <= 0 or Decimal(own) > threshold or store.is_mine(r):
                    continue
                lid = r["listing_id"]
                discount_pct = float(
                    ((Decimal(med) - Decimal(own)) / Decimal(med) * Decimal(100)).quantize(
                        Decimal("0.1"), rounding=ROUND_HALF_UP
                    )
                )
                prev = cheap.get(lid)
                if prev is not None and prev["_discount"] >= discount_pct:
                    continue
                biz = f"{r.get('business_name') or ''} {r.get('branch') or ''}".strip()
                cheap[lid] = {
                    "_discount": discount_pct,
                    "item": _item(
                        kind="price",
                        key=f"listing-{lid}",
                        title=f"시세보다 {discount_pct:g}% 싸요 — {biz or _industry}",
                        message=(
                            f"{_region} · {_industry} · {label} {int(own):,}원 "
                            f"({unit} 시세 중앙값 {med:,}원, 표본 {len(values)}건)"
                        ),
                        href=f"/market/listings/{lid}/detail",
                        amount=int(r.get("price")) if r.get("price") is not None else None,
                        priority=3,
                        score=int(discount_pct * 100),
                        listing_id=lid,
                        basis={
                            "rule": "listing_below_market_median",
                            "metric": metric,
                            "own": int(own),
                            "market_median": med,
                            "sample_count": len(values),
                            "discount_pct": discount_pct,
                            "region": _region,
                            "industry": _industry,
                        },
                    ),
                }
    ranked = sorted(cheap.values(), key=lambda x: -x["_discount"])[:MAX_CHEAP_LISTINGS]
    out.extend(x["item"] for x in ranked)
    return out, evaluation


# ---------------------------------------------------------------- 알림·스캔


def _put_opportunity_notification(store, item: dict[str, Any]) -> bool:
    """찾은 기회를 알림함에 한 번만 넣는다(결정형 ID). 새로 넣었으면 True."""
    from app.notifications.store import NotificationRecord, put_notification

    if item.get("existing_notification_id"):
        return False  # 가격 알림은 evaluate_price_alerts가 이미 알림을 만들었다
    target: dict[str, Any] = {
        "type": "opportunity",
        "kind": item["kind"],
        "route": item["href"],
        "opportunity_id": item["opportunity_id"],
    }
    if item.get("pass_id"):
        target["pass_id"] = item["pass_id"]
    if item.get("listing_id"):
        target["listing_id"] = item["listing_id"]
    if item.get("alert_id"):
        target["alert_id"] = item["alert_id"]
    if item.get("case_id"):
        target["case_id"] = item["case_id"]
    rec = NotificationRecord(
        notification_id=f"ntf-{item['opportunity_id']}",
        code=item["notification_code"],
        kind="info",
        title=item["title"],
        body=item["message"],
        target=target,
        created_at=now(),
        decision="ACTION",
        meta={"opportunity_id": item["opportunity_id"], "kind": item["kind"]},
    )
    return put_notification(store, rec)


def scan_opportunities(store, *, as_of: date | None = None, notify: bool = True) -> dict[str, Any]:
    """지금 내 데이터에서 양도·환불·가격 기회를 찾는다.

    store는 세션 저장소이면서 장터 목록(공개 매물)을 볼 수 있는 MarketStore여야 한다.
    """
    today = as_of or now_kst().date()
    refund = _refund_items(store, today)
    transfer = _transfer_items(store, today)
    price, price_evaluation = _price_items(store, today)
    items = [*refund, *transfer, *price]
    # 같은 기회가 두 규칙에서 나오면 하나만 (priority 높은 것만 남긴다)
    dedup: dict[str, dict[str, Any]] = {}
    for it in items:
        cur = dedup.get(it["opportunity_id"])
        if cur is None or (it["priority"], -it["score"]) < (cur["priority"], -cur["score"]):
            dedup[it["opportunity_id"]] = it
    ordered = sorted(
        dedup.values(), key=lambda x: (x["priority"], -x["score"], x["opportunity_id"])
    )
    notified = 0
    already = 0
    if notify:
        for it in ordered:
            if it.get("existing_notification_id"):
                continue
            if _put_opportunity_notification(store, it):
                notified += 1
            else:
                already += 1
    counts = {
        "refund": sum(1 for x in ordered if x["kind"] == "refund"),
        "transfer": sum(1 for x in ordered if x["kind"] == "transfer"),
        "price": sum(1 for x in ordered if x["kind"] == "price"),
    }
    return {
        "as_of": today.isoformat(),
        "count": len(ordered),
        "counts": counts,
        "items": ordered,
        "notified": notified,
        "notifications_existing": already,
        "price_alert_evaluation": {
            "evaluated": price_evaluation.get("evaluated"),
            "reached_count": price_evaluation.get("reached_count"),
        },
        "rules": {
            "refund": "환불 예정금이 남은 확인 건 · 기한이 지났는데 남은 횟수가 있는 이용권",
            "transfer": (
                f"만료 {TRANSFER_WINDOW_DAYS}일 안에 남은 횟수가 {TRANSFER_MIN_REMAINING}회 이상"
            ),
            "price": (
                "목표 가격에 닿은 알림 · 같은 업종·지역 시세 중앙값보다 "
                f"{int(CHEAP_DISCOUNT * 100)}% 이상 싼 공개 매물(표본 3건 이상)"
            ),
        },
        "note": (
            "결정형 규칙으로 먼저 찾은 기회예요. 실제 거래·환불·결제는 하지 않고 "
            "화면에서 확인한 뒤 직접 진행해 주세요"
        ),
    }
