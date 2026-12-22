"""돈의 디지털 트윈 API.

- GET  /api/twin/summary   분야별 분리 집계(합산 금지·근거 레코드 ID 포함)
- POST /api/twin/simulate  이용권별 미래 30/90일 손실 시뮬레이션·본전 주당 횟수·대안 비교
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.twin import service as twin_service

from .deps import Store

router = APIRouter(prefix="/api", tags=["twin"])


class TwinSimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str | None = None
    as_of: date | None = None
    current_weekly_uses: float | None = Field(default=None, ge=0)


@router.get("/twin/summary")
def twin_summary(store: Store, as_of: date | None = None):
    return twin_service.build_summary(store, as_of=as_of)


@router.post("/twin/simulate")
def twin_simulate(store: Store, body: TwinSimulateIn | None = None):
    req = body or TwinSimulateIn()
    try:
        return twin_service.simulate(
            store,
            pass_id=req.pass_id,
            as_of=req.as_of,
            current_weekly_uses=req.current_weekly_uses,
        )
    except twin_service.TwinError as e:
        return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)
