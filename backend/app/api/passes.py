"""이용권 등록·조회·수정·사용량·문서 인식 (Wave 1 / 05).

- POST   /api/passes                        직접 입력 등록
- GET    /api/passes/{pass_id}              단건 조회
- PATCH  /api/passes/{pass_id}    계약·결제·사업자·사용량 부분 수정
  expected_version이 지금 버전과 다르면 409 stale
- POST   /api/passes/{pass_id}/usage        사용량 기록 (0 미만·총 횟수 초과 방지)
- POST   /api/passes/intake/uploads         이미지/PDF 업로드 → 추출 초안
- POST   /api/passes/intake/{id}/confirm    초안(+수정값) 확정 → Pass 저장
"""

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import new_id, now
from app.config import get_settings
from app.p0b import contract_diff, ocr_guard, prevention
from app.passes import duplicate, image_prep, ocr
from app.passes import registration as reg
from app.schemas import (
    IntakeConfirmIn,
    Pass,
    PassCreate,
    PassPatch,
    RecordKind,
    Resolution,
    ResolutionKind,
    Route,
    UsageRecordIn,
)

from .deps import Store

router = APIRouter(prefix="/api", tags=["passes"])


def ocr_guard_billable_pages(parsed) -> int:
    """유료 OCR이 실제로 읽은 쪽 수 (B: 다중 페이지 OCR 한도)."""
    from app.v15 import evidence_links

    return evidence_links.billable_ocr_pages(parsed)


def ocr_guard_charge_extra_pages(store, **kwargs) -> None:
    from app.v15 import evidence_links

    evidence_links.charge_extra_ocr_pages(store, **kwargs)


def _register_evidence_quietly(store, intake: dict) -> None:
    """B: 업로드된 문서를 같은 증빙 구조로 자동 등록·후보 연결한다 (실패해도 업로드는 유지)."""
    from app.v15 import evidence_links

    try:
        evidence_links.register_from_intake(store, intake, source="upload")
    except Exception:  # noqa: BLE001 — 증빙 연결 실패가 업로드 응답을 막지 않는다
        pass


def _reevaluate_evidence_quietly(store) -> None:
    from app.v15 import evidence_links

    try:
        evidence_links.reevaluate_unlinked(store)
    except Exception:  # noqa: BLE001
        pass


def _fail(e: reg.RegistrationError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail, **e.extra}, status_code=e.status)


def _emit_registered(
    store, p: Pass, *, missing: list[str] | None = None, warning: str | None = None
) -> None:
    """N01 등록 완료 · N02 계약 정보 확인 (Wave 3 카탈로그 연결)."""
    from app.notifications import emit

    emit.emit_pass_registered(store, p, missing=missing, warning=warning)


def _still_missing(p: Pass, keys: list[str]) -> list[str]:
    """인식 초안에서 비어 있던 항목 중 확정된 이용권에도 아직 비어 있는 것만."""
    data = p.model_dump(mode="json")
    out = []
    for key in keys:
        node = data
        ok = True
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                ok = False
                break
            node = node[part]
        if ok and node is None:
            out.append(key)
    return out


@router.post("/passes", status_code=201, response_model=Pass)
def create_pass(body: PassCreate, store: Store):
    try:
        p = reg.create_pass(store, body)
    except reg.RegistrationError as e:
        return _fail(e)
    contract_diff.save_snapshot(store, p)
    _emit_registered(store, p)
    _reevaluate_evidence_quietly(store)
    return p


@router.post("/passes/duplicate-check")
def duplicate_purchase_check(body: duplicate.DuplicateCheckIn, store: Store):
    """새 이용권을 사기 전에 이미 가진 이용권과 겹치는지 확인한다 (F12-05).

    업종·기간·잔여 횟수 기준의 결정형 규칙만 쓴다. 저장·결제·알림 없음.
    """
    try:
        return duplicate.check(store, body.model_dump())
    except duplicate.DuplicateError as e:
        return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


@router.post("/passes/intake/uploads", status_code=201)
def upload_intake(
    request: Request,
    store: Store,
    file: Annotated[UploadFile, File()],
    consent_external: Annotated[bool, Form()] = False,
):
    """multipart 파일 1개. 크기·확장자·MIME 검증 뒤 초안만 저장한다 (원본 파일 저장 안 함).

    - 이미지(JPG/PNG/WEBP)는 EXIF 회전 보정·리사이즈·흐림/잘림 점사를 먼저 한다.
    - 외부 Vision으로 원본을 보내는 파서는 `consent_external=true` 동의가 없으면 호출하지
      않는다(428, 비용 차감·네트워크 호출 0). 로컬 규칙·PaddleOCR은 동의가 필요 없다.
    - 이미지 보정·OCR은 오래 걸려 동기 함수로 둔다(작업 스레드에서 돌아 다른 요청을 막지 않는다).
    - 실제 OCR이 실행되지 않으면 `ocr_status`(ocr_pending 등)와 `ocr_measured=false`로 정직하게
      표시한다.
    """
    settings = get_settings()
    max_bytes = int(getattr(request.app.state, "max_upload_bytes", settings.max_upload_bytes))
    data = file.file.read(max_bytes + 1)
    try:
        filename, content_type = ocr.validate_upload(
            file.filename, file.content_type, data, max_bytes
        )
    except ocr.UploadRejected as e:
        return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)
    parser = getattr(request.app.state, "pass_parser", None) or ocr.make_parser(settings)
    meta = ocr.parser_meta(parser)
    # 10. 외부 API 전송 전 사용자 고지/동의 게이트 (외부 파서일 때만)
    consent_required = bool(getattr(settings, "ocr_external_consent_required", True))
    if meta["external"] and consent_required and not consent_external:
        return JSONResponse(
            {
                "error": "external_ocr_consent_required",
                "detail": "사진 원본이 외부 AI로 전송되기 전에 동의가 필요해요. 동의하지 않으면 "
                "직접 입력하거나 로컬 OCR(PaddleOCR)을 사용해 주세요.",
                "policy": {
                    "external_target": meta.get("model") or meta["name"],
                    "payload": "원본 이미지 (파일명·사용자 ID 제외)",
                    "stored": "마스킹된 원문·구조화 필드만 저장 (원본 파일 미저장)",
                },
            },
            status_code=428,
        )
    # 01-12 OCR 비용 한도: 유료 Vision 호출만 한도 안에서 차감. 넘으면 429
    charged = ocr_guard.is_paid_parser(parser)
    ocr_limits = ocr_guard.limits_from(settings, getattr(request.app.state, "ocr_limits", None))
    if charged:
        try:
            ocr_guard.reserve_ocr_call(store, as_of=now(), limits=ocr_limits)
        except ocr_guard.OcrBudgetExceeded as e:
            return JSONResponse(
                {"error": e.code, "kind": e.kind, "detail": e.detail},
                status_code=e.status,
                headers={"Retry-After": str(e.retry_after)},
            )
        from app.usage.service_budget import usage_hook

        # 전역 소진은 provider(_call)에서 이미 차감했으니 여기서는 사용자별 카운터만 남긴다
        usage_hook(store, "ocr_calls", 1, settings=settings, charge_global=False)
    # 3. 촬영 이미지 회전·리사이즈·흐림/잘림 점사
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
    # 다중 페이지 유료 OCR: 실제로 읽은 쪽 수만큼 한도를 더 차감한다 (쪽 수 초과는 429, 저장 안 함)
    if charged:
        billable = ocr_guard_billable_pages(parsed)
        try:
            ocr_guard_charge_extra_pages(
                store,
                billable_pages=billable,
                already_charged=1,
                as_of=now(),
                limits=ocr_limits,
            )
        except ocr_guard.OcrBudgetExceeded as e:
            return JSONResponse(
                {"error": e.code, "kind": e.kind, "detail": e.detail},
                status_code=e.status,
                headers={"Retry-After": str(e.retry_after)},
            )
        extra_pages = max(int(billable) - 1, 0)
        if extra_pages:
            from app.usage.service_budget import usage_hook

            usage_hook(store, "ocr_calls", extra_pages, settings=settings, charge_global=False)
    parsed_pages = getattr(parsed, "pages", None) or []
    parsed_status = getattr(parsed, "ocr_status", None) or (
        ocr.OCR_STUB_TEXT if (parsed.text or "").strip() else ocr.OCR_PENDING
    )
    parsed_measured = bool(getattr(parsed, "measured", False))
    parsed_engine = getattr(parsed, "engine", None) or meta["engine"]
    parsed_model = getattr(parsed, "model", None)
    # 01-04 쪽·조항·좌표 보존 + 01-11 개인정보 마스킹 (원문은 마스킹한 것만 저장)
    source, draft = ocr_guard.build_source_record(
        text=parsed.text,
        draft=parsed.fields,
        parser=parsed.parser,
        pages=parsed_pages,
        quality=quality,
        ocr_status=parsed_status,
        engine=parsed_engine,
        measured=parsed_measured,
        model=parsed_model,
    )
    warnings = list(parsed.warnings)
    if quality and quality.get("retake_recommended"):
        # 품질 안내는 quality.warnings에도 있고, 사용자가 놓치지 않게 앞에 한 번 더 둔다
        for w in quality.get("warnings") or []:
            if w not in warnings:
                warnings.append(w)
    intake = {
        "intake_id": new_id("intake"),
        "status": "draft",
        "filename": filename,
        "content_type": content_type,
        "size_bytes": len(data),
        "parser": parsed.parser,
        "draft": draft,
        "original_draft": draft,
        "extracted": draft,
        "missing_fields": ocr.missing_fields(draft),
        "warnings": warnings,
        "quality_warnings": (quality or {}).get("warnings") or [],
        "quality": quality,
        "text_preview": (source["source_text_masked"] or "")[:2000],
        "pages": source["pages"],
        "page_count": source["page_count"],
        "page_source": source["page_source"],
        "clauses": source["clauses"],
        "field_evidence": source["field_evidence"],
        "field_meta": source["field_meta"],
        "source_text_masked": source["source_text_masked"],
        "source_text_sha256": source["source_text_sha256"],
        "privacy": source["privacy"],
        "ocr_status": source["ocr"]["status"],
        "ocr_engine": source["ocr"]["engine"],
        "ocr_measured": source["ocr"]["measured"],
        "ocr_model": source["ocr"]["model"],
        "ocr_meta": source["ocr"],
        "ocr": {
            "charged": charged,
            "day_limit": ocr_limits["daily"],
            "month_limit": ocr_limits["monthly"],
            "external": meta["external"],
            "consent_external": bool(consent_external),
            "engine": meta["engine"],
            "model": parsed_model,
            "status": source["ocr"]["status"],
            "measured": source["ocr"]["measured"],
            "real_ocr": source["ocr"]["measured"],
        },
        "edits": [],
        "revisions": [],
        "editable": True,  # 인식 초안(draft)은 confirm 전에 필드를 고칠 수 있다
        "created_at": now().isoformat(),
    }
    reg.save_intake(store, ocr_guard.intake_record_to_disk_safe(intake))
    _register_evidence_quietly(store, intake)
    return intake


@router.post("/passes/intake/{intake_id}/confirm", response_model=Pass)
def confirm_intake(
    intake_id: str, store: Store, response: Response, body: IntakeConfirmIn | None = None
):
    try:
        pass_, created = reg.confirm_intake(store, intake_id, body)
    except reg.RegistrationError as e:
        return _fail(e)
    if created:
        intake = reg.get_intake(store, intake_id)
        # 9. 사용자가 초안에서 고친 값(수정 이력)을 인테이크와 이용권 기록에 남긴다
        before = intake.get("original_draft") or intake.get("draft") or {}
        after_draft = {
            "business": pass_.business.model_dump(mode="json"),
            "contract": pass_.contract.model_dump(mode="json"),
            "payment": pass_.payment.model_dump(mode="json"),
            "usage": pass_.usage.model_dump(mode="json"),
        }
        edits = ocr_guard.diff_draft(before, after_draft)
        at = now().isoformat()
        stamped = [{**e, "at": at, "via": "intake_confirm"} for e in edits]
        if edits:
            intake = {
                **intake,
                "edits": [*(intake.get("edits") or []), *stamped],
                "revisions": [
                    *(intake.get("revisions") or []),
                    {"at": at, "via": "intake_confirm", "edits": edits},
                ],
            }
            reg.save_intake(store, intake)
        ocr_guard.save_pass_clauses(store, pass_, intake)
        contract_diff.save_snapshot(store, pass_)
        _reevaluate_evidence_quietly(store)
        warnings = list(intake.get("warnings") or [])
        _emit_registered(
            store,
            pass_,
            missing=_still_missing(pass_, list(intake.get("missing_fields") or [])),
            warning=warnings[0] if warnings else None,
        )
    response.status_code = 201 if created else 200
    return pass_


class ResolutionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    route: Route
    # 환불 입금은 금액 증빙이 필요해 /api/cases/{id}/refund-check 로만 기록한다
    kind: Literal["installment_stopped", "successor_accepted", "claim_filed"]
    note: str = Field(default="", max_length=200)


@router.post("/passes/{pass_id}/resolutions", response_model=Pass)
def add_resolution(pass_id: str, body: ResolutionIn, store: Store):
    """사용자가 확인한 경로별 진행·해결 기록 (S08). 해결된 경로는 같은 요청서를 다시 만들지 않는다.

    - installment_stopped: 카드사가 남은 할부 청구를 멈춤 (카드 경로만)
    - successor_accepted: 승계 업체에서 계속 이용하기로 함 (센터 경로만)
    - claim_filed: 신청함(진행 중, 해결 아님)
    같은 경로·종류는 한 번만 기록한다.
    """
    kind = ResolutionKind(body.kind)
    if kind is ResolutionKind.INSTALLMENT_STOPPED and body.route is not Route.CARD_COMPANY:
        return JSONResponse(
            {"error": "invalid_resolution", "detail": "할부 중지는 카드 경로만"}, 422
        )
    if kind is ResolutionKind.SUCCESSOR_ACCEPTED and body.route is not Route.BUSINESS:
        return JSONResponse(
            {"error": "invalid_resolution", "detail": "승계 수락은 센터 경로만"}, 422
        )
    with store.lock:
        p = store.get_pass(pass_id)
        if p is None:
            return JSONResponse({"error": "not_found", "detail": f"이용권 없음: {pass_id}"}, 404)
        if not any(r.kind is kind and r.route is body.route for r in p.resolutions):
            p.resolutions.append(
                Resolution(kind=kind, route=body.route, recorded_at=now(), note=body.note)
            )
            store.save_pass(p)
            store.record(RecordKind.DECIDED, f"[경로 기록] {body.route.value}: {kind.value}")
        return p


@router.get("/passes/{pass_id}", response_model=Pass)
def get_pass(pass_id: str, store: Store):
    try:
        return reg.get_pass(store, pass_id)
    except reg.RegistrationError as e:
        return _fail(e)


@router.patch("/passes/{pass_id}", response_model=Pass)
def update_pass(pass_id: str, body: PassPatch, store: Store):
    try:
        before = reg.get_pass(store, pass_id)
        p = reg.update_pass(store, pass_id, body)
    except reg.RegistrationError as e:
        return _fail(e)
    # 등록 뒤에 고친 값도 수정 이력에 남긴다
    before_draft = {
        "business": before.business.model_dump(mode="json"),
        "contract": before.contract.model_dump(mode="json"),
        "payment": before.payment.model_dump(mode="json"),
        "usage": before.usage.model_dump(mode="json"),
    }
    after_draft = {
        "business": p.business.model_dump(mode="json"),
        "contract": p.contract.model_dump(mode="json"),
        "payment": p.payment.model_dump(mode="json"),
        "usage": p.usage.model_dump(mode="json"),
    }
    ocr_guard.append_pass_edits(
        store, pass_id, ocr_guard.diff_draft(before_draft, after_draft), at=now().isoformat()
    )
    contract_diff.save_snapshot(store, p)
    return p


@router.post("/passes/{pass_id}/usage", response_model=Pass)
def record_usage(pass_id: str, store: Store, body: UsageRecordIn | None = None):
    try:
        p = reg.record_usage(store, pass_id, body)
    except reg.RegistrationError as e:
        return _fail(e)
    on = (body and (body.on or body.last_used_on)) or now().date()
    extra: dict[str, str] = {"via": "api"}
    if body is not None and body.used_at is not None:
        extra["used_at"] = body.used_at.isoformat()
        if not (body.on or body.last_used_on):
            on = body.used_at.date()
    prevention.log_usage(store, pass_id, p.usage.used_sessions, on, **extra)
    return p
