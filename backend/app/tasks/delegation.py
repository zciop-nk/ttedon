"""장기 업무 확장 — 음성 위임 확인 카드 저장(F11-06) · 전화 업무 동의·감사 로그(E12).

- 음성으로 맡긴 일은 ``app.voice.assistant``가 확인 카드(``pending_confirmation``)만 만든다.
  사용자가 카드에서 확인(confirm)해야만 맡긴 일(``delegated_task``)로 저장된다(같은 카드는 1건).
  실제 전화·발송은 하지 않는다 — 저장까지만.
- 전화 업무 동의: 발신 전에 동의 여부·요약을 기록해야만 동의 레코드가 생긴다(동의 없으면 422).
  감사 로그는 앞 기록의 해시를 이어 붙인 결정형 체인(``audit.prev_hash → audit.hash``)이고,
  기록마다 ``실제 발신 없음``을 명시한다(법무 승인 대기).
- 동의 철회(E12 화면): ``revoke_phone_consent`` 가 철회 시각·사유를 남긴다. 원래 해시 체인에
  들어가는 값(동의번호·목적·요약·기록 시각)은 바꾸지 않으므로 체인 검증은 그대로 유효하다.
  철회해도 실제 발신 기록은 없다.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from app.v15.common import now_kst

KIND_CONFIRM = "pending_confirmation"  # app.voice.assistant.KIND_CONFIRM 과 같은 값
DELEGATED_TASK_DOC = "delegated_task"
PHONE_CONSENT_DOC = "phone_consent"
CONSENT_VERSION = "phone-consent-v1"


class DelegationError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=now_kst().tzinfo)
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=now_kst().tzinfo)


def _h(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def get_confirmation(store, confirmation_id: str) -> dict[str, Any] | None:
    hit = store.get_doc(KIND_CONFIRM, confirmation_id)
    return dict(hit[1]) if hit is not None else None


def confirm_card(store, confirmation_id: str, *, now_dt: datetime | None = None) -> dict[str, Any]:
    """확인 카드 → 맡긴 일 저장. 만료된 카드는 410, 이미 저장된 카드는 같은 결과(멱등)."""
    moment = now_dt or now_kst()
    with store.lock:
        hit = store.get_doc(KIND_CONFIRM, confirmation_id)
        if hit is None:
            raise DelegationError(404, "confirmation_not_found", "확인 카드를 찾을 수 없어요")
        card = dict(hit[1])
        if card.get("status") == "saved":
            task_hit = store.get_doc(DELEGATED_TASK_DOC, str(card.get("task_id") or ""))
            return {
                "confirmation_id": confirmation_id,
                "status": "saved",
                "saved": True,
                "duplicate": True,
                "confirmation": card,
                "task": dict(task_hit[1]) if task_hit is not None else None,
            }
        expires = _parse_dt(card.get("expires_at"))
        if expires is not None and moment >= expires:
            raise DelegationError(
                410, "confirmation_expired", "확인 카드 유효 시간이 지났어요. 다시 말씀해 주세요"
            )
        if card.get("status") != "pending":
            raise DelegationError(409, "confirmation_not_pending", "대기 중인 확인 카드가 아니에요")
        details = card.get("details") or {}
        message = str(details.get("message") or "")
        task_id = "task-" + _h(confirmation_id, moment.isoformat())[:16]
        task = {
            "task_id": task_id,
            "confirmation_id": confirmation_id,
            "kind": "delegated_task",
            "title": message[:80],
            "message": message,
            "pass_id": details.get("pass_id"),
            "requested_action": details.get("requested_action") or card.get("action"),
            "source": "voice_confirmation_card",
            "status": "saved",
            "created_at": moment.isoformat(),
            "requires_human_execution": True,
            "external_send_performed": False,
            "note": (
                "맡긴 일로 저장했어요. 실제 전화·발송 같은 외부 실행은 사람 승인 뒤에만 진행해요"
            ),
        }
        store.put_doc(DELEGATED_TASK_DOC, task_id, task)
        card.update(
            status="saved",
            task_id=task_id,
            saved_at=moment.isoformat(),
            updated_at=moment.isoformat(),
        )
        store.put_doc(KIND_CONFIRM, confirmation_id, card)
        return {
            "confirmation_id": confirmation_id,
            "status": "saved",
            "saved": True,
            "duplicate": False,
            "confirmation": card,
            "task": task,
        }


def list_delegated_tasks(store) -> dict[str, Any]:
    rows = [dict(body) for _id, _v, body in store.list_docs(DELEGATED_TASK_DOC)]
    rows.sort(key=lambda r: (str(r.get("created_at") or ""), r.get("task_id") or ""))
    return {
        "count": len(rows),
        "tasks": rows,
        "note": "음성 확인 카드에서 저장된 맡긴 일이에요. 외부 실행은 하지 않았어요",
    }


# ---------------------------------------------------------------- 전화 업무 동의·감사 로그


def record_phone_consent(
    store,
    *,
    purpose: str,
    summary: str,
    consent_given: bool,
    target_label: str | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """발신 전 동의 + 요약을 감사 로그 체인에 기록한다. 동의 없이는 기록하지 않는다."""
    purpose = (purpose or "").strip()
    summary = (summary or "").strip()
    if not purpose:
        raise DelegationError(422, "invalid_purpose", "전화 업무 목적을 적어 주세요")
    if not summary:
        raise DelegationError(422, "invalid_summary", "전화로 확인할 내용 요약을 적어 주세요")
    if consent_given is not True:
        raise DelegationError(
            422,
            "consent_required",
            "전화 업무는 동의를 받은 뒤에만 기록할 수 있어요 (동의 없이는 진행하지 않아요)",
        )
    moment = now_dt or now_kst()
    at = moment.isoformat()
    with store.lock:
        prev = [dict(b) for _i, _v, b in store.list_docs(PHONE_CONSENT_DOC)]
        prev.sort(key=lambda r: (str(r.get("seq") or 0), str(r.get("recorded_at") or "")))
        last = prev[-1] if prev else None
        seq = int(last["seq"]) + 1 if last else 1
        prev_hash = str(last["audit"]["hash"]) if last else "0" * 64
        consent_id = "pc-" + _h(purpose, summary, at, str(seq))[:16]
        entry_hash = _h(prev_hash, consent_id, purpose, summary, at)
        doc = {
            "consent_id": consent_id,
            "seq": seq,
            "purpose": purpose,
            "target_label": (target_label or "").strip()[:80] or None,
            "summary": summary,
            "consent_given": True,
            "consent_version": CONSENT_VERSION,
            "recorded_at": at,
            "call_placed": False,
            "audit": {
                "event": "phone_consent_recorded",
                "seq": seq,
                "at": at,
                "prev_hash": prev_hash,
                "hash": entry_hash,
            },
            "note": "동의와 요약만 기록했어요. 실제 전화 발신은 하지 않았어요 (법무 승인 대기)",
        }
        store.put_doc(PHONE_CONSENT_DOC, consent_id, doc)
    return doc


def get_phone_consent(store, consent_id: str) -> dict[str, Any] | None:
    hit = store.get_doc(PHONE_CONSENT_DOC, consent_id)
    return dict(hit[1]) if hit is not None else None


def revoke_phone_consent(
    store,
    consent_id: str,
    *,
    reason: str | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """전화 업무 동의를 철회한다. 두 번째 철회는 처음 결과를 그대로 돌려준다(멱등)."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) > 200:
        raise DelegationError(422, "invalid_reason", "철회 사유는 200자 이하여야 해요")
    moment = now_dt or now_kst()
    at = moment.isoformat()
    with store.lock:
        hit = store.get_doc(PHONE_CONSENT_DOC, consent_id)
        if hit is None:
            raise DelegationError(404, "consent_not_found", "전화 업무 동의 기록을 찾을 수 없어요")
        doc = dict(hit[1])
        if doc.get("revoked_at"):
            return {**doc, "idempotent": True}
        doc.update(
            status="revoked",
            revoked_at=at,
            revocation_reason=clean_reason or None,
            updated_at=at,
            call_placed=False,
            revocation={
                "event": "phone_consent_revoked",
                "revoked_at": at,
                "reason": clean_reason or None,
                "call_placed": False,
            },
            note="동의를 철회했어요. 이 동의로는 전화 업무를 진행하지 않아요 (실제 발신 기능 없음)",
        )
        store.put_doc(PHONE_CONSENT_DOC, consent_id, doc)
    return {**doc, "idempotent": False}


def verify_audit_chain(store) -> dict[str, Any]:
    rows = [dict(b) for _i, _v, b in store.list_docs(PHONE_CONSENT_DOC)]
    rows.sort(key=lambda r: int(r.get("seq") or 0))
    prev = "0" * 64
    ok = True
    for row in rows:
        audit = row.get("audit") or {}
        expect = _h(prev, row["consent_id"], row["purpose"], row["summary"], row["recorded_at"])
        if audit.get("prev_hash") != prev or audit.get("hash") != expect:
            ok = False
            break
        prev = str(audit["hash"])
    revoked = sum(1 for row in rows if row.get("revoked_at"))
    return {
        "count": len(rows),
        "active_count": len(rows) - revoked,
        "revoked_count": revoked,
        "valid": ok,
        "head_hash": prev,
        "items": rows,
    }


__all__ = [
    "CONSENT_VERSION",
    "DELEGATED_TASK_DOC",
    "KIND_CONFIRM",
    "PHONE_CONSENT_DOC",
    "DelegationError",
    "confirm_card",
    "get_confirmation",
    "get_phone_consent",
    "list_delegated_tasks",
    "record_phone_consent",
    "revoke_phone_consent",
    "verify_audit_chain",
]
