"""개인 간 차용 API (S10–S15). 판단·잔액 계산은 서버 코드(app/loans/service.py)가 한다.

- 상대 B의 응답·확인은 시연용 모의 입력이다. 실제로 상대에게 전달·발송하지 않는다
- 409 stale(약속이 그새 바뀜) · version_conflict(선호가 그새 바뀜)
  · completed · not_active · not_pending · nothing_to_confirm · duplicate_installment
- 422 invalid_terms · invalid_preference · invalid_repayment · invalid_response · no_change
  · no_installment_plan · invalid_installment_no · missing_terms
"""

import json
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.approval.store import now
from app.config import get_settings
from app.events.event_log import EventLogRegistry
from app.loans import explain
from app.loans import service as svc
from app.p0b import ocr_guard
from app.passes import image_prep, ocr
from app.schemas import ProgressStep
from app.session import COOKIE, token_hash
from app.usage.service_budget import usage_hook

from .deps import Store

router = APIRouter(prefix="/api", tags=["loans"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoanIn(_In):
    role: Literal["lender", "borrower"] = "lender"
    counterparty_ref: str | None = Field(default=None, max_length=40)  # 실명·연락처 넣지 않기
    principal: int | None = Field(default=None, gt=0)
    due_on: date | None = None
    interest_kind: Literal["none_explicit", "agreed", "unknown"] | None = None
    interest_basis: str | None = Field(default=None, max_length=200)
    annual_rate_pct: float | None = None
    installment_count: int | None = Field(default=None, ge=2, le=120)  # 분할 상환 횟수 (F05-03)
    funded: bool | None = None  # 돈을 실제로 보냈는지 (모르면 비움)
    source_refs: list[str] = []


class TermsIn(_In):
    expected_terms_version: int
    principal: int | None = Field(default=None, gt=0)
    due_on: date | None = None
    interest_kind: Literal["none_explicit", "agreed", "unknown"] | None = None
    interest_basis: str | None = Field(default=None, max_length=200)
    annual_rate_pct: float | None = None
    installment_count: int | None = Field(default=None, ge=2, le=120)  # null = 분할 취소
    funded: bool | None = None


class InterestTotalIn(_In):
    expected_terms_version: int
    amount: int = Field(ge=0, le=1_000_000_000_000)


class InstallmentPlanIn(_In):
    """저장 전 분할 상환 미리보기. 저장은 하지 않는다."""

    principal: int = Field(gt=0)
    due_on: date
    interest_kind: Literal["none_explicit", "agreed", "unknown"] = "unknown"
    interest_basis: str | None = Field(default=None, max_length=200)
    annual_rate_pct: float | None = None
    installment_count: int = Field(ge=2, le=120)


class PreferenceIn(_In):
    reminder: Literal["d3", "d0", "off"] | None = None  # None = 미설정
    tone: Literal["warm", "plain", "coordinating"] | None = None
    # 사용자가 직접 고른 목표. 보내지 않으면 기존 목표 유지, null이면 지움
    goal: Literal["deadline_matters", "flexible"] | None = None
    # 화면이 읽은 선호 버전. 보내면 그새 다른 탭·기기가 바꿨을 때 409 version_conflict로
    # 덮어쓰지 않는다(UI-02). 보내지 않으면 예전처럼 저장(하위 호환)
    expected_version: int | None = Field(default=None, ge=0)


class TickIn(_In):
    as_of: AwareDatetime | None = None  # 비우면 지금. 시연은 가상 시각
    replay_id: str | None = Field(default=None, max_length=40)  # 시연 재생 (실제 점검과 분리)


class ResponseIn(_In):
    choice: Literal["planned", "paid_claim", "reschedule"]
    proposed_due_on: date | None = None
    text: str | None = Field(default=None, max_length=500)  # 원문 (같으면 정확 중복)
    occurred_at: AwareDatetime | None = None
    corrects_event_id: str | None = None  # 앞 응답을 정정
    replay_id: str | None = None


class MessageIn(_In):
    text: str = Field(min_length=1, max_length=500)  # 사용자가 고른 대화 문장
    occurred_at: AwareDatetime | None = None
    corrects_event_id: str | None = None  # 앞 대화를 정정
    replay_id: str | None = None
    # 메시지가 어느 약속의 것인지 매칭이 불확실할 때(예: 여러 약속·상대와 겹침).
    # 기본값 False라 기존 요청과 같다. True면 원장·이력은 그대로 두고 HOLD agreement_unconfirmed.
    matching_uncertain: bool = False


class RepaymentIn(_In):
    amount: int = Field(gt=0)
    on: date
    evidence_ref: str = Field(min_length=1, max_length=200)  # 증빙 위치 (필수)
    principal_applied: int | None = Field(default=None, ge=0)
    interest_applied: int | None = Field(default=None, ge=0)
    installment_no: int | None = Field(default=None, ge=1)  # 분할 회차 (F05-03)


class ConfirmIn(_In):
    actor_role: Literal["owner", "counterparty"]
    choice: Literal["confirm", "request_change", "decline"] = "confirm"
    target_version: int = Field(ge=1)  # 화면이 본 repayment_snapshot.version
    target_hash: str  # 화면이 본 repayment_snapshot.hash


def _err(e: svc.LoanError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except svc.LoanError as e:
        return _err(e)


def _event_registry(request: Request) -> EventLogRegistry:
    """Track C 영속 이벤트 로그(UI-12 기반). 세션 저장소와 같은 pool을 쓴다."""
    reg = getattr(request.app.state, "event_log_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = EventLogRegistry(pool)
        request.app.state.event_log_registry = reg
    return reg


def _event_scope(request: Request) -> str:
    """이벤트 로그 scope — 데이터 세션 ID(다른 세션과 격리). event_log API와 같은 규칙."""
    sessions = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if sessions is not None and hasattr(sessions, "session_id_for_cookie"):
        sid = sessions.session_id_for_cookie(cookie)
        if sid:
            return sid
    if cookie:
        return f"cookie-{token_hash(cookie)[:16]}"
    return "default"


def _loan_case_stream_id(case_id: str) -> str:
    """차용 사건 진행 이벤트 스트림 ID — 공유 링크 스트림(`loan:{loan_id}`)과 섞지 않는다."""
    return f"loan-case:{case_id}"


def _mirror_balance_done(request: Request, store, result) -> None:
    """UI-12 balance.done을 Track C EventLogRegistry에도 남긴다(재시작·Last-Event-ID 재연결).

    기존 store.emit(메모리 진행 이벤트)은 그대로 두고, 실제로 남은 balance.done만
    사건별 스트림(`loan-case:{case_id}`)에 멱등 키로 복제한다.
    영속 로그 기록 실패가 상환·취소 응답을 막지 않는다.
    """
    if not isinstance(result, dict):
        return
    case = (result.get("case") or {}).get("case") or {}
    case_id, loan_id = case.get("case_id"), case.get("loan_id")
    if not case_id or not loan_id:
        return
    events = store.events_of(case_id)
    if not events:
        return
    try:
        registry = _event_registry(request)
        scope = _event_scope(request)
    except Exception:  # noqa: BLE001 — 이벤트 로그를 열지 못해도 응답은 그대로
        return
    for idx, ev in enumerate(events):
        if ev.step is not ProgressStep.BALANCE_DONE:
            continue
        try:
            registry.append_event(
                scope_id=scope,
                stream_id=_loan_case_stream_id(case_id),
                event_type=ev.step.value,
                data=ev.model_dump(mode="json"),
                idempotency_key=f"balance-done:{case_id}:{idx}",
            )
        except Exception:  # noqa: BLE001 — 이벤트 기록 실패가 상환 기록을 막지 않는다
            pass


def _parse_last_event_id(request: Request, after: int) -> int:
    """SSE 재연결 위치 — Last-Event-ID 헤더(우선) 또는 `after` 쿼리. 음수·비정수는 400."""
    header = request.headers.get("last-event-id")
    if header is None:
        if after < 0:
            raise HTTPException(400, "after는 0 이상이어야 해요")
        return int(after)
    try:
        value = int(header.strip())
    except ValueError as e:
        raise HTTPException(400, "Last-Event-ID가 올바르지 않아요") from e
    if value < 0:
        raise HTTPException(400, "Last-Event-ID가 올바르지 않아요")
    return value


def _persisted_balance_events(request: Request, case_id: str, after_id: int) -> list[dict] | None:
    """EventLogRegistry에 저장된 이 사건의 balance.done 이벤트. 로그를 못 읽으면 None(폴백)."""
    try:
        registry = _event_registry(request)
        rows = registry.list_events(
            _event_scope(request), _loan_case_stream_id(case_id), after_event_id=after_id
        )
    except Exception:  # noqa: BLE001 — 영속 로그를 못 읽으면 기존 메모리 이벤트로 폴백
        return None
    return [
        ev
        for ev in rows
        if ev.get("event_type") == ProgressStep.BALANCE_DONE.value
        and (ev.get("data") or {}).get("case_id") == case_id
    ]


@router.post("/loans", status_code=201)
def create_loan(body: LoanIn, store: Store):
    """약속 등록. 원금·상환일·이자 근거·송금 여부가 다 있어야 진행 중(active)이 된다 (S10)."""
    return _run(svc.create_loan, store, body.model_dump())


@router.post("/loans/installment-plan")
def preview_installment_plan(body: InstallmentPlanIn):
    """저장 전 분할 상환 계획 미리보기 (F05-03). 이자·원금 배분을 결정형 규칙으로 계산한다."""
    return _run(svc.preview_installment_plan, body.model_dump())


@router.put("/loans/{loan_id}/interest-total")
def set_interest_total(loan_id: str, body: InterestTotalIn, store: Store):
    """둘이 정한 이자 총액. 한 번에 갚는 약속은 이 값이 있어야 완료할 수 있다 (F05-03)."""
    return _run(svc.set_interest_total, store, loan_id, body.amount, body.expected_terms_version)


@router.get("/loans/{loan_id}/installment-plan")
def get_installment_plan(loan_id: str, store: Store, as_of: date | None = None):
    """저장한 약속의 분할 상환 계획과 기록된 회차 (F05-03)."""
    return _run(svc.installment_plan_for, store, loan_id, as_of=as_of)


@router.get("/loans")
def list_loans(store: Store):
    return [svc.view(store, x) for x in svc.list_loans(store)]


@router.post("/loans/read-capture")
def read_capture(
    request: Request,
    store: Store,
    file: Annotated[UploadFile, File()],
    consent_external: Annotated[bool, Form()] = False,
):
    """카톡 캡처에서 글자만 읽어 돌려준다. 사진도 읽은 글도 저장하지 않는다.

    이용권 문서 인식과 같은 크기·형식 검사, 외부 전송 동의(428), 유료 호출 한도(429)를 쓴다.
    이미지 보정·인식이 오래 걸려 동기 함수로 둔다(다른 요청을 막지 않게).
    """
    settings = get_settings()
    max_bytes = int(getattr(request.app.state, "max_upload_bytes", settings.max_upload_bytes))
    data = file.file.read(max_bytes + 1)

    def fail(status: int, code: str, detail: str, **headers) -> JSONResponse:
        return JSONResponse({"error": code, "detail": detail}, status_code=status, headers=headers)

    try:
        name, mime = ocr.validate_upload(file.filename, file.content_type, data, max_bytes)
    except ocr.UploadRejected as e:
        return fail(e.status, e.code, e.detail)
    if mime not in ocr.IMAGE_MIMES:
        return fail(415, "image_only", "캡처 사진(JPG·PNG·WEBP)만 읽을 수 있어요")
    parser = getattr(request.app.state, "pass_parser", None) or ocr.make_parser(settings)
    if (
        ocr.parser_meta(parser)["external"]
        and settings.ocr_external_consent_required
        and not consent_external
    ):
        return fail(
            428, "external_ocr_consent_required", "사진을 외부 AI로 보내기 전에 동의가 필요해요."
        )
    if ocr_guard.is_paid_parser(parser):
        limits = ocr_guard.limits_from(settings, getattr(request.app.state, "ocr_limits", None))
        try:
            ocr_guard.reserve_ocr_call(store, as_of=now(), limits=limits)
        except ocr_guard.OcrBudgetExceeded as e:
            return fail(e.status, e.code, e.detail, **{"Retry-After": str(e.retry_after)})
        # 서비스 전체 한도는 파서가 실제 호출 직전에 차감한다(여기서는 사용자별 횟수만)
        usage_hook(store, "ocr_calls", 1, settings=settings, charge_global=False)
    image, _ = image_prep.preprocess_image(
        data, mime, max_dim=settings.ocr_max_image_dim, blur_threshold=settings.ocr_blur_threshold
    )
    parsed = parser.parse(image, mime, name)
    text, _ = ocr_guard.mask_pii((parsed.text or "").strip())
    if not text or not parsed.measured:
        return fail(
            422, "capture_unreadable", "글자를 읽지 못했어요. 내용을 직접 붙여 넣어 주세요."
        )
    return {"text": text, "saved": False}


@router.get("/loans/{loan_id}")
def get_loan(loan_id: str, store: Store):
    def go():
        loan = svc.get_loan(store, loan_id)
        return {**svc.view(store, loan), "cases": svc.list_cases(store, loan_id)}

    return _run(go)


@router.patch("/loans/{loan_id}/terms")
def update_terms(loan_id: str, body: TermsIn, store: Store):
    """빈 조건 채우기 또는 양측이 합의한 변경. 진행 중 약속이면 조건 버전 +1, 대기 결과물 무효."""
    return _run(svc.update_terms, store, loan_id, body.model_dump(exclude_unset=True))


@router.put("/loans/{loan_id}/preference")
def set_preference(loan_id: str, body: PreferenceIn, store: Store):
    extra: dict = {"goal": body.goal} if "goal" in body.model_fields_set else {}
    if body.expected_version is not None:
        extra["expected_version"] = body.expected_version
    return _run(svc.set_preference, store, loan_id, body.reminder, body.tone, **extra)


@router.post("/loans/deadline-tick")
def deadline_tick(body: TickIn, store: Store):
    """기한 점검 (DEADLINE_TICK). 새 D-3·D0 이벤트만 판단한다. 같은 시점은 다시 만들지 않는다."""
    return _run(svc.deadline_tick, store, body.as_of, body.replay_id)


@router.post("/loans/{loan_id}/responses")
def respond(loan_id: str, body: ResponseIn, store: Store):
    """상대 B의 응답 (모의). 예정·갚았다는 말·날짜 조정. 원장은 응답만으로 바뀌지 않는다."""
    return _run(svc.respond, store, loan_id, body.model_dump())


@router.post("/loans/{loan_id}/messages")
def submit_message(loan_id: str, body: MessageIn, store: Store):
    """차용 대화 한 마디 (모의 입력). 상환일 변경 요청만 사실로 뽑고, 원장·이자는 바꾸지 않는다."""
    return _run(svc.submit_message, store, loan_id, body.model_dump())


@router.post("/loans/{loan_id}/repayments")
def add_repayment(loan_id: str, body: RepaymentIn, request: Request, store: Store):
    result = _run(svc.add_repayment, store, loan_id, body.model_dump())
    _mirror_balance_done(request, store, result)
    return result


@router.post("/loans/{loan_id}/repayments/{repayment_id}/revoke")
def revoke_repayment(loan_id: str, repayment_id: str, request: Request, store: Store):
    result = _run(svc.revoke_repayment, store, loan_id, repayment_id)
    _mirror_balance_done(request, store, result)
    return result


@router.post("/loans/{loan_id}/confirmations")
def confirm(loan_id: str, body: ConfirmIn, store: Store):
    """양측 확인. 같은 상환 버전·해시에 두 쪽 모두 confirm이면 약속 완료 (S13)."""
    return _run(svc.confirm, store, loan_id, body.model_dump())


@router.get("/loan-cases")
def loan_cases(store: Store, loan_id: str | None = None):
    return svc.list_cases(store, loan_id)


@router.get("/loan-cases/{case_id}/stream")
def loan_case_stream(
    case_id: str, request: Request, store: Store, after: int = 0
) -> StreamingResponse:
    """차용 상환·취소로 잔액을 실제로 계산한 단계(SSE). 지나간 단계를 보내고 닫는다 (UI-12).

    Track C EventLogRegistry에 기록된 balance.done은 `id: <event_id>`와 함께 보내고,
    `Last-Event-ID` 헤더(또는 `after`) 이후 이벤트만 이어 보내 재연결 때 중복·누락을 막는다.
    영속 로그에 이 사건이 없거나 못 읽으면 기존처럼 세션 저장소의 메모리 진행 이벤트를 보낸다.
    """
    hit = store.get_doc(svc.CASE, case_id)
    events = store.events_of(case_id)
    if hit is None and not events:
        raise HTTPException(404, f"차용 사건 없음: {case_id}")
    after_id = _parse_last_event_id(request, after)
    persisted = _persisted_balance_events(request, case_id, after_id)

    def gen():
        yield "retry: 2000\n\n"
        if persisted:
            for ev in persisted:
                payload = json.dumps(ev["data"], ensure_ascii=False, separators=(",", ":"))
                yield f"id: {ev['event_id']}\nevent: {ev['event_type']}\ndata: {payload}\n\n"
            return
        if persisted is not None or after_id:
            return  # 영속 로그에 더 없음(또는 재연결 위치 이후 없음) → 다시 보내지 않는다
        for ev in events:
            yield f"event: {ev.step.value}\ndata: {ev.model_dump_json()}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


@router.post("/loan-cases/{case_id}/explain")
def explain_case(case_id: str, request: Request, store: Store):
    """왜 이 판단인지 (Deep Agents). 판단은 바뀌지 않는다. 키가 없으면 status=not_run."""
    model = getattr(request.app.state, "personal_model", None)
    return _run(explain.explain_case, store, model, case_id)


@router.get("/loan-artifacts/{artifact_id}")
def get_artifact(artifact_id: str, store: Store):
    return _run(lambda: svc._j(svc.get_artifact(store, artifact_id)))


@router.post("/loan-artifacts/{artifact_id}/approve")
def approve(artifact_id: str, store: Store):
    """모의 발송함에 1건 (실제로는 보내지 않음). 여러 번 눌러도 1건."""
    return _run(svc.approve_artifact, store, artifact_id)


@router.post("/loan-artifacts/{artifact_id}/decline")
def decline(artifact_id: str, store: Store):
    """이번 기한에는 보내지 않기. 같은 기한의 다음 점검은 조용히 넘어간다."""
    return _run(svc.decline_artifact, store, artifact_id)


@router.get("/loan-outbox")
def loan_outbox(store: Store):
    return svc.list_outbox(store)
