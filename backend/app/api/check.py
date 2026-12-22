"""비회원 안심 점검(/api/check) · 공유 리포트(/api/r/{token}) API.

- POST /api/check/analyze          계약서 텍스트·조항·업로드(OCR) → 무료 미리보기 + check_id
                                   (세션/IP당 분당·시간당 레이트리밋 — 넘으면 429 rate_limited)
- GET  /api/check/{check_id}       미리보기 또는 잠금해제(paid) 상태
- POST /api/check/{check_id}/unlock 실제 PG 미연결: 기본 501 payment_not_configured.
                                   PAYMENT_TEST_MODE=true에서만 모의 해제
- POST /api/check/{check_id}/share  마스킹된 공개 점검서 토큰 /r/{token}
- GET  /api/r/{token}              공개 점검서 조회(만료 30일·조회수 증가)
- POST /api/check/{check_id}/claim 로그인 후 본인 계정으로 이관
- GET  /api/check/{check_id}/report.pdf 잠금해제 리포트 PDF(monthly_pdf 도우미 재사용)

원문 전체는 응답·저장하지 않는다. 업로드는 기존 OCR 파서(app.state.pass_parser)를 재사용한다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, ValidationError

from app.approval.store import now
from app.check import service as check_service
from app.check.limiter import CheckAnalyzeRateLimiter, RateLimitDecision
from app.check.store import CheckRegistry
from app.config import get_settings
from app.p0b import ocr_guard
from app.passes import image_prep, ocr
from app.session import COOKIE, token_hash
from app.usage.service_budget import ServiceBudgetExceeded, usage_hook

from .session import client_key

router = APIRouter(prefix="/api", tags=["check"])


class CheckClauseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: str | None = None
    title: str = ""
    text: str


class CheckAnalyzeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    clauses: list[CheckClauseIn] | None = None
    mask_pii: bool = True
    as_of: date | None = None


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _registry(request: Request) -> CheckRegistry:
    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


def _form_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _optional_store(request: Request):
    try:
        return request.app.state.sessions.get(request.cookies.get(COOKIE))
    except Exception:  # noqa: BLE001
        return None


def _current_user(request: Request):
    try:
        return request.app.state.sessions.user_for_session(request.cookies.get(COOKIE))
    except Exception:  # noqa: BLE001
        return None


def _can_access(request: Request, record: dict[str, Any]) -> bool:
    owner = record.get("claimed_by")
    if not owner:
        return True
    user = _current_user(request)
    return bool(user is not None and user.user_id == owner)


def _analyze_limiter(request: Request) -> CheckAnalyzeRateLimiter:
    limiter = getattr(request.app.state, "check_analyze_limiter", None)
    if limiter is None:
        limiter = CheckAnalyzeRateLimiter()
        request.app.state.check_analyze_limiter = limiter
    return limiter


def _analyze_rate_keys(request: Request) -> list[str]:
    """세션(쿠키가 있으면) · IP(항상) 두 기준 모두로 센다."""
    keys = [f"ip:{client_key(request)}"]
    sid = request.cookies.get(COOKIE)
    if sid:
        keys.append(f"session:{token_hash(sid)[:32]}")
    return keys


def _rate_limited_response(decision: RateLimitDecision, settings: Any) -> JSONResponse:
    return JSONResponse(
        {
            "error": "rate_limited",
            "detail": "점검 요청이 너무 많아요. 잠시 뒤 다시 시도해 주세요",
            "retry_after_s": decision.retry_after_s,
            "window": decision.window,
            "limits": {
                "per_min": int(settings.check_analyze_rate_limit_per_min),
                "per_hour": int(settings.check_analyze_rate_limit_per_hour),
            },
        },
        status_code=429,
        headers={"Retry-After": str(decision.retry_after_s)},
    )


def _get_record(
    request: Request, check_id: str
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    record = _registry(request).get_check(check_id)
    if record is None or not _can_access(request, record):
        return None, _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")
    return record, None


async def _analyze_upload(request: Request) -> dict[str, Any] | JSONResponse:
    settings = get_settings()
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return _err(422, "missing_file", "점검할 계약서 파일을 올려 주세요")
    max_bytes = int(getattr(request.app.state, "max_upload_bytes", settings.max_upload_bytes))
    data = await upload.read(max_bytes + 1)
    try:
        filename, content_type = ocr.validate_upload(
            getattr(upload, "filename", None),
            getattr(upload, "content_type", None),
            data,
            max_bytes,
        )
    except ocr.UploadRejected as e:
        return _err(e.status, e.code, e.detail)
    parser = getattr(request.app.state, "pass_parser", None) or ocr.make_parser(settings)
    meta = ocr.parser_meta(parser)
    consent_required = bool(getattr(settings, "ocr_external_consent_required", True))
    if meta["external"] and consent_required and not _form_bool(form.get("consent_external")):
        return _err(
            428,
            "external_ocr_consent_required",
            (
                "사진 원본이 외부 AI로 전송되기 전에 동의가 필요해요. "
                "동의하지 않으면 직접 입력해 주세요"
            ),
            policy={
                "external_target": meta.get("model") or meta["name"],
                "payload": "원본 이미지 (파일명·사용자 ID 제외)",
            },
        )
    paid = ocr_guard.is_paid_parser(parser)
    store = _optional_store(request)
    if paid and store is not None:
        # 전역 한도는 OpenAIVisionParser가 실제 호출 직전에 차감한다(여기서는 사용자 카운터만)
        try:
            usage_hook(store, "ocr_calls", 1, settings=settings, charge_global=False)
        except Exception:  # noqa: BLE001 — 사용자 카운터 실패가 점검을 막지 않는다
            pass
    # 기존 업로드 파이프라인과 같은 촬영 이미지 보정·품질 점사
    quality = None
    parse_bytes = data
    if content_type in ocr.IMAGE_MIMES:
        parse_bytes, quality = image_prep.preprocess_image(
            data,
            content_type,
            max_dim=int(getattr(settings, "ocr_max_image_dim", 2000)),
            blur_threshold=float(getattr(settings, "ocr_blur_threshold", 80.0)),
        )
    parsed = parser.parse(parse_bytes, content_type, filename)
    ocr_meta = {
        "status": parsed.ocr_status,
        "engine": parsed.engine,
        "measured": parsed.measured,
        "parser": parsed.parser,
        "warnings": list(parsed.warnings),
        "external": bool(meta.get("external")),
        "paid": bool(meta.get("paid") or paid),
        "filename": filename,
        "content_type": content_type,
        "quality": quality,
    }
    if not (parsed.text or "").strip():
        return _err(
            422,
            "no_text",
            "문서에서 글자를 읽지 못했어요. 직접 입력하거나 더 선명한 문서로 다시 시도해 주세요",
            ocr=ocr_meta,
        )
    return check_service.analyze_contract(
        text=parsed.text,
        mask_pii=_form_bool(form.get("mask_pii"), default=True),
        as_of=None,
        source="upload",
        fields=parsed.fields,
        ocr_meta=ocr_meta,
    )


@router.post("/check/analyze", status_code=201)
async def analyze_check(request: Request):
    settings = get_settings()
    decision = _analyze_limiter(request).allow(
        _analyze_rate_keys(request),
        per_min=int(settings.check_analyze_rate_limit_per_min),
        per_hour=int(settings.check_analyze_rate_limit_per_hour),
    )
    if not decision.allowed:
        return _rate_limited_response(decision, settings)
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data"):
        try:
            result = await _analyze_upload(request)
        except ServiceBudgetExceeded:
            raise  # 서비스 전체 비용 한도는 main 핸들러가 429로 답한다
        except check_service.CheckError as e:
            return _err(e.status, e.code, e.detail)
        except Exception as e:  # noqa: BLE001 — OCR 파서 예외는 422로 정직하게
            return _err(422, "analyze_failed", f"문서를 점검하지 못했어요 ({type(e).__name__})")
        if isinstance(result, JSONResponse):
            return result
        record = result
    else:
        try:
            payload = await request.json()
            body = CheckAnalyzeIn.model_validate(payload)
        except (ValidationError, ValueError) as e:
            return _err(422, "invalid_request", f"요청 형식이 올바르지 않아요: {e}")
        try:
            record = check_service.analyze_contract(
                text=body.text,
                clauses=[c.model_dump() for c in body.clauses] if body.clauses else None,
                mask_pii=body.mask_pii,
                as_of=body.as_of,
                source="clauses" if body.clauses else "text",
            )
        except check_service.CheckError as e:
            return _err(e.status, e.code, e.detail)
    _registry(request).save_check(record)
    return JSONResponse(check_service.public_view(record), status_code=201)


@router.get("/check/{check_id}")
def get_check(check_id: str, request: Request):
    record, error = _get_record(request, check_id)
    if error is not None:
        return error
    return check_service.public_view(record)


@router.post("/check/{check_id}/unlock")
def unlock_check(check_id: str, request: Request):
    record, error = _get_record(request, check_id)
    if error is not None:
        return error
    settings = get_settings()
    if not bool(getattr(settings, "payment_test_mode", False)):
        return _err(
            501,
            "payment_not_configured",
            "실제 결제가 아직 연결되지 않았어요. 지금은 잠금 해제를 처리하지 않습니다.",
        )
    updated = _registry(request).update_check(
        check_id,
        lambda rec: check_service.unlock_check(rec, payment_test_mode=True),
    )
    if updated is None:
        return _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")
    return check_service.public_view(updated, reveal_all=True)


@router.post("/check/{check_id}/share")
def share_check(check_id: str, request: Request):
    record, error = _get_record(request, check_id)
    if error is not None:
        return error
    try:
        return check_service.create_share(record, _registry(request), now=now())
    except check_service.CheckError as e:
        return _err(e.status, e.code, e.detail)


@router.get("/r/{token}")
def public_share(token: str, request: Request):
    try:
        return check_service.get_share_view(_registry(request), token, now=now())
    except check_service.CheckError as e:
        return _err(e.status, e.code, e.detail)


@router.post("/check/{check_id}/claim")
def claim_check(check_id: str, request: Request):
    user = _current_user(request)
    if user is None:
        return _err(401, "login_required", "로그인한 계정만 점검을 이관받을 수 있어요")
    sid = request.cookies.get(COOKIE)
    store = request.app.state.sessions.get(sid)
    if store is None:
        return _err(401, "login_required", "로그인 세션을 찾을 수 없어요")
    record, error = _get_record(request, check_id)
    if error is not None:
        return error
    try:
        updated = _registry(request).update_check(
            check_id, lambda rec: check_service.claim_check(rec, user.user_id)
        )
    except check_service.CheckError as e:
        return _err(e.status, e.code, e.detail)
    if updated is None:
        return _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")
    with store.lock:
        store.put_doc("check_report", check_id, updated)
    return {
        "check_id": check_id,
        "claimed": True,
        "user_id": user.user_id,
        "saved_to_account": True,
        "check": check_service.public_view(updated),
    }


def _pdf_response(check_id: str, request: Request):
    record, error = _get_record(request, check_id)
    if error is not None:
        return error
    if not record.get("paid"):
        return _err(402, "payment_required", "잠금해제한 점검만 PDF로 받을 수 있어요")
    try:
        from app.reports.monthly_pdf import render_check_report_pdf

        data = render_check_report_pdf(record)
    except Exception as e:  # noqa: BLE001
        return _err(500, "pdf_generation_failed", f"PDF를 만들지 못했어요 ({type(e).__name__})")
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="ttedon-check-{check_id}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/check/{check_id}/report.pdf")
def check_report_pdf(check_id: str, request: Request):
    return _pdf_response(check_id, request)


@router.get("/check/{check_id}/pdf")
def check_pdf_alias(check_id: str, request: Request):
    return _pdf_response(check_id, request)
