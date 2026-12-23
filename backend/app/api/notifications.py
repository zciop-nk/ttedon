"""알림함 G3 · 발송 정책 · 유예/스누즈 큐 (Wave 3 / 09).

알림을 두 겹으로 보여 준다.
1) 사건·차용·환불 문서에서 파생한 항목: 알림 코드를 카탈로그(N01–N50)로 옮겨 쓴다
   - 운영 종료 N20 · 공지 정정 N23 · 확인 필요 HOLD N24 · 요청서 준비 N25 · 요청서 무효화 N26
   - 유효기간 N09/N10 (스케줄러 저장본) · 상환 D-3/D0 N36/N37 · 환불 예정일 경과 N28
2) 스케줄러·라우터·등록/환불 흐름이 저장한 알림(docs kind `notification`)을 합친다

- 같은 notification_id(ntf-{case_id})는 파생 항목을 우선한다 (거절·정정·해결을 파생이 판단)
- 정정·대체된 사건의 옛 N20·N28, 해결된 이용권의 옛 공지·기한 알림은 뺀다
- `GET /api/notifications` 응답 계약 {items, unread} 와 항목 모양
  (notification_id, code, kind, title, body, target, created_at, read)을 그대로 유지한다
- 유예/스누즈는 docs kind `notif_defer`에 영속 저장한다. user_snooze 중인 항목은
  지금(at) 알림함에서 숨기고 defer_until이 지나면 다시 보인다
- dispatch는 Wave 1의 PersonalProfile/pass_pref(조용한 시간·일일 한도)를 먼저 보고,
  보내지 못한 일반 알림은 사유(quiet_hours/daily_limit)와 함께 큐에 남긴다
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.approval.store import now
from app.loans import service as loans
from app.notifications import catalog as cat
from app.notifications import policy
from app.notifications import store as nstore
from app.passes.refund_check import list_checks
from app.personal import service as personal
from app.schemas import (
    Decision,
    DraftStatus,
    NoticeType,
    QuietHours,
    ReasonCode,
    RefundCheckStatus,
)

from .deps import Store

router = APIRouter(prefix="/api", tags=["notifications"])

READ = nstore.READ
CONFIRM_TITLE = cat.title_for("N24")
STATUS_CLOSED_TITLE = "다니던 곳이 폐업한 것으로 조회돼요"


def _pass_settled(store, pass_id: str | None) -> bool:
    if not pass_id:
        return False
    p = store.get_pass(pass_id)
    return p is not None and p.is_settled()


def _notice_items(store) -> list[dict]:
    out: list[dict] = []
    for c in store.list_cases():
        if c.decision is Decision.SILENT:
            continue
        if store.successor_case(c.case_id) is not None:
            continue  # 정정으로 새 사건이 생기면 이전 사건 자체는 최신 사건으로 대체된다
        if _pass_settled(store, c.pass_id):
            continue  # 해결된 이용권의 옛 공지 알림은 뺀다 (H9 '받았어요' → N20 정리)
        drafts = store.drafts_of(c)
        if drafts and all(d.status is DraftStatus.REJECTED for d in drafts):
            continue  # 사용자가 모두 거절
        closure = (
            c.classification is not None and c.classification.notice_type is NoticeType.CLOSURE
        )
        # 사업자 상태 조회로 공지 없이 폐업이 확인된 사건(#49)도 운영 종료 위험 알림 N20이다
        status_closed = ReasonCode.STATUS_CLOSED_NO_NOTICE in c.reasons
        hold = c.decision is Decision.HOLD
        pending = [
            d for d in drafts if d.status in (DraftStatus.PENDING_APPROVAL, DraftStatus.APPROVED)
        ]
        notice = store.get_notice(c.notice_id)
        corrected = notice is not None and notice.corrects_notice_id is not None
        if corrected:
            code, kind = "N23", ("confirm" if hold else "action")
        elif hold:
            code, kind = "N24", "confirm"
        elif closure or status_closed:
            code, kind = "N20", "action"
        elif c.decision is Decision.ACTION and pending:
            code, kind = "N25", "confirm"
        else:
            continue  # 이번 범위의 공지 알림: N20 · N23 · N24 · N25
        out.append(
            {
                "notification_id": f"ntf-{c.case_id}",
                "code": code,
                "kind": kind,
                "title": STATUS_CLOSED_TITLE
                if code == "N20" and status_closed and not closure
                else cat.title_for(code),
                "body": c.summary,
                "target": {"type": "case", "case_id": c.case_id, "pass_id": c.pass_id},
                "created_at": c.created_at.isoformat(),
            }
        )
    # N26 요청서 무효화: 정정으로 대기 중 초안이 무효가 됐고 새 초안이 아직 없을 때
    for c in store.list_cases():
        succ = store.successor_case(c.case_id)
        if succ is None:
            continue
        invalidated = [d for d in store.drafts_of(c) if d.status is DraftStatus.INVALIDATED]
        if not invalidated:
            continue
        succ_drafts = store.drafts_of(succ)
        if any(
            d.status in (DraftStatus.PENDING_APPROVAL, DraftStatus.APPROVED, DraftStatus.MOCK_SENT)
            for d in succ_drafts
        ):
            continue  # 새 초안이 준비되면 N25가 대신한다
        draft = invalidated[-1]
        out.append(
            {
                "notification_id": f"ntf-N26-{c.case_id}",
                "code": "N26",
                "kind": "confirm",
                "title": cat.title_for("N26"),
                "body": cat.body_for("N26"),
                "target": {
                    "type": "draft",
                    "draft_id": draft.draft_id,
                    "case_id": succ.case_id,
                    "pass_id": c.pass_id,
                },
                "created_at": draft.created_at.isoformat(),
            }
        )
    return out


def _loan_items(store) -> list[dict]:
    out = []
    current = {x.loan_id: x for x in loans.list_loans(store)}
    for row in loans.list_cases(store):
        case, meta = row["case"], row["meta"]
        loan = current.get(case["loan_id"])
        if case["decision"] == "SILENT" or meta["invalidated"] or loan is None:
            continue
        if meta["terms_version"] != loan.terms_version:
            continue  # 상환일 등 조건이 바뀌면 옛 알림은 빼고 새 기준으로
        if meta["kind"] == "terms":
            continue  # 사용자가 직접 입력한 결과는 알리지 않음 (화면에서 바로 보임)
        hold = case["decision"] == "HOLD"
        if meta["kind"] == "deadline" and not hold:
            if loan.status.value != "active":
                continue  # 상환 완료·취소
            if loans.get_pref(store, loan.loan_id) is None or not _reminder_on(store, loan.loan_id):
                continue  # 알림을 끔 (만든 뒤에 끈 경우 포함)
            arts = [loans.get_artifact(store, a) for a in case["artifact_ids"]]
            if any(a.status is DraftStatus.REJECTED for a in arts):
                continue  # 이번 기한은 보내지 않기로 함
            code = "N37" if meta.get("offset") == 0 else "N36"
        elif hold:
            code = "N24"  # 기존 HOLD → 카탈로그 N24 (확인이 필요한 소식)
        else:
            continue  # 차용의 다른 ACTION(상환 반영 등)은 이번 범위 밖
        out.append(
            {
                "notification_id": f"ntf-{case['case_id']}",
                "code": code,
                "kind": "confirm" if hold else "action",
                "title": cat.title_for(code),
                "body": case["summary"],
                "target": {"type": "loan", "loan_id": loan.loan_id, "case_id": case["case_id"]},
                "created_at": case["created_at"],
            }
        )
    return out


def _reminder_on(store, loan_id: str) -> bool:
    return loans.get_pref(store, loan_id).reminder_enabled is True


def _refund_items(store) -> list[dict]:
    """H9 환불 예정일 경과 확인 요청 (N28). 응답 전이고 정정·대체되지 않은 사건만."""
    out = []
    for chk in list_checks(store):
        if chk.status is not RefundCheckStatus.WAITING or chk.checked_event_id is None:
            continue  # 응답했거나('나중에' 포함) 아직 예정일이 지나지 않음
        if store.get_case(chk.case_id) is None or store.successor_case(chk.case_id) is not None:
            continue  # 정정·대체된 사건의 옛 N28은 자동 제외 (리뷰 P1-2)
        p = store.get_pass(chk.pass_id)
        if p is None or p.is_settled():
            continue  # 해결된 이용권은 조용히
        name = f"{p.business.name} {p.business.branch or ''}".strip()
        out.append(
            {
                "notification_id": f"ntf-refund-{chk.case_id}",
                "code": "N28",
                "kind": "confirm",
                "title": cat.title_for("N28"),
                "body": cat.body_for("N28", biz=name),
                "target": {
                    "type": "refund",
                    "case_id": chk.case_id,
                    "pass_id": chk.pass_id,
                    "expected_refund_on": chk.expected_refund_on.isoformat(),
                },
                "created_at": (chk.checked_at or chk.updated_at).isoformat(),
            }
        )
    return out


def _visible_stored(store, it: dict) -> bool:
    """저장된 알림이 지금도 보여야 하는지 (해결·초안 상태 반영)."""
    target = it.get("target") or {}
    kind = target.get("type")
    if kind in ("case", "loan"):
        return False  # 사건·차용에 붙은 저장본은 파생 항목이 보여 줄 때만 (api 모듈 머리말)
    code = it.get("code")
    if code in ("N09", "N10", "PASS_EXPIRY") and _pass_settled(store, target.get("pass_id")):
        return False  # 해결된 이용권의 기한 알림은 뺀다
    if code in ("OPP_REFUND", "OPP_TRANSFER") and _pass_settled(store, target.get("pass_id")):
        return False  # 해결된 이용권의 기회 알림은 뺀다
    if code == "N25":
        draft = store.get_draft(str(target.get("draft_id", "")))
        if draft is None or draft.status is not DraftStatus.PENDING_APPROVAL:
            return False  # 다시 준비한 초안도 발송·거절되면 N25는 끝난다
    if code == "N27":
        if _pass_settled(store, target.get("pass_id")):
            return False
        draft = store.get_draft(str(target.get("draft_id", "")))
        if draft is None or draft.status in (
            DraftStatus.REJECTED,
            DraftStatus.INVALIDATED,
            DraftStatus.SUPERSEDED,
        ):
            return False
    return True


# 화면 계약용 알림 안내: 우선순위·필요한 행동·관련 화면 진입 경로(서버 계산)
_ACTION_LABELS = {
    "N01": "등록한 이용권 확인하기",
    "N02": "빠진 이용권 정보 채우기",
    "N03": "인식 초안 확인하기",
    "N09": "이용권 기한 확인하기",
    "N10": "이용권 기한 확인하기",
    "N19": "할부 청구일 확인하기",
    "N20": "운영 종료 공지 확인하고 요청서 검토하기",
    "N23": "정정 공지 확인하기",
    "N24": "확인 필요한 자료 보기",
    "N25": "요청서 검토하고 승인하기",
    "N26": "새 요청서 확인하기",
    "N27": "보낸 요청의 답변 확인하기",
    "N28": "환불 받았는지 답하기",
    "N29": "남은 환불 확인하기",
    "N30": "해결 기록 보기",
    "N36": "상환일 확인하기",
    "N37": "상환일 확인하기",
    "OPP_REFUND": "환불 기회 보기",
    "OPP_TRANSFER": "양도 기회 보기",
    "OPP_PRICE": "가격 기회 보기",
}


def _route_of(target: dict) -> str | None:
    """알림 target에서 화면 진입 경로를 서버가 정한다 (화면마다 다르게 계산하지 않도록)."""
    if not isinstance(target, dict):
        return None
    case_id = target.get("case_id")
    pass_id = target.get("pass_id")
    loan_id = target.get("loan_id")
    kind = target.get("type")
    if kind == "refund" and case_id:
        return f"/cases/{case_id}/refund"
    if kind == "case" and case_id:
        return f"/cases/{case_id}"
    if kind == "loan" and loan_id:
        return f"/loans/{loan_id}"
    if kind in ("pass", "draft") and pass_id:
        return f"/passes/{pass_id}"
    if kind == "opportunity":
        route = target.get("route")
        return str(route) if route else None
    if case_id:
        return f"/cases/{case_id}"
    if pass_id:
        return f"/passes/{pass_id}"
    if loan_id:
        return f"/loans/{loan_id}"
    return None


def _enrich_notification(it: dict) -> dict:
    code = str(it.get("code") or "")
    entry = cat.CATALOG.get(code)
    it["priority"] = entry.priority if entry is not None else None  # P0~P4 (카탈로그)
    it["classification"] = entry.classification.value if entry is not None else None  # risk|general
    label = _ACTION_LABELS.get(code)
    if label is None:
        label = {"action": "알림 확인하기", "confirm": "확인 필요한 내용 답하기"}.get(
            it.get("kind"), "내용 확인하기"
        )
    it["action_label"] = label
    it["route"] = _route_of(it.get("target") or {})
    return it


def _all(store, *, at: datetime | None = None, filter_snooze: bool = True) -> list[dict]:
    derived = _notice_items(store) + _loan_items(store) + _refund_items(store)
    derived_ids = {it["notification_id"] for it in derived}
    stored = [
        it
        for it in nstore.list_items(store)
        if it["notification_id"] not in derived_ids and _visible_stored(store, it)
    ]
    items = derived + stored
    read = {doc_id for doc_id, _, _ in store.list_docs(READ)}
    for it in items:
        it["read"] = it["notification_id"] in read
        _enrich_notification(it)
    if filter_snooze:
        active = nstore.active_deferrals(store, at or now())
        hidden = {nid for nid, entry in active.items() if entry.get("reason") == "user_snooze"}
        items = [it for it in items if it["notification_id"] not in hidden]
    return sorted(items, key=lambda it: it["created_at"], reverse=True)


def _find(store, notification_id: str, at: datetime | None = None) -> dict | None:
    return next(
        (
            it
            for it in _all(store, at=at, filter_snooze=False)
            if it["notification_id"] == notification_id
        ),
        None,
    )


@router.get("/notifications")
def list_notifications(
    store: Store,
    at: Annotated[AwareDatetime | None, Query()] = None,
):
    """{items, unread}. unread = 배지 숫자. 비면 items=[] (빈 상태)."""
    items = _all(store, at=at)
    return {"items": items, "unread": sum(not it["read"] for it in items)}


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: str, store: Store):
    if _find(store, notification_id) is None:
        raise HTTPException(404, f"알림 없음: {notification_id}")
    with store.lock:
        if store.get_doc(READ, notification_id) is None:
            store.put_doc(READ, notification_id, {})
    return {"notification_id": notification_id, "read": True}


# ── 유예/스누즈 영속 큐 ─────────────────────────────────────────


class SnoozeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Literal["quiet_hours", "daily_limit", "user_snooze"] = "user_snooze"
    days: int | None = Field(default=None, ge=1, le=30)  # user_snooze일 때 (기본 7일)
    until: AwareDatetime | None = None  # 직접 지정 (지금보다 뒤여야 함)
    at: AwareDatetime | None = None  # 기준 시각 (비우면 지금 KST)


def _snooze_response(entry: dict, *, duplicate: bool = False) -> dict:
    return {
        "notification_id": entry["notification_id"],
        "reason": entry["reason"],
        "defer_until": entry["defer_until"],
        "code": entry.get("code"),
        "title": entry.get("title"),
        "queued": True,
        "duplicate": duplicate,
    }


@router.post("/notifications/{notification_id}/snooze")
def snooze_notification(
    notification_id: str,
    store: Store,
    body: SnoozeIn | None = None,
):
    """알림 하나를 유예/스누즈한다 (사유: quiet_hours/daily_limit/user_snooze).

    - user_snooze: defer_until까지 알림함에서 숨긴다 (기본 7일, 7일 간격 중복 억제)
    - quiet_hours: 조용한 시간 끝(아침)까지 미룬다
    - daily_limit: 다음 브리핑(아침)까지 미룬다
    같은 알림·같은 사유·같은 defer_until을 다시 보내면 한 줄을 유지하고 duplicate=true
    """
    req = body or SnoozeIn()
    at = req.at or now()
    item = _find(store, notification_id, at=at)
    if item is None:
        raise HTTPException(404, f"알림 없음: {notification_id}")
    quiet, _limit, _source = policy.settings_for_item(store, item)
    if req.until is not None:
        until = req.until
        if until <= at:
            return JSONResponse(
                {"error": "invalid_until", "detail": "유예 종료 시각은 지금보다 뒤여야 해요"},
                status_code=422,
            )
    elif req.reason == "user_snooze":
        until = policy.snooze_until(at, days=req.days or policy.DEFAULT_SNOOZE_DAYS)
    elif req.reason == "quiet_hours":
        until = (
            policy.quiet_hours_end(at, quiet)
            if policy.in_quiet_hours(at, quiet)
            else policy.next_quiet_start(at, quiet)
        )
    else:  # daily_limit
        until = policy.next_briefing(at, quiet)
    entry = {
        "notification_id": notification_id,
        "reason": req.reason,
        "defer_until": until.isoformat(),
        "code": item.get("code"),
        "title": item.get("title"),
        "body": item.get("body"),
        "target": item.get("target") or {},
        "created_at": at.isoformat(),
        "updated_at": at.isoformat(),
        "source": "user",
    }
    existing = nstore.get_deferral(store, notification_id)
    if (
        existing is not None
        and existing.get("reason") == req.reason
        and existing.get("defer_until") == entry["defer_until"]
    ):
        return _snooze_response(existing, duplicate=True)
    if existing is not None:
        entry["created_at"] = existing.get("created_at", entry["created_at"])
        # 같은 알림을 다시 미루면 새 종료 시각으로 한 줄만 바꾼다 (중복 억제)
        # user_snooze가 7일 안에 반복되면 마지막 요청 시각 기준 7일 뒤로만 연장한다
        if req.reason == "user_snooze" and existing.get("reason") == "user_snooze":
            prev = existing.get("defer_until")
            try:
                prev_until = datetime.fromisoformat(prev)
            except (TypeError, ValueError):
                prev_until = None
            if prev_until is not None and until < prev_until:
                entry["defer_until"] = prev_until.isoformat()
    saved = nstore.save_deferral(store, entry)
    return _snooze_response(saved)


@router.delete("/notifications/{notification_id}/snooze")
def clear_snooze(notification_id: str, store: Store):
    removed = nstore.delete_deferral(store, notification_id)
    return {"notification_id": notification_id, "cleared": removed}


@router.get("/notifications/queue")
def list_notification_queue(
    store: Store,
    at: Annotated[AwareDatetime | None, Query()] = None,
):
    """유예/스누즈 영속 큐. at 기준 active(아직 유예 중)와 due(곧 다시 볼 것)."""
    ref = at or now()
    entries = nstore.list_deferrals(store)
    active = nstore.active_deferrals(store, ref)
    return {
        "at": ref.isoformat(),
        "items": entries,
        "active": list(active.values()),
        "due": nstore.due_deferrals(store, ref),
    }


# ── 알림 설정 · 발송 정책(dispatch) ─────────────────────────────


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quiet_hours: QuietHours = Field(default_factory=QuietHours)
    daily_notification_limit: int = Field(default=policy.DEFAULT_DAILY_LIMIT, ge=0, le=10)


class DispatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: AwareDatetime | None = None  # 판단 시각. 비우면 지금(KST)
    commit: bool = True  # True면 보낸 알림·유예 큐를 저장한다
    push: bool = True  # 보낸 알림 중 푸시 채널이면 Web Push를 시도한다 (실패 시 인앱 폴백)


@router.get("/notifications/settings")
def get_notification_settings(store: Store):
    """기존 알림 설정 문서. PersonalProfile/pass_pref가 있으면 그쪽이 우선한다."""
    quiet, limit, _ = policy.settings_for_item(store, {})
    profile = personal.get_profile(store)
    return {
        "quiet_hours": quiet.model_dump(mode="json"),
        "daily_notification_limit": limit,
        "effective": policy.settings_for_items(store, []),
        "profile_version": int(profile.get("profile_version", 0)),
    }


@router.put("/notifications/settings")
def put_notification_settings(body: SettingsIn, store: Store):
    with store.lock:
        personal.patch_profile(
            store,
            {
                "quiet_hours": body.quiet_hours.model_dump(mode="json"),
                "daily_notification_limit": body.daily_notification_limit,
            },
        )
        store.put_doc(
            nstore.SETTINGS,
            "me",
            {
                "quiet_hours": body.quiet_hours.model_dump(mode="json"),
                "daily_notification_limit": body.daily_notification_limit,
            },
        )
    return get_notification_settings(store)  # GET과 같은 모양 (저장 후 복원 확인용)


def _last_delivered_map(store) -> dict[tuple[str, str], datetime]:
    out: dict[tuple[str, str], datetime] = {}
    for rec in nstore.delivery_records(store):
        target = rec.get("target") or {}
        key = (str(rec.get("code", "")), policy.target_key(target))
        at = rec["at_dt"]
        if key not in out or at > out[key]:
            out[key] = at
    return out


@router.post("/notifications/dispatch")
def dispatch_notifications(store: Store, request: Request, body: DispatchIn | None = None):
    """지금 알림 목록을 조용한 시간·일일 한도·최소 간격·유예 큐에 맞춰 보낼지 정한다.

    - Wave 1의 PersonalProfile/pass_pref(조용한 시간·일일 한도)를 먼저 반영한다
    - 위험(risk) 알림은 조용한 시간과 일일 한도를 예외로 바로 보낸다
    - 일반 알림은 조용한 시간이면 아침 9시로, 한도를 채웠으면 다음 아침으로 미루고 큐에 남긴다
    - 보낸 알림은 발송 기록(notif_delivery)에 남아 최소 간격·하루 한도에 쓰인다
    """
    req = body or DispatchIn()
    at = req.at or now()
    day = at.astimezone(policy.KST).date().isoformat()
    # #49: 판단(계획)과 기록을 한 잠금 안에서 한다. 연속 호출·동시 호출이 같은 알림을 두 번
    # 보내거나 하루 한도를 두 번 깎지 않게 한다 (store.lock은 RLock)
    store.lock.acquire()
    try:
        return _dispatch_locked(store, request, req, at, day)
    finally:
        store.lock.release()


def _dispatch_locked(store, request: Request, req: DispatchIn, at: datetime, day: str) -> dict:
    # 이미 보낸 알림(어느 날이든)은 already_sent로 다시 보내지 않는다 (#49 동일 알림 중복 발송 방지)
    ever_delivered = {rec.get("notification_id") for rec in nstore.delivery_records(store)}
    items = _all(store, at=at, filter_snooze=False)
    quiet_by_id: dict[str, QuietHours] = {}
    limit_by_id: dict[str, int] = {}
    for it in items:
        q, lim, _source = policy.settings_for_item(store, it)
        quiet_by_id[it["notification_id"]] = q
        limit_by_id[it["notification_id"]] = lim
    summary = policy.settings_for_items(store, items)
    active = nstore.active_deferrals(store, at)
    delivered_today = {
        it["notification_id"]
        for it in items
        if nstore.was_delivered_on(store, it["notification_id"], day)
    }
    sent_general_today = nstore.delivered_general_on(store, day)
    plans = policy.plan_delivery(
        items,
        at,
        quiet=QuietHours.model_validate(summary["quiet_hours"]),
        sent_general_today=sent_general_today,
        daily_limit=int(summary["daily_notification_limit"]),
        quiet_by_id=quiet_by_id,
        limit_by_id=limit_by_id,
        active_deferrals=active,
        was_delivered_today=delivered_today,
        last_delivered_at=_last_delivered_map(store),
        ever_delivered=ever_delivered,
    )
    by_id = {it["notification_id"]: it for it in items}
    delivered: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    push_results: list[dict[str, Any]] = []
    push_mod = getattr(request.app.state, "push", None)
    if push_mod is None:
        from app.notifications import push as push_mod
    settings = getattr(request.app.state, "settings", None)
    transport = getattr(request.app.state, "push_transport", None)
    now_at = now()
    with store.lock:
        for plan in plans:
            it = by_id[plan.notification_id]
            if plan.deliver:
                if req.commit:
                    nstore.record_delivery(
                        store,
                        notification_id=plan.notification_id,
                        code=str(it.get("code", "")),
                        target=it.get("target") or {},
                        classification=plan.classification.value,
                        at=at,
                    )
                    if nstore.get_deferral(store, plan.notification_id) is not None:
                        nstore.delete_deferral(store, plan.notification_id)
                delivered.append(
                    {
                        "notification_id": plan.notification_id,
                        "classification": plan.classification.value,
                        "reason": plan.reason,
                        "code": it["code"],
                        "title": it["title"],
                        "target": it.get("target") or {},
                    }
                )
                if req.push and push_mod is not None and push_mod.push_capable(it["code"]):
                    result = push_mod.send_notification(
                        store,
                        it,
                        settings=settings,
                        transport=transport,
                        at=now_at,
                    )
                    push_results.append(result)
            else:
                entry = {
                    "notification_id": plan.notification_id,
                    "classification": plan.classification.value,
                    "reason": plan.reason,
                    "defer_until": plan.defer_until.isoformat() if plan.defer_until else None,
                    "code": it["code"],
                    "title": it["title"],
                }
                held.append(entry)
                if (
                    req.commit
                    and plan.reason in ("quiet_hours", "daily_limit")
                    and plan.defer_until is not None
                    and plan.notification_id not in active
                ):
                    nstore.save_deferral(
                        store,
                        {
                            "notification_id": plan.notification_id,
                            "reason": plan.reason,
                            "defer_until": plan.defer_until.isoformat(),
                            "code": it.get("code"),
                            "title": it.get("title"),
                            "body": it.get("body"),
                            "target": it.get("target") or {},
                            "created_at": now_at.isoformat(),
                            "updated_at": now_at.isoformat(),
                            "source": "dispatch",
                        },
                    )
    return {
        "at": at.isoformat(),
        "quiet_hours": summary["quiet_hours"],
        "daily_notification_limit": summary["daily_notification_limit"],
        "overrides": summary["overrides"],
        "sent_general_today": sent_general_today,  # 이번 발송 전까지 오늘 보낸 일반 알림 수
        # 이번 발송을 기록한 뒤의 수 (commit=False면 기록하지 않으므로 그대로)
        "sent_general_after": nstore.delivered_general_on(store, day)
        if req.commit
        else sent_general_today,
        "delivered": delivered,
        "held": held,
        "queue": nstore.list_deferrals(store),
        "push": push_results,
    }
