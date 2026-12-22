"""양도·양수 장터 API.

- POST/GET /api/market/listings   양도 매물 등록·필터 조회(세션 저장소 격리)
- POST/GET /api/market/wanted     양수 희망 등록·조회(역방향 장터)
- GET      /api/market/matches    매물↔양수 희망 결정형 매칭 점수
- GET      /api/market/prices     지역·업종 표본 중앙값·범위(표본 0건이면 insufficient_data)
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from app.check.store import CheckRegistry
from app.market import service as market_service
from app.market.service import ListingIn, WantedIn

from .deps import Store

router = APIRouter(prefix="/api", tags=["market"])


def _err(status: int, code: str, detail: str, **extra) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _check_registry(request: Request):
    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


@router.post("/market/listings", status_code=201)
def create_listing(body: ListingIn, request: Request, store: Store):
    try:
        return market_service.create_listing(
            store,
            body.model_dump(),
            check_registry=_check_registry(request),
        )
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/listings")
def list_listings(
    store: Store,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    min_price: int | None = Query(default=None, ge=0),
    max_price: int | None = Query(default=None, ge=0),
    min_remaining_sessions: int | None = Query(default=None, ge=0),
    has_check: bool | None = None,
    status: str | None = "active",
    as_of: date | None = None,
):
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
        as_of=as_of,
    )


@router.post("/market/wanted", status_code=201)
def create_wanted(body: WantedIn, store: Store):
    try:
        return market_service.create_wanted(store, body.model_dump())
    except market_service.MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/wanted")
def list_wanted(
    store: Store,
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
    store: Store,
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


@router.get("/market/prices")
def market_prices(
    store: Store,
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
