"""F03-07 업체 비교 — 같은 업종 업체를 나란히 놓고 비교한다.

기존 업체 마스터(F07-01 `market_vendor`)와 공개 가격 표본(F07-02 `market_price_sample`),
검증된 제보 가격(F07-07 `market_price_report`), 양도 매물(`market_listing`), 내 이용권(Pass)을
한 표에 나란히 놓는다. 새 가격을 지어내지 않는다.

- 업체는 `vendor_ids`로 고르거나, `industry`(+ region/district/neighborhood)로 같은 업종을 모은다.
- 고른 업체의 업종이 서로 다르면 422(`mixed_industries`) — 같은 업종만 나란히 비교한다.
- 가격 표본이 3건 미만인 업체는 중앙값을 참고로만 보여 주고 **가격 순위를 매기지 않는다**
  (기존 시세 비교 규칙과 같은 기준, `_median_int`·`MIN_RATIO_SAMPLES` 재사용).
- 비교 항목(모든 업체에 같은 순서): 사업자 상태 · 가격 표본 수 · 희망가 중앙값 ·
  회당 중앙값 · 양도 매물 수 · 내 이용권 수.
- 외부 API 호출·결제 없음. 저장소 안의 공개/내 데이터만 읽는다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.v15.common import as_date, now_kst

from .community import BIZ_STATUS_LABEL, MIN_RATIO_SAMPLES, PRICE_REPORT, PRICE_SAMPLE, VENDOR
from .registry import LISTING
from .service import MarketError, _median_int, _norm, _price_per_session

MAX_COMPARE_VENDORS = 4
MAX_INDUSTRY_VENDORS = 8

CRITERIA = [
    {"key": "business_status", "label": "사업자 상태"},
    {"key": "sample_count", "label": "가격 표본"},
    {"key": "median_price", "label": "희망가 중앙값"},
    {"key": "median_per_session", "label": "회당 중앙값"},
    {"key": "listing_count", "label": "양도 매물"},
    {"key": "my_pass_count", "label": "내 이용권"},
]

NOTE = (
    "같은 업종 업체를 나란히 비교한 참고 표예요. 가격 표본이 "
    f"{MIN_RATIO_SAMPLES}건 미만인 업체는 중앙값만 보여 주고 가격 순위를 매기지 않아요."
)


def _vendor_view(row: dict[str, Any]) -> dict[str, Any]:
    status = str(row.get("business_status") or "unknown")
    return {
        "vendor_id": row["vendor_id"],
        "name": row.get("name"),
        "branch": row.get("branch"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "business_status": status,
        "business_status_label": BIZ_STATUS_LABEL.get(status, "미확인"),
        "business_status_checked": bool(row.get("business_status_checked")),
    }


def _matches_vendor(row: dict[str, Any], vendor: dict[str, Any]) -> bool:
    """가격 표본·매물의 업체명이 이 업체인지 (이름 또는 이름+지점)."""
    biz = _norm(row.get("business_name"))
    if not biz:
        return False
    name = _norm(vendor.get("name"))
    branch = _norm(vendor.get("branch"))
    if name and biz == name:
        return True
    if name and branch and biz == f"{name} {branch}":
        return True
    if name and branch and _norm(branch) in biz and name in biz:
        return True
    return False


def _industry_ok(row: dict[str, Any], vendor: dict[str, Any]) -> bool:
    ind = row.get("industry")
    return not ind or _norm(ind) == _norm(vendor.get("industry"))


def _matches_my_pass(p, vendor: dict[str, Any]) -> bool:
    name = _norm(p.business.name)
    v_name = _norm(vendor.get("name"))
    if not name or not v_name:
        return False
    branch = _norm(p.business.branch)
    v_branch = _norm(vendor.get("branch"))
    if name != v_name:
        return False
    return not (v_branch and branch and v_branch != branch)


def _price_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    prices: list[int] = []
    per_session: list[int] = []
    for r in rows:
        if r.get("price") is None:
            continue
        prices.append(int(r["price"]))
        per = _price_per_session(r.get("price"), r.get("remaining_sessions"))
        if per is not None:
            per_session.append(int(per))
    observed = sorted(str(r.get("observed_on")) for r in rows if r.get("observed_on"))
    return {
        "count": len(prices),
        "median": _median_int(prices) if prices else None,
        "min": min(prices) if prices else None,
        "max": max(prices) if prices else None,
        "median_per_session": _median_int(per_session) if per_session else None,
        "per_session_count": len(per_session),
        "latest_observed_on": observed[-1] if observed else None,
    }


def _vendor_metrics(
    market,
    store,
    vendor: dict[str, Any],
    *,
    samples: list[dict[str, Any]],
    reports: list[dict[str, Any]],
    listings: list[dict[str, Any]],
    today_iso: str,
) -> dict[str, Any]:
    my_samples = [
        r
        for r in samples
        if r.get("is_public", True)
        and _industry_ok(r, vendor)
        and _matches_vendor(r, vendor)
        and str(r.get("observed_on") or "") <= today_iso
    ]
    my_reports = [
        r
        for r in reports
        if r.get("verification_status") == "verified"
        and _industry_ok(r, vendor)
        and _matches_vendor(r, vendor)
        and str(r.get("observed_on") or "") <= today_iso
    ]
    price_rows = my_samples + my_reports
    stats = _price_stats(price_rows)
    stats["public_sample_count"] = len(my_samples)
    stats["verified_report_count"] = len(my_reports)
    stats["sufficient_for_rank"] = stats["count"] >= MIN_RATIO_SAMPLES

    my_listings = [
        r
        for r in listings
        if _industry_ok(r, vendor) and _matches_vendor(r, vendor) and r.get("price") is not None
    ]
    listing_prices = sorted(int(r["price"]) for r in my_listings)
    transfer = {
        "listing_count": len(my_listings),
        "lowest_price": listing_prices[0] if listing_prices else None,
        "lowest_price_per_session": min(
            (
                int(per)
                for r in my_listings
                if (per := _price_per_session(r.get("price"), r.get("remaining_sessions")))
                is not None
            ),
            default=None,
        ),
    }

    passes = [p for p in store.list_passes() if _matches_my_pass(p, vendor)]
    my_pass_rows = []
    for p in passes:
        total, used = p.contract.total_sessions, p.usage.used_sessions
        remaining = max(total - used, 0) if total is not None and used is not None else None
        my_pass_rows.append(
            {
                "pass_id": p.pass_id,
                "product_name": p.contract.product_name,
                "price": p.contract.price,
                "remaining_sessions": remaining,
                "expires_on": p.contract.expires_on.isoformat() if p.contract.expires_on else None,
            }
        )

    badges: list[str] = []
    if stats["count"]:
        badges.append(f"가격 표본 {stats['count']}건")
    if transfer["listing_count"]:
        badges.append(f"양도 매물 {transfer['listing_count']}건")
    if my_pass_rows:
        badges.append(f"내 이용권 {len(my_pass_rows)}장")
    if not stats["sufficient_for_rank"]:
        badges.append("가격 순위 미정 (표본 부족)")

    out = _vendor_view(vendor)
    out.update(
        {
            "price": stats,
            "transfer": transfer,
            "my_passes": my_pass_rows,
            "my_pass_count": len(my_pass_rows),
            "rankable": bool(stats["sufficient_for_rank"]),
            "badges": badges,
        }
    )
    return out


def compare_vendors(
    market,
    store,
    *,
    vendor_ids: list[str] | None = None,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    today = as_date(as_of) or now_kst().date()
    today_iso = today.isoformat()
    all_vendors = [body for _i, _v, body in market.list_docs(VENDOR)]

    ids = [str(x).strip() for x in (vendor_ids or []) if str(x).strip()]
    ids = list(dict.fromkeys(ids))
    if ids:
        if len(ids) > MAX_COMPARE_VENDORS:
            raise MarketError(
                422,
                "too_many_vendors",
                f"한 번에 {MAX_COMPARE_VENDORS}개 업체까지 나란히 비교할 수 있어요",
            )
        by_id = {str(v.get("vendor_id")): v for v in all_vendors}
        selected = []
        for vid in ids:
            row = by_id.get(vid)
            if row is None:
                raise MarketError(404, "vendor_not_found", f"업체 없음: {vid}")
            selected.append(row)
        industries = {_norm(v.get("industry")) for v in selected}
        if len(industries) > 1:
            raise MarketError(
                422,
                "mixed_industries",
                "같은 업종 업체끼리만 나란히 비교할 수 있어요 "
                f"(고른 업종: {', '.join(sorted({str(v.get('industry')) for v in selected}))})",
            )
        chosen_industry = str(selected[0].get("industry") or "")
    else:
        if not (industry or "").strip():
            raise MarketError(
                422, "industry_required", "업종(industry) 또는 업체 ID(vendor_ids)가 필요해요"
            )
        chosen_industry = industry.strip()
        selected = [
            v
            for v in all_vendors
            if _norm(v.get("industry")) == _norm(chosen_industry)
            and (region is None or _norm(region) in _norm(v.get("region")))
            and (district is None or _norm(v.get("district")) == _norm(district))
            and (neighborhood is None or _norm(v.get("neighborhood")) == _norm(neighborhood))
        ]
        selected.sort(
            key=lambda v: (
                str(v.get("district") or ""),
                str(v.get("name") or ""),
                str(v.get("branch") or ""),
                str(v.get("vendor_id") or ""),
            )
        )
        selected = selected[:MAX_INDUSTRY_VENDORS]

    samples = [b for _i, _v, b in market.list_docs(PRICE_SAMPLE)]
    reports = [b for _i, _v, b in market.list_docs(PRICE_REPORT)]
    listings = [
        b
        for _i, _v, b in market.list_docs(LISTING)
        if b.get("status") == "active" and b.get("publish_consent")
    ]

    vendors = [
        _vendor_metrics(
            market,
            store,
            v,
            samples=samples,
            reports=reports,
            listings=listings,
            today_iso=today_iso,
        )
        for v in selected
    ]

    rankable = [v for v in vendors if v["rankable"]]
    cheapest = None
    cheapest_per_session = None
    if rankable:
        lowest = min(v["price"]["median"] for v in rankable)
        cheap_ids = [v["vendor_id"] for v in rankable if v["price"]["median"] == lowest]
        cheapest = {"vendor_ids": cheap_ids, "median": lowest}
        per_rows = [v for v in rankable if v["price"]["median_per_session"] is not None]
        if per_rows:
            lowest_per = min(v["price"]["median_per_session"] for v in per_rows)
            cheapest_per_session = {
                "vendor_ids": [
                    v["vendor_id"]
                    for v in per_rows
                    if v["price"]["median_per_session"] == lowest_per
                ],
                "median_per_session": lowest_per,
            }
    with_samples = [v for v in vendors if v["price"]["count"] > 0]
    most_samples = None
    if with_samples:
        top = max(v["price"]["count"] for v in with_samples)
        most_samples = {
            "vendor_ids": [v["vendor_id"] for v in with_samples if v["price"]["count"] == top],
            "sample_count": top,
        }
    with_listings = [v for v in vendors if v["transfer"]["listing_count"] > 0]
    most_listings = None
    if with_listings:
        top_l = max(v["transfer"]["listing_count"] for v in with_listings)
        most_listings = {
            "vendor_ids": [
                v["vendor_id"] for v in with_listings if v["transfer"]["listing_count"] == top_l
            ],
            "listing_count": top_l,
        }

    highlights: list[str] = []
    by_id_view = {v["vendor_id"]: v for v in vendors}

    def _name(vid: str) -> str:
        v = by_id_view.get(vid) or {}
        return f"{v.get('name') or ''}{(' ' + v['branch']) if v.get('branch') else ''}".strip()

    if cheapest:
        highlights.append(
            "가격 표본이 충분한 업체 중 희망가 중앙값이 가장 낮은 곳은 "
            + ", ".join(_name(i) for i in cheapest["vendor_ids"])
            + f" ({cheapest['median']:,}원)이에요"
        )
    if most_samples:
        highlights.append(
            "가격 표본이 가장 많은 업체는 "
            + ", ".join(_name(i) for i in most_samples["vendor_ids"])
            + f" ({most_samples['sample_count']}건)이에요"
        )
    if most_listings:
        highlights.append(
            "양도 매물이 가장 많은 업체는 "
            + ", ".join(_name(i) for i in most_listings["vendor_ids"])
            + f" ({most_listings['listing_count']}건)이에요"
        )
    insufficient = [v for v in vendors if not v["price"]["sufficient_for_rank"]]
    if insufficient:
        highlights.append(
            ", ".join(_name(v["vendor_id"]) for v in insufficient)
            + f"는 가격 표본이 {MIN_RATIO_SAMPLES}건 미만이라 순위에서 뺐어요"
        )

    return {
        "industry": chosen_industry,
        "as_of": today_iso,
        "filters": {
            "region": region,
            "district": district,
            "neighborhood": neighborhood,
            "vendor_ids": ids or None,
        },
        "criteria": CRITERIA,
        "count": len(vendors),
        "vendors": vendors,
        "summary": {
            "comparable_count": len(rankable),
            "cheapest": cheapest,
            "cheapest_per_session": cheapest_per_session,
            "most_samples": most_samples,
            "most_listings": most_listings,
            "highlights": highlights,
        },
        "note": NOTE,
    }


__all__ = ["CRITERIA", "MAX_COMPARE_VENDORS", "NOTE", "compare_vendors"]
