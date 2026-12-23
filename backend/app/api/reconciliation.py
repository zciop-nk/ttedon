"""B16 정산 대사 API — 관리자 전용(``x-admin-token`` = ``USAGE_ADMIN_TOKEN``).

- GET  /api/admin/reconciliation                          배치 목록 + 마지막 대조 결과 요약
- POST /api/admin/reconciliation/settlements              PG 정산 CSV 업로드(multipart ``file``)
- GET  /api/admin/reconciliation/settlements              정산 배치 목록
- GET  /api/admin/reconciliation/settlements/{batch_id}   배치 1개(행 포함)
- POST /api/admin/reconciliation/run                      대조 실행(``batch_id`` 없으면 최신 배치)

``/api/admin/analytics`` 와 같은 관리자 키를 쓴다. 키가 서버에 없으면 503, 틀리면 403이다.
응답은 캐시하지 않는다(no-store). 이 API는 어떤 PG API도 호출하지 않는다(CSV ↔ 내부 기록만).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.billing import reconciliation as recon
from app.billing.providers import provider_readiness
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.support import service as support_service

router = APIRouter(prefix="/api", tags=["reconciliation"])


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _guard(request: Request) -> JSONResponse | None:
    configured = getattr(get_settings(), "usage_admin_token", "")
    if not configured:
        return _err(503, "admin_not_configured", "서버에 관리자 키가 설정되지 않았어요")
    provided = request.headers.get("x-admin-token")
    if not support_service.admin_token_matches(provided, configured):
        return _err(403, "admin_required", "관리자 키를 다시 확인해 주세요")
    return None


def _billing(request: Request) -> BillingRegistry:
    reg = getattr(request.app.state, "billing_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = BillingRegistry(pool)
        request.app.state.billing_registry = reg
    return reg


def _no_store(payload: dict[str, Any]) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def _fail(e: recon.ReconciliationError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


class ReconciliationRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str | None = Field(default=None, min_length=1, max_length=80)


@router.get("/admin/reconciliation")
def admin_reconciliation_overview(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    readiness = provider_readiness(get_settings())
    payload = recon.overview(
        _billing(request),
        payment_connected=bool(readiness["provider_configured"]),
        billing_provider=str(readiness["billing_provider"]),
    )
    return _no_store(payload)


@router.post("/admin/reconciliation/settlements")
async def admin_upload_settlement(request: Request, file: Annotated[UploadFile, File()]):
    guard = _guard(request)
    if guard is not None:
        return guard
    raw = await file.read(recon.MAX_CSV_BYTES + 1)
    try:
        batch, created = recon.upload_settlement(
            _billing(request),
            raw=raw,
            filename=file.filename,
            uploaded_by="admin",
        )
    except recon.ReconciliationError as e:
        return _fail(e)
    payload = {
        **batch,
        "duplicate": not created,
        "created": created,
        "note": (
            "같은 내용의 정산 CSV가 이미 있어 처음 배치를 그대로 돌려줬어요"
            if not created
            else "정산 내역을 저장했어요. 이제 대조를 실행할 수 있어요"
        ),
    }
    return JSONResponse(payload, status_code=201 if created else 200)


@router.get("/admin/reconciliation/settlements")
def admin_list_settlements(request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    return _no_store(recon.list_settlements(_billing(request)))


@router.get("/admin/reconciliation/settlements/{batch_id}")
def admin_get_settlement(batch_id: str, request: Request):
    guard = _guard(request)
    if guard is not None:
        return guard
    try:
        return _no_store(recon.get_settlement(_billing(request), batch_id))
    except recon.ReconciliationError as e:
        return _fail(e)


@router.post("/admin/reconciliation/run")
def admin_run_reconciliation(request: Request, body: ReconciliationRunIn | None = None):
    guard = _guard(request)
    if guard is not None:
        return guard
    batch_id = body.batch_id if body is not None else None
    try:
        return _no_store(recon.reconcile(_billing(request), batch_id=batch_id))
    except recon.ReconciliationError as e:
        return _fail(e)
