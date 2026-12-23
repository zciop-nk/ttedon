"""PRD 129 Track A — 이용권·증빙·업체 비교·검색 API.

- F01-04 복합 이용권:  GET /api/passes/{id}/balance · GET /api/hybrid-balances
- F01-07 휴회·연장:    GET·POST /api/passes/{id}/pauses
                        POST /api/passes/{id}/pauses/{pause_id}/end
- F03-07 업체 비교:    GET /api/market/vendors/compare
- F04-08·F09-07 증빙 묶음: POST·GET /api/evidence-bundles · GET /api/evidence-bundles/{id}/download
- F09-06 증빙 검색:    GET /api/evidence-items/search

`/api/evidence-items/search`는 v15 라우터의 `/api/evidence-items/{evidence_id}`보다 먼저
등록해야 한다(main.py에서 v15.router 앞에 include). 외부 호출·결제 없음.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.market import vendor_compare
from app.market.service import MarketError
from app.passes import composite, pauses
from app.v15 import evidence_bundle as bundle
from app.v15 import evidence_search as search

from .deps import Market, Store

router = APIRouter(prefix="/api", tags=["pass-tools"])


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _split_ids(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    out: list[str] = []
    for value in values:
        out.extend(part.strip() for part in str(value).split(",") if part.strip())
    return out or None


# ---------------------------------------------------------------- F01-04 복합 이용권


@router.get("/passes/{pass_id}/balance")
def pass_balance(
    pass_id: str,
    store: Store,
    as_of: date | None = None,
    pace_per_week: Annotated[float | None, Query(ge=0, le=100)] = None,
):
    try:
        return composite.balance(store, pass_id, as_of=as_of, pace_per_week=pace_per_week)
    except KeyError:
        return _err(404, "pass_not_found", f"이용권 없음: {pass_id}")


@router.get("/hybrid-balances")
def hybrid_balances(
    store: Store,
    as_of: date | None = None,
    pace_per_week: Annotated[float | None, Query(ge=0, le=100)] = None,
):
    return composite.summary(store, as_of=as_of, pace_per_week=pace_per_week)


# ---------------------------------------------------------------- F01-07 휴회·연장


@router.get("/passes/{pass_id}/pauses")
def list_pass_pauses(pass_id: str, store: Store, as_of: date | None = None):
    if store.get_pass(pass_id) is None:
        return _err(404, "pass_not_found", f"이용권 없음: {pass_id}")
    return pauses.list_pauses(store, pass_id, as_of=as_of)


@router.post("/passes/{pass_id}/pauses", status_code=201)
def create_pass_pause(pass_id: str, body: pauses.PauseIn, store: Store):
    try:
        return pauses.create_pause(store, pass_id, body)
    except pauses.PauseError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.post("/passes/{pass_id}/pauses/{pause_id}/end")
def end_pass_pause(
    pass_id: str,
    pause_id: str,
    store: Store,
    body: pauses.PauseEndIn | None = None,
):
    body = body or pauses.PauseEndIn()
    try:
        return pauses.end_pause(store, pass_id, pause_id, ended_on=body.ended_on, note=body.note)
    except pauses.PauseError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


# ---------------------------------------------------------------- F03-07 업체 비교


@router.get("/market/vendors/compare")
def compare_market_vendors(
    market: Market,
    store: Store,
    vendor_ids: Annotated[list[str] | None, Query()] = None,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
):
    try:
        return vendor_compare.compare_vendors(
            market,
            store,
            vendor_ids=_split_ids(vendor_ids),
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
            as_of=as_of,
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- F09-06 증빙 검색


@router.get("/evidence-items/search")
def search_evidence_items(
    store: Store,
    q: str = "",
    pass_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
):
    try:
        return search.search_evidence(
            store, q, pass_id=pass_id, kind=kind, status=status, limit=limit
        )
    except search.SearchError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- F04-08 · F09-07 증빙 묶음


class BundleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pass_id: str | None = None
    case_id: str | None = None
    evidence_ids: list[str] | None = None
    title: str | None = Field(default=None, max_length=120)


@router.post("/evidence-bundles", status_code=201)
def create_evidence_bundle(body: BundleIn, store: Store):
    try:
        return bundle.create_bundle(
            store,
            pass_id=body.pass_id,
            case_id=body.case_id,
            evidence_ids=body.evidence_ids,
            title=body.title,
        )
    except bundle.BundleError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.get("/evidence-bundles")
def list_evidence_bundles(store: Store, pass_id: str | None = None, case_id: str | None = None):
    return bundle.list_bundles(store, pass_id=pass_id, case_id=case_id)


@router.get("/evidence-bundles/{bundle_id}")
def get_evidence_bundle(bundle_id: str, store: Store):
    try:
        return bundle.get_bundle(store, bundle_id)
    except bundle.BundleError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/evidence-bundles/{bundle_id}/download")
def download_evidence_bundle(bundle_id: str, store: Store):
    try:
        data, filename = bundle.build_zip(store, bundle_id)
    except bundle.BundleError as e:
        return _err(e.status, e.code, e.detail)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(data)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
