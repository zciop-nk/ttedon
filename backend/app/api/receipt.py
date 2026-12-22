"""본전 영수증 · 계약 생애주기 타임라인 API (`/api/passes/{pass_id}/...`).

- GET /api/passes/{pass_id}/receipt       본전 영수증 JSON (확인·추정 분리, 합산 금지)
- GET /api/passes/{pass_id}/receipt.pdf   같은 JSON을 기존 PDF 글꼴·표 도우미로 그린 PDF
- GET /api/passes/{pass_id}/lifecycle     실제 저장소 기록만 시간순으로 정리한 생애주기 타임라인

세션 격리(``Store`` 의존성) 안에서만 동작한다. 다른 세션의 pass_id는 404다.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from app.receipt import service as receipt_service
from app.receipt.service import ReceiptError

from .deps import Store

router = APIRouter(prefix="/api", tags=["receipt"])


def _fail(e: ReceiptError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


@router.get("/passes/{pass_id}/receipt")
def get_pass_receipt(pass_id: str, store: Store, as_of: date | None = None):
    try:
        return receipt_service.build_receipt(store, pass_id, as_of=as_of)
    except ReceiptError as e:
        return _fail(e)


@router.get("/passes/{pass_id}/receipt.pdf")
def get_pass_receipt_pdf(pass_id: str, store: Store, as_of: date | None = None):
    try:
        receipt = receipt_service.build_receipt(store, pass_id, as_of=as_of)
    except ReceiptError as e:
        return _fail(e)
    try:
        from app.receipt.pdf import render_receipt_pdf

        data = render_receipt_pdf(receipt)
    except Exception as e:  # noqa: BLE001
        return JSONResponse(
            {
                "error": "pdf_generation_failed",
                "detail": f"PDF를 만들지 못했어요 ({type(e).__name__})",
            },
            status_code=500,
        )
    filename = receipt.get("document_no") or f"receipt-{pass_id}"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="ttedon-receipt-{pass_id}.pdf"',
            "Cache-Control": "no-store",
            "X-Receipt-Document": str(filename),
        },
    )


@router.get("/passes/{pass_id}/lifecycle")
def get_pass_lifecycle(pass_id: str, store: Store, as_of: date | None = None):
    try:
        return receipt_service.build_lifecycle(store, pass_id, as_of=as_of)
    except ReceiptError as e:
        return _fail(e)
