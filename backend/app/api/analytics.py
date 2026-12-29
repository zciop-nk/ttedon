"""운영 분석 API (B18 · B09 · B10) — 관리자 전용.

- GET /api/admin/analytics/daily?days=14   일별 운영 지표(결제·환불·공유·실험·문의·제휴)
- GET /api/admin/analytics/share-funnel    공유 유입 퍼널 집계(토큰·점검별 전환율)
- GET /api/admin/analytics/experiments     전환 실험군별 배정·노출·전환
- GET /api/admin/analytics/partners        제휴 클릭·예약 집계
- GET /api/admin/analytics/overview?days=14 위 네 가지를 한 번에

``/api/admin/support``와 같은 관리자 키(``x-admin-token`` = ``USAGE_ADMIN_TOKEN``)로만 연다.
키가 서버에 없으면 503, 틀리면 403이다. 응답은 캐시하지 않는다(no-store).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from app.analytics import ops
from app.billing.pilot import acquisition, pilot_metrics, visit_key
from app.billing.store import BillingRegistry
from app.check import extensions as check_ext
from app.check.store import (
    COLLECTION_EXPERIMENT,
    COLLECTION_FUNNEL,
    CheckRegistry,
)
from app.config import get_settings
from app.market import community
from app.market.registry import MarketRegistry
from app.support import service as support_service
from app.support.store import SupportRegistry
from app.usage.service_budget import SERVICE_BUDGET

router = APIRouter(prefix="/api", tags=["analytics"])


def _err(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


def _guard(request: Request) -> JSONResponse | None:
    configured = getattr(get_settings(), "usage_admin_token", "")
    if not configured:
        return _err(503, "admin_not_configured", "서버에 관리자 키가 설정되지 않았어요")
    provided = request.headers.get("x-admin-token")
    if not support_service.admin_token_matches(provided, configured):
        return _err(403, "admin_required", "관리자 키를 다시 확인해 주세요")
    return None


def _pool(request: Request) -> Any:
    return getattr(getattr(request.app.state, "sessions", None), "pool", None)


def _billing(request: Request) -> BillingRegistry:
    reg = getattr(request.app.state, "billing_registry", None)
    if reg is None:
        reg = BillingRegistry(_pool(request))
        request.app.state.billing_registry = reg
    return reg


def _checks(request: Request) -> CheckRegistry:
    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        reg = CheckRegistry(_pool(request))
        request.app.state.check_registry = reg
    return reg


def _support(request: Request) -> SupportRegistry:
    reg = getattr(request.app.state, "support_registry", None)
    if reg is None:
        reg = SupportRegistry(_pool(request))
        request.app.state.support_registry = reg
    return reg


def _market(request: Request) -> MarketRegistry:
    reg = getattr(request.app.state, "market_registry", None)
    if reg is None:
        reg = MarketRegistry(_pool(request))
        request.app.state.market_registry = reg
    return reg


def _no_store(payload: dict[str, Any]) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def _funnel_events(checks) -> list[dict[str, Any]]:
    """집계에 넣을 유입 이벤트. 결제로 확인되지 않은 예전 paid 기록은 뺀다."""
    return [e for e in checks.list_kv(COLLECTION_FUNNEL) if check_ext.counts_in_funnel(e)]


def _daily_payload(request: Request, days: int) -> dict[str, Any]:
    checks = _checks(request)
    support = _support(request)
    partners = community.partner_event_summary(_market(request))
    return ops.daily_metrics(
        payments=_billing(request).list("payment"),
        shares=checks.list_shares(),
        funnel_events=_funnel_events(checks),
        experiment_docs=checks.list_kv(COLLECTION_EXPERIMENT),
        support_docs=support.list("ticket") + support.list("report"),
        partner_days=partners.get("days") or [],
        days=days,
    )


def _share_funnel_payload(request: Request) -> dict[str, Any]:
    checks = _checks(request)
    return ops.share_funnel_overview(
        shares=checks.list_shares(),
        funnel_events=_funnel_events(checks),
    )


def _experiments_payload(request: Request) -> dict[str, Any]:
    return ops.experiments_overview(_checks(request).list_kv(COLLECTION_EXPERIMENT))


def _partners_payload(request: Request) -> dict[str, Any]:
    return community.partner_event_summary(_market(request))


@router.get("/admin/analytics/daily")
def admin_analytics_daily(request: Request, days: int = Query(default=14, ge=1, le=90)):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(_daily_payload(request, days))


@router.get("/admin/analytics/share-funnel")
def admin_analytics_share_funnel(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(_share_funnel_payload(request))


@router.get("/admin/analytics/experiments")
def admin_analytics_experiments(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(_experiments_payload(request))


@router.get("/admin/analytics/partners")
def admin_analytics_partners(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(_partners_payload(request))


@router.get("/admin/analytics/overview")
def admin_analytics_overview(request: Request, days: int = Query(default=14, ge=1, le=90)):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(
        {
            "generated_at": ops.now_kst().isoformat(),
            "daily": _daily_payload(request, days),
            "share_funnel": _share_funnel_payload(request),
            "experiments": _experiments_payload(request),
            "partners": _partners_payload(request),
        }
    )


@router.get("/admin/analytics/pilot")
def admin_pilot(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(
        pilot_metrics(
            _billing(request).list("payment"),
            SERVICE_BUDGET.snapshot(settings=get_settings()),
        )
    )


@router.post("/analytics/pilot/visit")
def record_visit(request: Request):
    from app.api.billing import _who

    owner, _ = _who(request)
    if not owner or request.headers.get("x-pilot-opt-in") != "yes":
        return _err(403, "opt_in_required", "참여 동의와 세션이 필요해요")
    now = ops.now_kst()
    day = now.date().isoformat()
    key = visit_key(day, owner)
    visit = {"key": key, "day": day, "at": now.timestamp()}
    _billing(request).claim_once("pilot_visit", key, visit)
    return _no_store({"recorded": True})


@router.get("/admin/analytics/acquisition")
def admin_acquisition(
    request: Request,
    cohort_spend_krw: int | None = Query(default=None, ge=0),
):
    guard = _guard(request)
    if guard is not None:
        return guard
    reg = _billing(request)
    return _no_store(
        acquisition(
            reg.list("pilot_visit"),
            reg.list("payment"),
            ops.now_kst().date().isoformat(),
            cohort_spend_krw,
        )
    )
