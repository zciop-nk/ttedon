"""양도·양수 장터(세션 저장소 격리) · 역방향 매칭 · 지역 시세 기반.

- 매물·양수 희망은 모두 세션 저장소 문서로만 저장한다 → 다른 사용자의 세션에서는 보이지 않는다.
- **기본 비공개(draft)**: 등록만으로는 공개·매칭되지 않는다. 명시적 공개 동의(publish) 후
  active가 되고, 매칭은 매물·양수 희망 양쪽 모두 active(동의)일 때만 성립한다.
  동의 전 매칭 정보·개인정보는 내보내지 않는다.
- 매칭은 업종·지역·잔여 횟수·예산·만료일의 결정형 점수(100점)로 계산한다(LLM 없음).
  매칭이 성립하면 양쪽에 알림을 만들되 결정형 idempotency key(알림 ID)로 중복을 막는다.
- 시세는 실제 등록 표본에서만 중앙값·범위를 계산하고, 표본이 0건이면
  숫자를 지어내지 않고 ``status="insufficient_data"``를 반환한다.
  희망가(asking)·정가(original)·실거래가(actual)를 구분하고, 희망가만 단가·통계에 합산한다.
- 회당·월당 단가와 계산 근거(price_basis)를 함께 내려 준다.
- 연락처·정확한 주소 필드는 받지 않으며(스키마 extra=forbid), 설명 문구는 자동 마스킹한다.
  마스킹 검증에 실패하면 등록하지 않는다(fail-closed).
"""

from __future__ import annotations

import copy
import math
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.v15.common import as_date, now_kst

from .registry import LISTING, MATCH_LOG, WANTED

MATCH_NOTIFICATION = "market_match"
MATCH_NOTIFICATION_CODE = "MARKET_MATCH"
STATUS_DRAFT = "draft"
STATUS_ACTIVE = "active"
STATUS_CLOSED = "closed"
STATUSES = (STATUS_DRAFT, STATUS_ACTIVE, STATUS_CLOSED)
STATUS_PATTERN = "^(draft|active|closed)$"

# 내 위치 반경 검색 (F06-03) — 매물 위치는 약 1km 격자(소수 둘째 자리)로 반올림해 저장한다
EARTH_RADIUS_KM = 6371.0088
DEFAULT_RADIUS_KM = 5.0
MAX_RADIUS_KM = 50.0
LOCATION_DECIMALS = 2

# 매칭 정확도 기록 (F06-04)
MATCH_OUTCOMES = ("interested", "not_interested", "deal_agreed")
MIN_ACCURACY_SAMPLE = 5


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
    # 정가(original_price)·희망가(price/asking_price)와 구분되는 실거래가(거래 성사 가격)
    actual_price: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices(
            "actual_price", "actual_transaction_price", "actual_price_krw", "sold_price"
        ),
    )
    expires_on: date | None = None
    transfer_fee: int | None = Field(default=None, ge=0)
    transfer_fee_known: bool = False
    check_id: str | None = Field(default=None, max_length=120)
    share_token: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    status: str = Field(default=STATUS_DRAFT, pattern=STATUS_PATTERN)
    # 명시적 공개 동의 — true일 때만 active(공개·매칭 가능)가 된다
    publish_consent: bool = Field(
        default=False,
        validation_alias=AliasChoices("publish_consent", "consent_to_publish", "consent"),
    )
    consent_to_match: bool = Field(
        default=False,
        validation_alias=AliasChoices("consent_to_match", "match_consent"),
    )
    # 대략 위치(선택). 둘 다 있을 때만 받고 소수 둘째 자리(~1km)로 반올림해 저장한다
    lat: float | None = Field(
        default=None, ge=-90, le=90, validation_alias=AliasChoices("lat", "latitude")
    )
    lng: float | None = Field(
        default=None, ge=-180, le=180, validation_alias=AliasChoices("lng", "longitude")
    )


class MatchFeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    wanted_id: str = Field(min_length=1, max_length=80)
    outcome: Literal["interested", "not_interested", "deal_agreed"]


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
    max_price_per_month: int | None = Field(default=None, ge=0)
    min_days_left: int | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, max_length=1000)
    status: str = Field(default=STATUS_ACTIVE, pattern=STATUS_PATTERN)
    # 양수 희망은 목록에 보이되, 매칭은 명시적 매칭 동의(match_consent) 후에만 성립한다
    match_consent: bool = Field(
        default=False,
        validation_alias=AliasChoices("match_consent", "consent_to_match", "consent"),
    )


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


def _months_left(days_left: int | None) -> Decimal | None:
    """남은 날짜를 30일 = 1개월로 환산한다(계산에는 원래 정밀도를 쓴다). 계산할 수 없으면 None."""
    if days_left is None or days_left <= 0:
        return None
    return Decimal(days_left) / Decimal(30)


def _price_per_month(price: int | None, days_left: int | None) -> int | None:
    """월당 단가 = 희망가 / (남은 일수 / 30). 남은 일수가 없거나 지났으면 None(지어내지 않는다)."""
    months = _months_left(days_left)
    if price is None or months is None or months <= 0:
        return None
    return _rot(Decimal(price) / months)


def _price_per_day(price: int | None, days_left: int | None) -> int | None:
    """하루 단가 = 희망가 / 남은 일수 (F07-04 기간제 이용권). 남은 일수가 없거나 지났으면 None."""
    if price is None or days_left is None or days_left <= 0:
        return None
    return _rot(Decimal(price) / Decimal(days_left))


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 위경도 사이 대원 거리(km). 결정형·외부 호출 없음."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _approx_location(lat: float | None, lng: float | None) -> tuple[float | None, float | None]:
    """위치를 소수 둘째 자리(~1km)로 반올림한다. 한 값만 오면 422(지어내지 않음)."""
    if lat is None and lng is None:
        return None, None
    if lat is None or lng is None:
        raise MarketError(422, "invalid_location", "위치(lat·lng)는 두 값 모두 보내야 해요")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise MarketError(422, "invalid_location", "위도·경도 범위를 확인해 주세요")
    return round(float(lat), LOCATION_DECIMALS), round(float(lng), LOCATION_DECIMALS)


# 마스킹으로 안전하게 가릴 수 없는 연락처 표현(한글 숫자 낱말·메신저 아이디 안내)
_KOREAN_DIGITS = "공영일이삼사오육칠팔구"
_OBFUSCATED_PHONE = re.compile(rf"(?:[{_KOREAN_DIGITS}])(?:[\s\-_.]*[{_KOREAN_DIGITS}]){{6,}}")
_MESSENGER_ID = re.compile(
    r"(?:카\s*톡|카카오톡|텔레그램|인스타(?:그램)?|오픈\s*채팅|위챗)"
    r"[^\n]{0,25}?(?:아이디|ID|id|@|[A-Za-z][A-Za-z0-9_.]{2,})",
)


def has_hidden_contact(text: str) -> bool:
    return bool(_OBFUSCATED_PHONE.search(text) or _MESSENGER_ID.search(text))


def _reject_contact_in_public_fields(row: dict[str, Any]) -> None:
    """다른 사람에게 그대로 보이는 짧은 칸에 개인정보가 있으면 저장하지 않는다(fail-closed)."""
    from app.p0b import ocr_guard

    for key in ("industry", "region", "district", "neighborhood", "business_name", "branch"):
        value = row.get(key)
        if value and (ocr_guard.scan_pii(value) or has_hidden_contact(value)):
            raise MarketError(
                422,
                "pii_not_allowed",
                "업종·지역·시설 이름 칸에는 연락처 같은 개인정보를 적을 수 없어요",
            )


def _mask_description(text: str | None) -> str | None:
    if text is None:
        return None
    if has_hidden_contact(str(text)):
        raise MarketError(
            422,
            "masking_failed",
            "설명의 연락처를 안전하게 가릴 수 없어 등록하지 않았어요. 연락처는 빼 주세요",
        )
    from app.check.service import mask_public_text

    masked = mask_public_text(str(text))[:1000]
    # 마스킹 뒤에도 개인정보 패턴이 남으면 발행하지 않는다 (fail-closed)
    from app.p0b import ocr_guard

    if ocr_guard.scan_pii(masked):
        raise MarketError(
            422,
            "masking_failed",
            "설명 문구의 개인정보 마스킹을 확인하지 못해 등록하지 않았어요",
        )
    return masked


def _check_snapshot(
    *,
    check_id: str | None,
    share_token: str | None,
    check_registry: Any,
    guest_cache: Any = None,
    check_access_token: str | None = None,
) -> dict[str, Any] | None:
    if not check_id and not share_token:
        return None
    if check_registry is None and guest_cache is None:
        raise MarketError(422, "check_not_available", "안심 점검 저장소를 사용할 수 없어요")
    if share_token:
        share = check_registry.get_share(share_token) if check_registry is not None else None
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
    record = check_registry.get_check(str(check_id)) if check_registry is not None else None
    if record is None and guest_cache is not None:
        status, guest_rec = guest_cache.get(str(check_id), check_access_token)
        record = guest_rec if status == "ok" else None
    if record is None:
        raise MarketError(422, "check_not_found", "연결할 안심 점검 기록을 찾을 수 없어요")
    return {
        "attached": True,
        "check_id": check_id,
        "share_token": None,
        "summary": copy.deepcopy(record.get("summary") or {}),
        "masked": True,
    }


def _listing_view(
    row: dict[str, Any], as_of: date, *, mine: bool = True, detail: bool = True
) -> dict[str, Any]:
    expires_on = as_date(row.get("expires_on"))
    days_left = (expires_on - as_of).days if expires_on else None
    per = _price_per_session(row.get("price"), row.get("remaining_sessions"))
    months_left = _months_left(days_left)
    per_month = _price_per_month(row.get("price"), days_left)
    per_day = _price_per_day(row.get("price"), days_left)
    flags: list[dict[str, str]] = []
    if days_left is not None and days_left < 0:
        flags.append({"code": "expired", "label": "유효기간이 지났어요"})
    elif days_left is not None and days_left <= 30:
        flags.append({"code": "expiring_soon", "label": "유효기간 30일 안 남음"})
    if row.get("remaining_sessions") == 0:
        flags.append({"code": "no_remaining", "label": "남은 횟수가 없어요"})
    if not row.get("transfer_fee_known"):
        flags.append({"code": "fee_unknown", "label": "양도 수수료 확인 필요"})
    if row.get("status", STATUS_DRAFT) != STATUS_ACTIVE:
        flags.append({"code": "not_public", "label": "공개 동의 전 비공개"})
    out = {
        "listing_id": row["listing_id"],
        "kind": "listing",
        "is_mine": mine,
        "status": row.get("status") or STATUS_DRAFT,
        "is_public": (row.get("status") == STATUS_ACTIVE) and bool(row.get("publish_consent")),
        "publish_consent": bool(row.get("publish_consent")),
        "consent_given_at": row.get("consent_given_at"),
        "published_at": row.get("published_at"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "approx_lat": row.get("approx_lat"),
        "approx_lng": row.get("approx_lng"),
        "location_precision": "approx_0.01deg" if row.get("approx_lat") is not None else None,
        "business_name": row.get("business_name"),
        "branch": row.get("branch"),
        "remaining_sessions": row.get("remaining_sessions"),
        "total_sessions": row.get("total_sessions"),
        "price": row.get("price"),
        "asking_price": row.get("price"),
        "original_price": row.get("original_price"),
        "actual_price": row.get("actual_price"),
        "price_fields": {
            "asking_price": row.get("price"),
            "original_price": row.get("original_price"),
            "actual_price": row.get("actual_price"),
        },
        "price_per_session": per,
        "price_per_day": per_day,
        "price_per_month": per_month,
        "months_left": float(months_left) if months_left is not None else None,
        "price_basis": {
            "price_field": "asking_price",
            "price_krw": row.get("price"),
            "remaining_sessions": row.get("remaining_sessions"),
            "days_left": days_left,
            "months_left": float(months_left) if months_left is not None else None,
            "formula_per_session": "asking_price / remaining_sessions",
            "formula_per_day": "asking_price / days_left",
            "formula_per_month": "asking_price / (days_left / 30)",
            "as_of": as_of.isoformat(),
        },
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
    if not mine and out["check"]:
        out["check"].pop("check_id", None)  # 점검 원본 번호는 올린 사람만 본다
    if not detail:
        out.pop("description", None)
    return out


def _wanted_view(row: dict[str, Any], *, mine: bool = True) -> dict[str, Any]:
    return {
        "wanted_id": row["wanted_id"],
        "kind": "wanted",
        "is_mine": mine,
        "status": row.get("status") or STATUS_ACTIVE,
        "is_public": row.get("status") == STATUS_ACTIVE,
        "match_consent": bool(row.get("match_consent")),
        "consent_given_at": row.get("consent_given_at"),
        "published_at": row.get("published_at"),
        "industry": row.get("industry"),
        "region": row.get("region"),
        "district": row.get("district"),
        "neighborhood": row.get("neighborhood"),
        "max_budget": row.get("max_budget"),
        "budget": row.get("max_budget"),
        "min_remaining_sessions": row.get("min_remaining_sessions"),
        "max_price_per_session": row.get("max_price_per_session"),
        "max_price_per_month": row.get("max_price_per_month"),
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
    guest_cache: Any = None,
    check_access_token: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    try:
        body = ListingIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_listing", f"매물 정보가 올바르지 않아요: {e}") from e
    now = now_kst()
    lid = new_id("lst")
    approx_lat, approx_lng = _approx_location(body.lat, body.lng)
    consent = bool(body.publish_consent or body.consent_to_match)
    if body.status == STATUS_ACTIVE and not consent:
        raise MarketError(
            422,
            "consent_required",
            "매물을 공개(active)하려면 명시적 공개 동의(publish_consent=true)가 필요해요",
        )
    if body.status == STATUS_CLOSED:
        status = STATUS_CLOSED
    elif consent:
        status = STATUS_ACTIVE
    else:
        status = STATUS_DRAFT
    row = {
        "listing_id": lid,
        "owner_id": store.me,
        "status": status,
        "publish_consent": consent,
        "consent_to_match": bool(body.consent_to_match or consent),
        "consent_given_at": now.isoformat() if consent else None,
        "published_at": now.isoformat() if status == STATUS_ACTIVE else None,
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "approx_lat": approx_lat,
        "approx_lng": approx_lng,
        "business_name": (body.business_name or "").strip() or None,
        "branch": (body.branch or "").strip() or None,
        "remaining_sessions": body.remaining_sessions,
        "total_sessions": body.total_sessions,
        "price": body.price,
        "original_price": body.original_price,
        "actual_price": body.actual_price,
        "expires_on": body.expires_on.isoformat() if body.expires_on else None,
        "transfer_fee": body.transfer_fee,
        "transfer_fee_known": bool(body.transfer_fee_known),
        "description_masked": _mask_description(body.description),
        "check": _check_snapshot(
            check_id=body.check_id,
            share_token=body.share_token,
            check_registry=check_registry,
            guest_cache=guest_cache,
            check_access_token=check_access_token,
        ),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    _reject_contact_in_public_fields(row)
    with store.lock:
        store.put_doc(LISTING, lid, row)
    if status == STATUS_ACTIVE:
        _emit_match_notifications(store, as_of=as_of or now.date())
    view = _listing_view(row, as_of or now.date())
    view["next_step"] = (
        "공개 완료"
        if status == STATUS_ACTIVE
        else "POST /api/market/listings/{id}/publish 동의 후 공개"
    )
    return view


def create_wanted(store, payload: dict[str, Any], *, as_of: date | None = None) -> dict[str, Any]:
    try:
        body = WantedIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_wanted", f"양수 희망 정보가 올바르지 않아요: {e}") from e
    now = now_kst()
    wid = new_id("wnt")
    consent = bool(body.match_consent)
    if body.status == STATUS_CLOSED:
        status = STATUS_CLOSED
    elif body.status == STATUS_DRAFT:
        status = STATUS_DRAFT
    else:
        status = STATUS_ACTIVE
    row = {
        "wanted_id": wid,
        "owner_id": store.me,
        "status": status,
        "match_consent": consent,
        "consent_given_at": now.isoformat() if consent else None,
        "published_at": now.isoformat() if status == STATUS_ACTIVE else None,
        "industry": body.industry.strip(),
        "region": body.region.strip(),
        "district": (body.district or "").strip() or None,
        "neighborhood": (body.neighborhood or "").strip() or None,
        "max_budget": body.max_budget,
        "min_remaining_sessions": body.min_remaining_sessions,
        "max_price_per_session": body.max_price_per_session,
        "max_price_per_month": body.max_price_per_month,
        "min_days_left": body.min_days_left,
        "description_masked": _mask_description(body.description),
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    _reject_contact_in_public_fields(row)
    with store.lock:
        store.put_doc(WANTED, wid, row)
    if status == STATUS_ACTIVE:
        _emit_match_notifications(store, as_of=as_of or now.date())
    view = _wanted_view(row)
    view["next_step"] = (
        "매칭 동의 완료"
        if consent
        else "POST /api/market/wanted/{id}/publish 로 매칭 동의 후 매칭 가능"
    )
    return view


# ---------------------------------------------------------------- 명시적 공개 동의(draft → active)


def _find_doc(store, collection: str, key: str, key_name: str) -> dict[str, Any]:
    for doc_id, _v, body in store.list_docs(collection):
        if body.get(key_name) == key or doc_id == key:
            return dict(body)
    raise MarketError(404, f"{key_name.replace('_id', '')}_not_found", "매물 정보를 찾을 수 없어요")


def _find_mine(store, collection: str, key: str, key_name: str) -> dict[str, Any]:
    row = _find_doc(store, collection, key, key_name)
    if not store.is_mine(row):
        raise MarketError(403, "not_owner", "올린 사람만 바꿀 수 있어요")
    return row


def close_listing(store, listing_id: str) -> dict[str, Any]:
    """공개를 멈춘다(동의 철회). 진행 중인 거래 기록은 당사자에게 남는다. 다시 눌러도 같다."""
    with store.lock:
        row = _find_mine(store, LISTING, listing_id, "listing_id")
        if row.get("status") != STATUS_CLOSED:
            now = _iso()
            row.update(
                status=STATUS_CLOSED,
                publish_consent=False,
                consent_to_match=False,
                closed_reason="owner_closed",
                closed_at=now,
                updated_at=now,
            )
            store.put_doc(LISTING, row["listing_id"], row)
    return _listing_view(row, now_kst().date())


def close_wanted(store, wanted_id: str) -> dict[str, Any]:
    with store.lock:
        row = _find_mine(store, WANTED, wanted_id, "wanted_id")
        if row.get("status") != STATUS_CLOSED:
            row.update(status=STATUS_CLOSED, match_consent=False, updated_at=_iso())
            store.put_doc(WANTED, row["wanted_id"], row)
    return _wanted_view(row)


def publish_listing(
    store, listing_id: str, *, consent: bool, as_of: date | None = None
) -> dict[str, Any]:
    """매물 공개 동의 → active. consent가 명시적 True가 아니면 거부한다."""
    if consent is not True:
        raise MarketError(
            422,
            "consent_required",
            "공개하려면 명시적 동의(consent=true)가 필요해요",
        )
    row = _find_mine(store, LISTING, listing_id, "listing_id")
    if row.get("status") == STATUS_CLOSED:
        raise MarketError(409, "listing_closed", "이미 닫힌 매물은 공개할 수 없어요")
    now = now_kst()
    row["publish_consent"] = True
    row["consent_to_match"] = True
    row["consent_given_at"] = now.isoformat()
    row["status"] = STATUS_ACTIVE
    row["published_at"] = now.isoformat()
    row["updated_at"] = now.isoformat()
    with store.lock:
        store.put_doc(LISTING, row["listing_id"], row)
    notified = _emit_match_notifications(store, as_of=as_of or now.date())
    view = _listing_view(row, as_of or now.date())
    view["published"] = True
    view["match_notifications"] = notified
    return view


def publish_wanted(
    store, wanted_id: str, *, consent: bool, as_of: date | None = None
) -> dict[str, Any]:
    if consent is not True:
        raise MarketError(
            422,
            "consent_required",
            "매칭에 동의하려면 명시적 동의(consent=true)가 필요해요",
        )
    row = _find_mine(store, WANTED, wanted_id, "wanted_id")
    if row.get("status") == STATUS_CLOSED:
        raise MarketError(409, "wanted_closed", "이미 닫힌 희망은 공개할 수 없어요")
    now = now_kst()
    row["match_consent"] = True
    row["consent_given_at"] = now.isoformat()
    row["status"] = STATUS_ACTIVE
    row["published_at"] = now.isoformat()
    row["updated_at"] = now.isoformat()
    with store.lock:
        store.put_doc(WANTED, row["wanted_id"], row)
    notified = _emit_match_notifications(store, as_of=as_of or now.date())
    view = _wanted_view(row)
    view["published"] = True
    view["match_notifications"] = notified
    return view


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
    lat: float | None = None,
    lng: float | None = None,
    radius_km: float | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    status_filter = None if status in (None, "all") else status
    # 내 위치 반경 검색(F06-03): 위치를 주면 반경 안의 매물만, 가까운 순으로.
    if (lat is None) != (lng is None):
        raise MarketError(422, "invalid_location", "내 위치(lat·lng)는 두 값 모두 보내야 해요")
    if radius_km is not None and lat is None:
        raise MarketError(422, "invalid_location", "반경 검색에는 내 위치(lat·lng)가 필요해요")
    location_search = lat is not None and lng is not None
    radius: float | None = None
    if location_search:
        if not (-90 <= float(lat) <= 90 and -180 <= float(lng) <= 180):
            raise MarketError(422, "invalid_location", "위도·경도 범위를 확인해 주세요")
        radius = float(DEFAULT_RADIUS_KM if radius_km is None else radius_km)
        if not (0 < radius <= MAX_RADIUS_KM):
            raise MarketError(
                422, "invalid_radius", f"반경은 0보다 크고 {int(MAX_RADIUS_KM)}km 이하여야 해요"
            )
    rows = [body for _id, _v, body in store.list_docs(LISTING)]
    scored_out: list[tuple[float | None, dict[str, Any]]] = []
    without_location = 0
    for row in rows:
        if status_filter is not None and (row.get("status") or STATUS_DRAFT) != status_filter:
            continue
        if status_filter == STATUS_ACTIVE and not row.get("publish_consent"):
            continue  # 동의 없는 active는 공개하지 않는다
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
        distance: float | None = None
        if location_search:
            r_lat, r_lng = row.get("approx_lat"), row.get("approx_lng")
            if r_lat is None or r_lng is None:
                without_location += 1
                continue  # 대략 위치가 없는 매물은 반경 검색에서 뺀다(위치를 지어내지 않음)
            distance = _haversine_km(float(lat), float(lng), float(r_lat), float(r_lng))
            if distance > radius:
                continue
        view = _listing_view(row, as_of_d, mine=store.is_mine(row))
        if distance is not None:
            view["distance_km"] = round(distance, 1)
        scored_out.append((distance, view))
    if location_search:
        # 같은 거리면 최신 매물 먼저(안정 정렬)
        scored_out.sort(
            key=lambda pair: (str(pair[1].get("created_at") or ""), str(pair[1]["listing_id"])),
            reverse=True,
        )
        scored_out.sort(key=lambda pair: round(pair[0] or 0.0, 2))
    else:
        scored_out.sort(
            key=lambda pair: (str(pair[1].get("created_at") or ""), str(pair[1]["listing_id"])),
            reverse=True,
        )
    out = [view for _d, view in scored_out]
    return {
        "items": out,
        "count": len(out),
        "as_of": as_of_d.isoformat(),
        "location_filtered": location_search,
        "without_location_count": without_location if location_search else None,
        "location": (
            {
                "lat": round(float(lat), 4),
                "lng": round(float(lng), 4),
                "radius_km": radius,
                "precision": "approx_0.01deg",
            }
            if location_search
            else None
        ),
        "location_note": (
            "내 위치에서 반경 안의 매물만 가까운 순으로 보여 드려요. "
            "매물 위치는 약 1km 격자로 반올림한 대략 위치이고, 위치가 없는 매물은 빠져요."
            if location_search
            else None
        ),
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
            "lat": lat,
            "lng": lng,
            "radius_km": radius,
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
    status_filter = None if status in (None, "all") else status
    for row in rows:
        if status_filter is not None and (row.get("status") or STATUS_ACTIVE) != status_filter:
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
        out.append(_wanted_view(row, mine=store.is_mine(row)))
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


def _consented_listings(store) -> list[dict[str, Any]]:
    return [
        b
        for _i, _v, b in store.list_docs(LISTING)
        if b.get("status") == STATUS_ACTIVE
        and b.get("publish_consent")
        and (b.get("consent_to_match", True))
    ]


def _consented_wanted(store) -> list[dict[str, Any]]:
    return [
        b
        for _i, _v, b in store.list_docs(WANTED)
        if b.get("status") == STATUS_ACTIVE and b.get("match_consent")
    ]


def _is_my_pair(store, listing: dict[str, Any], wanted: dict[str, Any]) -> bool:
    """내 매물과 남의 희망, 또는 남의 매물과 내 희망. 혼자 올린 둘은 거래가 될 수 없다."""
    return store.is_mine(listing) != store.is_mine(wanted)


def _emit_match_notifications(store, *, as_of: date | None = None) -> dict[str, Any]:
    """성립한 매칭(양쪽 동의 완료)에 대해 결정형 ID로 알림을 만든다(중복 방지 멱등키).

    notification_id = ``ntf-market-match-{listing_id}-{wanted_id}`` — 같은 쌍은 몇 번을 돌려도 1건.
    매물 주인과 희망을 올린 사람 양쪽에 보낸다. 개수는 지금 사용자의 알림만 센다.
    알림 본문에는 상대방 개인정보·연락처·설명을 넣지 않는다(업종·지역·조건·점수만).
    """
    as_of_d = as_of or now_kst().date()
    created = 0
    existing = 0
    ids: list[str] = []
    for lrow in _consented_listings(store):
        for wrow in _consented_wanted(store):
            if not _is_my_pair(store, lrow, wrow):
                continue
            scored = match_score(lrow, wrow, as_of_d)
            if scored is None:
                continue
            _upsert_match_log(store, lrow, wrow, scored, as_of=as_of_d)
            nid = f"ntf-market-match-{lrow['listing_id']}-{wrow['wanted_id']}"
            record = {
                "notification_id": nid,
                "code": MATCH_NOTIFICATION_CODE,
                "kind": "info",
                "title": "양도 매칭 상대를 찾았어요",
                "body": (
                    f"{lrow.get('industry')} · {lrow.get('region')} 조건이 맞아요 "
                    f"(매칭 {scored['score']}점). 양쪽 모두 공개에 동의해 매칭이 성립했어요."
                ),
                "target": {
                    "type": MATCH_NOTIFICATION,
                    "listing_id": lrow["listing_id"],
                    "wanted_id": wrow["wanted_id"],
                },
                "created_at": now_kst().isoformat(),
                "meta": {
                    "idempotency_key": nid,
                    "score": scored["score"],
                    "consent": {"listing": True, "wanted": True, "both": True},
                },
            }
            mine, other = (lrow, wrow) if store.is_mine(lrow) else (wrow, lrow)
            store.notify(other.get("owner_id"), record)
            if store.notify(mine.get("owner_id"), record):
                created += 1
            else:
                existing += 1
            ids.append(nid)
    return {"created": created, "existing": existing, "total": created + existing, "ids": ids}


def list_matches(
    store,
    *,
    listing_id: str | None = None,
    wanted_id: str | None = None,
    min_score: int = 0,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    # 양쪽 모두 공개·매칭 동의(active + consent)한 경우에만 매칭 정보를 보여 준다
    listings = _consented_listings(store)
    wanted = _consented_wanted(store)
    if listing_id:
        listings = [b for b in listings if b.get("listing_id") == listing_id]
    if wanted_id:
        wanted = [b for b in wanted if b.get("wanted_id") == wanted_id]
    out: list[dict[str, Any]] = []
    for lrow in listings:
        for wrow in wanted:
            if not _is_my_pair(store, lrow, wrow):
                continue
            scored = match_score(lrow, wrow, as_of_d)
            if scored is None or scored["score"] < min_score:
                continue
            _upsert_match_log(store, lrow, wrow, scored, as_of=as_of_d)
            out.append(
                {
                    "listing_id": lrow["listing_id"],
                    "wanted_id": wrow["wanted_id"],
                    **scored,
                    "consent": {
                        "listing_consent": bool(lrow.get("publish_consent")),
                        "wanted_consent": bool(wrow.get("match_consent")),
                        "both_consented": True,
                    },
                    "listing": _listing_view(lrow, as_of_d, mine=store.is_mine(lrow)),
                    "wanted": _wanted_view(wrow, mine=store.is_mine(wrow)),
                }
            )
    out.sort(key=lambda m: (-m["score"], m["listing_id"], m["wanted_id"]))
    # 매칭 알림 생성(결정형 ID로 중복 방지). 매칭이 없으면 아무것도 만들지 않는다
    notified = (
        _emit_match_notifications(store, as_of=as_of_d)
        if out
        else {
            "created": 0,
            "existing": 0,
            "total": 0,
            "ids": [],
        }
    )
    return {
        "items": out,
        "count": len(out),
        "max_score": 100,
        "min_score": min_score,
        "as_of": as_of_d.isoformat(),
        "consent_required": True,
        "match_notifications": notified,
        "method": (
            "deterministic_weights: industry 30 · region 25 · remaining 15 · budget 20 · expiry 10"
        ),
    }


# ---------------------------------------------------------------- 매칭 정확도 기록 (F06-04)


def _upsert_match_log(
    store,
    listing: dict[str, Any],
    wanted: dict[str, Any],
    scored: dict[str, Any],
    *,
    as_of: date,
    outcome: str | None = None,
    source: str | None = None,
    decided_by: str | None = None,
) -> dict[str, Any]:
    """성립한 매칭 쌍을 결정형 키(listing_id|wanted_id)로 한 번만 기록한다.

    저장하는 것은 점수·내역·결과뿐이다(이름·연락처·설명 같은 개인정보 없음).
    같은 쌍을 다시 봐도 같은 행을 갱신하므로 total_matches가 부풀지 않는다.
    """
    listing_id, wanted_id = str(listing["listing_id"]), str(wanted["wanted_id"])
    key = f"{listing_id}|{wanted_id}"
    now = _iso()
    with store.lock:
        row = store.registry.get(MATCH_LOG, key) or {
            "match_id": key,
            "listing_id": listing_id,
            "wanted_id": wanted_id,
            "first_matched_at": now,
            "first_as_of": as_of.isoformat(),
            "outcome": None,
            "outcome_source": None,
            "decided_at": None,
            "decided_by_identity": None,
            "recorded_count": 0,
        }
        row["score"] = scored["score"]
        row["max_score"] = scored.get("max_score", 100)
        row["breakdown"] = dict(scored.get("breakdown") or {})
        row["last_matched_at"] = now
        row["last_as_of"] = as_of.isoformat()
        row["recorded_count"] = int(row.get("recorded_count") or 0) + 1
        if outcome is not None:
            row["outcome"] = outcome
            row["outcome_source"] = source or "user_feedback"
            row["decided_at"] = now
            if decided_by is not None:
                row["decided_by_identity"] = decided_by
        store.registry.put(MATCH_LOG, key, row)
        return dict(row)


def record_match_outcome_by_ids(
    store,
    listing_id: str,
    wanted_id: str,
    *,
    outcome: str,
    source: str,
    decided_by: str | None = None,
) -> dict[str, Any] | None:
    """합의 확정 같은 거래 신호로 이미 기록된 매칭 쌍의 결과를 남긴다."""
    if outcome not in MATCH_OUTCOMES:
        raise ValueError(f"알 수 없는 매칭 결과: {outcome}")
    key = f"{listing_id}|{wanted_id}"
    with store.lock:
        row = store.registry.get(MATCH_LOG, key)
        if row is None:
            return None
        row["outcome"] = outcome
        row["outcome_source"] = source
        row["decided_at"] = _iso()
        if decided_by is not None:
            row["decided_by_identity"] = decided_by
        store.registry.put(MATCH_LOG, key, row)
        return dict(row)


def record_match_feedback(
    store,
    payload: dict[str, Any],
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """매칭 쌍의 결과(관심 있음·아니오·합의)를 기록한다. 내가 당사자인 매칭만."""
    try:
        body = MatchFeedbackIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_feedback", f"매칭 결과가 올바르지 않아요: {e}") from e
    as_of_d = as_date(as_of) or now_kst().date()
    listing = next(
        (b for _i, _v, b in store.list_docs(LISTING) if b.get("listing_id") == body.listing_id),
        None,
    )
    wanted = next(
        (b for _i, _v, b in store.list_docs(WANTED) if b.get("wanted_id") == body.wanted_id),
        None,
    )
    if listing is None or wanted is None or not _is_my_pair(store, listing, wanted):
        raise MarketError(404, "match_not_found", "매칭을 찾을 수 없어요")
    if not (
        listing.get("status") == STATUS_ACTIVE
        and listing.get("publish_consent")
        and listing.get("consent_to_match", True)
        and wanted.get("status") == STATUS_ACTIVE
        and wanted.get("match_consent")
    ):
        raise MarketError(
            409, "match_not_consented", "양쪽 모두 공개에 동의한 매칭만 기록할 수 있어요"
        )
    scored = match_score(listing, wanted, as_of_d)
    if scored is None:
        raise MarketError(404, "match_not_found", "매칭을 찾을 수 없어요")
    row = _upsert_match_log(
        store,
        listing,
        wanted,
        scored,
        as_of=as_of_d,
        outcome=body.outcome,
        source="user_feedback",
        decided_by=store.me,
    )
    return {
        "match_id": row["match_id"],
        "listing_id": row["listing_id"],
        "wanted_id": row["wanted_id"],
        "score": row["score"],
        "outcome": row["outcome"],
        "outcome_source": row["outcome_source"],
        "decided_at": row["decided_at"],
        "note": "매칭 결과는 정확도 집계에만 쓰고 상대방·다른 이용자에게는 보여 주지 않아요.",
    }


def match_accuracy(store) -> dict[str, Any]:
    """매칭 정확도 기록 요약(F06-04). 개인 식별자 없이 집계 숫자만 돌려준다."""
    rows = [body for _k, body in store.registry.list(MATCH_LOG)]
    outcomes = {name: 0 for name in MATCH_OUTCOMES}
    scores: list[float] = []
    positive_scores: list[float] = []
    negative_scores: list[float] = []
    for row in rows:
        score = row.get("score")
        if isinstance(score, (int, float)):
            scores.append(float(score))
        outcome = row.get("outcome")
        if outcome in outcomes:
            outcomes[outcome] += 1
            if isinstance(score, (int, float)):
                if outcome == "not_interested":
                    negative_scores.append(float(score))
                else:
                    positive_scores.append(float(score))
    decided = sum(outcomes.values())
    positive = outcomes["deal_agreed"] + outcomes["interested"]
    sufficient = decided >= MIN_ACCURACY_SAMPLE

    def _avg(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 1) if values else None

    return {
        "total_matches": len(rows),
        "decided": decided,
        "unrated": len(rows) - decided,
        "outcomes": outcomes,
        "positive_rate": round(positive / decided, 3) if decided and sufficient else None,
        "deal_rate": round(outcomes["deal_agreed"] / decided, 3)
        if decided and sufficient
        else None,
        "average_score": _avg(scores),
        "average_score_positive": _avg(positive_scores),
        "average_score_not_interested": _avg(negative_scores),
        "min_sample": MIN_ACCURACY_SAMPLE,
        "sample_sufficient": sufficient,
        "method": (
            "결정형 점수로 성립한 매칭 쌍을 1건으로 기록"
            "(업종 30·지역 25·남은 횟수 15·예산 20·만료 10)"
        ),
        "note": (
            "응답이 기록된 매칭만 셉니다. "
            f"표본이 {MIN_ACCURACY_SAMPLE}건 미만이면 비율은 내지 않습니다."
            if not sufficient
            else "응답이 기록된 매칭만 비율로 셉니다. 표본이 적을수록 해석에 주의해 주세요."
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


def _stats_or_empty(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"median": None, "min": None, "max": None, "sample_count": 0}
    return _stats(values)


def prices(
    store,
    *,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """지역·업종 표본 통계. 희망가(asking)·정가(original)·실거래가(actual)를 구분한다.

    - 단가·통계의 기준은 희망가(asking_price)만이다. actual_price는 따로 통계내고 합산하지 않는다.
    - 회당 단가 = asking_price / remaining_sessions
    - 하루 단가 = asking_price / days_left  (기간제 이용권 F07-04)
    - 월당 단가 = asking_price / (days_left / 30)  (days_left = expires_on - as_of)
    """
    as_of_d = as_date(as_of) or now_kst().date()
    filters = {
        "industry": industry,
        "region": region,
        "district": district,
        "neighborhood": neighborhood,
    }
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for _i, _v, row in store.list_docs(LISTING):
        # 시세 표본은 공개 동의된 활성 매물뿐이다. 내 비공개 초안은 시장 가격이 아니다
        if row.get("status") != STATUS_ACTIVE or not row.get("publish_consent"):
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
        expires_on = as_date(row.get("expires_on"))
        days_left = (expires_on - as_of_d).days if expires_on else None
        per_day = _price_per_day(int(price) if price is not None else None, days_left)
        # 회당(횟수제) 또는 하루(기간제) 단가 중 하나라도 계산되는 매물만 표본으로 센다
        if price is None or (per is None and per_day is None):
            continue
        per_month = _price_per_month(int(price), days_left)
        actual = row.get("actual_price")
        key = (str(row.get("region") or ""), str(row.get("industry") or ""))
        groups.setdefault(key, []).append(
            {
                "asking_price": int(price),
                "original_price": int(row["original_price"])
                if row.get("original_price") is not None
                else None,
                "actual_price": int(actual) if actual is not None else None,
                "per_session": per,
                "per_day": per_day,
                "per_month": per_month,
                "source": "market_listing",
                "observed_on": row.get("published_at") or row.get("created_at"),
            }
        )
    # 공개 가격 표본(F07-02) · 검증된 사용자 제보(F07-07)도 같은 시세 집계에 합산한다
    try:
        from app.market.community import extra_price_rows

        for key, extra in extra_price_rows(
            store,
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
            as_of_d=as_of_d,
        ):
            groups.setdefault(key, []).append(extra)
    except Exception:  # noqa: BLE001 - 표본 보강 실패는 기존 매물 집계를 막지 않는다
        pass
    if not groups:
        return {
            "status": "insufficient_data",
            "reason": "no_listing_samples",
            "sample_count": 0,
            "as_of": as_of_d.isoformat(),
            "filters": filters,
            "groups": [],
            "calculation_basis": {
                "price_field": "asking_price",
                "formula_per_session": "asking_price / remaining_sessions",
                "formula_per_day": "asking_price / days_left",
                "formula_per_month": "asking_price / (days_left / 30)",
                "days_left": "expires_on - as_of (KST date)",
                "as_of": as_of_d.isoformat(),
            },
            "note": "표본이 없어 시세를 지어내지 않아요. 매물이 등록되면 그때 계산해요",
            "sources": [],
            "basis_dates": [],
            "comparison_allowed": False,
        }
    out_groups: list[dict[str, Any]] = []
    total_samples = 0
    all_sources: set[str] = set()
    all_dates: set[str] = set()
    for (grp_region, grp_industry), rows in sorted(groups.items()):
        per_values = [r["per_session"] for r in rows if r.get("per_session") is not None]
        per_day_values = [r["per_day"] for r in rows if r.get("per_day") is not None]
        total_values = [r["asking_price"] for r in rows]
        original_values = [r["original_price"] for r in rows if r["original_price"] is not None]
        actual_values = [r["actual_price"] for r in rows if r["actual_price"] is not None]
        monthly_values = [r["per_month"] for r in rows if r["per_month"] is not None]
        total_samples += len(rows)
        sources = sorted({str(r.get("source")) for r in rows if r.get("source")})
        dates = sorted({str(r.get("observed_on")) for r in rows if r.get("observed_on")})
        all_sources.update(sources)
        all_dates.update(dates)
        out_groups.append(
            {
                "region": grp_region,
                "industry": grp_industry,
                "sample_count": len(rows),
                "sources": sources,
                "source_count": len(sources),
                "basis_date": dates[-1] if dates else None,
                "basis_dates": dates,
                "comparison_allowed": len(rows) >= 3,
                "ratio_fields_allowed": len(rows) >= 3,
                "price_per_session": _stats_or_empty(per_values),
                "asking_price": _stats(total_values),
                "original_price": _stats_or_empty(original_values),
                "actual_price": _stats_or_empty(actual_values),
                "price_per_month": _stats_or_empty(monthly_values),
                "median_price_per_session": _median_int(per_values) if per_values else None,
                "range_price_per_session": {
                    "min": min(per_values),
                    "max": max(per_values),
                }
                if per_values
                else None,
                "price_per_day": _stats_or_empty(per_day_values),
                "median_price_per_day": _median_int(per_day_values) if per_day_values else None,
                "range_price_per_day": {
                    "min": min(per_day_values),
                    "max": max(per_day_values),
                }
                if per_day_values
                else None,
                "sample_count_price_per_day": len(per_day_values),
                "median_price_per_month": _median_int(monthly_values) if monthly_values else None,
                "range_price_per_month": {
                    "min": min(monthly_values),
                    "max": max(monthly_values),
                }
                if monthly_values
                else None,
                "sample_count_price_per_month": len(monthly_values),
                "price_fields": {
                    "asking_price": "판매자가 부른 가격(기준)",
                    "original_price": "정가(계약상 금액)",
                    "actual_price": "실제 거래된 가격(제보된 경우만)",
                },
                "calculation_basis": {
                    "price_field": "asking_price",
                    "formula_per_session": "asking_price / remaining_sessions",
                    "formula_per_day": "asking_price / days_left",
                    "formula_per_month": "asking_price / (days_left / 30)",
                    "days_left": "expires_on - as_of (KST date)",
                    "as_of": as_of_d.isoformat(),
                },
                "basis": "장터에 공개 동의로 등록된 활성 양도 매물 표본",
            }
        )
    return {
        "status": "ok",
        "sample_count": total_samples,
        "as_of": as_of_d.isoformat(),
        "filters": filters,
        "groups": out_groups,
        "sources": sorted(all_sources),
        "basis_dates": sorted(all_dates),
        "note": (
            "표본이 3건 미만이면 참고용이에요. 실제 시세는 업종·지점·잔여 횟수·만료일에 따라 달라요"
        ),
    }


__all__ = [
    "LISTING",
    "MATCH_NOTIFICATION",
    "MATCH_NOTIFICATION_CODE",
    "STATUSES",
    "WANTED",
    "ListingIn",
    "MarketError",
    "WantedIn",
    "close_listing",
    "close_wanted",
    "create_listing",
    "create_wanted",
    "has_hidden_contact",
    "list_listings",
    "list_matches",
    "list_wanted",
    "match_score",
    "prices",
    "publish_listing",
    "publish_wanted",
]
