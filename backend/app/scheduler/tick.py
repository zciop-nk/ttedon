"""통합 tick 오케스트레이터 (Wave 2 / 03).

활성 세션(사용자)마다 순서대로:
  1) 차용 기한 점검: `loans.service.run_deadline_tick` → DEADLINE 이벤트 생성·판단·사건 기록,
     EventEnvelope를 docs kind `events`에 저장
  2) 이용권·공지 능동 스캔: 만료 임박 이용권(PASS_EXPIRY)·접수된 공지(NOTICE)를 EventEnvelope로
     영속화 (docs kind `events`)
  3) EventKind → Case/Notification 라우터: events 장부 전체를 훑어 알림 저장소에 기록 (멱등)

같은 as_of·replay_id로 두 번 돌려도 중복 이벤트·중복 알림은 0건이다.
- 이벤트 ID는 중복 방지 키에서 결정적 (이미 events 문서가 있으면 다시 만들지 않음)
- 알림 ID는 사건에서 결정적 (put_notification은 같은 ID를 다시 쓰지 않음)
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta

from app.events.deadline import KST, replay_key_prefix
from app.events.prepay_followup import check_prepay_followups
from app.loans import service as loans
from app.schemas import (
    AgreementKind,
    AgreementRef,
    EventEnvelope,
    EventKind,
    NoticeChannel,
    SourceKind,
)

log = logging.getLogger(__name__)

OWNER = loans.OWNER  # "me" — 세션 하나 = 사용자 한 명
EVENTS = "events"
PREPAY_FOLLOWUP_SEEN = "prepay_followup_seen"
PASS_INTAKE = "pass_intake"
PASS_EXPIRY_DEFAULT_OFFSETS = (7, 3, 0)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=KST)


def next_event_sequence(store) -> int:
    """이 세션(사용자)의 다음 이벤트 접수 순번."""
    seq = 0
    for _doc_id, _version, body in store.list_docs(EVENTS):
        value = body.get("sequence")
        if isinstance(value, int) and value > seq:
            seq = value
    return seq + 1


def _persist_event(store, ev: EventEnvelope) -> bool:
    """이벤트 장부에 저장. 이미 있으면 False (멱등). store.lock 안에서 호출."""
    if store.get_doc(EVENTS, ev.event_id) is not None:
        return False
    store.put_doc(EVENTS, ev.event_id, ev.model_dump(mode="json"), expected_version=0)
    return True


def _expiry_offsets(pref: dict) -> list[int]:
    confirmed = pref.get("confirmed_at") is not None
    if not confirmed:
        return list(PASS_EXPIRY_DEFAULT_OFFSETS)
    if pref.get("reminder_enabled") is True and pref.get("reminder_days") is not None:
        return sorted({0, int(pref["reminder_days"])}, reverse=True)
    if pref.get("reminder_enabled") is False:
        return [0]
    return list(PASS_EXPIRY_DEFAULT_OFFSETS)


def check_pass_expiry(
    store,
    as_of: datetime,
    *,
    replay_id: str | None = None,
    now: Callable[[], datetime] = loans.now,
) -> list[EventEnvelope]:
    """유효기간이 있는 이용권을 스캔해 PASS_EXPIRY 이벤트를 만든다 (store.lock 안)."""
    from app.personal import service as personal

    out: list[EventEnvelope] = []
    today = as_of.astimezone(KST).date()
    prefix = replay_key_prefix(replay_id)
    for p in sorted(store.list_passes(), key=lambda x: x.pass_id):
        expires_on = p.contract.expires_on
        if expires_on is None or expires_on < today or p.is_settled():
            continue
        used, total = p.usage.used_sessions, p.contract.total_sessions
        if used is not None and total is not None and used >= total:
            continue  # 다 쓴 이용권은 알리지 않는다
        pref = personal.get_pass_preference(store, p.pass_id)
        offsets = _expiry_offsets(pref)
        reached = [
            (n, expires_on - timedelta(days=n))
            for n in offsets
            if expires_on - timedelta(days=n) <= today
        ]
        hit = min(reached, default=None)  # 가장 최근에 지난 시점
        if hit is None:
            continue
        offset, on = hit
        key = (
            f"{prefix}{OWNER}|pass:{p.pass_id}|expiry:{expires_on}|c{p.contract.version}|D-{offset}"
        )
        digest = hashlib.sha256(key.encode()).hexdigest()
        event_id = f"expiry-{digest[:16]}"
        if store.get_doc(EVENTS, event_id) is not None:
            continue
        out.append(
            EventEnvelope(
                event_id=event_id,
                owner_id=OWNER,
                ref=AgreementRef(kind=AgreementKind.PASS, ref_id=p.pass_id, owner_id=OWNER),
                kind=EventKind.PASS_EXPIRY,
                source_kind=SourceKind.REPLAY if replay_id else SourceKind.INTERNAL,
                source_ref=f"pass_expiry:{p.pass_id}:{expires_on}:D-{offset}",
                payload_hash=digest,
                occurred_at=datetime.combine(on, time.min, KST),
                received_at=now(),
                as_of=as_of,
                sequence=next_event_sequence(store),
                replay_id=replay_id,
            )
        )
        # 방금 만든 이벤트도 순번 계산에 들어가게 바로 저장 (호출자가 lock을 쥐고 있다)
        _persist_event(store, out[-1])
    return out


def check_notices(
    store,
    as_of: datetime,
    *,
    replay_id: str | None = None,
    now: Callable[[], datetime] = loans.now,
) -> list[EventEnvelope]:
    """접수된 공지(사건이 있는 공지)를 NOTICE EventEnvelope로 장부에 남긴다 (store.lock 안)."""
    out: list[EventEnvelope] = []
    prefix = replay_key_prefix(replay_id)
    for case in sorted(store.list_cases(), key=lambda c: (c.created_at, c.case_id)):
        notice = store.get_notice(case.notice_id)
        if notice is None:
            continue
        digest_body = hashlib.sha256(notice.body.encode()).hexdigest()
        content = notice.content_hash or digest_body
        key = f"{prefix}{OWNER}|pass:{case.pass_id}|notice:{notice.notice_id}|{content}"
        digest = hashlib.sha256(key.encode()).hexdigest()
        event_id = f"notice-{digest[:16]}"
        if store.get_doc(EVENTS, event_id) is not None:
            continue
        if replay_id:
            source_kind = SourceKind.REPLAY
        elif notice.channel is NoticeChannel.MANUAL:
            source_kind = SourceKind.MANUAL
        else:
            source_kind = SourceKind.INTERNAL
        out.append(
            EventEnvelope(
                event_id=event_id,
                owner_id=OWNER,
                ref=AgreementRef(kind=AgreementKind.PASS, ref_id=case.pass_id, owner_id=OWNER),
                kind=EventKind.NOTICE,
                source_kind=source_kind,
                source_ref=notice.notice_id,
                payload_hash=digest,
                occurred_at=_aware(notice.received_at),
                received_at=now(),
                as_of=as_of,
                sequence=next_event_sequence(store),
                replay_id=replay_id,
            )
        )
        _persist_event(store, out[-1])
    return out


def _actual_sent(store) -> dict[str, datetime]:
    """'보냈어요'로 기록한 실제 발송 시각 (api/prepay.py DRAFT_SENT 문서)."""
    from app.api.prepay import _sent_by_draft

    return _sent_by_draft(store)


def check_prepay_followup_events(
    store,
    as_of: datetime,
    *,
    replay_id: str | None = None,
    now: Callable[[], datetime] = loans.now,
) -> list[EventEnvelope]:
    """요청서 발송 후 7일 미답변 재확인 이벤트를 만든다 (store.lock 안)."""
    from app.passes.refund_check import list_checks

    seen = {doc_id for doc_id, _, _ in store.list_docs(PREPAY_FOLLOWUP_SEEN)}
    before = set(seen)
    drafts = [d for c in store.list_cases() for d in store.drafts_of(c)]
    answered_cases = {c.case_id for c in list_checks(store) if c.responded_at is not None}
    out = check_prepay_followups(
        store.list_passes(),
        store.list_cases(),
        drafts,
        store.list_outbox(),
        as_of,
        seen,
        lambda: next_event_sequence(store),
        answered_case_ids=answered_cases,
        replay_id=replay_id,
        now=now,
        actual_sent_by_draft=_actual_sent(store),
    )
    for ev in out:
        _persist_event(store, ev)
    for key in seen - before:
        store.put_doc(PREPAY_FOLLOWUP_SEEN, key, {"seen": True})
    return out


def recompute_prevention_plans(store, as_of: datetime, *, notify: bool = True) -> dict:
    """활성 이용권마다 계약 기반 예방 계획을 다시 계산한다 (C 트랙 · 능동 예방).

    - `contract_ops.recompute`가 저장된 `prevention_state` 서명과 비교해 바뀐 경우에만
      위험·임박 마감일 알림을 만든다 (notification_id 중복 차단).
    - 다 쓴·해결된 이용권은 건너뛰고, 한 이용권의 실패가 다른 이용권을 막지 않는다.
    """
    from app.v15 import contract_ops as cops

    day = as_of.astimezone(KST).date()
    checked = 0
    changed_pass_ids: list[str] = []
    notifications: list[dict] = []
    for p in sorted(store.list_passes(), key=lambda x: x.pass_id):
        if p.is_settled():
            continue
        checked += 1
        try:
            out = cops.recompute(store, p.pass_id, as_of=day, notify=notify)
        except cops.ContractError:
            continue
        except Exception:  # 한 이용권 실패가 tick 전체를 막지 않는다
            log.exception("예방 계획 재계산 실패: %s", p.pass_id)
            continue
        if out.get("changed"):
            changed_pass_ids.append(p.pass_id)
        notifications.extend(out.get("notifications") or [])
    return {
        "checked": checked,
        "changed": len(changed_pass_ids),
        "changed_pass_ids": changed_pass_ids,
        "notifications": notifications,
    }


def check_price_alerts(store, as_of: datetime) -> int:
    """목표 가격 알림(F07-05)을 다시 비교해 도달한 알림마다 한 번만 만든다 (외부 호출 없음)."""
    from app.market.community import evaluate_price_alerts

    try:
        out = evaluate_price_alerts(store, as_of=as_of.astimezone(KST).date())
    except Exception:  # 가격 비교 실패가 기한·환불 확인을 막지 않는다
        log.exception("목표 가격 알림 확인 실패")
        return 0
    return int(out["notifications_created"])


def nudge_unfinished_intakes(
    store, as_of: datetime, *, now: Callable[[], datetime] = loans.now
) -> int:
    """24시간 넘게 확정하지 않은 문서 인식 초안에 N03을 남긴다 (store.lock 안)."""
    from app.notifications import emit

    threshold = as_of - timedelta(hours=24)
    created = 0
    at = now()
    for _doc_id, _version, body in store.list_docs(PASS_INTAKE):
        if body.get("status") != "draft":
            continue
        try:
            made = datetime.fromisoformat(str(body.get("created_at", "")))
        except ValueError:
            continue
        if made.tzinfo is None:
            made = made.replace(tzinfo=KST)
        if made <= threshold and emit.emit_intake_nudge(store, body, at=at) is not None:
            created += 1
    return created


def tick_store(
    store,
    *,
    billing=None,
    as_of: datetime | None = None,
    replay_id: str | None = None,
    now: Callable[[], datetime] = loans.now,
) -> dict:
    """한 세션(저장소)의 통합 tick. store.lock 안에서 1·2·3 단계를 차례로 돌린다."""
    from app.notifications import briefing as briefing_mod
    from app.passes.refund_check import run_refund_checks
    from app.scheduler.router import route_pending

    as_of = as_of or now()
    if as_of.tzinfo is None:
        raise ValueError("as_of는 시간대가 있어야 해요")
    with store.lock:
        deadline_events, _rows = loans.run_deadline_tick(store, as_of, replay_id)
        expiry_events = check_pass_expiry(store, as_of, replay_id=replay_id, now=now)
        notice_events = check_notices(store, as_of, replay_id=replay_id, now=now)
        refund_events = run_refund_checks(store, as_of=as_of, replay_id=replay_id, now_fn=now)
        followup_events = check_prepay_followup_events(store, as_of, replay_id=replay_id, now=now)
        intake_nudges = nudge_unfinished_intakes(store, as_of, now=now)
        price_alerts = check_price_alerts(store, as_of)
        # 맡긴 일: 하루 한 번 다시 관측해 다음 단계·재계획 (모델은 쓰지 않음 — 비용 방지)
        from app.tasks.lifecycle import advance_all

        goals = advance_all(store, as_of=as_of, billing=billing)
        from app.tasks.loan_goal import advance_all as advance_loan_goals

        goals = {**goals, **advance_loan_goals(store, as_of=as_of)}
        # P0-B: 포기 기준 제안 · 재계획 알림 묶음 · 근거 정기 재검증 (실패해도 tick은 계속)
        from app.p0b import evidence_revalidation as p0b_evr
        from app.p0b import goal_tools as p0b_goals

        give_up = p0b_goals.apply_give_up_criteria(store, as_of=as_of)
        replan_bundle = p0b_goals.dispatch_replan_bundle(store, as_of=as_of)
        evidence_rep = p0b_evr.revalidation_tick(store, as_of=as_of)
        routed = route_pending(store)
        # C 트랙: 계약 기반 예방 계획 재계산 → 바뀐 조건의 위험·임박 마감 알림 (멱등)
        prevention = recompute_prevention_plans(store, as_of)
        from app.notifications import store as nstore

        expired_subs = nstore.cleanup_expired_subscriptions(store)
        _briefing, briefing_saved = briefing_mod.save_weekly_briefing(
            store, as_of=as_of, now_fn=now
        )
        try:
            # 재시작 복구용 마지막 tick 기록 (어느 시점까지 돌았는지)
            store.put_doc(
                "scheduler_state",
                "last_tick",
                {
                    "as_of": as_of.isoformat(),
                    "ran_at": now().isoformat(),
                    "replay_id": replay_id,
                    "notifications_new": routed["notifications_new"],
                    "events_scanned": routed["events_scanned"],
                },
                expected_version=None,
            )
        except Exception:  # 기록 실패가 tick 결과를 막지 않는다
            log.exception("scheduler_state 기록 실패")
    events_new = (
        len(deadline_events)
        + len(expiry_events)
        + len(notice_events)
        + len(refund_events)
        + len(followup_events)
    )
    return {
        "deadlines_new": len(deadline_events),
        "pass_expiry_events": len(expiry_events),
        "notice_events": len(notice_events),
        "refund_check_events": len(refund_events),
        "prepay_followup_events": len(followup_events),
        "intake_nudges_new": intake_nudges,
        "price_alerts_new": price_alerts,
        "events_new": events_new,
        "events_scanned": routed["events_scanned"],
        "notifications_new": routed["notifications_new"]
        + intake_nudges
        + price_alerts
        + len(prevention["notifications"]),
        "prevention_plans_checked": prevention["checked"],
        "prevention_plans_changed": prevention["changed"],
        "prevention_notifications_new": len(prevention["notifications"]),
        "weekly_briefing_saved": briefing_saved,
        "goals_changed": goals["goals_changed"],
        "goals_retry_pending": goals.get("goals_retry_pending", 0),
        "goals_give_up_proposed": give_up["proposed"],
        "replan_bundle_created": bool(replan_bundle["created"]),
        "replan_bundled": replan_bundle["bundled"],
        "evidence_revalidation_ran": bool(evidence_rep["ran"]),
        "evidence_revalidations_new": evidence_rep["new_findings"],
        "push_subscriptions_expired": expired_subs,
    }


def _retry_pending(state, current: datetime) -> bool:
    """손상된 이전 상태가 정상 작업을 영구 차단하지 않게 한다."""
    raw = state.get("retry_after") if isinstance(state, dict) else None
    if not isinstance(raw, str):
        return False
    try:
        due = datetime.fromisoformat(raw)
    except ValueError:
        return False
    return due.tzinfo is not None and current < due


def run_tick(
    registry,
    *,
    billing=None,
    as_of: datetime | None = None,
    replay_id: str | None = None,
    session_ids: list[str] | None = None,
    now: Callable[[], datetime] = loans.now,
) -> dict:
    """모든 활성 세션(사용자) 대상 통합 tick. 세션 하나가 실패해도 나머지는 계속 돈다."""
    as_of = as_of or now()
    if as_of.tzinfo is None:
        raise ValueError("as_of는 시간대가 있어야 해요")
    pairs = registry.list_stores() if hasattr(registry, "list_stores") else []
    if session_ids is not None:
        wanted = set(session_ids)
        pairs = [(sid, s) for sid, s in pairs if sid in wanted]
    details = []
    totals = {
        "deadlines_new": 0,
        "pass_expiry_events": 0,
        "notice_events": 0,
        "refund_check_events": 0,
        "prepay_followup_events": 0,
        "intake_nudges_new": 0,
        "price_alerts_new": 0,
        "prevention_plans_checked": 0,
        "prevention_plans_changed": 0,
        "prevention_notifications_new": 0,
        "events_new": 0,
        "notifications_new": 0,
    }
    for sid, store in pairs:
        if getattr(store, "closed", False):
            continue
        try:
            if replay_id is None and session_ids is None:
                with store.lock:
                    previous = store.get_doc("scheduler_state", "execution")
                if previous and _retry_pending(previous[1], now()):
                    details.append({"session_id": sid, "retry_deferred": True})
                    continue
            rep = tick_store(store, as_of=as_of, replay_id=replay_id, now=now, billing=billing)
        except Exception as e:  # 한 세션의 오류가 다른 사용자 tick을 막지 않는다
            # 예외 메시지와 세션 쿠키는 기록하지 않는다
            log.error("tick 실패: %s", type(e).__name__)
            rep = {"error": type(e).__name__}
        if replay_id is None:
            try:
                with store.lock:
                    previous = store.get_doc("scheduler_state", "execution")
                    state = previous[1] if previous else {}
                    count = state.get("consecutive_failures") if isinstance(state, dict) else 0
                    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                        count = 0
                    failed = "error" in rep
                    store.put_doc(
                        "scheduler_state",
                        "execution",
                        {
                            "status": "failed" if failed else "succeeded",
                            "consecutive_failures": count + 1 if failed else 0,
                            "as_of": as_of.isoformat(),
                            "recorded_at": now().isoformat(),
                            "error_type": rep.get("error"),
                            "retry_after": (
                                now() + timedelta(seconds=min(3600, 60 * 2 ** min(count, 6)))
                            ).isoformat()
                            if failed
                            else None,
                        },
                        expected_version=previous[0] if previous else 0,
                    )
            except Exception:
                log.exception("스케줄러 실행 상태 기록 실패")
                rep["execution_state_saved"] = False
            else:
                rep["execution_state_saved"] = True
        rep["session_id"] = sid
        details.append(rep)
        for key in totals:
            totals[key] += int(rep.get(key, 0))
    return {
        "as_of": as_of.isoformat(),
        "replay_id": replay_id,
        "sessions": len(details),
        **totals,
        "details": details,
    }
