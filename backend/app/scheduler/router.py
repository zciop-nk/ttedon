"""EventKind → Case/Notification 라우터 (Wave 2 / 03).

발생한 이벤트(EventEnvelope)를 실제 알림 저장소(app/notifications/store.py)에 기록한다.
- 같은 이벤트는 몇 번을 돌아도 알림이 하나만 생긴다 (notification_id가 사건·이벤트에서 결정적)
- 판정이 아직 없는 이벤트(처리 중인 공지 등)는 None을 돌려주고, 다음 tick에서 다시 본다
- 알림 ID는 기존 알림함(`app/api/notifications.py`) 파생 항목과 같은 규칙(`ntf-{case_id}`)을 써서
  이중 표시를 막는다
"""

from __future__ import annotations

from typing import Any

from app.loans import service as loans
from app.notifications import catalog as cat
from app.notifications.store import NotificationRecord, notification_id_for
from app.schemas import Decision, DraftStatus, EventEnvelope, EventKind, NoticeType, Route

CONFIRM_TITLE = cat.title_for("N24")


def _loan_notification(store, ev: EventEnvelope) -> NotificationRecord | None:
    rows = [
        r
        for r in loans.list_cases(store)
        if r["meta"].get("event_id") == ev.event_id and r["meta"].get("kind") == "deadline"
    ]
    if not rows:
        return None
    row = rows[0]
    case, meta = row["case"], row["meta"]
    if case["decision"] == "SILENT" or meta.get("invalidated"):
        return None
    loans_now = {x.loan_id: x for x in loans.list_loans(store)}
    loan = loans_now.get(case["loan_id"])
    if loan is None or meta.get("terms_version") != loan.terms_version:
        return None
    hold = case["decision"] == "HOLD"
    if hold:
        code, kind, title = "N24", "confirm", CONFIRM_TITLE
    else:
        if loan.status.value != "active":
            return None
        pref = loans.get_pref(store, loan.loan_id)
        if pref is None or pref.reminder_enabled is not True:
            return None
        arts = [loans.get_artifact(store, a) for a in case["artifact_ids"]]
        if any(a.status is DraftStatus.REJECTED for a in arts):
            return None
        code = "N37" if meta.get("offset") == 0 else "N36"
        kind = "action"
        title = cat.title_for(code)
    return NotificationRecord(
        notification_id=f"ntf-{case['case_id']}",
        code=code,
        kind=kind,
        title=title,
        body=case["summary"],
        target={"type": "loan", "loan_id": loan.loan_id, "case_id": case["case_id"]},
        created_at=case["created_at"],
        source_event_id=ev.event_id,
        decision=case["decision"],
        meta={"offset": meta.get("offset")},
    )


def _notice_notification(store, ev: EventEnvelope) -> NotificationRecord | None:
    pass_id, notice_id = ev.ref.ref_id, ev.source_ref
    case = store.case_for_notice(pass_id, notice_id)
    if case is None:
        return None
    if case.decision is Decision.SILENT or store.successor_case(case.case_id) is not None:
        return None
    p = store.get_pass(pass_id)
    if p is not None and p.is_settled():
        return None  # 해결된 이용권의 옛 공지 알림은 뺸다
    drafts = store.drafts_of(case)
    if drafts and all(d.status is DraftStatus.REJECTED for d in drafts):
        return None
    closure = (
        case.classification is not None and case.classification.notice_type is NoticeType.CLOSURE
    )
    hold = case.decision is Decision.HOLD
    notice = store.get_notice(case.notice_id)
    corrected = notice is not None and notice.corrects_notice_id is not None
    pending = [
        d for d in drafts if d.status in (DraftStatus.PENDING_APPROVAL, DraftStatus.APPROVED)
    ]
    if corrected:
        code, kind = "N23", ("confirm" if hold else "action")
    elif hold:
        code, kind = "N24", "confirm"
    elif closure:
        code, kind = "N20", "action"
    elif case.decision is Decision.ACTION and pending:
        code, kind = "N25", "confirm"
    else:
        return None  # 이번 범위의 공지 알림: N20 · N23 · N24 · N25
    return NotificationRecord(
        notification_id=f"ntf-{case.case_id}",
        code=code,
        kind=kind,
        title=cat.title_for(code),
        body=case.summary,
        target={"type": "case", "case_id": case.case_id, "pass_id": case.pass_id},
        created_at=case.created_at,
        source_event_id=ev.event_id,
        decision=case.decision.value,
    )


def _loan_case_notification(store, ev: EventEnvelope) -> NotificationRecord | None:
    rows = [
        r
        for r in loans.list_cases(store)
        if r["meta"].get("event_id") == ev.event_id and r["meta"].get("kind") != "deadline"
    ]
    if not rows:
        return None
    row = rows[0]
    case, meta = row["case"], row["meta"]
    if case["decision"] != "HOLD" or meta.get("invalidated"):
        return None
    return NotificationRecord(
        notification_id=f"ntf-{case['case_id']}",
        code="N24",
        kind="confirm",
        title=CONFIRM_TITLE,
        body=case["summary"],
        target={"type": "loan", "loan_id": case["loan_id"], "case_id": case["case_id"]},
        created_at=case["created_at"],
        source_event_id=ev.event_id,
        decision="HOLD",
    )


def _pass_expiry_notification(store, ev: EventEnvelope) -> NotificationRecord | None:
    p = store.get_pass(ev.ref.ref_id)
    if p is None or p.contract.expires_on is None or p.is_settled():
        return None
    used, total = p.usage.used_sessions, p.contract.total_sessions
    if total is not None and used is not None and used >= total:
        return None
    if ev.source_ref.startswith("pass_expiry:"):
        # A queued expiry may belong to a contract extended before delivery.
        expected = f"pass_expiry:{p.pass_id}:{p.contract.expires_on}:D-"
        if not ev.source_ref.startswith(expected):
            return None
    try:
        offset = int(ev.source_ref.rsplit("D-", 1)[1])
    except (IndexError, ValueError):
        offset = 0
    biz = f"{p.business.name} {p.business.branch or ''}".strip()
    # 기존 PASS_EXPIRY → 카탈로그 N09(D-n) / N10(D0)
    code = cat.catalog_code_for_legacy("PASS_EXPIRY", offset=offset)
    if code == "N10":
        title = cat.title_for("N10")
        body = cat.body_for("N10", biz=biz)
    else:
        title = cat.title_for("N09")
        body = cat.body_for("N09", biz=biz, n=offset)
    return NotificationRecord(
        notification_id=notification_id_for("expiry", ev.event_id),
        code=code,
        kind="info",
        title=title,
        body=body,
        target={"type": "pass", "pass_id": p.pass_id},
        created_at=ev.received_at,
        source_event_id=ev.event_id,
        decision="ACTION",
        meta={"expires_on": p.contract.expires_on.isoformat(), "offset": offset},
    )


# N27 제목·본문에 쓰는 받는 곳 (제목 속 이름, 본문 속 이름 — None이면 가게 이름)
_FOLLOWUP_RECIPIENT: dict[Route, tuple[str, str | None]] = {
    Route.BUSINESS: ("가게", None),
    Route.CARD_COMPANY: ("카드사", "카드사"),
    Route.GUARANTOR: ("보증기관", "보증기관"),
    Route.SUCCESSOR: ("승계 업체", "승계 업체"),
    Route.CONSUMER_AGENCY: ("소비자원", "한국소비자원"),
}


def _prepay_followup_notification(store, ev: EventEnvelope) -> NotificationRecord | None:
    """PREPAY_FOLLOWUP(7일 미답변) → N27 (업체 답변·재확인)."""
    parts = ev.source_ref.split(":")
    if len(parts) < 5:
        return None
    pass_id, draft_id = parts[1], parts[3]
    sent_on = parts[4] if len(parts) > 4 else ""
    p = store.get_pass(pass_id)
    if p is None or p.is_settled():
        return None
    draft = store.get_draft(draft_id)
    if draft is None or draft.status in (
        DraftStatus.REJECTED,
        DraftStatus.INVALIDATED,
        DraftStatus.SUPERSEDED,
    ):
        return None
    case = store.get_case(draft.case_id)
    if case is None or store.successor_case(case.case_id) is not None:
        return None
    biz = f"{p.business.name} {p.business.branch or ''}".strip()
    # 요청서마다 받는 곳이 달라요.
    # 카드사 요청서까지 '가게'라고 하면 같은 알림이 두 번 뜬 것처럼 보여요.
    who, where = _FOLLOWUP_RECIPIENT.get(draft.route, ("가게", None))
    where = f"{where}에 보낸 {biz}" if where else f"{biz}에 보낸"
    return NotificationRecord(
        notification_id=f"ntf-N27-{ev.event_id}",
        code="N27",
        kind="confirm",
        title=f"{who} 답변이 아직 없어요",
        body=f"{where} 요청서의 답변이 7일째 없어요({sent_on}). 다시 여쭤볼까요?",
        target={
            "type": "draft",
            "draft_id": draft_id,
            "case_id": case.case_id,
            "pass_id": pass_id,
        },
        created_at=ev.received_at,
        source_event_id=ev.event_id,
        decision="HOLD",
        meta={"draft_id": draft_id, "sent_on": sent_on},
    )


def notification_for_event(store, event: EventEnvelope) -> NotificationRecord | None:
    """이벤트 하나가 알림이 되는지 정한다. 알림이 아니면 None."""
    if event.kind is EventKind.DEADLINE:
        return _loan_notification(store, event)
    if event.kind is EventKind.NOTICE:
        return _notice_notification(store, event)
    if event.kind is EventKind.PASS_EXPIRY:
        return _pass_expiry_notification(store, event)
    if event.kind is EventKind.PREPAY_FOLLOWUP:
        return _prepay_followup_notification(store, event)
    if event.kind in (EventKind.LOAN_RESPONSE, EventKind.REPAYMENT, EventKind.LOAN_MESSAGE):
        return _loan_case_notification(store, event)
    return None


def route_event(store, event: EventEnvelope) -> bool:
    """이벤트 하나를 알림 저장소에 기록. 새로 저장됐으면 True (중복이면 False)."""
    from app.notifications import store as notification_store

    rec: NotificationRecord | None = notification_for_event(store, event)
    if rec is None:
        return False
    return notification_store.put_notification(store, rec)


def route_pending(store) -> dict[str, Any]:
    """이벤트 장부(docs kind `events`) 전체를 훑어 아직 없는 알림을 만든다 (멱등)."""
    created = 0
    scanned = 0
    with store.lock:
        rows = store.list_docs("events")
    for _doc_id, _version, body in rows:
        try:
            ev = EventEnvelope.model_validate(body)
        except Exception:
            continue
        scanned += 1
        if route_event(store, ev):
            created += 1
    return {"events_scanned": scanned, "notifications_new": created}
