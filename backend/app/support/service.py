"""고객 문의 티켓 · 신고(분쟁 포함) 접수 서비스 (B17).

- 문의(티켓): 접수 → 처리 중 → 답변 → 해결. 담당자 처리 상태가 바뀌면 작성자 세션에 알림이 간다.
- 신고: 상시 접수(시간 제한 없음). 대상 유형과 사유를 받아 접수하고 SLA 마감 시각을 돌려준다.
  거래 분쟁은 별도 상태(``dispute_received``)로 접수하고 SLA 24시간을 붙인다.
- 자유 문구(사유·상세·답변)는 공개 마스킹 뒤 개인정보 패턴이 남으면 저장하지 않는다(fail-closed).
- 접수 건은 ``SupportRegistry``(메모리/PG)에만 두고, 알림은 작성자의 세션 저장소에 넣는다.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.v15.common import KST, now_kst

COLLECTION_TICKET = "ticket"
COLLECTION_TICKET_EVENT = "ticket_event"
COLLECTION_REPORT = "report"
COLLECTION_REPORT_EVENT = "report_event"

TICKET_CATEGORIES = ("inquiry", "bug", "payment", "account", "other")
TICKET_STATUSES = ("received", "in_progress", "answered", "resolved", "closed")
TICKET_SLA_HOURS = 24

REPORT_TARGET_TYPES = (
    "listing",
    "user",
    "chat",
    "price_report",
    "price_sample",
    "price_comment",
    "community",
    "transaction",
)
REPORT_CATEGORIES = ("abuse", "dispute", "fraud", "spam", "other")
ABUSE_SLA_HOURS = 48
DISPUTE_SLA_HOURS = 24
REPORT_STATUSES = ("received", "dispute_received", "reviewing", "resolved", "rejected")
OPEN_STATUSES = ("received", "in_progress", "dispute_received", "reviewing")
ADMIN_DONE_LIMIT = 50

# 알림 문구에 쓰는 상태 이름
_STATUS_LABEL = {
    "received": "접수됨",
    "in_progress": "확인 중",
    "answered": "답변 완료",
    "resolved": "해결됨",
    "closed": "종료",
    "reviewing": "확인 중",
    "rejected": "반려됨",
}

SUPPORT_RECEIVED_CODE = "SUPPORT_RECEIVED"
SUPPORT_REPLY_CODE = "SUPPORT_REPLY"
REPORT_RECEIVED_CODE = "REPORT_RECEIVED"
REPORT_STATUS_CODE = "REPORT_STATUS"


class SupportError(Exception):
    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


class TicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(default="inquiry")
    subject: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=2000)


class TicketStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(min_length=1, max_length=20)
    reply: str | None = Field(default=None, max_length=2000)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_type: str = Field(min_length=1, max_length=30)
    target_id: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=1, max_length=300)
    details: str | None = Field(default=None, max_length=2000)
    category: str = Field(default="abuse")
    transaction_id: str | None = Field(default=None, max_length=120)
    listing_id: str | None = Field(default=None, max_length=120)


class ReportStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(min_length=1, max_length=20)
    resolution: str | None = Field(default=None, max_length=1000)


def _iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).astimezone(KST).isoformat()


def _mask(text: str | None, *, label: str, max_len: int = 2000) -> str | None:
    if text is None:
        return None
    from app.market.community import mask_or_fail
    from app.market.service import MarketError

    try:
        return mask_or_fail(text, label=label, max_len=max_len)
    except MarketError as e:
        raise SupportError(e.status, e.code, e.detail) from e


def _notify(
    store,
    *,
    notification_id: str,
    code: str,
    title: str,
    body: str,
    target: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> bool:
    if store is None:
        return False
    from app.notifications import store as nstore

    record = {
        "notification_id": notification_id,
        "code": code,
        "kind": "info",
        "title": title,
        "body": body,
        "target": target,
        "created_at": _iso(),
        "meta": {"idempotency_key": notification_id, **(meta or {})},
    }
    return nstore.put_notification(store, record)


def _editable(reg, collection: str, key: str) -> dict[str, Any]:
    """담당자가 처리할 접수 건. 작성자가 지운 건은 답을 받을 사람이 없으므로 막는다."""
    row = reg.get(collection, key)
    if row is None:
        raise SupportError(404, "not_found", "접수 건을 찾을 수 없어요")
    if row.get("anonymized_at"):
        raise SupportError(
            409, "record_anonymized", "작성자가 계정이나 기록을 지워 내용이 삭제된 접수 건이에요"
        )
    return row


# ---------------------------------------------------------------- 담당자 화면


def admin_inbox(reg) -> dict[str, Any]:
    """담당자가 볼 문의·신고 전체. 처리할 건은 기한이 급한 순, 끝난 건은 최근 순으로 자른다.

    작성자 식별자는 싣지 않고 계정인지 비회원인지만 알린다.
    """
    rows = [
        {
            **view(row),
            "owner_kind": str(row.get(f"{who}_principal") or "").split(":", 1)[0],
            "anonymized": bool(row.get("anonymized_at")),
        }
        for collection, who, view in (
            (COLLECTION_TICKET, "owner", _ticket_view),
            (COLLECTION_REPORT, "reporter", _report_view),
        )
        for row in reg.list(collection)
    ]
    is_open = [r["status"] in OPEN_STATUSES and not r["anonymized"] for r in rows]
    todo = [r for r, o in zip(rows, is_open, strict=True) if o]
    done = [r for r, o in zip(rows, is_open, strict=True) if not o]
    todo.sort(key=lambda r: str(r["sla_due_at"] or ""))
    done.sort(key=lambda r: str(r["updated_at"] or ""), reverse=True)
    return {"open": todo, "done": done[:ADMIN_DONE_LIMIT], "done_total": len(done)}


# ---------------------------------------------------------------- 문의 티켓


def create_ticket(
    reg,
    *,
    principal: str,
    session_id: str,
    owner_store: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    try:
        body = TicketIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise SupportError(422, "invalid_ticket", f"문의 내용이 올바르지 않아요: {e}") from e
    category = body.category.strip().lower()
    if category not in TICKET_CATEGORIES:
        raise SupportError(
            422,
            "invalid_category",
            f"문의 분류는 {', '.join(TICKET_CATEGORIES)} 중 하나여야 해요",
        )
    now = now_kst()
    due = now + timedelta(hours=TICKET_SLA_HOURS)
    tid = new_id("tkt")
    row = {
        "ticket_id": tid,
        "kind": "support_ticket",
        "category": category,
        "subject": _mask(body.subject.strip(), label="문의 제목", max_len=120),
        "body": _mask(body.body.strip(), label="문의 내용", max_len=2000),
        "status": "received",
        "owner_principal": principal,
        "owner_session_id": session_id,
        "sla_due_at": due.isoformat(),
        "sla_hours": TICKET_SLA_HOURS,
        "events": [],
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    reg.put(COLLECTION_TICKET, tid, row)
    _notify(
        owner_store,
        notification_id=f"ntf-support-received-{tid}",
        code=SUPPORT_RECEIVED_CODE,
        title="문의가 접수됐어요",
        body=f"문의 번호 {tid}. 보통 {TICKET_SLA_HOURS}시간 안에 답변드려요.",
        target={"type": "support_ticket", "ticket_id": tid},
        meta={"sla_due_at": row["sla_due_at"], "category": category},
    )
    return _ticket_view(row)


def _ticket_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticket_id": row["ticket_id"],
        "kind": "support_ticket",
        "category": row.get("category"),
        "subject": row.get("subject"),
        "body": row.get("body"),
        "status": row.get("status"),
        "sla_due_at": row.get("sla_due_at"),
        "sla_hours": row.get("sla_hours"),
        "events": list(row.get("events") or []),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "resolved_at": row.get("resolved_at"),
    }


def list_tickets(reg, *, principal: str, admin: bool = False) -> dict[str, Any]:
    rows = reg.list(COLLECTION_TICKET)
    if not admin:
        rows = [r for r in rows if r.get("owner_principal") == principal]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_ticket_view(r) for r in rows]}


def get_ticket(reg, ticket_id: str, *, principal: str, admin: bool = False) -> dict[str, Any]:
    row = reg.get(COLLECTION_TICKET, ticket_id)
    if row is None:
        raise SupportError(404, "ticket_not_found", "문의를 찾을 수 없어요")
    if not admin and row.get("owner_principal") != principal:
        raise SupportError(403, "forbidden", "이 문의에 접근할 수 없어요")
    return _ticket_view(row)


def update_ticket_status(
    reg,
    ticket_id: str,
    *,
    payload: dict[str, Any],
    sessions: Any = None,
) -> dict[str, Any]:
    """담당자 처리 상태 변경. 바뀌면 작성자 세션에 답변 알림을 넣는다."""
    if reg.get(COLLECTION_TICKET, ticket_id) is None:
        raise SupportError(404, "ticket_not_found", "문의를 찾을 수 없어요")
    try:
        body = TicketStatusIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise SupportError(422, "invalid_status", f"상태 변경이 올바르지 않아요: {e}") from e
    status = body.status.strip().lower()
    if status not in TICKET_STATUSES:
        raise SupportError(422, "invalid_status", f"허용되지 않은 상태예요: {status}")
    now = now_kst()
    reply = _mask(body.reply, label="답변", max_len=2000) if body.reply else None
    with reg.lock:  # 계정 삭제가 지운 내용을 옛 사본으로 덮어쓰지 않게 읽기와 저장을 묶는다
        row = _editable(reg, COLLECTION_TICKET, ticket_id)
        events = list(row.get("events") or [])
        events.append(
            {
                "event_id": new_id("tev"),
                "status": status,
                "reply": reply,
                "at": now.isoformat(),
                "actor": "staff",
            }
        )
        row["events"] = events
        row["status"] = status
        row["updated_at"] = now.isoformat()
        if status == "resolved":
            row["resolved_at"] = now.isoformat()
        reg.put(COLLECTION_TICKET, ticket_id, row)

    notified = False
    if reply:
        owner_store = None
        if sessions is not None and row.get("owner_session_id"):
            owner_store = sessions.store_for_session_id(str(row["owner_session_id"]))
        notified = _notify(
            owner_store,
            notification_id=f"ntf-support-reply-{ticket_id}-{len(events)}",
            code=SUPPORT_REPLY_CODE,
            title="문의에 답변이 왔어요",
            body=(f"문의 번호 {ticket_id} · {_STATUS_LABEL[status]}. 앱에서 답변을 확인해 주세요."),
            target={"type": "support_ticket", "ticket_id": ticket_id},
            meta={"status": status, "has_reply": True},
        )
    view = _ticket_view(row)
    view["notification_created"] = notified
    return view


# ---------------------------------------------------------------- 신고·분쟁 접수


def create_report(
    reg,
    *,
    principal: str,
    session_id: str,
    owner_store: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    try:
        body = ReportIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise SupportError(422, "invalid_report", f"신고 내용이 올바르지 않아요: {e}") from e
    target_type = body.target_type.strip().lower()
    if target_type not in REPORT_TARGET_TYPES:
        raise SupportError(
            422,
            "invalid_target_type",
            f"신고 대상은 {', '.join(REPORT_TARGET_TYPES)} 중 하나여야 해요",
        )
    category = body.category.strip().lower()
    if category not in REPORT_CATEGORIES:
        raise SupportError(
            422, "invalid_category", f"신고 분류는 {', '.join(REPORT_CATEGORIES)} 중 하나여야 해요"
        )
    is_dispute = category == "dispute" or bool(body.transaction_id) or target_type == "transaction"
    now = now_kst()
    sla_hours = DISPUTE_SLA_HOURS if is_dispute else ABUSE_SLA_HOURS
    due = now + timedelta(hours=sla_hours)
    status = "dispute_received" if is_dispute else "received"
    rid = new_id("rpt")
    row = {
        "report_id": rid,
        "kind": "abuse_report",
        "category": category,
        "flow": "dispute" if is_dispute else "abuse",
        "target_type": target_type,
        "target_id": body.target_id,
        "transaction_id": body.transaction_id,
        "listing_id": body.listing_id or (body.target_id if target_type == "listing" else None),
        "reason": _mask(body.reason.strip(), label="신고 사유", max_len=300),
        "details": _mask(body.details, label="신고 상세", max_len=2000),
        "status": status,
        "sla_due_at": due.isoformat(),
        "sla_hours": sla_hours,
        "reporter_principal": principal,
        "reporter_session_id": session_id,
        "steps": (
            ["dispute_received", "reviewing", "resolved"]
            if is_dispute
            else ["received", "reviewing", "resolved"]
        ),
        "events": [],
        "always_open": True,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    reg.put(COLLECTION_REPORT, rid, row)
    _notify(
        owner_store,
        notification_id=f"ntf-report-received-{rid}",
        code=REPORT_RECEIVED_CODE,
        title="신고가 접수됐어요",
        body=(
            f"접수 번호 {rid}. {'거래 분쟁으로' if is_dispute else '신고로'} 접수했고 "
            f"{sla_hours}시간 안에 처리 상태를 알려드려요."
        ),
        target={"type": "support_report", "report_id": rid},
        meta={"status": status, "sla_due_at": row["sla_due_at"], "flow": row["flow"]},
    )
    return _report_view(row)


def _report_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_id": row["report_id"],
        "accepted": True,
        "kind": "abuse_report",
        "category": row.get("category"),
        "flow": row.get("flow"),
        "target_type": row.get("target_type"),
        "target_id": row.get("target_id"),
        "transaction_id": row.get("transaction_id"),
        "listing_id": row.get("listing_id"),
        "reason": row.get("reason"),
        "details": row.get("details"),
        "status": row.get("status"),
        "sla_due_at": row.get("sla_due_at"),
        "sla_hours": row.get("sla_hours"),
        "steps": list(row.get("steps") or []),
        "events": list(row.get("events") or []),
        "always_open": True,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "resolved_at": row.get("resolved_at"),
        "next_step": "처리 상태가 바뀌면 알림으로 알려드려요",
    }


def list_reports(reg, *, principal: str, admin: bool = False) -> dict[str, Any]:
    rows = reg.list(COLLECTION_REPORT)
    if not admin:
        rows = [r for r in rows if r.get("reporter_principal") == principal]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_report_view(r) for r in rows]}


def get_report(reg, report_id: str, *, principal: str, admin: bool = False) -> dict[str, Any]:
    row = reg.get(COLLECTION_REPORT, report_id)
    if row is None:
        raise SupportError(404, "report_not_found", "신고를 찾을 수 없어요")
    if not admin and row.get("reporter_principal") != principal:
        raise SupportError(403, "forbidden", "이 신고에 접근할 수 없어요")
    return _report_view(row)


def update_report_status(
    reg,
    report_id: str,
    *,
    payload: dict[str, Any],
    sessions: Any = None,
) -> dict[str, Any]:
    if reg.get(COLLECTION_REPORT, report_id) is None:
        raise SupportError(404, "report_not_found", "신고를 찾을 수 없어요")
    try:
        body = ReportStatusIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise SupportError(422, "invalid_status", f"상태 변경이 올바르지 않아요: {e}") from e
    status = body.status.strip().lower()
    if status not in ("reviewing", "resolved", "rejected"):
        raise SupportError(
            422, "invalid_status", "처리 상태는 reviewing·resolved·rejected 중 하나예요"
        )
    now = now_kst()
    resolution = (
        _mask(body.resolution, label="처리 결과", max_len=1000) if body.resolution else None
    )
    with reg.lock:  # 문의와 같은 이유로 읽기와 저장을 묶는다
        row = _editable(reg, COLLECTION_REPORT, report_id)
        events = list(row.get("events") or [])
        events.append(
            {
                "event_id": new_id("rev"),
                "status": status,
                "resolution": resolution,
                "at": now.isoformat(),
            }
        )
        row["events"] = events
        row["status"] = status
        row["updated_at"] = now.isoformat()
        if status in ("resolved", "rejected"):
            row["resolved_at"] = now.isoformat()
        reg.put(COLLECTION_REPORT, report_id, row)
    owner_store = None
    if sessions is not None and row.get("reporter_session_id"):
        owner_store = sessions.store_for_session_id(str(row["reporter_session_id"]))
    notified = _notify(
        owner_store,
        notification_id=f"ntf-report-status-{report_id}-{len(events)}",
        code=REPORT_STATUS_CODE,
        title="신고 처리 상태가 바뀌었어요",
        body=f"접수 번호 {report_id} · {_STATUS_LABEL[status]}.",
        target={"type": "support_report", "report_id": report_id},
        meta={"status": status, "sla_due_at": row.get("sla_due_at")},
    )
    view = _report_view(row)
    view["notification_created"] = notified
    return view


# 컬렉션별 (접수 번호 필드, 작성자 필드 접두사, 지울 내용 필드, 이력에서 지울 필드, 요약 이름)
_OWNED = (
    (COLLECTION_TICKET, "ticket_id", "owner", ("subject", "body"), "reply", "tickets"),
    (
        COLLECTION_REPORT,
        "report_id",
        "reporter",
        ("reason", "details", "target_id", "transaction_id", "listing_id"),
        "resolution",
        "reports",
    ),
)


def anonymize_owner(
    reg, *, principals: Iterable[str] = (), session_ids: Iterable[str | None] = ()
) -> dict[str, int]:
    """계정·세션이 지워질 때 그 사용자가 낸 문의·신고의 식별자와 내용을 지운다.

    - 접수 번호·분류·처리 상태·시각만 남긴다. 답변·처리 결과도 원문을 인용할 수 있어 지운다
    - 신고 대상·거래·매물 번호는 사용자가 넣는 자유 입력값이고 당사자를 가리키므로 지운다
    - principal과 데이터 세션 중 하나라도 맞으면 그 사용자의 접수 건으로 본다
    - 다른 사용자가 낸 문의·신고는 건드리지 않는다
    """
    summary = {"tickets_anonymized": 0, "reports_anonymized": 0}
    names, sids = [p for p in principals if p], [s for s in session_ids if s]
    if not names and not sids:
        return summary
    at = _iso()
    tombstone = f"deleted:{secrets.token_hex(6)}"
    with reg.lock:
        for collection, id_key, who, content_keys, event_text, label in _OWNED:
            owners = {f"{who}_principal": names, f"{who}_session_id": sids}
            for row in reg.list_owned(collection, owners):
                row[f"{who}_principal"] = tombstone
                row[f"{who}_session_id"] = None
                for key in content_keys:
                    row[key] = None
                for event in row.get("events") or []:
                    event[event_text] = None
                row["anonymized_at"] = at
                reg.put(collection, row[id_key], row)
                summary[f"{label}_anonymized"] += 1
    return summary


def anonymize_sessions(reg, session_ids: Iterable[str]) -> None:
    """만료된 게스트 세션 정리용 (``sessions.on_guest_expired``). 묶음마다 한 세션씩 익명화한다.

    한 번에 처리하면 서로 다른 게스트가 같은 tombstone을 받아 한 사람처럼 보인다.
    """
    for sid in session_ids:
        anonymize_owner(reg, session_ids=[sid])


def transfer_guest(reg, *, guest_session_id: str, principal: str, session_id: str) -> int:
    """게스트로 낸 문의·신고를 로그인한 계정으로 옮긴다 (다른 게스트 데이터 승계와 같은 규칙).

    기존 계정에 로그인하면 게스트 세션이 합쳐져 사라지므로, 옮기지 않으면 계정을 삭제해도 남는다.
    """
    moved = 0
    with reg.lock:
        for collection, id_key, who, *_ in _OWNED:
            for row in reg.list_owned(collection, {f"{who}_session_id": [guest_session_id]}):
                row[f"{who}_principal"] = principal
                row[f"{who}_session_id"] = session_id
                reg.put(collection, row[id_key], row)
                moved += 1
    return moved


def admin_token_matches(provided: str | None, configured: str | None) -> bool:
    configured = str(configured or "")
    if provided is None or not configured:
        return False
    # str끼리는 ASCII가 아니면 TypeError가 나므로 바이트로 비교한다
    return secrets.compare_digest(provided.encode("utf-8"), configured.encode("utf-8"))


__all__ = [
    "ABUSE_SLA_HOURS",
    "DISPUTE_SLA_HOURS",
    "REPORT_STATUSES",
    "SupportError",
    "TICKET_STATUSES",
    "admin_inbox",
    "admin_token_matches",
    "anonymize_owner",
    "anonymize_sessions",
    "create_report",
    "create_ticket",
    "get_report",
    "get_ticket",
    "list_reports",
    "list_tickets",
    "transfer_guest",
    "update_report_status",
    "update_ticket_status",
]
