"""양도·양수 장터 API.

- POST/GET /api/market/listings   양도 매물 등록(draft 기본)·필터 조회(공개 동의한 매물 + 내 매물)
- POST     /api/market/listings/{listing_id}/publish  명시적 공개 동의(consent=true) → active
- POST/GET /api/market/wanted     양수 희망 등록(draft 기본)·조회(역방향 장터)
- POST     /api/market/wanted/{wanted_id}/publish    명시적 매칭 동의(consent=true) → active
- POST     /api/market/{listings|wanted}/{id}/close   올린 사람이 공개를 멈춤(동의 철회)
- GET      /api/market/listings  필터 + lat·lng·radius_km 반경 검색(F06-03, 가까운 순)
- GET      /api/market/matches    매물↔양수 희망 결정형 매칭(양쪽 동의 완료 쌍만) + 매칭 알림(멱등)
- POST     /api/market/matches/feedback  매칭 결과 기록(interested·not_interested·deal_agreed)
- GET      /api/market/matches/accuracy  매칭 정확도 집계(개인 식별자 없는 집계 숫자, F06-04)
- GET      /api/market/prices     지역·업종 표본 중앙값·범위(표본 0건이면 insufficient_data)
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.check.store import GUEST_ACCESS_COOKIE, CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.market import service as market_service
from app.market.service import ListingIn, MatchFeedbackIn, WantedIn

from .deps import Market

router = APIRouter(prefix="/api", tags=["market"])


class MarketConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "consent", "publish_consent", "consent_to_publish", "match_consent", "consent_to_match"
        ),
    )


def _err(status: int, code: str, detail: str, **extra) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _check_registry(request: Request):
    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


def _guest_cache(request: Request) -> GuestCheckCache:
    cache = getattr(request.app.state, "guest_check_cache", None)
    if cache is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        cache = GuestCheckCache(
            ttl_s=int(getattr(get_settings(), "guest_check_ttl_s", 1800)), pool=pool
        )
        request.app.state.guest_check_cache = cache
    return cache


@router.post("/market/listings", status_code=201)
def create_listing(
    body: ListingIn,
    request: Request,
    store: Market,
    as_of: date | None = None,
):
    try:
        return market_service.create_listing(
            store,
            body.model_dump(),
            check_registry=_check_registry(request),
            guest_cache=_guest_cache(request),
            check_access_token=request.cookies.get(GUEST_ACCESS_COOKIE),
            as_of=as_of,
        )
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/listings/{listing_id}/publish")
def publish_listing(
    listing_id: str,
    store: Market,
    as_of: date | None = None,
    body: MarketConsentIn | None = None,
):
    req = body or MarketConsentIn()
    try:
        return market_service.publish_listing(
            store, listing_id, consent=bool(req.consent), as_of=as_of
        )
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/listings/{listing_id}/close")
def close_listing(listing_id: str, store: Market):
    try:
        return market_service.close_listing(store, listing_id)
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/listings")
def list_listings(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    min_price: int | None = Query(default=None, ge=0),
    max_price: int | None = Query(default=None, ge=0),
    min_remaining_sessions: int | None = Query(default=None, ge=0),
    has_check: bool | None = None,
    status: str | None = "active",
    lat: float | None = Query(default=None, ge=-90, le=90),
    lng: float | None = Query(default=None, ge=-180, le=180),
    radius_km: float | None = Query(default=None, gt=0, le=50),
    as_of: date | None = None,
):
    try:
        return market_service.list_listings(
            store,
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
            min_price=min_price,
            max_price=max_price,
            min_remaining_sessions=min_remaining_sessions,
            has_check=has_check,
            status=status,
            lat=lat,
            lng=lng,
            radius_km=radius_km,
            as_of=as_of,
        )
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/wanted", status_code=201)
def create_wanted(body: WantedIn, store: Market, as_of: date | None = None):
    try:
        return market_service.create_wanted(store, body.model_dump(), as_of=as_of)
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/wanted/{wanted_id}/publish")
def publish_wanted(
    wanted_id: str,
    store: Market,
    as_of: date | None = None,
    body: MarketConsentIn | None = None,
):
    req = body or MarketConsentIn()
    try:
        return market_service.publish_wanted(
            store, wanted_id, consent=bool(req.consent), as_of=as_of
        )
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/wanted/{wanted_id}/close")
def close_wanted(wanted_id: str, store: Market):
    try:
        return market_service.close_wanted(store, wanted_id)
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/wanted")
def list_wanted(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    max_budget: int | None = Query(default=None, ge=0),
    status: str | None = "active",
):
    return market_service.list_wanted(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        max_budget=max_budget,
        status=status,
    )


@router.get("/market/matches")
def list_matches(
    store: Market,
    listing_id: str | None = None,
    wanted_id: str | None = None,
    min_score: int = Query(default=0, ge=0, le=100),
    as_of: date | None = None,
):
    return market_service.list_matches(
        store,
        listing_id=listing_id,
        wanted_id=wanted_id,
        min_score=min_score,
        as_of=as_of,
    )


@router.post("/market/matches/feedback")
def post_match_feedback(body: MatchFeedbackIn, store: Market, as_of: date | None = None):
    try:
        return market_service.record_match_feedback(store, body.model_dump(), as_of=as_of)
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/matches/accuracy")
def get_match_accuracy(store: Market):
    return market_service.match_accuracy(store)


@router.get("/market/prices")
def market_prices(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
):
    return market_service.prices(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        as_of=as_of,
    )
