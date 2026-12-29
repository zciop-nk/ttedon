"""비회원 안심 점검(/api/check) · 공유 리포트(/api/r/{token}) API.

- POST /api/check/analyze          계약서 텍스트·조항·업로드(OCR) → 무료 미리보기 + check_id
                                   (세션/IP당 분당·시간당 레이트리밋 — 넘으면 429 rate_limited)
- GET  /api/check/{check_id}       미리보기 또는 잠금해제(paid) 상태
- POST /api/check/{check_id}/unlock 실제 결제 미연결: 기본 501 payment_not_configured.
                                   PAYMENT_TEST_MODE=true에서는 모의 해제,
                                   PAYMENT_TEST_MODE=false에서도 PG가 승인·조회로 확인한 실결제
                                   (real_payment=true · 금액 일치 · 환불 없음) payment_id를
                                   주면 해제한다. 미승인·금액 불일치·모의 결제·환불 결제는 402 차단
- POST /api/check/{check_id}/share  마스킹된 공개 점검서 토큰 /r/{token} (잔여 PII면 fail-closed)
- GET  /api/r/{token}              공개 점검서 조회(계정 점검 30일, 비회원은 임시 보관이
                                   정리될 때까지·조회수 증가)
- POST /api/check/{check_id}/claim 로그인 후 본인 계정으로 이관(게스트 임시 레코드 실제 삭제)
- GET  /api/check/{check_id}/report.pdf 잠금해제 리포트 PDF(monthly_pdf 도우미 재사용)

P0 저장 정책
- 비회원 점검은 **기본으로 영속 저장하지 않는다**: 프로세스 메모리의 TTL 임시 캐시(GuestCheckCache)
  에만 두고, 소유 브라우저에 발급한 HttpOnly 쿠키(``kch_check``)의 해시에 묶는다.
  다른 클라이언트가 check_id만 알아도 조회할 수 없고, TTL이 지나면 410 check_expired다.
- 로그인한 사용자의 점검은 그 계정 세션 저장소의 ``check_report`` 문서로 저장한다.
- 승계(claim)하면 계정 저장소로 옮기고 게스트 임시 레코드는 실제로 삭제한다(중복 승계 멱등).

원문 전체는 응답·저장하지 않는다. 업로드는 기존 OCR 파서(app.state.pass_parser)를 재사용한다.
"""

from __future__ import annotations

import json
import secrets
from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.approval.store import now
from app.billing import refund_rules
from app.billing import service as billing_service
from app.billing.providers import provider_readiness
from app.check import extensions as check_ext
from app.check import listing as check_listing
from app.check import service as check_service
from app.check.limiter import CheckAnalyzeRateLimiter, RateLimitDecision
from app.check.store import GUEST_ACCESS_COOKIE, CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.p0b import ocr_guard
from app.passes import image_prep, ocr
from app.session import COOKIE, token_hash
from app.usage.service_budget import ServiceBudgetExceeded, usage_hook

from .session import client_key

router = APIRouter(prefix="/api", tags=["check"])

CHECK_REPORT_KIND = "check_report"
REPORT_PLANS = frozenset({"report_single", "transfer_package"})


class CheckClauseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: str | None = None
    title: str = ""
    text: str


class CheckListingIn(BaseModel):
    """매물에서 빠진 칸을 사용자가 채워 다시 보낼 때의 값 (B02)."""

    model_config = ConfigDict(extra="forbid")
    vendor: str | None = Field(default=None, max_length=80)
    amount: str | int | None = None
    remaining: str | None = Field(default=None, max_length=80)


class CheckAnalyzeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    clauses: list[CheckClauseIn] | None = None
    mask_pii: bool = True
    as_of: date | None = None
    listing: CheckListingIn | None = None


class CheckUnlockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_id: str | None = None
    # B09: 공유 링크를 보고 들어온 방문자면 그 링크와 방문자 표시(임의 문자열)
    share_token: str | None = Field(default=None, max_length=120)
    visitor_id: str | None = Field(default=None, max_length=120)


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _registry(request: Request) -> CheckRegistry:
    """공유 토큰 저장소(영속). 비회원 기본 점검 레코드는 여기에 넣지 않는다."""
    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


def _guest_cache(request: Request) -> GuestCheckCache:
    """비회원 점검 임시 캐시(TTL). DATABASE_URL이 있으면 PostgreSQL 공유 테이블, 없으면 메모리."""
    cache = getattr(request.app.state, "guest_check_cache", None)
    if cache is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        cache = GuestCheckCache(
            ttl_s=int(getattr(get_settings(), "guest_check_ttl_s", 1800)), pool=pool
        )
        cache.on_expired = lambda check_ids: check_service.purge_owned_shares(
            _registry(request), check_ids=check_ids
        )
        request.app.state.guest_check_cache = cache
    return cache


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


def _check_token(request: Request) -> str | None:
    return request.cookies.get(GUEST_ACCESS_COOKIE)


def _new_check_token(request: Request) -> tuple[str, bool]:
    """(접근 토큰, 새로 발급했는지). 이미 쿠키가 있으면 그대로 쓴다."""
    cur = _check_token(request)
    if cur and len(cur) >= 20:
        return cur, False
    return secrets.token_urlsafe(24), True


def _set_check_cookie(response: JSONResponse, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        GUEST_ACCESS_COOKIE,
        token,
        max_age=int(getattr(s, "guest_check_ttl_s", 1800)),
        httponly=True,
        samesite=s.session_cookie_samesite,
        secure=s.session_cookie_secure,
        path="/",
    )


def _account_record(request: Request, check_id: str) -> dict[str, Any] | None:
    store = _optional_store(request)
    if store is None:
        return None
    try:
        hit = store.get_doc(CHECK_REPORT_KIND, check_id)
    except Exception:  # noqa: BLE001
        return None
    if hit is None:
        return None
    return dict(hit[1])


def _analyze_limiter(request: Request) -> CheckAnalyzeRateLimiter:
    limiter = getattr(request.app.state, "check_analyze_limiter", None)
    if limiter is None:
        limiter = CheckAnalyzeRateLimiter()
        request.app.state.check_analyze_limiter = limiter
    return limiter


def _analyze_rate_keys(request: Request) -> list[str]:
    """세션(쿠키가 있으면) · IP(항상) · 기기(헤더 또는 점검 쿠키) 기준 모두로 센다."""
    keys = [f"ip:{client_key(request)}"]
    sid = request.cookies.get(COOKIE)
    if sid:
        keys.append(f"session:{token_hash(sid)[:32]}")
    device = (request.headers.get("x-device-id") or "").strip()[:160]
    if device:
        keys.append(f"device:{token_hash(device)[:32]}")
    else:
        chk = _check_token(request)
        if chk:
            keys.append(f"device:{token_hash(chk)[:32]}")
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


def _resolve_record(
    request: Request, check_id: str
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """계정 저장본 우선 → 비회원 임시 캐시(소유 브라우저 쿠키 필요)."""
    rec = _account_record(request, check_id)
    if rec is not None:
        return rec, None
    status, rec = _guest_cache(request).get(check_id, _check_token(request))
    if status == "ok" and rec is not None:
        return rec, None
    if status == "expired":
        return None, _err(
            410,
            "check_expired",
            "비회원 점검 임시 보관 시간이 지났어요. 다시 점검해 주세요",
        )
    return None, _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")


def _billing_registry(request: Request):
    reg = getattr(request.app.state, "billing_registry", None)
    if reg is None:
        return None
    return reg


def _principal(request: Request) -> str | None:
    from app.api.billing import _who

    principal, _sid = _who(request)
    return principal


def _payment_readiness() -> dict[str, Any]:
    """실제 PG 연결 상태(키 값 없이 준비 여부만). 비회원 /check 결제 UI가 이 값을 읽는다."""
    readiness = provider_readiness(get_settings())
    return {
        "payment_connected": bool(readiness["provider_configured"]),
        "billing_provider": readiness["billing_provider"],
        "payment_test_mode": bool(getattr(get_settings(), "payment_test_mode", False)),
    }


def _paid_access(request: Request, record: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """기록의 유료 권한을 지금 기준으로 판정한다.

    - payment_id에 묶인 기록은 그 결제가 유효(paid/partially_refunded)해야만 유료 열람을 허용한다.
      취소·환불되면 권한을 회수하되 무료 안전 정보(요약·공개 항목 1건·면책)는 그대로 남긴다.
    - payment_id가 없는 기록은 기존 테스트 모드 해제(paid=True)를 그대로 따른다.
    """
    if not record.get("paid"):
        return False, {"paid": False, "revoked": False, "free_safety_info": True}
    payment_id = record.get("payment_id")
    if not payment_id:
        return True, {
            "paid": True,
            "revoked": False,
            "free_safety_info": True,
            "source": "test_mode_mock",
        }
    reg = _billing_registry(request)
    principal = record.get("payment_principal") or _principal(request)
    if reg is None or principal is None:
        return False, {
            "paid": False,
            "revoked": True,
            "reason": "entitlement_check_unavailable",
            "free_safety_info": True,
        }
    try:
        ent = billing_service.entitlement_status(
            reg,
            principal=principal,
            payment_id=payment_id,
            require_real=bool((record.get("payment") or {}).get("mode") == "real"),
        )
    except Exception:  # noqa: BLE001 — 권한 확인 실패는 fail-closed
        return False, {
            "paid": False,
            "revoked": True,
            "reason": "entitlement_check_failed",
            "free_safety_info": True,
        }
    if ent.get("has_access"):
        return True, {
            "paid": True,
            "revoked": False,
            "free_safety_info": True,
            "payment_id": payment_id,
            "payment_status": ent.get("status"),
        }
    return False, {
        "paid": False,
        "revoked": True,
        "reason": ent.get("reason"),
        "payment_id": payment_id,
        "payment_status": ent.get("status"),
        "free_safety_info": True,
    }


def _account_view(
    request: Request, record: dict[str, Any], *, channel: str = "check_view", **kw: Any
) -> dict[str, Any]:
    paid_active, access = _paid_access(request, record)
    view = check_service.public_view(
        record,
        paid_active=paid_active,
        access=access,
        payment_readiness=_payment_readiness(),
        **kw,
    )
    if view.get("paid") and not view.get("preview"):
        # B05·P-11: 유료 항목을 내려 주는 응답은 어느 경로든 열람이다(환불 규칙 판정 근거)
        _record_paid_view(request, record, channel=channel)
    return view


def _analyze_upload(request: Request, form: Any) -> dict[str, Any] | JSONResponse:
    settings = get_settings()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return _err(422, "missing_file", "점검할 계약서 파일을 올려 주세요")
    max_bytes = int(getattr(request.app.state, "max_upload_bytes", settings.max_upload_bytes))
    data = upload.file.read(max_bytes + 1)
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
        "filename": check_service.mask_public_text(filename),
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
    listing_overrides: dict[str, Any] = {}
    for key, field_name in (
        ("vendor", "listing_vendor"),
        ("amount", "listing_amount"),
        ("remaining", "listing_remaining"),
    ):
        value = form.get(field_name)
        if isinstance(value, str) and value.strip():
            listing_overrides[key] = value.strip()[:80]
    return check_service.analyze_contract(
        text=parsed.text,
        mask_pii=_form_bool(form.get("mask_pii"), default=True),
        as_of=None,
        source="upload",
        fields=parsed.fields,
        ocr_meta=ocr_meta,
        listing=listing_overrides or None,
    )


def _finalize_new_check(request: Request, record: dict[str, Any]) -> JSONResponse:
    """새 점검을 저장 위치에 놓는다.

    - 로그인 사용자: 계정 세션 저장소 문서(check_report)에 저장
    - 비회원: TTL 임시 캐시에만 두고(영속 저장 안 함) 소유 브라우저 쿠키를 발급한다
    """
    user = _current_user(request)
    store = _optional_store(request)
    if user is not None and store is not None:
        record = {**record, "storage": "account"}
        with store.lock:
            store.put_doc(CHECK_REPORT_KIND, record["check_id"], record)
        return JSONResponse(_account_view(request, record), status_code=201)
    token, issued = _new_check_token(request)
    cached = _guest_cache(request).put(record, token)
    response = JSONResponse(
        check_service.public_view(cached, payment_readiness=_payment_readiness()), status_code=201
    )
    if issued:
        _set_check_cookie(response, token)
    return response


@router.post("/check/analyze", status_code=201)
async def analyze_check(request: Request):
    """본문만 여기서 읽고, 오래 걸리는 처리(이미지 보정·OCR·점검)는 작업 스레드에서 한다."""
    content_type = (request.headers.get("content-type") or "").lower()
    if not content_type.startswith("multipart/form-data"):
        return await run_in_threadpool(_analyze, request, None, await request.body())
    try:
        async with request.form() as form:
            return await run_in_threadpool(_analyze, request, form, b"")
    except StarletteHTTPException:  # 깨진 multipart
        return _err(422, "analyze_failed", "올린 파일을 읽지 못했어요. 다시 올려 주세요")


def _analyze(request: Request, form: Any, raw: bytes):
    settings = get_settings()
    decision = _analyze_limiter(request).allow(
        _analyze_rate_keys(request),
        per_min=int(settings.check_analyze_rate_limit_per_min),
        per_hour=int(settings.check_analyze_rate_limit_per_hour),
    )
    if not decision.allowed:
        return _rate_limited_response(decision, settings)
    if form is not None:
        try:
            result = _analyze_upload(request, form)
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
            body = CheckAnalyzeIn.model_validate(json.loads(raw))
        except (ValidationError, ValueError) as e:
            return _err(422, "invalid_request", f"요청 형식이 올바르지 않아요: {e}")
        try:
            record = check_service.analyze_contract(
                text=body.text,
                clauses=[c.model_dump() for c in body.clauses] if body.clauses else None,
                mask_pii=body.mask_pii,
                as_of=body.as_of,
                source="clauses" if body.clauses else "text",
                listing=body.listing.model_dump() if body.listing else None,
            )
        except check_service.CheckError as e:
            return _err(e.status, e.code, e.detail)
    return _finalize_new_check(request, record)


@router.get("/check/{check_id}")
def get_check(check_id: str, request: Request):
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    return _account_view(request, record)


def _record_paid_view(request: Request, record: dict[str, Any], *, channel: str) -> None:
    """유료 결과 열람 기록을 결제에 남긴다. 기록에 실패해도 조회는 돌려준다."""
    payment_id = record.get("payment_id")
    reg = _billing_registry(request)
    if not payment_id or reg is None:
        return
    try:
        refund_rules.record_content_view(
            reg,
            payment_id=str(payment_id),
            principal=record.get("payment_principal"),
            channel=channel,
        )
    except Exception:  # noqa: BLE001 — 열람 기록 실패가 리포트 조회를 막지 않는다
        pass


def _mutate_record(
    request: Request, check_id: str, fn
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """계정 저장본이면 문서를 갱신하고, 비회원 임시 캐시면 캐시 항목을 갱신한다."""
    account = _account_record(request, check_id)
    if account is not None:
        store = _optional_store(request)
        updated = fn(account)
        if store is not None:
            with store.lock:
                store.put_doc(CHECK_REPORT_KIND, check_id, updated)
        return updated, None
    status, rec = _guest_cache(request).update(check_id, _check_token(request), fn)
    if status == "ok" and rec is not None:
        return rec, None
    if status == "expired":
        return None, _err(
            410,
            "check_expired",
            "비회원 점검 임시 보관 시간이 지났어요. 다시 점검해 주세요",
        )
    return None, _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")


def _mark_payment_unlocked(
    request: Request,
    record: dict[str, Any],
    payment_id: str,
    *,
    require_real: bool = False,
) -> dict[str, Any] | JSONResponse:
    """payment_id(2,900원 점검서 결제 등)에 유료 열람 권한을 묶는다.

    ``require_real=True``는 실결제 게이트다(PAYMENT_TEST_MODE=false). PG 승인·조회로 확인된
    실결제(real_payment=True)이면서 금액 일치·환불 없음일 때만 해제한다.
    미승인·모의 결제·금액 불일치·환불된 결제는 402 payment_required로 차단한다.
    """
    principal = _principal(request)
    reg = _billing_registry(request)
    if reg is None:
        return _err(503, "billing_unavailable", "결제 권한을 확인할 저장소가 준비되지 않았어요")
    if principal is None:
        return _err(401, "session_required", "결제 권한을 확인할 세션이 필요해요")
    try:
        ent = billing_service.entitlement_status(
            reg, principal=principal, payment_id=payment_id, require_real=require_real
        )
    except billing_service.BillingError as e:
        if e.status == 403:
            return _err(403, "forbidden", "이 결제에 접근할 권한이 없어요")
        return _err(404, "payment_not_found", "결제 기록을 찾을 수 없어요")
    if ent.get("plan_id") not in REPORT_PLANS:
        return _err(
            422,
            "plan_not_eligible",
            "이 플랜은 점검서 잠금 해제에 쓸 수 없어요",
            plan_id=ent.get("plan_id"),
            eligible_plans=sorted(REPORT_PLANS),
        )
    if not ent.get("has_access"):
        return _err(
            402,
            "payment_required",
            "유효한 결제가 확인되지 않아 잠금을 해제할 수 없어요",
            payment_status=ent.get("status"),
            reason=ent.get("reason"),
            real_payment=bool(ent.get("real_payment")),
            require_real=bool(require_real),
        )
    updated = check_service.unlock_check(record, payment_test_mode=True)
    mode = "real" if ent.get("real_payment") else "mock"
    updated["payment_id"] = payment_id
    updated["payment_principal"] = principal  # 승계 뒤에도 결제 소유자가 유지되게
    updated["payment"] = {
        "provider": (ent.get("pg_provider") if mode == "real" else None) or "billing_test_mode",
        "mode": mode,
        "amount_krw": ent.get("amount_krw", check_service.REPORT_PRICE_KRW),
        "payment_id": payment_id,
        "paid_at": ent.get("paid_at") or updated.get("unlocked_at"),
        "withdrawn_consent_at": ent.get("withdrawn_consent_at"),
        "real_payment": mode == "real",
    }
    updated["paid_by_payment"] = True
    # B05·P-11: 이 결제가 어떤 유료 결과(점검 리포트)를 열었는지 결제 기록에 묶어 둔다
    refund_rules.link_content(
        reg,
        payment_id=payment_id,
        principal=principal,
        kind="check_report",
        content_id=str(record["check_id"]),
    )
    return updated


@router.post("/check/{check_id}/listing")
def fill_check_listing(check_id: str, body: CheckListingIn, request: Request):
    """매물에서 빠진 칸(업체·금액·남은 이용)을 같은 점검에 채운다.

    원문은 저장하지 않으므로 다시 읽지 않는다. 점검 번호·결제·공유 링크·먼저 채운 칸은 그대로다.
    """

    def fill(record: dict[str, Any]) -> dict[str, Any]:
        listing = check_listing.apply_overrides(
            record.get("listing") or {}, body.model_dump(), clean=check_service.mask_public_text
        )
        return {**record, "listing": listing}

    record, error = _mutate_record(request, check_id, fill)
    if error is not None:
        return error
    return _account_view(request, record)


@router.post("/check/{check_id}/unlock")
def unlock_check(check_id: str, request: Request, body: CheckUnlockIn | None = None):
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    req = body or CheckUnlockIn()
    payment_id = req.payment_id
    test_mode = bool(getattr(get_settings(), "payment_test_mode", False))
    if not test_mode and not payment_id:
        return _err(
            501,
            "payment_not_configured",
            "실제 결제가 아직 연결되지 않았어요. 지금은 잠금 해제를 처리하지 않습니다.",
            real_pg_connected=False,
            payment_test_mode=False,
        )

    def apply(rec: dict[str, Any]) -> dict[str, Any]:
        if payment_id:
            # 테스트 모드에서는 모의 결제도, 운영(테스트 모드 꺼짐)에서는 실결제만 인정한다.
            linked = _mark_payment_unlocked(request, rec, payment_id, require_real=not test_mode)
            if isinstance(linked, JSONResponse):
                raise _UnlockAbort(linked)
            return linked
        return check_service.unlock_check(rec, payment_test_mode=True)

    try:
        updated, err = _mutate_record(request, check_id, apply)
    except _UnlockAbort as abort:
        return abort.response
    if err is not None:
        return err
    _refresh_shares(request, updated)
    _record_share_conversion(request, updated, req)
    # 결제로 연 점검은 여기서 유료 항목을 싣지 않는다. 결과를 열기 전까지는 환불할 수 있어야 하고,
    # 싣는 순간 열람이 되기 때문이다. 내용은 GET /api/check/{id}·PDF로 연다(그때 열람으로 기록).
    return _account_view(request, updated, reveal_all=not updated.get("payment_id"))


def _record_share_conversion(request: Request, record: dict[str, Any], req: CheckUnlockIn) -> None:
    """공유 링크를 보고 온 사람이 자기 점검을 결제로 열었으면 유입의 '유료' 단계로 센다."""
    if not req.share_token or not record.get("payment_id"):
        return
    try:
        check_ext.record_paid_conversion(
            _registry(request),
            req.share_token,
            visitor_id=req.visitor_id,
            unlocked_check_id=str(record["check_id"]),
            now=now(),
        )
    except Exception:  # noqa: BLE001 — 집계 실패가 잠금 해제를 막지 않는다
        pass


def _refresh_shares(request: Request, record: dict[str, Any]) -> None:
    """점검 기록의 paid가 바뀌면(잠금 해제) 이 점검을 가리키는 공유 리포트를 다시 만든다.

    계정 저장본은 CheckRegistry에 없으므로(세션 문서) 읽을 때 재평가가 닿지 않는다.
    갱신에 실패해도 공유는 저장된 값(미결제면 잠금)으로 fail-closed 유지된다.
    """
    try:
        reg = _registry(request)
        for share in reg.list_shares():
            if str(share.get("check_id") or "") != record["check_id"]:
                continue
            share["report"] = check_service.build_share_report(record)
            share["grant"] = check_service.share_grant(record)
            reg.save_share(share)
            check_service.invalidate_share_cache(str(share.get("token")))
    except Exception:  # noqa: BLE001 — 공유 갱신 실패가 해제 응답을 막지 않는다
        pass


class _UnlockAbort(Exception):
    def __init__(self, response: JSONResponse) -> None:
        super().__init__("unlock aborted")
        self.response = response


def _share_owner(request: Request) -> dict[str, Any]:
    """공유 링크를 만든 로그인 계정·데이터 세션 표시(계정·세션 삭제 때 링크를 찾는 용도)."""
    sessions = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if sessions is None or not cookie:
        return {}
    try:
        user = sessions.user_for_session(cookie)
        sid = (
            sessions.session_id_for_cookie(cookie)
            if hasattr(sessions, "session_id_for_cookie")
            else None
        )
    except Exception:  # noqa: BLE001 — 표시를 못 붙여도 공유는 만든다
        return {}
    return {"user_id": user.user_id if user else None, "session_id": sid}


@router.post("/check/{check_id}/share")
def share_check(check_id: str, request: Request):
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    paid_active, _access = _paid_access(request, record)
    if not paid_active:
        # 환불된 점검은 잠긴 리포트로 저장한다. 다시 결제하면 _refresh_shares가 연다
        record = {**record, "paid": False}
    try:
        return check_service.create_share(
            record, _registry(request), now=now(), owner=_share_owner(request)
        )
    except check_service.CheckError as e:
        return _err(e.status, e.code, e.detail)


def _share_payment_active(request: Request, grant: dict[str, Any]) -> bool:
    """공유 링크를 연 결제가 지금도 유효한지 본다. 확인하지 못하면 잠근다(fail-closed).

    보는 사람은 결제자가 아니므로, 소유자는 요청 세션이 아니라 결제 기록에서 읽는다.
    """
    reg = _billing_registry(request)
    if reg is None:
        return False
    try:
        payment_id = str(grant["payment_id"])
        payment = reg.get("payment", payment_id)
        ent = billing_service.entitlement_status(
            reg,
            principal=str(payment["owner_principal"]),
            payment_id=payment_id,
            require_real=bool(grant.get("require_real")),
        )
    except Exception:  # noqa: BLE001 — 권한 확인 실패는 fail-closed
        return False
    return bool(ent.get("has_access"))


@router.get("/r/{token}")
def public_share(token: str, request: Request):
    try:
        guest_cache = getattr(request.app.state, "guest_check_cache", None)
        view = check_service.get_share_view(
            _registry(request),
            token,
            now=now(),
            guest_cache=guest_cache,
            payment_active=lambda grant: _share_payment_active(request, grant),
        )
    except check_service.CheckError as e:
        resp = _err(e.status, e.code, e.detail)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if view.get("paid"):
        # 공유 링크로 유료 전체를 열어도 열람이다(결제자가 자기 링크로 보고 환불하는 우회 방지)
        _record_shared_paid_view(request, token)
    resp = JSONResponse(view)
    # 공유 링크는 철회·만료 즉시 무효 — 브라우저·프록시 캐시에 남기지 않는다
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _record_shared_paid_view(request: Request, token: str) -> None:
    """공유본의 유료 전체를 내려 줬음을 그 결제에 남긴다."""
    share = _registry(request).get_share(token) or {}
    record = _registry(request).get_check(str(share.get("check_id") or ""))
    if record is None:
        record = _guest_cache(request).peek(str(share.get("check_id") or ""))
    grant = (check_service.share_grant(record) if record else None) or share.get("grant") or {}
    if grant.get("payment_id"):
        _record_paid_view(request, {"payment_id": grant["payment_id"]}, channel="share_view")


@router.delete("/r/{token}")
def revoke_public_share(token: str, request: Request):
    """공유 링크 철회(토큰 소지자). 철회하면 같은 토큰 조회는 404다(멱등)."""
    out = check_ext.revoke_share_by_token(_registry(request), token, now=now())
    if out is None:
        return _err(404, "share_not_found", "공유 점검서를 찾을 수 없어요")
    check_service.invalidate_share_cache(token)
    return out


class ShareEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: str
    visitor_id: str | None = Field(default=None, max_length=120)


@router.post("/r/{token}/events")
def share_funnel_event(token: str, body: ShareEventIn, request: Request):
    """공유 유입 퍼널 이벤트(click → free). 같은 유입은 1건으로 합쳐요.

    paid(유료 잠금해제)는 브라우저가 보낼 수 없다. 방문자가 자기 점검을 실제로 결제해 열었을 때
    서버가 기록한다(POST /check/{check_id}/unlock의 share_token).
    """
    if body.stage == "paid":
        return _err(422, "paid_stage_server_only", "유료 잠금해제는 결제가 확인될 때만 기록해요")
    share = _registry(request).get_share(token)
    if share is None or share.get("revoked_at"):
        return _err(404, "share_not_found", "공유 점검서를 찾을 수 없어요")
    try:
        ev = check_ext.record_funnel_event(
            _registry(request), token, body.stage, visitor_id=body.visitor_id, now=now()
        )
    except ValueError as e:
        return _err(422, "invalid_stage", str(e))
    return JSONResponse(ev, status_code=201 if ev.get("created") else 200)


@router.get("/check/{check_id}/funnel")
def check_funnel(check_id: str, request: Request):
    """점검 1건의 공유 유입 퍼널: click → free → paid 건수·전환율."""
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    return check_ext.funnel_summary(_registry(request), record["check_id"])


@router.post("/check/{check_id}/share/revoke")
def revoke_check_share(check_id: str, request: Request):
    """점검 소유자가 공유 링크를 철회한다(쿠키 바인딩 확인). 철회 뒤 /api/r/{token} 은 404."""
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    out = check_ext.revoke_share(_registry(request), record["check_id"], now=now())
    for share in _registry(request).list_shares():
        if share.get("check_id") == record["check_id"] and share.get("revoked_at"):
            check_service.invalidate_share_cache(str(share.get("token")))
    return out


@router.post("/check/{check_id}/goal-draft")
def check_goal_draft(check_id: str, request: Request):
    """점검 결과 → 맡길 일(목표)·요청서 초안 (B12 '이 일 맡기기' 연결). 멱등.

    잠긴 항목의 결론은 지금 유효한 유료 권한이 있을 때만 싣는다(환불되면 다시 잠김).
    """
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    paid_active, _access = _paid_access(request, record)
    out = check_ext.save_goal_draft(_registry(request), record, paid=paid_active)
    if paid_active:  # 잠긴 항목의 결론이 실렸으니 열람이다
        _record_paid_view(request, record, channel="goal_draft")
    return JSONResponse(out, status_code=201 if out.get("created") else 200)


# ---------------------------------------------------------------- B10 A/B 실험


def _subject_id(request: Request, explicit: str | None = None) -> str:
    """실험 대상 식별자: 명시값 → X-Device-Id → 점검 쿠키 → 세션 쿠키 순."""
    if explicit and explicit.strip():
        return explicit.strip()[:120]
    device = (request.headers.get("x-device-id") or "").strip()
    if device:
        return f"dev-{token_hash(device)[:24]}"
    chk = _check_token(request)
    if chk:
        return f"chk-{token_hash(chk)[:24]}"
    sid = request.cookies.get(COOKIE)
    if sid:
        return f"ses-{token_hash(sid)[:24]}"
    return "anon-" + token_hash(client_key(request))[:24]


@router.get("/experiments/{experiment}/assignment")
def experiment_assignment(experiment: str, request: Request, subject_id: str | None = None):
    """A/B 고정 배정. 같은 대상은 다시 물어도 같은 군."""
    return check_ext.get_or_assign(
        _registry(request), experiment, _subject_id(request, subject_id), now=now()
    )


class ExposureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject_id: str | None = Field(default=None, max_length=120)
    context: str | None = Field(default=None, max_length=80)


@router.post("/experiments/{experiment}/exposures", status_code=201)
def experiment_exposure(experiment: str, request: Request, body: ExposureIn | None = None):
    """실험군 노출 기록 — 같은 대상·같은 맥락은 1번만 센다."""
    req = body or ExposureIn()
    out = check_ext.record_exposure(
        _registry(request),
        experiment,
        _subject_id(request, req.subject_id),
        context=req.context,
        now=now(),
    )
    return JSONResponse(out, status_code=201 if out.get("created") else 200)


class ConversionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject_id: str | None = Field(default=None, max_length=120)


@router.post("/experiments/{experiment}/conversions")
def experiment_conversion(experiment: str, request: Request, body: ConversionIn | None = None):
    """전환 기록(유료 잠금해제 등) — 대상당 1회."""
    req = body or ConversionIn()
    out = check_ext.record_conversion(
        _registry(request), experiment, _subject_id(request, req.subject_id), now=now()
    )
    return JSONResponse(out, status_code=201 if out.get("created") else 200)


@router.get("/experiments/{experiment}/metrics")
def experiment_metrics(experiment: str, request: Request):
    """군별 배정·노출·전환 건수와 전환율."""
    return check_ext.experiment_metrics(_registry(request), experiment)


@router.post("/check/{check_id}/claim")
def claim_check(check_id: str, request: Request):
    user = _current_user(request)
    if user is None:
        return _err(401, "login_required", "로그인한 계정만 점검을 이관받을 수 있어요")
    sid = request.cookies.get(COOKIE)
    store = request.app.state.sessions.get(sid)
    if store is None:
        return _err(401, "login_required", "로그인 세션을 찾을 수 없어요")
    # 이미 이 계정에 승계돼 있으면 같은 결과(중복 승계 멱등)
    existing = _account_record(request, check_id)
    if existing is not None:
        if existing.get("claimed_by") == user.user_id:
            return {
                "check_id": check_id,
                "claimed": True,
                "already_claimed": True,
                "user_id": user.user_id,
                "saved_to_account": True,
                "check": _account_view(request, existing),
            }
        return _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")
    # 게스트 점검은 생성 브라우저의 HttpOnly 소유 쿠키까지 확인한 뒤에만 이관한다.
    # check_id만 알아도 다른 로그인 계정으로 빼앗을 수 있던 경로를 차단한다.
    status, rec = _guest_cache(request).pop_for_claim(check_id, _check_token(request))
    if status == "expired":
        return _err(
            410,
            "check_expired",
            "비회원 점검 임시 보관 시간이 지났어요. 다시 점검해 주세요",
        )
    if status != "ok" or rec is None:
        return _err(404, "check_not_found", "점검 기록을 찾을 수 없어요")
    try:
        updated = check_service.claim_check(rec, user.user_id)
    except check_service.CheckError as e:
        return _err(e.status, e.code, e.detail)
    residual = check_service._residual_pii(updated)
    if residual:
        return _err(
            422,
            "masking_failed",
            "개인정보 마스킹을 확인하지 못해 계정으로 옮기지 않았어요",
        )
    updated["storage"] = "account"
    updated["claim_id"] = f"claim-{check_id}"  # 중복 승계 방지용 결정형 키
    updated["claimed_from_guest"] = True
    updated.pop("expires_at", None)
    updated.pop("ttl_s", None)
    with store.lock:
        cur = store.get_doc(CHECK_REPORT_KIND, check_id)
        if cur is None:
            store.put_doc(CHECK_REPORT_KIND, check_id, updated, expected_version=0)
        else:  # 동시 승계: 이미 들어간 것을 정본으로 한다
            updated = dict(cur[1])
    try:  # 비회원 때 만든 공유 링크도 계정 점검과 같은 기한으로 이어 준다
        check_service.keep_claimed_shares(
            _registry(request), check_id, now=now(), owner=_share_owner(request)
        )
    except Exception:  # noqa: BLE001 — 링크 기한 연장 실패가 승계를 막지 않는다
        pass
    return {
        "check_id": check_id,
        "claimed": True,
        "already_claimed": False,
        "user_id": user.user_id,
        "saved_to_account": True,
        "guest_record_deleted": True,
        "check": _account_view(request, updated),
    }


def _pdf_response(check_id: str, request: Request):
    record, error = _resolve_record(request, check_id)
    if error is not None:
        return error
    paid_active, _access = _paid_access(request, record)
    if not (record.get("paid") and paid_active):
        return _err(402, "payment_required", "잠금해제한 점검만 PDF로 받을 수 있어요")
    try:
        from app.reports.monthly_pdf import render_check_report_pdf

        data = render_check_report_pdf(record)
    except Exception as e:  # noqa: BLE001
        return _err(500, "pdf_generation_failed", f"PDF를 만들지 못했어요 ({type(e).__name__})")
    # B05·P-11: 유료 PDF를 내려 준 것도 유료 결과 열람이다
    _record_paid_view(request, record, channel="report_pdf")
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
