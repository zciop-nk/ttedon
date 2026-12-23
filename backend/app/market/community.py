"""시세·업체 탐색·제휴 표시·가격 알림 (F07 · B14 · B09 · B17) — 세션 저장소 격리.

기존 ``app.market.service`` (매물 등록·매칭·시세 집계) 위에 다음을 더한다.

- **공개 가격 표본** (F07-02): 출처(source)와 기준일(observed_on)이 반드시 있어야 저장한다.
  출처가 없으면 422 ``source_required``. 공개 표본·검증된 제보는 시세 집계에 함께 들어간다.
- **사용자 제보 가격** (F07-07): 출처(필수)·증빙 여부로 검증 상태를 붙인다. 같은 제보를 다시 보내면
  409 ``duplicate_report``, 기존 검증 표본 중앙값에서 ±50%를 넘는 값은 ``flagged``(허위 의심)로
  집계에서 뺀다.
- **시세 댓글** (B09): 자유 문구는 공개 마스킹 뒤 개인정보 패턴이 남으면
  저장하지 않는다(fail-closed).
- **목표가 알림** (F07-05): 목표가에 도달할 때만 알림 1건. notification_id 가 결정형이라 중복 0건.
  목표가에 닿지 않으면 알림을 만들지 않는다.
- **업체 마스터** (F07-01): 한 구(district) 안의 업종·지역 업체 목록. 사업자번호가 있으면
  사업자 상태 조회기(국세청 키가 없으면 가짜 명부)로 상태를 붙인다(확인 안 되면 ``unknown``).
- **제휴·광고 표시** (B14): 외부 링크가 있는 항목은 제휴 라벨('제휴')이 없으면 등록을 거부한다.
  숨김 항목은 노출 목록에서 빠지고, 정렬은 제휴 여부와 무관하게 가격 오름차순이다.
- **가격 조사 PDF** (F07-08): 표본·출처·기준일을 담은 A4 PDF를 만든다.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.p0b import ocr_guard
from app.v15.common import as_date, now_kst

from .registry import PARTNER_EVENT, PARTNER_OFFER
from .service import (
    LISTING,
    STATUS_ACTIVE,
    MarketError,
    _median_int,
    _norm,
    _price_per_day,
    _price_per_month,
    _price_per_session,
)

PRICE_SAMPLE = "market_price_sample"
PRICE_REPORT = "market_price_report"
PRICE_COMMENT = "market_price_comment"
PRICE_ALERT = "market_price_alert"
VENDOR = "market_vendor"
PARTNER_EVENT_TYPES = ("click", "booking")
PARTNER_EVENT_LABEL = {"click": "제휴 링크 클릭", "booking": "제휴 예약 기록"}

PRICE_ALERT_CODE = "MARKET_PRICE_ALERT"
AFFILIATE_LABEL = "제휴"
MIN_RATIO_SAMPLES = 3
OUTLIER_RATIO = Decimal("0.50")

REPORT_VERIFIED = "verified"
REPORT_PENDING = "pending_review"
REPORT_FLAGGED = "flagged"
EVIDENCE_STRONG = ("receipt", "screenshot", "contract", "visit")


# ---------------------------------------------------------------- 공통 도우미


def _iso(dt=None) -> str:
    return (dt or now_kst()).isoformat()


def mask_or_fail(text: str | None, *, label: str, max_len: int = 1000) -> str | None:
    """공개 마스킹 뒤 개인정보 패턴이 남으면 저장하지 않는다(fail-closed)."""
    if text is None:
        return None
    from app.check.service import mask_public_text
    from app.p0b import ocr_guard

    masked = mask_public_text(str(text))[:max_len]
    if ocr_guard.scan_pii(masked):
        raise MarketError(
            422,
            "masking_failed",
            f"{label}의 개인정보 마스킹을 확인하지 못해 저장하지 않았어요",
        )
    return masked


def _match_filters(
    row: dict[str, Any],
    *,
    industry: str | None,
    region: str | None,
    district: str | None,
    neighborhood: str | None,
) -> bool:
    if industry is not None and _norm(row.get("industry")) != _norm(industry):
        return False
    if region is not None and _norm(region) not in _norm(row.get("region")):
        return False
    if district is not None and _norm(row.get("district")) != _norm(district):
        return False
    if neighborhood is not None and _norm(row.get("neighborhood")) != _norm(neighborhood):
        return False
    return True


def _date_ok(value: date | None, as_of: date) -> bool:
    return value is not None and value <= as_of


# ---------------------------------------------------------------- 공개 가격 표본 (F07-02)


class PriceSampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(default=None, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    business_name: str | None = Field(default=None, max_length=80)
    price: int = Field(ge=0, le=100_000_000)
    remaining_sessions: int | None = Field(default=None, ge=0, le=10_000)
    # 기간제 이용권의 이용 기간(일). 있으면 하루 단가를 계산한다 (F07-04)
    duration_days: int | None = Field(default=None, ge=1, le=3650)
    observed_on: date
    source: str | None = Field(default=None, max_length=120)
    source_url: str | None = Field(default=None, max_length=300)
    is_public: bool = True


def create_price_sample(
    store, payload: dict[str, Any], *, as_of: date | None = None
) -> dict[str, Any]:
    try:
        body = PriceSampleIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_price_sample", f"가격 표본이 올바르지 않아요: {e}") from e
    today = as_date(as_of) or now_kst().date()
    source = (body.source or "").strip()
    if not source:
        raise MarketError(422, "source_required", "공개 가격 표본은 출처(source)가 있어야 해요")
    if body.observed_on > today:
        raise MarketError(422, "invalid_observed_on", "기준일(observed_on)은 오늘 이후일 수 없어요")
    if body.source_url:
        url = body.source_url.strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            raise MarketError(422, "invalid_source_url", "출처 주소는 http(s)로 시작해야 해요")
    sid = new_id("psm")
    now = now_kst()
    row = {
        "sample_id": sid,
        "kind": "public_price_sample",
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "business_name": (body.business_name or "").strip() or None,
        "price": int(body.price),
        "remaining_sessions": body.remaining_sessions,
        "duration_days": body.duration_days,
        "observed_on": body.observed_on.isoformat(),
        "source": mask_or_fail(source, label="출처", max_len=120),
        "source_url": (body.source_url or "").strip() or None,
        "is_public": bool(body.is_public),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(PRICE_SAMPLE, sid, row)
    out = _sample_view(row)
    out["alerts"] = evaluate_price_alerts(store, as_of=today)
    return out


def _sample_view(row: dict[str, Any]) -> dict[str, Any]:
    per = _price_per_session(row.get("price"), row.get("remaining_sessions"))
    per_day = _price_per_day(row.get("price"), row.get("duration_days"))
    return {
        "sample_id": row["sample_id"],
        "kind": "public_price_sample",
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "business_name": row.get("business_name"),
        "price": row.get("price"),
        "asking_price": row.get("price"),
        "remaining_sessions": row.get("remaining_sessions"),
        "duration_days": row.get("duration_days"),
        "price_per_session": per,
        "price_per_day": per_day,
        "price_per_month": _price_per_month(row.get("price"), row.get("duration_days")),
        "observed_on": row.get("observed_on"),
        "basis_date": row.get("observed_on"),
        "source": row.get("source"),
        "source_url": row.get("source_url"),
        "is_public": bool(row.get("is_public", True)),
        "created_at": row.get("created_at"),
    }


def list_price_samples(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
) -> dict[str, Any]:
    rows = [
        body
        for _i, _v, body in store.list_docs(PRICE_SAMPLE)
        if _match_filters(
            body, industry=industry, region=region, district=district, neighborhood=neighborhood
        )
    ]
    rows.sort(
        key=lambda r: (str(r.get("observed_on") or ""), str(r.get("sample_id"))), reverse=True
    )
    items = [_sample_view(r) for r in rows]
    return {
        "count": len(items),
        "items": items,
        "requires": ["source", "observed_on"],
        "note": "출처와 기준일이 있는 공개 가격 표본만 보여 줘요",
    }


# ---------------------------------------------------------------- 사용자 제보 가격 (F07-07)


class PriceReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(default=None, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    business_name: str | None = Field(default=None, max_length=80)
    price: int = Field(ge=0, le=100_000_000)
    remaining_sessions: int | None = Field(default=None, ge=0, le=10_000)
    duration_days: int | None = Field(default=None, ge=1, le=3650)
    observed_on: date | None = None
    source: str | None = Field(default=None, max_length=120)
    evidence: str | None = Field(default=None, max_length=30)
    memo: str | None = Field(default=None, max_length=500)


def _verified_samples(store) -> list[dict[str, Any]]:
    """시세 outlier 판정에 쓰는 기존 검증 표본(공개 표본 + 검증된 제보 + 활성 매물)."""
    rows: list[dict[str, Any]] = []
    for _i, _v, b in store.list_docs(PRICE_SAMPLE):
        if b.get("is_public", True) and b.get("price") is not None:
            rows.append(b)
    for _i, _v, b in store.list_docs(PRICE_REPORT):
        if b.get("verification_status") == REPORT_VERIFIED and b.get("price") is not None:
            rows.append(b)
    return rows


def _is_outlier(store, row: dict[str, Any]) -> bool:
    peers = [
        int(b["price"])
        for b in _verified_samples(store)
        if _norm(b.get("industry")) == _norm(row.get("industry"))
        and _norm(b.get("region")) == _norm(row.get("region"))
    ]
    if len(peers) < MIN_RATIO_SAMPLES:
        return False
    median = _median_int(peers)
    if median <= 0:
        return False
    diff = abs(Decimal(int(row["price"])) - Decimal(median))
    return diff / Decimal(median) > OUTLIER_RATIO


def create_price_report(
    store, payload: dict[str, Any], *, as_of: date | None = None
) -> dict[str, Any]:
    try:
        body = PriceReportIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_price_report", f"제보 가격이 올바르지 않아요: {e}") from e
    today = as_date(as_of) or now_kst().date()
    source = (body.source or "").strip()
    if not source:
        raise MarketError(422, "source_required", "제보 가격은 출처(source)가 있어야 해요")
    observed_on = body.observed_on or today
    if observed_on > today:
        raise MarketError(422, "invalid_observed_on", "확인일은 오늘 이후일 수 없어요")
    business_name = (body.business_name or "").strip() or None
    for _i, _v, existing in store.list_docs(PRICE_REPORT):
        if (
            _norm(existing.get("industry")) == _norm(body.industry)
            and _norm(existing.get("region")) == _norm(body.region)
            and _norm(existing.get("business_name")) == _norm(business_name)
            and int(existing.get("price") or -1) == int(body.price)
            and existing.get("observed_on") == observed_on.isoformat()
        ):
            raise MarketError(
                409,
                "duplicate_report",
                f"같은 업체·같은 가격을 같은 날 이미 제보했어요"
                f"(report_id={existing.get('report_id')})",
            )
    evidence = (body.evidence or "").strip().lower() or None
    rid = new_id("prp")
    now = now_kst()
    row = {
        "report_id": rid,
        "kind": "price_report",
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "business_name": business_name,
        "price": int(body.price),
        "remaining_sessions": body.remaining_sessions,
        "duration_days": body.duration_days,
        "observed_on": observed_on.isoformat(),
        "source": mask_or_fail(source, label="출처", max_len=120),
        "evidence": evidence,
        "memo": mask_or_fail(body.memo, label="메모", max_len=500),
        "verification_status": REPORT_VERIFIED if evidence in EVIDENCE_STRONG else REPORT_PENDING,
        "verification_reason": (
            "증빙 첨부로 검증됨" if evidence in EVIDENCE_STRONG else "증빙 없음 — 확인 대기"
        ),
        "flagged": False,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    if _is_outlier(store, row):
        row["verification_status"] = REPORT_FLAGGED
        row["verification_reason"] = "기존 표본 중앙값과 50% 넘게 달라 허위 의심"
        row["flagged"] = True
    with store.lock:
        store.put_doc(PRICE_REPORT, rid, row)
    out = _report_view(row)
    out["alerts"] = evaluate_price_alerts(store, as_of=today)
    return out


def _report_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_id": row["report_id"],
        "kind": "price_report",
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "business_name": row.get("business_name"),
        "price": row.get("price"),
        "asking_price": row.get("price"),
        "remaining_sessions": row.get("remaining_sessions"),
        "duration_days": row.get("duration_days"),
        "price_per_session": _price_per_session(row.get("price"), row.get("remaining_sessions")),
        "price_per_day": _price_per_day(row.get("price"), row.get("duration_days")),
        "observed_on": row.get("observed_on"),
        "basis_date": row.get("observed_on"),
        "source": row.get("source"),
        "evidence": row.get("evidence"),
        "memo": row.get("memo"),
        "verification_status": row.get("verification_status"),
        "verification_reason": row.get("verification_reason"),
        "verified": row.get("verification_status") == REPORT_VERIFIED,
        "flagged": bool(row.get("flagged")),
        "included_in_stats": row.get("verification_status") == REPORT_VERIFIED,
        "created_at": row.get("created_at"),
    }


def list_price_reports(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    rows = [
        b
        for _i, _v, b in store.list_docs(PRICE_REPORT)
        if _match_filters(
            b, industry=industry, region=region, district=district, neighborhood=neighborhood
        )
        and (status is None or b.get("verification_status") == status)
    ]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    items = [_report_view(r) for r in rows]
    return {
        "count": len(items),
        "items": items,
        "verification": {
            "verified": "증빙(영수증·캡처 등) 첨부 — 시세 집계 포함",
            "pending_review": "증빙 없음 — 확인 대기, 집계 미포함",
            "flagged": "기존 표본 대비 ±50% 초과 — 허위 의심, 집계 제외",
        },
    }


# ---------------------------------------------------------------- 시세 댓글 (B09)


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=500)
    author_label: str | None = Field(default=None, max_length=30)


def add_price_comment(
    store, sample_id: str, payload: dict[str, Any], *, kind: str = "sample"
) -> dict[str, Any]:
    try:
        body = CommentIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_comment", f"댓글이 올바르지 않아요: {e}") from e
    collection = PRICE_SAMPLE if kind == "sample" else PRICE_REPORT
    key_name = "sample_id" if kind == "sample" else "report_id"
    target = None
    for _i, _v, row in store.list_docs(collection):
        if row.get(key_name) == sample_id:
            target = row
            break
    if target is None:
        raise MarketError(404, "price_sample_not_found", "가격 표본을 찾을 수 없어요")
    masked = mask_or_fail(body.body.strip(), label="댓글", max_len=500)
    if not masked:
        raise MarketError(422, "empty_comment", "댓글 내용이 비어 있어요")
    cid = new_id("pcm")
    now = now_kst()
    row = {
        "comment_id": cid,
        "kind": "price_comment",
        "target_type": kind,
        "target_id": sample_id,
        "body": masked,
        "masked": True,
        "author_label": mask_or_fail(body.author_label, label="작성자", max_len=30),
        "created_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(PRICE_COMMENT, cid, row)
    return {
        "comment_id": cid,
        "target_type": kind,
        "target_id": sample_id,
        "body": masked,
        "masked": True,
        "created_at": row["created_at"],
    }


def list_price_comments(store, sample_id: str, *, kind: str = "sample") -> dict[str, Any]:
    rows = [
        b
        for _i, _v, b in store.list_docs(PRICE_COMMENT)
        if b.get("target_id") == sample_id and b.get("target_type") == kind
    ]
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    items = [
        {
            "comment_id": r["comment_id"],
            "body": r.get("body"),
            "masked": True,
            "created_at": r.get("created_at"),
        }
        for r in rows
    ]
    return {"target_id": sample_id, "count": len(items), "items": items}


# ---------------------------------------------------------------- 목표가 알림 (F07-05)


class PriceAlertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(default=None, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    target_price: int = Field(gt=0, le=100_000_000)
    direction: str = Field(default="below", pattern="^(below|above)$")
    unit: str = Field(default="asking_price", pattern="^(asking_price|price_per_session)$")


def _alert_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "alert_id": row["alert_id"],
        "kind": "price_alert",
        "status": row.get("status"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "target_price": row.get("target_price"),
        "direction": row.get("direction"),
        "unit": row.get("unit"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "last_checked_at": row.get("last_checked_at"),
        "last_observed_price": row.get("last_observed_price"),
        "triggered_at": row.get("triggered_at"),
        "triggered_price": row.get("triggered_price"),
        "sample_count": row.get("sample_count"),
        "notification_id": row.get("notification_id"),
    }


def _alert_fingerprint(row: dict[str, Any]) -> tuple:
    return (
        _norm(row.get("industry")),
        _norm(row.get("region")),
        _norm(row.get("district")),
        _norm(row.get("neighborhood")),
        int(row.get("target_price") or 0),
        row.get("direction"),
        row.get("unit"),
    )


def create_price_alert(
    store, payload: dict[str, Any], *, as_of: date | None = None
) -> dict[str, Any]:
    try:
        body = PriceAlertIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(
            422, "invalid_price_alert", f"가격 알림 설정이 올바르지 않아요: {e}"
        ) from e
    row = {
        "alert_id": new_id("pal"),
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "target_price": int(body.target_price),
        "direction": body.direction,
        "unit": body.unit,
    }
    with store.lock:
        for _i, _v, existing in store.list_docs(PRICE_ALERT):
            if existing.get("status") == "watching" and _alert_fingerprint(
                existing
            ) == _alert_fingerprint(row):
                view = _alert_view(existing)
                view["created"] = False
                view["deduplicated"] = True
                return view
        now = now_kst()
        row.update(
            status="watching",
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
            last_checked_at=None,
            last_observed_price=None,
            triggered_at=None,
            triggered_price=None,
            notification_id=None,
        )
        store.put_doc(PRICE_ALERT, row["alert_id"], row)
    out = _alert_view(row)
    out["created"] = True
    out["evaluation"] = evaluate_price_alerts(store, as_of=as_of)
    return out


def list_price_alerts(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(PRICE_ALERT)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_alert_view(r) for r in rows]}


def delete_price_alert(store, alert_id: str) -> dict[str, Any]:
    with store.lock:
        cur = store.get_doc(PRICE_ALERT, alert_id)
        if cur is None:
            # alert_id 필드로도 찾는다
            for doc_id, _v, body in store.list_docs(PRICE_ALERT):
                if body.get("alert_id") == alert_id:
                    alert_id = doc_id
                    cur = (0, body)
                    break
        if cur is None:
            raise MarketError(404, "price_alert_not_found", "가격 알림을 찾을 수 없어요")
        deleted = store.delete_doc(PRICE_ALERT, alert_id)
    return {"alert_id": alert_id, "deleted": bool(deleted)}


def _observed_price(store, alert: dict[str, Any], *, as_of: date) -> tuple[int | None, int]:
    """알림 조건의 현재 관측값(중앙값)과 표본 수. 표본 0건이면 (None, 0)."""
    from .service import prices

    result = prices(
        store,
        industry=alert.get("industry"),
        region=alert.get("region"),
        district=alert.get("district"),
        neighborhood=alert.get("neighborhood"),
        as_of=as_of,
    )
    groups = result.get("groups") or []
    if not groups:
        return None, 0
    values: list[int] = []
    for g in groups:
        stats = (
            g.get("asking_price")
            if alert.get("unit") == "asking_price"
            else g.get("price_per_session")
        )
        n = int((stats or {}).get("sample_count") or 0)
        median = (stats or {}).get("median")
        if n <= 0 or median is None:
            continue
        values.append(int(median))
        # 표본 가중은 하지 않고 그룹 중앙값의 중앙값을 관측값으로 쓴다(그룹 1개면 그 중앙값)
    if not values:
        return None, 0
    observed = _median_int(values)
    return observed, sum(int(g.get("sample_count") or 0) for g in groups)


def evaluate_price_alerts(store, *, as_of: date | None = None) -> dict[str, Any]:
    """목표가에 도달한 알림에만 알림 1건을 만든다(결정형 ID로 중복 0건)."""
    from app.notifications import store as nstore

    today = as_date(as_of) or now_kst().date()
    created = 0
    already = 0
    reached_ids: list[str] = []
    watching = 0
    with store.lock:
        rows = [b for _i, _v, b in store.list_docs(PRICE_ALERT)]
        for row in rows:
            if row.get("status") in ("triggered", "cancelled"):
                continue
            observed, sample_count = _observed_price(store, row, as_of=today)
            now_iso = now_kst().isoformat()
            row["last_checked_at"] = now_iso
            row["last_observed_price"] = observed
            row["sample_count"] = sample_count
            target = int(row.get("target_price") or 0)
            if observed is None:
                row["status"] = "watching"
                row["updated_at"] = now_iso
                store.put_doc(PRICE_ALERT, row["alert_id"], row)
                watching += 1
                continue
            reached = observed <= target if row.get("direction") == "below" else observed >= target
            if not reached:
                row["status"] = "watching"
                row["updated_at"] = now_iso
                store.put_doc(PRICE_ALERT, row["alert_id"], row)
                watching += 1
                continue
            nid = f"ntf-market-price-alert-{row['alert_id']}"
            record = {
                "notification_id": nid,
                "code": PRICE_ALERT_CODE,
                "kind": "info",
                "title": "목표 가격에 도달했어요",
                "body": (
                    f"{row.get('industry')} · {row.get('region')} 시세가 목표가 "
                    f"{target:,}원에 도달했어요(관측 {observed:,}원, 표본 {sample_count}건)."
                ),
                "target": {
                    "type": "market_price_alert",
                    "alert_id": row["alert_id"],
                },
                "created_at": now_iso,
                "meta": {
                    "idempotency_key": nid,
                    "target_price": target,
                    "observed_price": observed,
                    "sample_count": sample_count,
                    "unit": row.get("unit"),
                },
            }
            if nstore.put_notification(store, record):
                created += 1
            else:
                already += 1
            row["status"] = "triggered"
            row["triggered_at"] = now_iso
            row["triggered_price"] = observed
            row["notification_id"] = nid
            row["updated_at"] = now_iso
            store.put_doc(PRICE_ALERT, row["alert_id"], row)
            reached_ids.append(row["alert_id"])
    return {
        "checked_at": now_kst().isoformat(),
        "evaluated": len(rows),
        "watching": watching,
        "reached_count": len(reached_ids),
        "reached_alert_ids": reached_ids,
        "notifications_created": created,
        "notifications_existing": already,
        "note": "목표 가격에 도달한 알림에만 1회 알림을 보내요(중복 0건)",
    }


# ---------------------------------------------------------------- 업체 마스터 (F07-01)


class VendorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    branch: str | None = Field(default=None, max_length=80)
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str = Field(min_length=1, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    business_number: str | None = Field(
        default=None,
        max_length=20,
        validation_alias=AliasChoices("business_number", "biz_reg_no"),
    )
    address: str | None = Field(default=None, max_length=200)


BIZ_STATUS_LABEL = {
    "active": "계속사업자(정상)",
    "suspended": "휴업",
    "closed": "폐업",
    "unregistered": "미등록 번호",
    "unknown": "미확인",
}


def _vendor_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "vendor_id": row["vendor_id"],
        "name": row.get("name"),
        "branch": row.get("branch"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "address": row.get("address"),
        "business_status": row.get("business_status", "unknown"),
        "business_status_label": BIZ_STATUS_LABEL.get(
            str(row.get("business_status") or "unknown"), "미확인"
        ),
        "business_status_source": row.get("business_status_source"),
        "business_status_checked": bool(row.get("business_status_checked")),
        "business_number_masked": row.get("business_number_masked"),
        "created_at": row.get("created_at"),
    }


def register_vendor(
    store,
    payload: dict[str, Any],
    *,
    status_provider: Any = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    try:
        body = VendorIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_vendor", f"업체 정보가 올바르지 않아요: {e}") from e
    business_status = "unknown"
    source = None
    checked = False
    masked_no = None
    if body.business_number:
        from app.bizstatus.lookup import BizStatus, normalize

        try:
            digits = normalize(body.business_number)
        except ValueError as e:
            raise MarketError(422, "invalid_business_number", "사업자번호는 숫자 10자리예요") from e
        masked_no = f"{digits[:3]}-**-*****"
        provider = status_provider
        if provider is not None:
            lookup = provider.lookup(digits)
            source = getattr(lookup, "source", None) or getattr(provider, "source", None)
            if getattr(lookup, "ok", False) and lookup.status is not None:
                st = lookup.status
                business_status = st.value if isinstance(st, BizStatus) else str(st)
                checked = True
            else:
                business_status = "unknown"
    vid = new_id("ven")
    now = now_kst()
    row = {
        "vendor_id": vid,
        "kind": "vendor",
        "name": body.name.strip(),
        "branch": (body.branch or "").strip() or None,
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": body.district.strip(),
        "neighborhood": (body.neighborhood or "").strip() or None,
        "address": mask_or_fail(body.address, label="주소", max_len=200),
        "business_status": business_status,
        "business_status_source": source,
        "business_status_checked": checked,
        "business_number_masked": masked_no,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(VENDOR, vid, row)
    return _vendor_view(row)


def list_vendors(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    business_status: str | None = None,
) -> dict[str, Any]:
    rows = [
        b
        for _i, _v, b in store.list_docs(VENDOR)
        if _match_filters(
            b, industry=industry, region=region, district=district, neighborhood=neighborhood
        )
        and (business_status is None or b.get("business_status") == business_status)
    ]
    rows.sort(
        key=lambda r: (str(r.get("district") or ""), str(r.get("name") or ""), str(r["vendor_id"]))
    )
    items = [_vendor_view(r) for r in rows]
    return {
        "count": len(items),
        "items": items,
        "filters": {
            "industry": industry,
            "region": region,
            "district": district,
            "neighborhood": neighborhood,
            "business_status": business_status,
        },
        "scope_note": "업체 마스터는 동네(구) 단위로 등록·조회해요",
    }


# ---------------------------------------------------------------- 제휴·광고 표시 (B14)


class PartnerOfferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor_name: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=120)
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(default=None, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    price: int = Field(ge=0, le=100_000_000)
    link: str | None = Field(default=None, max_length=400)
    affiliate: bool = True
    label: str | None = Field(default=None, max_length=20)
    hidden: bool = False


def create_partner_offer(store, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = PartnerOfferIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_partner_offer", f"제휴 항목이 올바르지 않아요: {e}") from e
    if body.link:
        link = body.link.strip()
        if not (link.startswith("http://") or link.startswith("https://")):
            raise MarketError(422, "invalid_link", "제휴 링크는 http(s)로 시작해야 해요")
        # B14: 제휴 라벨이 없는 링크는 노출·등록하지 않는다
        if not body.affiliate or (body.label is not None and AFFILIATE_LABEL not in body.label):
            raise MarketError(
                422,
                "affiliate_label_required",
                "광고·제휴 링크에는 항상 '제휴' 라벨이 붙어야 해요. "
                "라벨 없는 링크는 등록할 수 없어요",
            )
    oid = new_id("pof")
    now = now_kst()
    row = {
        "offer_id": oid,
        "kind": "partner_offer",
        # B14: 제휴 항목은 공개 목록이다. 등록한 사람(세션)만 숨김 항목을 다시 볼 수 있다
        "owner_id": getattr(store, "me", None),
        "vendor_name": body.vendor_name.strip(),
        "title": body.title.strip(),
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "price": int(body.price),
        "link": (body.link or "").strip() or None,
        "is_affiliate": bool(body.affiliate),
        "affiliate_label": AFFILIATE_LABEL if body.affiliate else None,
        "hidden": bool(body.hidden),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    with store.lock:
        store.put_doc(PARTNER_OFFER, oid, row)
    return _offer_view(row)


def _offer_view(row: dict[str, Any]) -> dict[str, Any]:
    affiliate = bool(row.get("is_affiliate"))
    return {
        "offer_id": row["offer_id"],
        "vendor_name": row.get("vendor_name"),
        "title": row.get("title"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "price": row.get("price"),
        "asking_price": row.get("price"),
        "link": row.get("link"),
        "is_affiliate": affiliate,
        "affiliate": affiliate,
        "affiliate_label": AFFILIATE_LABEL if affiliate else None,
        # 제휴 라벨은 항상 강제로 붙여 내려 준다(숨김 필터는 이 항목을 빼고 내려 준다)
        "label": AFFILIATE_LABEL if affiliate else None,
        "hidden": bool(row.get("hidden")),
        "sort_affected_by_affiliate": False,
        "created_at": row.get("created_at"),
    }


def list_partner_offers(store, *, include_hidden: bool = False) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(PARTNER_OFFER)]
    if not include_hidden:
        rows = [r for r in rows if not r.get("hidden")]
    rows.sort(key=lambda r: (int(r.get("price") or 0), str(r["offer_id"])))
    items = [_offer_view(r) for r in rows]
    return {
        "count": len(items),
        "items": items,
        "label_policy": (
            "제휴 항목에는 항상 '제휴' 라벨을 붙이고, 숨김 표시 항목은 응답에서 제외해요"
        ),
        "disclosure": PARTNER_DISCLOSURE,
        "api_only": False,
    }


PARTNER_DISCLOSURE = (
    "'제휴' 표시가 붙은 항목은 떼돈이 업체로부터 수수료를 받을 수 있는 제휴 링크예요. "
    "가격·조건은 업체 안내가 기준이고, 정렬 순서는 제휴 여부와 상관없이 가격 오름차순이에요"
)


class PartnerEventIn(BaseModel):
    """제휴 클릭·예약 기록 본문(B15). 개인정보는 받지 않는다(방문자 식별자는 임의 문자열)."""

    model_config = ConfigDict(extra="forbid")
    visitor_id: str | None = Field(default=None, max_length=120)
    source: str | None = Field(default=None, max_length=80)
    idempotency_key: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=200)


def _partner_offer(store, offer_id: str) -> dict[str, Any]:
    hit = store.get_doc(PARTNER_OFFER, offer_id)
    if hit is None:
        raise MarketError(404, "partner_offer_not_found", "제휴 항목을 찾을 수 없어요")
    row = dict(hit[1])
    if row.get("hidden") and row.get("owner_id") != getattr(store, "me", None):
        raise MarketError(404, "partner_offer_not_found", "제휴 항목을 찾을 수 없어요")
    return row


def _event_key(*parts: str) -> str:
    import hashlib

    return "pev-" + hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def record_partner_event(
    store,
    offer_id: str,
    event_type: str,
    *,
    visitor_id: str | None = None,
    source: str | None = None,
    idempotency_key: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """B15: 제휴 클릭·예약을 기록한다.

    - 클릭: 같은 방문자·같은 출처·같은 날(KST)은 1건으로 합친다(중복 0).
    - 예약: 같은 방문자·같은 멱등키는 1건으로 합친다. 멱등키가 없으면 매번 다른 건으로 셀다.
    """
    if event_type not in PARTNER_EVENT_TYPES:
        raise MarketError(
            422, "invalid_event_type", "제휴 기록 종류는 click · booking 중 하나여야 해요"
        )
    offer = _partner_offer(store, offer_id)
    moment = now_kst()
    at = moment.isoformat()
    day = moment.date().isoformat()
    visitor = (visitor_id or "").strip()[:120] or "anonymous"
    src = (source or "").strip()[:80] or None
    key = (idempotency_key or "").strip()[:120] or None
    if event_type == "click":
        event_id = _event_key(offer_id, "click", visitor, src or "", day)
    elif key is not None:
        event_id = _event_key(offer_id, "booking", visitor, key)
    else:
        event_id = new_id("pev")
    with store.lock:
        registry = store.registry
        existing = registry.get(PARTNER_EVENT, event_id)
        if existing is not None:
            return {**_event_view(store, existing), "created": False, "duplicate": True}
        doc = {
            "event_id": event_id,
            "offer_id": offer_id,
            "event_type": event_type,
            "event_label": PARTNER_EVENT_LABEL[event_type],
            "vendor_name": offer.get("vendor_name"),
            "title": offer.get("title"),
            "is_affiliate": bool(offer.get("is_affiliate")),
            "affiliate_label": offer.get("affiliate_label"),
            # 계정·내 데이터 삭제 때 이 사람의 기록을 찾아 지우려고 남긴다. 응답에는 넣지 않는다
            "owner_id": getattr(store, "me", None),
            "visitor_id": visitor,
            "source": src,
            "idempotency_key": key,
            "note": ocr_guard.mask_pii((note or "").strip()[:200])[0] or None,
            "at": at,
            "day": day,
        }
        registry.put(PARTNER_EVENT, event_id, doc)
    return {**_event_view(store, doc), "created": True, "duplicate": False}


def _event_view(store, doc: dict[str, Any]) -> dict[str, Any]:
    """기록한 사람에게 돌려주는 모양. 다른 사람이 같은 키로 불러도 메모는 보여 주지 않는다."""
    out = {k: v for k, v in doc.items() if k != "owner_id"}
    if doc.get("owner_id") is None or not store.is_mine(doc):
        out["note"] = None
    return out


def _partner_events_for(registry, offer_id: str | None = None) -> list[dict[str, Any]]:
    rows = [b for _k, b in registry.list(PARTNER_EVENT)]
    if offer_id is not None:
        rows = [r for r in rows if r.get("offer_id") == offer_id]
    rows.sort(key=lambda r: (str(r.get("at") or ""), str(r.get("event_id") or "")))
    return rows


def _stats_view(rows: list[dict[str, Any]]) -> dict[str, Any]:
    clicks = [r for r in rows if r.get("event_type") == "click"]
    bookings = [r for r in rows if r.get("event_type") == "booking"]
    visitors = {str(r.get("visitor_id") or "anonymous") for r in clicks}
    rate = round(len(bookings) / len(clicks), 4) if clicks else None
    return {
        "clicks": len(clicks),
        "unique_click_visitors": len(visitors),
        "bookings": len(bookings),
        "conversion_rate": rate,
        "last_click_at": clicks[-1]["at"] if clicks else None,
        "last_booking_at": bookings[-1]["at"] if bookings else None,
    }


def partner_offer_stats(store, offer_id: str) -> dict[str, Any]:
    """제휴 항목 1건의 클릭·예약 수·전환율. 누구나 보므로 합계만 주고 개별 기록은 넣지 않는다."""
    offer = _partner_offer(store, offer_id)
    rows = _partner_events_for(store.registry, offer_id)
    return {
        "offer_id": offer_id,
        "vendor_name": offer.get("vendor_name"),
        "title": offer.get("title"),
        "is_affiliate": bool(offer.get("is_affiliate")),
        "affiliate_label": offer.get("affiliate_label"),
        **_stats_view(rows),
        "note": "클릭은 같은 방문자·출처·날(하루) 1건, 예약은 같은 방문자·멱등키 1건으로 합쳐요",
    }


def partner_event_summary(registry) -> dict[str, Any]:
    """전체 제휴 클릭·예약 집계(운영 분석용). 항목별·일별 합계를 함께 준다."""
    rows = _partner_events_for(registry)
    by_offer: dict[str, list[dict[str, Any]]] = {}
    by_day: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_offer.setdefault(str(row.get("offer_id") or ""), []).append(row)
        by_day.setdefault(str(row.get("day") or ""), []).append(row)
    offers = [
        {
            "offer_id": oid,
            "vendor_name": (items[0].get("vendor_name") if items else None),
            "title": (items[0].get("title") if items else None),
            **_stats_view(items),
        }
        for oid, items in sorted(by_offer.items())
    ]
    days = [
        {
            "day": day,
            "clicks": len([r for r in items if r.get("event_type") == "click"]),
            "bookings": len([r for r in items if r.get("event_type") == "booking"]),
        }
        for day, items in sorted(by_day.items())
    ]
    return {"event_count": len(rows), "offers": offers, "days": days, **_stats_view(rows)}


def sort_offers(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    include_affiliate: bool = True,
) -> dict[str, Any]:
    """매물(비제휴) + 제휴 항목을 가격 오름차순으로 합쳐 내려 준다.

    정렬 규칙(B14): 가격 오름차순만 쓴다. 제휴 여부는 순위를 바꾸지 않는다.
    제휴 항목은 항상 ``affiliate_label='제휴'``가 붙고, 숨김 항목은 빠진다.
    """
    items: list[dict[str, Any]] = []
    for _i, _v, row in store.list_docs(LISTING):
        if row.get("status") != STATUS_ACTIVE or not row.get("publish_consent"):
            continue
        if not _match_filters(
            row, industry=industry, region=region, district=district, neighborhood=neighborhood
        ):
            continue
        price = row.get("price")
        if price is None:
            continue
        items.append(
            {
                "offer_id": row["listing_id"],
                "source_type": "listing",
                "vendor_name": row.get("business_name") or row.get("branch"),
                "title": f"{row.get('industry')} 양도 {row.get('remaining_sessions') or ''}회",
                "industry": row.get("industry"),
                "region": row.get("region"),
                "district": row.get("district"),
                "neighborhood": row.get("neighborhood"),
                "price": int(price),
                "link": None,
                "is_affiliate": False,
                "affiliate": False,
                "affiliate_label": None,
                "label": None,
                "hidden": False,
            }
        )
    affiliate_count = 0
    if include_affiliate:
        for _i, _v, row in store.list_docs(PARTNER_OFFER):
            if row.get("hidden"):
                continue
            if not _match_filters(
                row, industry=industry, region=region, district=district, neighborhood=neighborhood
            ):
                continue
            view = _offer_view(row)
            view["source_type"] = "partner"
            items.append(view)
            affiliate_count += 1
    items.sort(key=lambda r: (int(r["price"]), str(r["offer_id"])))
    return {
        "count": len(items),
        "items": items,
        "affiliate_count": affiliate_count,
        "sort": "price_asc",
        "sort_rule": (
            "가격 오름차순 — 제휴 여부는 정렬 순위에 영향을 주지 않아요. "
            "제휴 항목에는 항상 '제휴' 라벨이 붙고 숨김 항목은 빠져요"
        ),
        "label_policy": "affiliate_label 필수 · hidden 제외",
    }


# ---------------------------------------------------------------- 시세 비교 (F07-02)


def compare_price(
    store,
    asking_price: int,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """내 가격이 주변 시세와 비교해 어디쯤인지. 표본 3건 미만이면 비율·순위 단정 금지."""
    from .service import prices

    today = as_date(as_of) or now_kst().date()
    result = prices(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        as_of=today,
    )
    groups = result.get("groups") or []
    values: list[int] = []
    for g in groups:
        stats = g.get("asking_price") or {}
        n = int(stats.get("sample_count") or 0)
        if n and stats.get("median") is not None:
            values.append(int(stats["median"]))
    sample_count = int(result.get("sample_count") or 0)
    if not values:
        return {
            "status": "insufficient_data",
            "asking_price": asking_price,
            "sample_count": sample_count,
            "median": None,
            "position": None,
            "ratio_permitted": False,
            "ratio_suppressed": True,
            "note": "비교할 표본이 없어 시세를 지어내지 않아요",
            "as_of": today.isoformat(),
        }
    median = _median_int(values)
    diff = Decimal(asking_price) - Decimal(median)
    ratio_pct = (
        (diff / Decimal(median) * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if median > 0
        else Decimal(0)
    )
    permitted = sample_count >= MIN_RATIO_SAMPLES
    if not permitted:
        return {
            "status": "sample_too_small",
            "asking_price": asking_price,
            "sample_count": sample_count,
            "median": median,
            "position": None,
            "diff_from_median_pct": None,
            "ratio": None,
            "ratio_permitted": False,
            "ratio_suppressed": True,
            "note": (
                f"표본이 {sample_count}건뿐이라 중앙값만 참고로 보여 주고 "
                f"비율·순위는 단정하지 않아요(표본 {MIN_RATIO_SAMPLES}건 이상부터)"
            ),
            "as_of": today.isoformat(),
        }
    position = "below_median" if diff < 0 else ("above_median" if diff > 0 else "at_median")
    return {
        "status": "ok",
        "asking_price": asking_price,
        "sample_count": sample_count,
        "median": median,
        "position": position,
        "diff_from_median": int(diff),
        "diff_from_median_pct": float(ratio_pct),
        "ratio": float(ratio_pct),
        "ratio_permitted": True,
        "ratio_suppressed": False,
        "note": "같은 업종·지역 표본의 중앙값과 비교한 참고 수치예요",
        "as_of": today.isoformat(),
    }


# ---------------------------------------------------------------- 기존 prices() 집계 보강


def extra_price_rows(
    store,
    *,
    industry: str | None,
    region: str | None,
    district: str | None,
    neighborhood: str | None,
    as_of_d: date,
) -> list[tuple[tuple[str, str], dict[str, Any]]]:
    """공개 표본 + 검증된 제보를 시세 집계용 행으로 돌려준다(service.prices가 합산)."""
    out: list[tuple[tuple[str, str], dict[str, Any]]] = []
    samples: list[dict[str, Any]] = []
    for _i, _v, b in store.list_docs(PRICE_SAMPLE):
        if not b.get("is_public", True):
            continue
        samples.append(b)
    for _i, _v, b in store.list_docs(PRICE_REPORT):
        if b.get("verification_status") == REPORT_VERIFIED:
            samples.append(b)
    for b in samples:
        if not _match_filters(
            b, industry=industry, region=region, district=district, neighborhood=neighborhood
        ):
            continue
        price = b.get("price")
        if price is None:
            continue
        exp = as_date(b.get("observed_on"))
        if exp is not None and exp > as_of_d:
            continue
        per = _price_per_session(int(price), b.get("remaining_sessions"))
        duration_days = b.get("duration_days")
        per_day = _price_per_day(int(price), int(duration_days) if duration_days else None)
        key = (str(b.get("region") or ""), str(b.get("industry") or ""))
        out.append(
            (
                key,
                {
                    "asking_price": int(price),
                    "original_price": None,
                    "actual_price": None,
                    "per_session": per,
                    "per_day": per_day,
                    "per_month": _price_per_month(
                        int(price), int(duration_days) if duration_days else None
                    ),
                    "source": b.get("source"),
                    "observed_on": b.get("observed_on"),
                    "origin": "price_sample" if "sample_id" in b else "price_report",
                },
            )
        )
    return out


# ---------------------------------------------------------------- 하루 단가·단위 가격 비교 (F07-04)


def _unit_price_values(
    store,
    *,
    industry: str | None,
    region: str | None,
    district: str | None,
    neighborhood: str | None,
    today: date,
) -> tuple[list[int], list[int]]:
    """같은 업종·지역의 공개 매물 + 공개 가격 표본에서 하루 단가·회당 단가를 모은다."""
    per_day: list[int] = []
    per_session: list[int] = []
    for _i, _v, row in store.list_docs(LISTING):
        if row.get("status") != STATUS_ACTIVE or not row.get("publish_consent"):
            continue
        if not _match_filters(
            row, industry=industry, region=region, district=district, neighborhood=neighborhood
        ):
            continue
        price = row.get("price")
        if price is None:
            continue
        expires_on = as_date(row.get("expires_on"))
        days_left = (expires_on - today).days if expires_on else None
        d = _price_per_day(int(price), days_left)
        s = _price_per_session(int(price), row.get("remaining_sessions"))
        if d is not None:
            per_day.append(d)
        if s is not None:
            per_session.append(s)
    for _key, extra in extra_price_rows(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        as_of_d=today,
    ):
        if extra.get("per_day") is not None:
            per_day.append(int(extra["per_day"]))
        if extra.get("per_session") is not None:
            per_session.append(int(extra["per_session"]))
    return per_day, per_session


def _unit_compare(own: int | None, values: list[int]) -> dict[str, Any]:
    """내 단가를 주변 표본 중앙값과 비교. 표본 3건 미만이면 비율·순위를 단정하지 않는다."""
    if own is None:
        return {"own": None, "status": "not_computed", "market_median": None, "sample_count": 0}
    if not values:
        return {
            "own": own,
            "status": "insufficient_data",
            "market_median": None,
            "sample_count": 0,
            "note": "비교할 표본이 없어 시세를 지어내지 않아요",
        }
    median = _median_int(values)
    diff = own - median
    base = {
        "own": own,
        "market_median": median,
        "market_min": min(values),
        "market_max": max(values),
        "sample_count": len(values),
        "diff_from_median": diff,
    }
    if len(values) < MIN_RATIO_SAMPLES:
        return {
            **base,
            "status": "sample_too_small",
            "position": None,
            "diff_from_median_pct": None,
            "ratio_permitted": False,
            "note": (
                f"표본이 {len(values)}건뿐이라 중앙값만 참고로 보여 주고 "
                f"비율·순위는 단정하지 않아요(표본 {MIN_RATIO_SAMPLES}건 이상부터)"
            ),
        }
    ratio_pct = (
        (Decimal(diff) / Decimal(median) * Decimal(100)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        if median > 0
        else Decimal(0)
    )
    position = "below_median" if diff < 0 else ("above_median" if diff > 0 else "at_median")
    return {
        **base,
        "status": "ok",
        "position": position,
        "diff_from_median_pct": float(ratio_pct),
        "ratio_permitted": True,
        "note": "같은 업종·지역 표본의 중앙값과 비교한 참고 수치예요",
    }


def unit_price(
    store,
    price: int,
    *,
    expires_on: date | None = None,
    duration_days: int | None = None,
    remaining_sessions: int | None = None,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """기간제·횟수제 이용권의 하루/회당 단가를 계산하고 주변 시세와 비교한다 (F07-04).

    - 남은 일수: expires_on이 있으면 expires_on − as_of, 없으면 duration_days(이용 기간)
    - 하루 단가 = 가격 / 남은 일수, 회당 단가 = 가격 / 남은 횟수, 월당 단가 = 가격 / (일수/30)
    - 표본은 공개 동의된 활성 양도 매물 + 공개 가격 표본 + 검증된 제보만 쓴다
    """
    if price is None or price < 0:
        raise MarketError(422, "invalid_price", "가격은 0원 이상이어야 해요")
    today = as_date(as_of) or now_kst().date()
    days_left: int | None = None
    if expires_on is not None:
        days_left = (expires_on - today).days
        if days_left <= 0:
            raise MarketError(422, "invalid_expires_on", "만료일은 오늘 이후여야 해요")
    elif duration_days is not None:
        if duration_days <= 0:
            raise MarketError(422, "invalid_duration_days", "이용 기간은 1일 이상이어야 해요")
        days_left = int(duration_days)
    if remaining_sessions is not None and remaining_sessions <= 0:
        remaining_sessions = None

    price_per_day = _price_per_day(price, days_left)
    price_per_session = _price_per_session(price, remaining_sessions)
    price_per_month = _price_per_month(price, days_left)
    filters = {
        "industry": industry,
        "region": region,
        "district": district,
        "neighborhood": neighborhood,
    }
    if price_per_day is None and price_per_session is None:
        return {
            "status": "insufficient_input",
            "as_of": today.isoformat(),
            "input": {
                "price": price,
                "expires_on": expires_on.isoformat() if expires_on else None,
                "days_left": days_left,
                "remaining_sessions": remaining_sessions,
                "filters": filters,
            },
            "unit_prices": {
                "price_per_day": None,
                "price_per_session": None,
                "price_per_month": None,
            },
            "market": {"sample_count": 0},
            "comparison": {
                "price_per_day": _unit_compare(None, []),
                "price_per_session": _unit_compare(None, []),
            },
            "note": (
                "하루 단가를 내려면 만료일이나 이용 기간(일)을, "
                "회당 단가를 내려면 남은 횟수를 알려 주세요"
            ),
        }
    market_per_day, market_per_session = _unit_price_values(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        today=today,
    )
    return {
        "status": "ok",
        "as_of": today.isoformat(),
        "input": {
            "price": price,
            "expires_on": expires_on.isoformat() if expires_on else None,
            "days_left": days_left,
            "remaining_sessions": remaining_sessions,
            "filters": filters,
        },
        "unit_prices": {
            "price_per_day": price_per_day,
            "price_per_session": price_per_session,
            "price_per_month": price_per_month,
        },
        "market": {
            "sample_count": max(len(market_per_day), len(market_per_session)),
            "price_per_day": {
                "sample_count": len(market_per_day),
                "median": _median_int(market_per_day) if market_per_day else None,
                "min": min(market_per_day) if market_per_day else None,
                "max": max(market_per_day) if market_per_day else None,
            },
            "price_per_session": {
                "sample_count": len(market_per_session),
                "median": _median_int(market_per_session) if market_per_session else None,
                "min": min(market_per_session) if market_per_session else None,
                "max": max(market_per_session) if market_per_session else None,
            },
        },
        "comparison": {
            "price_per_day": _unit_compare(price_per_day, market_per_day),
            "price_per_session": _unit_compare(price_per_session, market_per_session),
        },
        "calculation_basis": {
            "price_field": "buyer_price",
            "formula_per_day": "price / days_left (만료일 - 기준일, 또는 이용 기간 일수)",
            "formula_per_session": "price / remaining_sessions",
            "formula_per_month": "price / (days_left / 30)",
            "as_of": today.isoformat(),
        },
        "note": (
            "내가 적은 가격을 같은 업종·지역의 공개 표본과 비교한 참고 수치예요. "
            "실제 시세는 지점·잔여 횟수·만료일에 따라 달라요"
        ),
    }


# ---------------------------------------------------------------- 가격 조사 PDF (F07-08)


def build_price_report_document(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    from .service import prices

    today = as_date(as_of) or now_kst().date()
    stats = prices(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        as_of=today,
    )
    samples = list_price_samples(
        store, industry=industry, region=region, district=district, neighborhood=neighborhood
    )["items"]
    reports = [
        r
        for r in list_price_reports(
            store,
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
        )["items"]
        if r.get("verified")
    ]
    sources = sorted(
        {str(s.get("source")) for s in samples if s.get("source")}
        | {str(r.get("source")) for r in reports if r.get("source")}
    )
    dates = sorted(
        {str(s.get("observed_on")) for s in samples if s.get("observed_on")}
        | {str(r.get("observed_on")) for r in reports if r.get("observed_on")}
    )
    return {
        "title": "가격 조사 보고서",
        "as_of": today.isoformat(),
        "generated_at": now_kst().isoformat(),
        "filters": {
            "industry": industry,
            "region": region,
            "district": district,
            "neighborhood": neighborhood,
        },
        "sample_count": int(stats.get("sample_count") or 0),
        "status": stats.get("status"),
        "groups": stats.get("groups") or [],
        "samples": samples,
        "verified_reports": reports,
        "sources": sources,
        "basis_dates": dates,
        "note": stats.get("note") or "표본이 없어 시세를 지어내지 않아요",
        "disclaimer": (
            "이 보고서는 공개 가격 표본과 검증된 제보만 모은 참고 자료예요. "
            "표본이 3건 미만이면 비율·순위를 단정하지 않아요."
        ),
    }


def render_price_report_pdf(doc: dict[str, Any]) -> bytes:
    from app.reports.pdf import (
        CONTENT_W,
        FONT_NAME,
        FOREST,
        INK_MUTE,
        INK_SUB,
        ReportPdf,
        _clean,
        _heading,
        _paragraph,
        _table,
    )

    title = str(doc.get("title") or "가격 조사 보고서")
    pdf = ReportPdf(goal_id=f"price-{doc.get('as_of')}", title=title)
    pdf.add_page()
    pdf.set_font(FONT_NAME, size=19)
    pdf.set_text_color(*FOREST)
    pdf.multi_cell(CONTENT_W, 9.5, _clean(title), align="L", new_x="LMARGIN", new_y="NEXT")
    flt = doc.get("filters") or {}
    filter_text = " · ".join(f"{k}={v}" for k, v in flt.items() if v) or "전체"
    pdf.set_font(FONT_NAME, size=9.2)
    pdf.set_text_color(*INK_SUB)
    pdf.multi_cell(
        CONTENT_W,
        5,
        _clean(
            f"기준일 {doc.get('as_of')} · 조건 {filter_text} · 표본 {doc.get('sample_count', 0)}건"
        ),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)
    _heading(pdf, "요약")
    _table(
        pdf,
        ["항목", "값"],
        [
            ["표본 수", f"{doc.get('sample_count', 0)}건"],
            ["출처", ", ".join(doc.get("sources") or []) or "없음"],
            ["기준일", ", ".join(doc.get("basis_dates") or []) or "없음"],
            ["집계 상태", str(doc.get("status") or "")],
        ],
        [30, 130],
        size=8.4,
    )
    _heading(pdf, "지역·업종별 시세")
    group_rows = []
    for g in doc.get("groups") or []:
        asking = g.get("asking_price") or {}
        per = g.get("price_per_session") or {}
        group_rows.append(
            [
                f"{g.get('region')} · {g.get('industry')}",
                g.get("sample_count"),
                f"{asking.get('median', 0):,}원" if asking.get("median") is not None else "—",
                f"{per.get('median', 0):,}원" if per.get("median") is not None else "—",
                f"{asking.get('min', 0):,}~{asking.get('max', 0):,}원"
                if asking.get("median") is not None
                else "—",
            ]
        )
    _table(
        pdf,
        ["지역·업종", "표본", "희망가 중앙값", "회당 중앙값", "범위"],
        group_rows,
        [58, 16, 30, 28, 38],
        size=8.0,
        empty_text="표본이 없어요",
    )
    _heading(pdf, "가격 표본 (출처·기준일)")
    sample_rows = []
    for s in doc.get("samples") or []:
        sample_rows.append(
            [
                f"{s.get('region')} · {s.get('industry')}",
                s.get("business_name") or "—",
                f"{int(s.get('price') or 0):,}원",
                s.get("observed_on") or "—",
                s.get("source") or "—",
            ]
        )
    for r in doc.get("verified_reports") or []:
        sample_rows.append(
            [
                f"{r.get('region')} · {r.get('industry')}",
                r.get("business_name") or "—",
                f"{int(r.get('price') or 0):,}원",
                r.get("observed_on") or "—",
                f"{r.get('source')} (제보 검증)",
            ]
        )
    _table(
        pdf,
        ["지역·업종", "업체", "가격", "기준일", "출처"],
        sample_rows,
        [40, 28, 24, 22, 56],
        size=7.6,
        empty_text="표본이 없어요",
    )
    _heading(pdf, "안내")
    _paragraph(pdf, str(doc.get("note") or ""), size=8.4, color=INK_SUB, h=5)
    _paragraph(pdf, str(doc.get("disclaimer") or ""), size=7.8, color=INK_MUTE, h=4.8)
    pdf.set_font(FONT_NAME, size=7.4)
    pdf.set_text_color(*INK_MUTE)
    pdf.cell(CONTENT_W, 5, _clean(f"만든 시각 {doc.get('generated_at')}"))
    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")


__all__ = [
    "AFFILIATE_LABEL",
    "PARTNER_DISCLOSURE",
    "PARTNER_EVENT",
    "PARTNER_EVENT_LABEL",
    "PARTNER_EVENT_TYPES",
    "PARTNER_OFFER",
    "PRICE_ALERT",
    "PRICE_ALERT_CODE",
    "PRICE_COMMENT",
    "PRICE_REPORT",
    "PRICE_SAMPLE",
    "VENDOR",
    "add_price_comment",
    "build_price_report_document",
    "compare_price",
    "create_partner_offer",
    "create_price_alert",
    "create_price_report",
    "create_price_sample",
    "delete_price_alert",
    "evaluate_price_alerts",
    "extra_price_rows",
    "list_partner_offers",
    "list_price_alerts",
    "list_price_comments",
    "list_price_reports",
    "list_price_samples",
    "list_vendors",
    "mask_or_fail",
    "partner_event_summary",
    "partner_offer_stats",
    "record_partner_event",
    "register_vendor",
    "render_price_report_pdf",
    "sort_offers",
]
