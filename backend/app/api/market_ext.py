"""양도·양수 확장 API — 찜·신청·대화·A2A 협의·인계 + 시세·업체·제휴·가격 알림.

기존 ``/api/market/listings`` · ``/api/market/matches`` · ``/api/market/prices`` 위에
``F06-03/05/06/08``, ``F07-01/02/05/07/08``, ``B09/B14`` 기능을 더한다.
찜·시세 제보·알림은 세션마다 따로 저장하고, 신청·대화·협의·인계는 판매자와 구매자 두 사람만 본다.
역할(판매자·구매자)은 서버가 세션으로 정한다. 요청의 party·sender는 생략할 수 있고, 다르면 403.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.market import community, deals
from app.market.service import MarketError

from .analytics import _guard as _admin_guard
from .deps import Market

router = APIRouter(prefix="/api", tags=["market-ext"])


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


# ---------------------------------------------------------------- 요청 본문


class FavoriteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str | None = Field(default=None, max_length=80)
    wanted_id: str | None = Field(default=None, max_length=80)


class FavoriteSyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    add: list[str] = Field(default_factory=list, max_length=200)
    remove: list[str] = Field(default_factory=list, max_length=200)
    client_version: str | None = Field(default=None, max_length=64)


class ApplicationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str | None = Field(default=None, max_length=500)
    sender_label: str | None = Field(default=None, max_length=30)


class MessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=1000)
    sender: str | None = Field(default=None, pattern="^(buyer|seller)$")


class BlockBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=200)


class NegotiationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    application_id: str | None = Field(default=None, max_length=80)
    wanted_id: str | None = Field(default=None, max_length=80)
    buyer_max_budget: int | None = Field(default=None, ge=0)
    rounds: int = Field(default=3, ge=1, le=5)


class ApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str | None = Field(default=None, pattern="^(seller|buyer)$")
    approve: bool = True
    consent: bool = True


class HandoverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    application_id: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=300)


class HandoverConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str | None = Field(default=None, pattern="^(seller|buyer)$")
    consent: bool = True
    note: str | None = Field(default=None, max_length=300)


class CommentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=500)
    author_label: str | None = Field(default=None, max_length=30)


class PriceAlertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: str = Field(min_length=1, max_length=50)
    region: str = Field(min_length=1, max_length=80)
    district: str | None = Field(default=None, max_length=40)
    neighborhood: str | None = Field(default=None, max_length=40)
    target_price: int = Field(gt=0, le=100_000_000)
    direction: str = Field(default="below", pattern="^(below|above)$")
    unit: str = Field(default="asking_price", pattern="^(asking_price|price_per_session)$")


# ---------------------------------------------------------------- 찜 (F06-03)


@router.post("/market/favorites", status_code=201)
def add_market_favorite(body: FavoriteIn, store: Market):
    try:
        return deals.add_favorite(store, listing_id=body.listing_id, wanted_id=body.wanted_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/favorites")
def list_market_favorites(store: Market):
    return deals.list_favorites(store)


@router.post("/market/favorites/sync")
def sync_market_favorites(body: FavoriteSyncIn, store: Market):
    try:
        return deals.sync_favorites(store, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.delete("/market/favorites/{target_id}")
def delete_market_favorite(target_id: str, store: Market, kind: str | None = None):
    return deals.remove_favorite(store, target_id, kind=kind)


# ---------------------------------------------------------------- 신청·대화 (F06-05)


@router.post("/market/listings/{listing_id}/applications", status_code=201)
def apply_market_listing(listing_id: str, store: Market, body: ApplicationBody | None = None):
    try:
        return deals.apply_to_listing(store, listing_id, (body or ApplicationBody()).model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/applications")
def list_market_applications(store: Market, listing_id: str | None = None):
    return deals.list_applications(store, listing_id=listing_id)


@router.post("/market/applications/{application_id}/accept")
def accept_market_application(application_id: str, store: Market):
    try:
        return deals.accept_application(store, application_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/applications/{application_id}/reject")
def reject_market_application(application_id: str, store: Market):
    try:
        return deals.reject_application(store, application_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/chats")
def list_market_chats(store: Market):
    return deals.list_chats(store)


@router.post("/market/chats/{chat_id}/messages", status_code=201)
def send_market_chat_message(chat_id: str, body: MessageBody, store: Market):
    try:
        return deals.send_message(store, chat_id, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/chats/{chat_id}/messages")
def list_market_chat_messages(chat_id: str, store: Market):
    try:
        return deals.list_messages(store, chat_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/chats/{chat_id}/block")
def block_market_chat(chat_id: str, store: Market, body: BlockBody | None = None):
    try:
        return deals.block_chat(store, chat_id, (body or BlockBody()).model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- A2A 협의 (F06-06)


@router.post("/market/negotiations", status_code=201)
def create_market_negotiation(body: NegotiationBody, store: Market):
    try:
        return deals.create_negotiation(store, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/negotiations")
def list_market_negotiations(store: Market):
    return deals.list_negotiations(store)


@router.get("/market/negotiations/{negotiation_id}")
def get_market_negotiation(negotiation_id: str, store: Market):
    try:
        return deals.get_negotiation(store, negotiation_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/negotiations/{negotiation_id}/approve")
def approve_market_negotiation(negotiation_id: str, body: ApprovalBody, store: Market):
    try:
        return deals.approve_negotiation(store, negotiation_id, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- 인계·종료 (F06-08)


@router.post("/market/handover", status_code=201)
def create_market_handover(body: HandoverBody, store: Market):
    try:
        return deals.create_handover(store, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/handover")
def list_market_handovers(store: Market):
    return deals.list_handovers(store)


@router.get("/market/handover/{handover_id}")
def get_market_handover(handover_id: str, store: Market):
    try:
        return deals.get_handover(store, handover_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/market/handover/{handover_id}/confirm")
def confirm_market_handover(handover_id: str, body: HandoverConfirmBody, store: Market):
    try:
        return deals.confirm_handover(store, handover_id, body.model_dump())
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- 매물 검색 최소 수집 (B09)


@router.get("/market/search")
def search_market(
    request: Request,
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    min_price: int | None = Query(default=None, ge=0),
    max_price: int | None = Query(default=None, ge=0),
    min_remaining_sessions: int | None = Query(default=None, ge=0),
    has_check: bool | None = None,
    as_of: date | None = None,
):
    filters = {
        "industry": industry,
        "region": region,
        "district": district,
        "neighborhood": neighborhood,
        "min_price": min_price,
        "max_price": max_price,
        "min_remaining_sessions": min_remaining_sessions,
        "has_check": has_check,
    }
    # 허용 목록 밖의 검색 파라미터(전화번호·이메일 같은 값이 섞일 수 있음)는 아예 받지 않는다
    allowed = set(deals.SEARCH_FILTER_KEYS) | {"as_of"}
    for key, value in request.query_params.multi_items():
        if key in allowed:
            continue
        filters[key] = value
    try:
        return deals.search_listings(store, filters, as_of=as_of)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- 업체 마스터 (F07-01)


@router.post("/market/vendors", status_code=201)
def create_market_vendor(
    body: dict[str, Any], request: Request, store: Market, as_of: date | None = None
):
    try:
        return community.register_vendor(
            store,
            body,
            status_provider=getattr(request.app.state, "status_provider", None),
            as_of=as_of,
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/vendors")
def list_market_vendors(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    business_status: str | None = None,
):
    return community.list_vendors(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        business_status=business_status,
    )


# ---------------------------------------------------------------- 공개 가격 표본 (F07-02)


@router.post("/market/price-samples", status_code=201)
def create_market_price_sample(body: dict[str, Any], store: Market, as_of: date | None = None):
    try:
        return community.create_price_sample(store, body, as_of=as_of)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-samples")
def list_market_price_samples(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
):
    return community.list_price_samples(
        store, industry=industry, region=region, district=district, neighborhood=neighborhood
    )


@router.post("/market/price-samples/{sample_id}/comments", status_code=201)
def create_price_sample_comment(sample_id: str, body: CommentBody, store: Market):
    try:
        return community.add_price_comment(store, sample_id, body.model_dump(), kind="sample")
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-samples/{sample_id}/comments")
def list_price_sample_comments(sample_id: str, store: Market):
    return community.list_price_comments(store, sample_id, kind="sample")


# ---------------------------------------------------------------- 사용자 제보 가격 (F07-07)


@router.post("/market/price-reports", status_code=201)
def create_market_price_report(body: dict[str, Any], store: Market, as_of: date | None = None):
    try:
        return community.create_price_report(store, body, as_of=as_of)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-reports")
def list_market_price_reports(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    status: str | None = None,
):
    return community.list_price_reports(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        status=status,
    )


@router.post("/market/price-reports/{report_id}/comments", status_code=201)
def create_price_report_comment(report_id: str, body: CommentBody, store: Market):
    try:
        return community.add_price_comment(store, report_id, body.model_dump(), kind="report")
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-reports/{report_id}/comments")
def list_price_report_comments(report_id: str, store: Market):
    return community.list_price_comments(store, report_id, kind="report")


# ---------------------------------------------------------------- 단위 가격 비교 (F07-04)


@router.get("/market/unit-price")
def market_unit_price(
    store: Market,
    price: int = Query(ge=0, le=100_000_000),
    expires_on: date | None = None,
    duration_days: int | None = Query(default=None, ge=1, le=3650),
    remaining_sessions: int | None = Query(default=None, ge=0, le=10_000),
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
):
    """기간제 이용권의 하루 단가·회당 단가를 계산하고 같은 업종·지역 시세와 비교한다 (F07-04)."""
    try:
        return community.unit_price(
            store,
            price,
            expires_on=expires_on,
            duration_days=duration_days,
            remaining_sessions=remaining_sessions,
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
            as_of=as_of,
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- 시세 비교·PDF


@router.get("/market/prices/comparison")
def compare_market_price(
    store: Market,
    asking_price: int = Query(ge=0),
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
):
    try:
        return community.compare_price(
            store,
            asking_price,
            industry=industry,
            region=region,
            district=district,
            neighborhood=neighborhood,
            as_of=as_of,
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-report/pdf")
def market_price_report_pdf(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    as_of: date | None = None,
):
    doc = community.build_price_report_document(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        as_of=as_of,
    )
    pdf_bytes = community.render_price_report_pdf(doc)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="price-report.pdf"',
            "X-Report-Sample-Count": str(doc.get("sample_count") or 0),
            "X-Report-Sources": quote(",".join(doc.get("sources") or [])[:200]),
        },
    )


# ---------------------------------------------------------------- 목표가 알림 (F07-05)


@router.post("/market/price-alerts", status_code=201)
def create_market_price_alert(body: PriceAlertBody, store: Market, as_of: date | None = None):
    try:
        return community.create_price_alert(store, body.model_dump(), as_of=as_of)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/price-alerts")
def list_market_price_alerts(store: Market):
    return community.list_price_alerts(store)


@router.post("/market/price-alerts/evaluate")
def evaluate_market_price_alerts(store: Market, as_of: date | None = None):
    return community.evaluate_price_alerts(store, as_of=as_of)


@router.delete("/market/price-alerts/{alert_id}")
def delete_market_price_alert(alert_id: str, store: Market):
    try:
        return community.delete_price_alert(store, alert_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


# ---------------------------------------------------------------- 제휴·광고 표시 (B14)


@router.post("/market/partner-offers", status_code=201)
def create_market_partner_offer(request: Request, body: dict[str, Any], store: Market):
    """제휴 항목 등록은 운영자만 한다. 모두에게 '제휴'로 보이는 외부 링크라 관리자 키가 필요하다."""
    if (blocked := _admin_guard(request)) is not None:
        return blocked
    try:
        return community.create_partner_offer(store, body)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/partner-offers")
def list_market_partner_offers(store: Market, include_hidden: bool = False):
    return community.list_partner_offers(store, include_hidden=include_hidden)


# ---------------------------------------------------------------- 제휴 전환 (B15)


class PartnerEventBody(BaseModel):
    """제휴 클릭·예약 기록 본문. 개인정보는 받지 않는다(방문자 식별자는 임의 문자열)."""

    model_config = ConfigDict(extra="forbid")
    visitor_id: str | None = Field(default=None, max_length=120)
    source: str | None = Field(default=None, max_length=80)
    idempotency_key: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=200)


@router.post("/market/partner-offers/{offer_id}/clicks", status_code=201)
def market_partner_offer_click(offer_id: str, store: Market, body: PartnerEventBody | None = None):
    """제휴 링크 클릭 기록. 같은 방문자·출처·날은 1건으로 합쳐요."""
    req = body or PartnerEventBody()
    try:
        out = community.record_partner_event(
            store, offer_id, "click", visitor_id=req.visitor_id, source=req.source
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)
    return JSONResponse(out, status_code=201 if out.get("created") else 200)


@router.post("/market/partner-offers/{offer_id}/bookings", status_code=201)
def market_partner_offer_booking(
    offer_id: str, store: Market, body: PartnerEventBody | None = None
):
    """제휴 예약 기록. 같은 방문자·멱등키는 1건으로 합쳐요."""
    req = body or PartnerEventBody()
    try:
        out = community.record_partner_event(
            store,
            offer_id,
            "booking",
            visitor_id=req.visitor_id,
            source=req.source,
            idempotency_key=req.idempotency_key,
            note=req.note,
        )
    except MarketError as e:
        return _err(e.status, e.code, e.detail)
    return JSONResponse(out, status_code=201 if out.get("created") else 200)


@router.get("/market/partner-offers/{offer_id}/stats")
def market_partner_offer_stats(offer_id: str, store: Market):
    """제휴 항목 1건의 클릭·예약 수와 전환율."""
    try:
        return community.partner_offer_stats(store, offer_id)
    except MarketError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/market/offers")
def list_market_offers(
    store: Market,
    industry: str | None = None,
    region: str | None = None,
    district: str | None = None,
    neighborhood: str | None = None,
    include_affiliate: bool = True,
):
    return community.sort_offers(
        store,
        industry=industry,
        region=region,
        district=district,
        neighborhood=neighborhood,
        include_affiliate=include_affiliate,
    )
