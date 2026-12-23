"""UI-06: 차용 상대방 공유 링크 — 만료·취소·PII 마스킹·소유자 권한·상태 동기화.

- 소유자가 만든 공유 토큰으로 상대방(계정 없음)이 차용/상환 문구를 조회하고
  ``confirm``(확인) 또는 ``request_change``(수정 요청, 원하면 새 상환일 제안)로 응답한다.
- 응답은 기존 ``loans.service.confirm``·``loans.service.respond``에 연결해 상태를 동기화하고,
  가능하면 새 SSE 이벤트 로그(``app.events.event_log``)에도 기록한다.
- 토큰은 만료(기본 72시간)·취소 상태를 가지며, 공개 응답의 모든 문자열은 PII 마스킹한다.
- 기존 ``c242e98`` 수정 파일(loans/api·service)은 건드리지 않고 새 모듈로 분리한다.
"""

from __future__ import annotations

import copy
import secrets
from datetime import datetime, timedelta
from typing import Any

from app.approval.store import new_id
from app.check.service import mask_public_text
from app.loans import service as loan_service
from app.schemas import LoanRole, LoanStatus
from app.share.store import LoanShareRegistry
from app.v15.common import as_date, excerpt, now_kst

DEFAULT_TTL_HOURS = 72
MAX_TTL_HOURS = 168
MAX_RESPONSE_CHARS = 500
SHARE_DISCLAIMER = (
    "이 링크는 차용 약속을 확인받기 위한 상대방 확인용 화면이에요. "
    "실제 송금·자동이체·발송을 대신하지 않으며, 응답 내용은 소유자 화면에 동기화됩니다."
)


class ShareError(Exception):
    def __init__(self, status: int, code: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra


def _iso_moment(moment: datetime | None = None) -> datetime:
    return moment or now_kst()


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        from app.v15.common import KST

        dt = dt.replace(tzinfo=KST)
    return dt


def _mask(text: Any, limit: int | None = None) -> str:
    out = mask_public_text(str(text or ""))
    if limit is not None:
        out = excerpt(out, limit)
    return out


def _role_label(loan: Any) -> str:
    return "빌려준 돈" if loan.role is LoanRole.LENDER else "빌린 돈"


def _loan_face(store: Any, loan: Any) -> dict[str, Any]:
    return {
        "loan_id": loan.loan_id,
        "role": loan.role.value,
        "role_label": _role_label(loan),
        "counterparty_ref": _mask(loan.counterparty_ref),
        "principal": loan.principal,
        "balance": loan_service.balance(loan),
        # 상대가 이자까지 보고 확인하게 한다. 총액을 정하지 않았으면 None
        "interest_kind": loan.interest.kind.value,
        "interest_total": loan_service.interest_total(store, loan),
        "interest_remaining": loan_service.interest_left(store, loan),
        "due_on": loan.due_on.isoformat() if loan.due_on else None,
        "status": loan.status.value,
        "terms_version": loan.terms_version,
        "repayment_version": loan.repayment_version,
    }


def _snapshot(loan: Any) -> dict[str, Any]:
    return {
        "terms_version": loan.terms_version,
        "repayment_version": loan.repayment_version,
        "snapshot_hash": loan_service.snapshot_hash(loan),
    }


def _public_sync(sync: dict[str, Any] | None) -> dict[str, Any]:
    src = sync or {}
    out = {
        "status": src.get("status") or "pending",
        "loan_status": src.get("loan_status"),
        "balance": src.get("balance"),
        "synced_at": src.get("synced_at") or src.get("at"),
        "event_id": src.get("event_id"),
    }
    if src.get("reason"):
        out["reason"] = src["reason"]
    return out


def public_view(share: dict[str, Any]) -> dict[str, Any]:
    status = str(share.get("status") or "active")
    return {
        "token": share.get("token"),
        "path": f"/api/share/loan/{share.get('token')}",
        "purpose": share.get("purpose"),
        "artifact_id": share.get("artifact_id"),
        "status": status,
        "created_at": share.get("created_at"),
        "expires_at": share.get("expires_at"),
        "expires_in_hours": share.get("expires_in_hours"),
        "views": int(share.get("views") or 0),
        "message": copy.deepcopy(share.get("message") or {}),
        "loan": copy.deepcopy(share.get("loan") or {}),
        "allowed_actions": ["confirm", "request_change"] if status == "active" else [],
        "already_responded": status == "responded",
        "response": copy.deepcopy(share.get("response")),
        "state_sync": _public_sync(share.get("state_sync")),
        "disclaimer": SHARE_DISCLAIMER,
    }


def _artifact_message(store, loan_id: str, artifact_id: str | None) -> tuple[str, str, str | None]:
    if not artifact_id:
        return (
            "loan_summary",
            "차용 약속 확인 요청",
            _mask("약속한 차용 내용을 확인해 주세요. 확인하거나 바꿀 날짜가 있으면 알려 주세요."),
        )
    art = loan_service.get_artifact(store, artifact_id)
    if art.loan_id != loan_id:
        raise ShareError(422, "artifact_mismatch", "이 약속에 속한 문구가 아니에요")
    return art.kind.value, _mask(art.title, 200), _mask(art.body, 1200)


def create_share_link(
    store,
    registry: LoanShareRegistry,
    *,
    loan_id: str,
    owner_session_id: str,
    owner_user_id: str | None = None,
    artifact_id: str | None = None,
    expires_in_hours: int = DEFAULT_TTL_HOURS,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not owner_session_id:
        raise ShareError(401, "session_required", "공유 링크를 만들 세션이 필요해요")
    if not 1 <= int(expires_in_hours) <= MAX_TTL_HOURS:
        raise ShareError(422, "invalid_expiry", f"만료 시간은 1~{MAX_TTL_HOURS}시간이어야 해요")
    try:
        loan = loan_service.get_loan(store, loan_id)
        purpose, title, body = _artifact_message(store, loan_id, artifact_id)
    except loan_service.LoanError as e:
        raise ShareError(e.status, e.code, e.detail) from e
    except ShareError:
        raise
    moment = _iso_moment(now)
    expires = moment + timedelta(hours=int(expires_in_hours))
    token = secrets.token_urlsafe(24)
    share = {
        "token": token,
        "loan_id": loan_id,
        "artifact_id": artifact_id,
        "purpose": purpose,
        "owner_session_id": owner_session_id,
        "owner_user_id": owner_user_id,
        "status": "active",
        "created_at": moment.isoformat(),
        "expires_at": expires.isoformat(),
        "expires_in_hours": int(expires_in_hours),
        "views": 0,
        "message": {"title": title, "body": body},
        "loan": _loan_face(store, loan),
        "snapshot": _snapshot(loan),
        "response": None,
        "responses": [],
        "state_sync": {
            "status": "pending",
            "loan_status": loan.status.value,
            "balance": loan_service.balance(loan),
        },
        "disclaimer": SHARE_DISCLAIMER,
    }
    registry.save(share)
    return {
        "token": token,
        "path": f"/api/share/loan/{token}",
        "url": f"/api/share/loan/{token}",
        "status": "active",
        "created_at": share["created_at"],
        "expires_at": share["expires_at"],
        "expires_in_hours": share["expires_in_hours"],
        "share": public_view(share),
    }


def _ensure_active(share: dict[str, Any], moment: datetime) -> None:
    status = str(share.get("status") or "active")
    if status == "cancelled":
        raise ShareError(410, "share_cancelled", "소유자가 취소한 공유 링크예요")
    expires = _parse_dt(share.get("expires_at"))
    if expires is not None and moment >= expires:
        raise ShareError(410, "share_expired", "공유 링크가 만료됐어요")
    if status == "expired":
        raise ShareError(410, "share_expired", "공유 링크가 만료됐어요")


def _ensure_owner_alive(share: dict[str, Any], sessions_reg) -> None:
    """소유자 데이터가 지워졌거나 만료됐으면 링크도 닫는다.

    만료 정리는 다른 요청이 와야 돌고 실패할 수도 있어, 링크가 남아 있어도 내용을 주지 않는다.
    """
    sid = str(share.get("owner_session_id") or "")
    if sid not in sessions_reg.live_session_ids({sid}):
        raise ShareError(
            410,
            "share_owner_unavailable",
            "소유자의 이용 기록이 지워졌거나 만료돼 이 링크를 더 쓸 수 없어요",
        )


def get_public_share(
    registry: LoanShareRegistry, token: str, *, now: datetime | None = None, sessions_reg=None
) -> dict[str, Any]:
    share = registry.get(token)
    if share is None:
        raise ShareError(404, "share_not_found", "공유 링크를 찾을 수 없어요")
    moment = _iso_moment(now)
    _ensure_active(share, moment)
    if sessions_reg is not None:
        _ensure_owner_alive(share, sessions_reg)
    updated = registry.update(
        token,
        lambda cur: {
            **cur,
            "views": int(cur.get("views") or 0) + 1,
            "last_viewed_at": moment.isoformat(),
        },
    )
    if updated is None:  # 읽는 사이 소유자가 지웠다
        raise ShareError(404, "share_not_found", "공유 링크를 찾을 수 없어요")
    return public_view(updated)


def _stale_or_raise(share: dict[str, Any], loan: Any) -> None:
    snap = share.get("snapshot") or {}
    # 0은 유효한 버전(상환 이력 0건)이다 — or -1이면 0이 falsy로 -1이 되어 즉시 stale (H22-LN-11)
    snap_terms = snap.get("terms_version")
    snap_repayment = snap.get("repayment_version")
    if (
        int(snap_terms if snap_terms is not None else -1) != loan.terms_version
        or int(snap_repayment if snap_repayment is not None else -1) != loan.repayment_version
        or str(snap.get("snapshot_hash") or "") != loan_service.snapshot_hash(loan)
    ):
        raise ShareError(
            409,
            "stale",
            "약속 조건이 바뀌어 이 링크는 최신이 아니에요. 소유자에게 새 링크를 요청해 주세요",
        )


def _append_sync_event(
    event_log,
    *,
    share: dict[str, Any],
    event_type: str,
    data: dict[str, Any],
    idempotency_key: str | None,
) -> int | None:
    if event_log is None:
        return None
    try:
        event, _created = event_log.append_event(
            scope_id=share["owner_session_id"],
            stream_id=f"loan:{share['loan_id']}",
            event_type=event_type,
            data=data,
            idempotency_key=idempotency_key,
        )
        return int(event["event_id"])
    except Exception:  # noqa: BLE001 — 이벤트 로그 실패가 응답 저장을 막지 않는다
        return None


def _drop_owner_events(event_log, share: dict[str, Any]) -> None:
    """소유자 데이터가 지워진 뒤에 방금 적힌 이벤트가 남지 않게 한다."""
    if event_log is not None:
        event_log.delete_scopes([share.get("owner_session_id")])


def respond_share(
    registry: LoanShareRegistry,
    sessions_reg,
    token: str,
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
    event_log=None,
) -> dict[str, Any]:
    """상대방 응답(confirm/request_change)을 기록하고 기존 차용 상태와 동기화한다."""
    moment = _iso_moment(now)
    share = registry.get(token)
    if share is None:
        raise ShareError(404, "share_not_found", "공유 링크를 찾을 수 없어요")
    _ensure_active(share, moment)
    _ensure_owner_alive(share, sessions_reg)
    action = str(payload.get("action") or "")
    if action not in ("confirm", "request_change"):
        raise ShareError(422, "invalid_action", "응답은 confirm 또는 request_change만 가능해요")
    key = (payload.get("idempotency_key") or "").strip() or None
    if share.get("status") == "responded":
        for prev in share.get("responses") or []:
            if key and prev.get("idempotency_key") == key:
                return {
                    "duplicate": True,
                    "response": copy.deepcopy(prev),
                    "share": public_view(share),
                }
        raise ShareError(409, "already_responded", "이미 응답한 공유 링크예요")

    store = sessions_reg.store_for_session_id(share.get("owner_session_id"))
    if store is None:
        raise ShareError(
            410, "share_owner_unavailable", "소유자 세션이 만료돼 응답을 반영할 수 없어요"
        )
    try:
        loan = loan_service.get_loan(store, share["loan_id"])
    except loan_service.LoanError as e:
        raise ShareError(e.status, e.code, e.detail) from e
    _stale_or_raise(share, loan)
    if loan.status in (LoanStatus.COMPLETED, LoanStatus.CANCELLED):
        raise ShareError(409, "loan_not_active", "이미 끝난 약속이라 이 링크로 응답할 수 없어요")

    message = _mask(payload.get("message"), MAX_RESPONSE_CHARS) or None
    proposed = as_date(payload.get("proposed_due_on"))
    if payload.get("proposed_due_on") and proposed is None:
        raise ShareError(422, "invalid_proposed_date", "제안 날짜를 다시 확인해 주세요")
    if action == "request_change" and not (message or proposed):
        raise ShareError(422, "empty_request", "수정 요청 내용이나 제안 날짜를 적어 주세요")

    before = _loan_face(store, loan)
    sync: dict[str, Any] = {
        "status": "recorded_only",
        "loan_id": loan.loan_id,
        "before": before,
        "at": moment.isoformat(),
    }
    updated_loan = loan
    try:
        if action == "request_change" and proposed is not None:
            result = loan_service.respond(
                store,
                loan.loan_id,
                {
                    "choice": "reschedule",
                    "proposed_due_on": proposed.isoformat(),
                    "text": message or "날짜 변경 요청",
                    "occurred_at": moment.isoformat(),
                },
            )
            updated_loan = loan_service.get_loan(store, loan.loan_id)
            sync.update(
                status="synced_response",
                case_id=((result or {}).get("case") or {}).get("case_id"),
            )
        elif loan.repayment_version >= 1:
            choice = "confirm" if action == "confirm" else "request_change"
            result = loan_service.confirm(
                store,
                loan.loan_id,
                {
                    "actor_role": "counterparty",
                    "choice": choice,
                    "target_version": loan.repayment_version,
                    "target_hash": loan_service.snapshot_hash(loan),
                },
            )
            updated_loan = loan_service.get_loan(store, loan.loan_id)
            sync.update(
                status="synced_confirmation",
                # confirm()은 약속 보기 안에 사건을 한 겹 더 넣어 돌려준다
                case_id=(((result or {}).get("case") or {}).get("case") or {}).get("case_id"),
            )
        else:
            sync["reason"] = "no_repayment_snapshot"
    except loan_service.LoanError as e:
        raise ShareError(e.status, e.code, e.detail) from e

    sync.update(
        loan_status=updated_loan.status.value,
        balance=loan_service.balance(updated_loan),
        terms_version=updated_loan.terms_version,
        repayment_version=updated_loan.repayment_version,
        synced_at=moment.isoformat(),
        after=_loan_face(store, updated_loan),
    )
    response = {
        "response_id": new_id("shr"),
        "action": action,
        "message": message,
        "proposed_due_on": proposed.isoformat() if proposed else None,
        "responded_at": moment.isoformat(),
        "idempotency_key": key,
        "state_sync": {k: v for k, v in sync.items() if k != "before"},
    }
    event_id = _append_sync_event(
        event_log,
        share=share,
        event_type="share.loan.responded",
        data={
            "token": token,
            "action": action,
            "response_id": response["response_id"],
            "state_sync": _public_sync(sync),
        },
        idempotency_key=key or f"{token}:{response['response_id']}",
    )
    if event_id is not None:
        response["state_sync"]["event_id"] = event_id
    updated = registry.update(
        token,
        lambda cur: {
            **cur,
            "status": "responded",
            "responded_at": moment.isoformat(),
            "response": response,
            "responses": [*(cur.get("responses") or []), response],
            "state_sync": sync,
            "updated_at": moment.isoformat(),
        },
    )
    if updated is None:  # 응답하는 사이 소유자가 지웠다
        _drop_owner_events(event_log, share)
        raise ShareError(404, "share_not_found", "공유 링크를 찾을 수 없어요")
    return {
        "duplicate": False,
        "response": copy.deepcopy(response),
        "share": public_view(updated),
    }


def _is_owner(
    share: dict[str, Any], current_session_id: str | None, current_user_id: str | None
) -> bool:
    if share.get("owner_user_id") and current_user_id:
        return share["owner_user_id"] == current_user_id
    return bool(current_session_id and share.get("owner_session_id") == current_session_id)


def cancel_share(
    registry: LoanShareRegistry,
    token: str,
    *,
    current_session_id: str | None,
    current_user_id: str | None = None,
    now: datetime | None = None,
    event_log=None,
) -> dict[str, Any]:
    share = registry.get(token)
    if share is None:
        raise ShareError(404, "share_not_found", "공유 링크를 찾을 수 없어요")
    if not _is_owner(share, current_session_id, current_user_id):
        raise ShareError(403, "not_owner", "이 공유 링크를 취소할 권한이 없어요")
    moment = _iso_moment(now)
    if share.get("status") == "cancelled":
        return {
            "token": token,
            "status": "cancelled",
            "duplicate": True,
            "cancelled_at": share.get("cancelled_at"),
        }
    _ensure_active(share, moment)
    event_id = _append_sync_event(
        event_log,
        share=share,
        event_type="share.loan.cancelled",
        data={"token": token, "loan_id": share.get("loan_id")},
        idempotency_key=f"cancel:{token}",
    )
    updated = registry.update(
        token,
        lambda cur: {
            **cur,
            "status": "cancelled",
            "cancelled_at": moment.isoformat(),
            "updated_at": moment.isoformat(),
        },
    )
    out = {
        "token": token,
        "status": "cancelled",
        "duplicate": False,
        "cancelled_at": moment.isoformat(),
    }
    if event_id is not None:
        out["event_id"] = event_id
    if updated is not None:
        out["share"] = public_view(updated)
    else:  # 취소하는 사이 소유자가 지웠다
        _drop_owner_events(event_log, share)
    return out


def list_owner_shares(
    registry: LoanShareRegistry,
    *,
    current_session_id: str | None,
    current_user_id: str | None = None,
    loan_id: str | None = None,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for share in registry.list_all():
        if not _is_owner(share, current_session_id, current_user_id):
            continue
        if loan_id and share.get("loan_id") != loan_id:
            continue
        items.append(
            {
                "token": share.get("token"),
                "path": f"/api/share/loan/{share.get('token')}",
                "loan_id": share.get("loan_id"),
                "artifact_id": share.get("artifact_id"),
                "status": share.get("status"),
                "created_at": share.get("created_at"),
                "expires_at": share.get("expires_at"),
                "views": int(share.get("views") or 0),
                "response": copy.deepcopy(share.get("response")),
                "state_sync": _public_sync(share.get("state_sync")),
            }
        )
    items.sort(key=lambda x: (str(x.get("created_at") or ""), str(x.get("token"))), reverse=True)
    return {"items": items, "count": len(items)}


__all__ = [
    "DEFAULT_TTL_HOURS",
    "MAX_TTL_HOURS",
    "ShareError",
    "cancel_share",
    "create_share_link",
    "get_public_share",
    "list_owner_shares",
    "public_view",
    "respond_share",
]
