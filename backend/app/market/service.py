"""양도·양수 장터(세션 저장소 격리) · 역방향 매칭 · 지역 시세 기반.

- 매물·양수 희망은 모두 세션 저장소 문서로만 저장한다 → 다른 사용자의 세션에서는 보이지 않는다.
- 매칭은 업종·지역·잔여 횟수·예산·만료일의 결정형 점수(100점)로 계산한다(LLM 없음).
- 시세는 실제 등록 표본에서만 중앙값·범위를 계산하고, 표본이 0건이면
  숫자를 지어내지 않고 ``status="insufficient_data"``를 반환한다.
- 연락처·정확한 주소 필드는 받지 않으며(스키마 extra=forbid), 설명 문구는 자동 마스킹한다.
"""

from __future__ import annotations

import copy
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.v15.common import as_date, now_kst

LISTING = "market_listing"
WANTED = "market_wanted"


class MarketError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


class ListingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(
        min_length=1, max_length=50, validation_alias=AliasChoices("industry", "category")
    )
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(
        default=None, max_length=40, validation_alias=AliasChoices("district", "gu")
    )
    neighborhood: str | None = Field(
        default=None, max_length=40, validation_alias=AliasChoices("neighborhood", "dong")
    )
    business_name: str | None = Field(default=None, max_length=80)
    branch: str | None = Field(default=None, max_length=80)
    remaining_sessions: int | None = Field(default=None, ge=0)
    total_sessions: int | None = Field(default=None, gt=0)
    price: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("price", "asking_price")
    )
    original_price: int | None = Field(default=None, ge=0)
    expires_on: date | None = None
    transfer_fee: int | None = Field(default=None, ge=0)
    transfer_fee_known: bool = False
    check_id: str | None = Field(default=None, max_length=120)
    share_token: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    status: str = Field(default="active", pattern="^(active|closed)$")


class WantedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(
        min_length=1, max_length=50, validation_alias=AliasChoices("industry", "category")
    )
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(
        default=None, max_length=40, validation_alias=AliasChoices("district", "gu")
    )
    neighborhood: str | None = Field(
        default=None, max_length=40, validation_alias=AliasChoices("neighborhood", "dong")
    )
    max_budget: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("max_budget", "budget", "budget_max"),
    )
    min_remaining_sessions: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("min_remaining_sessions", "min_sessions"),
    )
    max_price_per_session: int | None = Field(default=None, ge=0)
    min_days_left: int | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, max_length=1000)
    status: str = Field(default="active", pattern="^(active|closed)$")


def _rot(x: Decimal) -> int:
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _norm(value: Any) -> str:
    return re.sub(r"[\s·.,:;()\[\]\-_/]+", "", str(value or "").lower())


def _iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).isoformat()


def _price_per_session(price: int | None, sessions: int | None) -> int | None:
    if price is None or not sessions or sessions <= 0:
        return None
    return _rot(Decimal(price) / Decimal(sessions))


def _mask_description(text: str | None) -> str | None:
    if text is None:
        return None
    from app.check.service import mask_public_text

    return mask_public_text(str(text))[:1000]


def _check_snapshot(
    *,
    check_id: str | None,
    share_token: str | None,
    check_registry: Any,
) -> dict[str, Any] | None:
    if not check_id and not share_token:
        return None
    if check_registry is None:
        raise MarketError(422, "check_not_available", "안심 점검 저장소를 사용할 수 없어요")
    if share_token:
        share = check_registry.get_share(share_token)
        if share is None:
            raise MarketError(
                422, "share_not_found", "연결할 안심 점검서 공유 토큰을 찾을 수 없어요"
            )
        try:
            expires_at = datetime.fromisoformat(str(share.get("expires_at")))
            if now_kst() >= expires_at:
                raise MarketError(422, "share_expired", "연결할 안심 점검서 링크가 만료됐어요")
        except ValueError:
            pass
        report = share.get("report") or {}
        return {
            "attached": True,
            "check_id": share.get("check_id"),
            "share_token": share_token,
            "summary": copy.deepcopy(report.get("summary") or {}),
            "masked": True,
        }
    record = check_registry.get_check(str(check_id))
    if record is None:
        raise MarketError(422, "check_not_found", "연결할 안심 점검 기록을 찾을 수 없어요")
    return {
        "attached": True,
        "check_id": check_id,
        "share_token": None,
        "summary": copy.deepcopy(record.get("summary") or {}),
        "masked": True,
    }


def _listing_view(row: dict[str, Any], as_of: date, *, detail: bool = True) -> dict[str, Any]:
    expires_on = as_date(row.get("expires_on"))
    days_left = (expires_on - as_of).days if expires_on else None
    per = _price_per_session(row.get("price"), row.get("remaining_sessions"))
    flags: list[dict[str, str]] = []
    if days_left is not None and days_left < 0:
        flags.append({"code": "expired", "label": "유효기간이 지났어요"})
    elif days_left is not None and days_left <= 30:
        flags.append({"code": "expiring_soon", "label": "유효기간 30일 안 남음"})
    if row.get("remaining_sessions") == 0:
        flags.append({"code": "no_remaining", "label": "남은 횟수가 없어요"})
    if not row.get("transfer_fee_known"):
        flags.append({"code": "fee_unknown", "label": "양도 수수료 확인 필요"})
    out = {
        "listing_id": row["listing_id"],
        "kind": "listing",
        "status": row.get("status") or "active",
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "business_name": row.get("business_name"),
        "branch": row.get("branch"),
        "remaining_sessions": row.get("remaining_sessions"),
        "total_sessions": row.get("total_sessions"),
        "price": row.get("price"),
        "asking_price": row.get("price"),
        "original_price": row.get("original_price"),
        "price_per_session": per,
        "expires_on": row.get("expires_on"),
        "days_left": days_left,
        "transfer_fee": row.get("transfer_fee") if row.get("transfer_fee_known") else None,
        "transfer_fee_known": bool(row.get("transfer_fee_known")),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "flags": flags,
        "check": copy.deepcopy(row.get("check")),
        "description": row.get("description_masked"),
    }
    if not detail:
        out.pop("description", None)
    return out


def _wanted_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "wanted_id": row["wanted_id"],
        "kind": "wanted",
        "status": row.get("status") or "active",
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "max_budget": row.get("max_budget"),
        "budget": row.get("max_budget"),
        "min_remaining_sessions": row.get("min_remaining_sessions"),
        "max_price_per_session": row.get("max_price_per_session"),
        "min_days_left": row.get("min_days_left"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "description": row.get("description_masked"),
    }


def create_listing(
    store,
    payload: dict[str, Any],
    *,
    check_registry: Any = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    try:
        body = ListingIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_listing", f"매물 정보가 올바르지 않아요: {e}") from e
    now = now_kst()
    lid = new_id("lst")
    row = {
        "listing_id": lid,
        "status": body.status,
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "business_name": (body.business_name or "").strip() or None,
        "branch": (body.branch or "").strip() or None,
        "remaining_sessions": body.remaining_sessions,
        "total_sessions": body.total_sessions,
        "price": body.price,
        "original_price": body.original_price,
        "expires_on": body.expires_on.isoformat() if body.expires_on else None,
        "transfer_fee": body.transfer_fee,
        "transfer_fee_known": bool(body.transfer_fee_known),
        "description_masked": _mask_description(body.description),
        "check": _check_snapshot(
            check_id=body.check_id,
            share_token=body.share_token,
            check_registry=check_registry,
        ),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(LISTING, lid, row)
    return _listing_view(row, as_of or now.date())


def create_wanted(store, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = WantedIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_wanted", f"양수 희망 정보가 올바르지 않아요: {e}") from e
    now = now_kst()
    wid = new_id("wnt")
    row = {
        "wanted_id": wid,
        "status": body.status,
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "max_budget": body.max_budget,
        "min_remaining_sessions": body.min_remaining_sessions,
        "max_price_per_session": body.max_price_per_session,
        "min_days_left": body.min_days_left,
        "description_masked": _mask_description(body.description),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(WANTED, wid, row)
    return _wanted_view(row)


def list_listings(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    min_remaining_sessions: int | None = None,
    has_check: bool | None = None,
    status: str | None = "active",
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    rows = [body for _id, _v, body in store.list_docs(LISTING)]
    out: list[dict[str, Any]] = []
    for row in rows:
        if status is not None and (row.get("status") or "active") != status:
            continue
        if industry is not None and _norm(row.get("industry")) != _norm(industry):
            continue
        if region is not None and _norm(region) not in _norm(row.get("region")):
            continue
        if district is not None and _norm(row.get("district")) != _norm(district):
            continue
        if neighborhood is not None and _norm(row.get("neighborhood")) != _norm(neighborhood):
            continue
        price = row.get("price")
        if min_price is not None and (price is None or price < min_price):
            continue
        if max_price is not None and (price is None or price > max_price):
            continue
        rem = row.get("remaining_sessions")
        if min_remaining_sessions is not None and (rem is None or rem < min_remaining_sessions):
            continue
        attached = bool((row.get("check") or {}).get("attached"))
        if has_check is not None and attached != has_check:
            continue
        out.append(_listing_view(row, as_of_d))
    out.sort(key=lambda r: (str(r.get("created_at") or ""), str(r["listing_id"])), reverse=True)
    return {
        "items": out,
        "count": len(out),
        "as_of": as_of_d.isoformat(),
        "filters": {
            "industry": industry,
            "region": region,
            "district": district,
            "neighborhood": neighborhood,
            "min_price": min_price,
            "max_price": max_price,
            "min_remaining_sessions": min_remaining_sessions,
            "has_check": has_check,
            "status": status,
        },
    }


def list_wanted(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    max_budget: int | None = None,
    status: str | None = "active",
) -> dict[str, Any]:
    rows = [body for _id, _v, body in store.list_docs(WANTED)]
    out: list[dict[str, Any]] = []
    for row in rows:
        if status is not None and (row.get("status") or "active") != status:
            continue
        if industry is not None and _norm(row.get("industry")) != _norm(industry):
            continue
        if region is not None and _norm(region) not in _norm(row.get("region")):
            continue
        if district is not None and _norm(row.get("district")) != _norm(district):
            continue
        if neighborhood is not None and _norm(row.get("neighborhood")) != _norm(neighborhood):
            continue
        budget = row.get("max_budget")
        if max_budget is not None and (budget is None or budget > max_budget):
            continue
        out.append(_wanted_view(row))
    out.sort(key=lambda r: (str(r.get("created_at") or ""), str(r["wanted_id"])), reverse=True)
    return {"items": out, "count": len(out)}


# ---------------------------------------------------------------- 역방향 매칭


def match_score(
    listing: dict[str, Any], wanted: dict[str, Any], as_of: date
) -> dict[str, Any] | None:
    """매물↔양수 희망 결정형 점수. 필수 조건이 어긋나면 None(매칭 없음)."""
    li, wi = _norm(listing.get("industry")), _norm(wanted.get("industry"))
    if not li or not wi:
        return None
    if li == wi:
        score_industry = 30
    elif li in wi or wi in li:
        score_industry = 15
    else:
        return None

    l_region, w_region = _norm(listing.get("region")), _norm(wanted.get("region"))
    l_dong, w_dong = _norm(listing.get("neighborhood")), _norm(wanted.get("neighborhood"))
    l_gu, w_gu = _norm(listing.get("district")), _norm(wanted.get("district"))
    if (
        l_region
        and w_region
        and (l_region == w_region or l_region in w_region or w_region in l_region)
    ):
        score_region, region_reason = 25, "같은 지역"
    elif l_dong and w_dong and l_dong == w_dong:
        score_region, region_reason = 25, "같은 동"
    elif l_gu and w_gu and l_gu == w_gu:
        score_region, region_reason = 15, "같은 구"
    else:
        return None

    min_sessions = wanted.get("min_remaining_sessions")
    rem = listing.get("remaining_sessions")
    if min_sessions is None:
        score_sessions, session_reason = 15, "희망 최소 횟수 조건 없음"
    elif rem is None:
        return None
    elif rem < int(min_sessions):
        return None
    else:
        score_sessions, session_reason = 15, f"남은 {rem}회 ≥ 희망 {min_sessions}회"

    budget = wanted.get("max_budget")
    price = listing.get("price")
    if budget is None:
        score_budget, budget_reason = 20, "예산 조건 없음"
    elif price is None:
        score_budget, budget_reason = 0, "매물 가격 미확인"
    elif int(price) > int(budget):
        return None
    else:
        score_budget, budget_reason = 20, f"{price:,}원 ≤ 예산 {int(budget):,}원"

    expires_on = as_date(listing.get("expires_on"))
    days_left = (expires_on - as_of).days if expires_on else None
    min_days = wanted.get("min_days_left")
    if days_left is not None and days_left < 0:
        return None
    if min_days is not None:
        if days_left is None or days_left < int(min_days):
            return None
        score_expiry, expiry_reason = 10, f"만료까지 {days_left}일 ≥ 희망 {min_days}일"
    elif days_left is None:
        score_expiry, expiry_reason = 5, "만료일 미확인"
    elif days_left > 30:
        score_expiry, expiry_reason = 10, f"만료까지 {days_left}일"
    else:
        score_expiry, expiry_reason = 5, f"만료 임박({days_left}일)"
    total = score_industry + score_region + score_sessions + score_budget + score_expiry
    return {
        "score": total,
        "max_score": 100,
        "breakdown": {
            "industry": score_industry,
            "region": score_region,
            "remaining_sessions": score_sessions,
            "budget": score_budget,
            "expiry": score_expiry,
        },
        "reasons": [region_reason, session_reason, budget_reason, expiry_reason],
    }


def list_matches(
    store,
    *,
    listing_id: str | None = None,
    wanted_id: str | None = None,
    min_score: int = 0,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    listings = [
        b for _i, _v, b in store.list_docs(LISTING) if (b.get("status") or "active") == "active"
    ]
    wanted = [
        b for _i, _v, b in store.list_docs(WANTED) if (b.get("status") or "active") == "active"
    ]
    if listing_id:
        listings = [b for b in listings if b.get("listing_id") == listing_id]
    if wanted_id:
        wanted = [b for b in wanted if b.get("wanted_id") == wanted_id]
    out: list[dict[str, Any]] = []
    for lrow in listings:
        for wrow in wanted:
            scored = match_score(lrow, wrow, as_of_d)
            if scored is None or scored["score"] < min_score:
                continue
            out.append(
                {
                    "listing_id": lrow["listing_id"],
                    "wanted_id": wrow["wanted_id"],
                    **scored,
                    "listing": _listing_view(lrow, as_of_d),
                    "wanted": _wanted_view(wrow),
                }
            )
    out.sort(key=lambda m: (-m["score"], m["listing_id"], m["wanted_id"]))
    return {
        "items": out,
        "count": len(out),
        "max_score": 100,
        "min_score": min_score,
        "as_of": as_of_d.isoformat(),
        "method": (
            "deterministic_weights: industry 30 · region 25 · remaining 15 · budget 20 · expiry 10"
        ),
    }


# ---------------------------------------------------------------- 지역 시세


def _median_int(values: list[int]) -> int:
    vals = sorted(values)
    n = len(vals)
    if n % 2 == 1:
        return int(vals[n // 2])
    mid = (Decimal(vals[n // 2 - 1]) + Decimal(vals[n // 2])) / Decimal(2)
    return _rot(mid)


def _stats(values: list[int]) -> dict[str, Any]:
    return {
        "median": _median_int(values),
        "min": min(values),
        "max": max(values),
        "sample_count": len(values),
    }


def prices(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    filters = {
        "industry": industry,
        "region": region,
        "district": district,
        "neighborhood": neighborhood,
    }
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for _i, _v, row in store.list_docs(LISTING):
        if (row.get("status") or "active") != "active":
            continue
        if industry is not None and _norm(row.get("industry")) != _norm(industry):
            continue
        if region is not None and _norm(region) not in _norm(row.get("region")):
            continue
        if district is not None and _norm(row.get("district")) != _norm(district):
            continue
        if neighborhood is not None and _norm(row.get("neighborhood")) != _norm(neighborhood):
            continue
        price = row.get("price")
        rem = row.get("remaining_sessions")
        per = _price_per_session(price, rem)
        if price is None or per is None:
            continue
        key = (str(row.get("region") or ""), str(row.get("industry") or ""))
        groups.setdefault(key, []).append({"asking_price": int(price), "per_session": per})
    if not groups:
        return {
            "status": "insufficient_data",
            "reason": "no_listing_samples",
            "sample_count": 0,
            "as_of": as_of_d.isoformat(),
            "filters": filters,
            "groups": [],
            "note": "표본이 없어 시세를 지어내지 않아요. 매물이 등록되면 그때 계산해요",
        }
    out_groups: list[dict[str, Any]] = []
    total_samples = 0
    for (grp_region, grp_industry), rows in sorted(groups.items()):
        per_values = [r["per_session"] for r in rows]
        total_values = [r["asking_price"] for r in rows]
        total_samples += len(rows)
        out_groups.append(
            {
                "region": grp_region,
                "industry": grp_industry,
                "sample_count": len(rows),
                "price_per_session": _stats(per_values),
                "asking_price": _stats(total_values),
                "median_price_per_session": _median_int(per_values),
                "range_price_per_session": {
                    "min": min(per_values),
                    "max": max(per_values),
                },
                "basis": "현재 세션 저장소에 등록된 활성 양도 매물 표본",
            }
        )
    return {
        "status": "ok",
        "sample_count": total_samples,
        "as_of": as_of_d.isoformat(),
        "filters": filters,
        "groups": out_groups,
        "note": (
            "표본이 3건 미만이면 참고용이에요. 실제 시세는 업종·지점·잔여 횟수·만료일에 따라 달라요"
        ),
    }


__all__ = [
    "LISTING",
    "WANTED",
    "ListingIn",
    "MarketError",
    "WantedIn",
    "create_listing",
    "create_wanted",
    "list_listings",
    "list_matches",
    "list_wanted",
    "match_score",
    "prices",
]
