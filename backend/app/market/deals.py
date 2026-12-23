"""양도·양수 장터의 신청·대화·합의·인계·찜 (F06-03 · F06-05 · F06-06 · F06-08 · B09).

기존 매물 등록·조회·매칭(`app.market.service`) 위에 거래 진행 흐름을 더한다.

- **두 사람 거래**: 매물 주인이 판매자, 신청한 사람이 구매자다. 역할은 서버가 세션으로 정하고,
  요청의 ``party``·``sender``가 내 역할과 다르면 403으로 거절한다. 상대방 몫은 누를 수 없다.
  협의·인계는 **판매자가 수락한 신청**이 있어야 시작할 수 있다.
- **찜** (F06-03): 저장·해제·목록·동기화. 세션 저장소 격리, 같은 요청은 멱등.
- **신청·대화** (F06-05): 매물 신청 → 수락 시 대화방 생성. 대화 문구는 연락처를
  자동 마스킹하고, 마스킹으로 안전하게 가릴 수 없는 형태(한글 숫자 낙서·카톡 아이디 등)는
  **보내지 않고 422로 차단**한다(fail-closed, 저장 0건). 차단한 대화방은 새 메시지를 거부한다.
- **A2A 협의** (F06-06): 양측 에이전트(결정형 규칙, LLM 아님)가 가격을 조율해 합의안을
  제시하되, **양쪽 사람이 모두 승인하기 전에는 확정되지 않는다**. 한쪽만 승인하면
  ``pending_human_approval`` 그대로다.
- **인계·종료** (F06-08): 매물·인계 기록을 만들고, 판매자·구매자 **양쪽 확인이 모두 있어야**
  ``COMPLETED``. 한쪽만 확인하면 ``PENDING_CONFIRMATION``.
- **매물 검색 최소 수집** (B09): 검색은 허용된 필터만 받고 전화번호·이메일 같은 개인정보가
  섞이면 422. 응답에 연락처 필드를 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import wraps
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.v15.common import now_kst

from .community import mask_or_fail
from .registry import APPLICATION, CHAT, CHAT_MESSAGE, HANDOVER, NEGOTIATION
from .service import (
    LISTING,
    STATUS_ACTIVE,
    STATUS_CLOSED,
    WANTED,
    MarketError,
    _find_doc,
    _listing_view,
    has_hidden_contact,
    list_listings,
    record_match_outcome_by_ids,
)

FAVORITE = "market_favorite"

APP_PENDING = "pending"
APP_ACCEPTED = "accepted"
APP_REJECTED = "rejected"

HANDOVER_PENDING = "PENDING_CONFIRMATION"
HANDOVER_COMPLETED = "COMPLETED"

NEGOTIATION_PENDING = "pending_human_approval"
NEGOTIATION_AGREED = "agreed"
NEGOTIATION_DECLINED = "declined"

_LONG_DIGITS = re.compile(r"\d[\d\s\-_.]{9,}\d")


def _now_iso() -> str:
    return now_kst().isoformat()


def _atomic(fn):
    """읽기·검사·쓰기를 한 묶음으로 실행한다. 동시에 눌러도 한쪽 확인이 사라지지 않는다."""

    @wraps(fn)
    def run(store, *args, **kwargs):
        with store.lock:
            return fn(store, *args, **kwargs)

    return run


def _parties(row: dict[str, Any]) -> dict[str, Any]:
    return {"seller_id": row.get("seller_id"), "buyer_id": row.get("buyer_id")}


def _require_role(store, row: dict[str, Any], claimed: str | None) -> str:
    """내 역할. 요청이 상대방 역할을 주장하면 거절한다."""
    role = store.role_in(row)
    if role is None:  # 저장소가 당사자 아닌 행을 숨기므로 보통 여기까지 오지 않는다
        raise MarketError(404, "deal_not_found", "거래 정보를 찾을 수 없어요")
    if claimed is not None and claimed != role:
        raise MarketError(403, "party_mismatch", "상대방 몫은 대신 누를 수 없어요")
    return role


def _notify_other(
    store, row: dict[str, Any], *, code: str, ref: str, title: str, body: str, target: dict
) -> None:
    """거래 상대방에게 알림. 문구에 이름·연락처·메시지 내용을 넣지 않는다."""
    other = "buyer_id" if store.role_in(row) == "seller" else "seller_id"
    nid = f"ntf-market-{ref}"
    store.notify(
        row.get(other),
        {
            "notification_id": nid,
            "code": code,
            "kind": "action",
            "title": title,
            "body": body,
            "target": target,
            "created_at": _now_iso(),
            "meta": {"idempotency_key": nid},
        },
    )


def _deal_target(application_id: str | None) -> dict[str, Any]:
    return {"type": "market_deal", "application_id": application_id}


def _listing_brief(store, listing_id: str | None) -> dict[str, Any] | None:
    """거래 화면에 함께 보여 줄 매물 요약. 지워진 매물이면 None."""
    hit = store.get_doc(LISTING, str(listing_id))
    if hit is None:
        return None
    return _listing_view(hit[1], now_kst().date(), mine=store.is_mine(hit[1]))


def _accepted_application(store, listing_id: str, application_id: str | None) -> dict[str, Any]:
    """협의·인계의 바탕이 되는 수락된 신청. 번호가 없으면 이 매물의 내 거래가 하나일 때만 쓴다."""
    rows = [
        b
        for _i, _v, b in store.list_docs(APPLICATION)
        if b.get("listing_id") == listing_id
        and b.get("status") == APP_ACCEPTED
        and (application_id is None or b.get("application_id") == application_id)
    ]
    if len(rows) != 1:
        raise MarketError(
            409,
            "application_required",
            "판매자가 수락한 신청이 있어야 진행할 수 있어요"
            if not rows
            else "거래가 여러 개예요. application_id로 하나를 골라 주세요",
        )
    return rows[0]


def _require_open_chat(store, application: dict[str, Any]) -> None:
    hit = store.get_doc(CHAT, str(application.get("chat_id")))
    if hit is None or hit[1].get("blocked"):
        raise MarketError(409, "chat_blocked", "차단된 상대와는 협의할 수 없어요")


# ---------------------------------------------------------------- 찜 (F06-03)


def _favorite_doc_id(kind: str, target_id: str) -> str:
    return f"{kind}:{target_id}"


def _favorite_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "favorite_id": row["favorite_id"],
        "kind": row.get("target_kind"),
        "target_id": row.get("target_id"),
        "listing_id": row.get("target_id") if row.get("target_kind") == "listing" else None,
        "wanted_id": row.get("target_id") if row.get("target_kind") == "wanted" else None,
        "created_at": row.get("created_at"),
    }


def _sync_version(rows: list[dict[str, Any]]) -> str:
    keys = sorted(f"{r.get('target_kind')}:{r.get('target_id')}" for r in rows)
    return hashlib.sha1("|".join(keys).encode("utf-8")).hexdigest()[:16]


def add_favorite(
    store, *, listing_id: str | None = None, wanted_id: str | None = None
) -> dict[str, Any]:
    if bool(listing_id) == bool(wanted_id):
        raise MarketError(
            422,
            "target_required",
            "찜할 매물(listing_id)이나 양수 희망(wanted_id) 하나만 보내 주세요",
        )
    if listing_id:
        kind, target_id = "listing", listing_id
        _find_doc(store, LISTING, listing_id, "listing_id")
    else:
        kind, target_id = "wanted", str(wanted_id)
        _find_doc(store, WANTED, target_id, "wanted_id")
    doc_id = _favorite_doc_id(kind, target_id)
    with store.lock:
        cur = store.get_doc(FAVORITE, doc_id)
        if cur is not None:
            view = _favorite_view(cur[1])
            view["created"] = False
            view["idempotent_replay"] = True
            return view
        now = _now_iso()
        row = {
            "favorite_id": doc_id,
            "target_kind": kind,
            "target_id": target_id,
            "created_at": now,
            "updated_at": now,
        }
        store.put_doc(FAVORITE, doc_id, row)
    view = _favorite_view(row)
    view["created"] = True
    return view


def remove_favorite(store, target_id: str, *, kind: str | None = None) -> dict[str, Any]:
    candidates = (
        [f"{kind}:{target_id}"]
        if kind in ("listing", "wanted")
        else [f"listing:{target_id}", f"wanted:{target_id}"]
    )
    removed = False
    with store.lock:
        for doc_id in candidates:
            if store.get_doc(FAVORITE, doc_id) is not None:
                removed = store.delete_doc(FAVORITE, doc_id) or removed
    return {
        "target_id": target_id,
        "removed": removed,
        "deleted": removed,
        "idempotent": not removed,
    }


def list_favorites(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(FAVORITE)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    items = [_favorite_view(r) for r in rows]
    return {
        "count": len(items),
        "items": items,
        "sync_version": _sync_version(rows),
        "synced_at": _now_iso(),
    }


def sync_favorites(store, payload: dict[str, Any]) -> dict[str, Any]:
    """클라이언트의 찜 목록을 서버와 동기화한다(add/remove 목록을 순서대로 반영, 멱등)."""
    add = [str(x) for x in (payload.get("add") or [])]
    remove = [str(x) for x in (payload.get("remove") or [])]
    if len(add) > 200 or len(remove) > 200:
        raise MarketError(422, "too_many_items", "한 번에 200개까지만 동기화할 수 있어요")
    applied_add: list[str] = []
    applied_remove: list[str] = []
    errors: list[dict[str, str]] = []
    for item in add:
        # "listing:lst-..." 또는 listing_id 단독 표기 모두 허용
        if ":" in item:
            kind, target_id = item.split(":", 1)
        else:
            kind, target_id = "listing", item
        try:
            res = add_favorite(
                store,
                listing_id=target_id if kind == "listing" else None,
                wanted_id=target_id if kind == "wanted" else None,
            )
            if res.get("created"):
                applied_add.append(item)
        except MarketError as e:
            errors.append({"item": item, "code": e.code})
    for item in remove:
        if ":" in item:
            kind, target_id = item.split(":", 1)
            res = remove_favorite(store, target_id, kind=kind)
        else:
            res = remove_favorite(store, item)
        if res.get("removed"):
            applied_remove.append(item)
    cur = list_favorites(store)
    cur.update(
        {
            "applied_add": applied_add,
            "applied_remove": applied_remove,
            "errors": errors,
            "client_version": payload.get("client_version"),
            "server_version": cur["sync_version"],
        }
    )
    return cur


# ---------------------------------------------------------------- 신청·대화 (F06-05)


class ApplicationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str | None = Field(default=None, max_length=500)
    sender_label: str | None = Field(default=None, max_length=30)


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=1000)
    sender: str | None = Field(default=None, pattern="^(buyer|seller)$")


def _public_listing_for_apply(store, listing_id: str) -> dict[str, Any]:
    row = _find_doc(store, LISTING, listing_id, "listing_id")
    if row.get("status") != STATUS_ACTIVE or not row.get("publish_consent"):
        raise MarketError(422, "listing_not_active", "공개 동의된 활성 매물에만 신청할 수 있어요")
    return row


@_atomic
def apply_to_listing(
    store, listing_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    listing = _public_listing_for_apply(store, listing_id)
    if store.is_mine(listing):
        raise MarketError(409, "own_listing", "내가 올린 매물에는 신청할 수 없어요")
    try:
        body = ApplicationIn.model_validate(payload or {})
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_application", f"신청 내용이 올바르지 않아요: {e}") from e
    if body.message and has_hidden_contact(body.message):
        raise MarketError(
            422,
            "masking_failed",
            "연락처를 안전하게 가릴 수 없어 신청하지 않았어요. 연락처 안내는 지원하지 않아요",
        )
    masked_message = mask_or_fail(body.message, label="신청 문구", max_len=500)
    with store.lock:
        for _i, _v, existing in store.list_docs(APPLICATION):
            if existing.get("listing_id") == listing_id and existing.get("status") in (
                APP_PENDING,
                APP_ACCEPTED,
            ):
                raise MarketError(
                    409,
                    "already_applied",
                    f"이미 이 매물에 신청했어요(application_id={existing.get('application_id')})",
                )
        aid = new_id("apl")
        now = _now_iso()
        row = {
            "application_id": aid,
            "kind": "market_application",
            "seller_id": listing.get("owner_id"),
            "buyer_id": store.me,
            "listing_id": listing_id,
            "industry": listing.get("industry"),
            "region": listing.get("region"),
            "message": masked_message,
            "message_masked": True,
            "status": APP_PENDING,
            "chat_id": None,
            "created_at": now,
            "updated_at": now,
        }
        store.put_doc(APPLICATION, aid, row)
    _notify_other(
        store,
        row,
        code="MARKET_APPLICATION",
        ref=f"application-{aid}",
        title="내 매물에 신청이 왔어요",
        body=f"{row['industry']} · {row['region']} 매물이에요. 보고 수락하거나 거절해 주세요.",
        target=_deal_target(aid),
    )
    return _application_view(store, row)


def _application_view(store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "application_id": row["application_id"],
        "listing_id": row.get("listing_id"),
        "listing": _listing_brief(store, row.get("listing_id")),
        "my_role": store.role_in(row),
        "status": row.get("status"),
        "message": row.get("message"),
        "message_masked": True,
        "chat_id": row.get("chat_id"),
        "created_at": row.get("created_at"),
        "accepted_at": row.get("accepted_at"),
    }


def _find_by_key(store, collection: str, key_name: str, value: str) -> dict[str, Any]:
    for doc_id, _v, body in store.list_docs(collection):
        if body.get(key_name) == value or doc_id == value:
            return body
    raise MarketError(404, f"{key_name.replace('_id', '')}_not_found", "신청 정보를 찾을 수 없어요")


def list_applications(store, *, listing_id: str | None = None) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(APPLICATION)]
    if listing_id:
        rows = [r for r in rows if r.get("listing_id") == listing_id]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_application_view(store, r) for r in rows]}


@_atomic
def accept_application(store, application_id: str) -> dict[str, Any]:
    app_row = _find_by_key(store, APPLICATION, "application_id", application_id)
    if store.role_in(app_row) != "seller":
        raise MarketError(403, "seller_only", "신청은 판매자만 수락할 수 있어요")
    if app_row.get("status") == APP_REJECTED:
        raise MarketError(409, "application_rejected", "이미 거절한 신청이에요")
    if app_row.get("status") == APP_ACCEPTED and app_row.get("chat_id"):
        chat = _find_by_key(store, CHAT, "chat_id", str(app_row["chat_id"]))
        return {
            "application": _application_view(store, app_row),
            "chat": _chat_view(store, chat),
            "idempotent": True,
        }
    _public_listing_for_apply(store, str(app_row.get("listing_id")))
    now = _now_iso()
    chat_id = new_id("cht")
    chat = {
        "chat_id": chat_id,
        "kind": "market_chat",
        **_parties(app_row),
        "application_id": app_row["application_id"],
        "listing_id": app_row.get("listing_id"),
        "industry": app_row.get("industry"),
        "region": app_row.get("region"),
        "status": "open",
        "blocked": False,
        "created_at": now,
        "updated_at": now,
    }
    app_row.update(status=APP_ACCEPTED, chat_id=chat_id, accepted_at=now, updated_at=now)
    with store.lock:
        store.put_doc(CHAT, chat_id, chat)
        store.put_doc(APPLICATION, app_row["application_id"], app_row)
    _notify_other(
        store,
        app_row,
        code="MARKET_APPLICATION",
        ref=f"application-{app_row['application_id']}-accepted",
        title="신청이 수락됐어요",
        body="이제 거래 대화에서 이야기하고 금액을 협의할 수 있어요.",
        target=_deal_target(app_row["application_id"]),
    )
    return {
        "application": _application_view(store, app_row),
        "chat": _chat_view(store, chat),
        "idempotent": False,
    }


@_atomic
def reject_application(store, application_id: str) -> dict[str, Any]:
    app_row = _find_by_key(store, APPLICATION, "application_id", application_id)
    if store.role_in(app_row) != "seller":
        raise MarketError(403, "seller_only", "신청은 판매자만 거절할 수 있어요")
    if app_row.get("status") == APP_ACCEPTED:
        raise MarketError(409, "application_accepted", "이미 수락한 신청이에요")
    app_row.update(status=APP_REJECTED, updated_at=_now_iso())
    with store.lock:
        store.put_doc(APPLICATION, app_row["application_id"], app_row)
    _notify_other(
        store,
        app_row,
        code="MARKET_APPLICATION",
        ref=f"application-{app_row['application_id']}-rejected",
        title="신청이 거절됐어요",
        body="다른 매물을 찾아보거나 구하는 조건을 남겨 둘 수 있어요.",
        target=_deal_target(app_row["application_id"]),
    )
    return _application_view(store, app_row)


def _chat_view(store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "chat_id": row["chat_id"],
        "application_id": row.get("application_id"),
        "listing_id": row.get("listing_id"),
        "status": row.get("status"),
        "blocked": bool(row.get("blocked")),
        "blocked_by_me": row.get("blocked_by") == store.role_in(row),
        "my_role": store.role_in(row),
        "listing": _listing_brief(store, row.get("listing_id")),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_chats(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(CHAT)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    items = []
    for r in rows:
        msgs = [
            m for _i, _v, m in store.list_docs(CHAT_MESSAGE) if m.get("chat_id") == r["chat_id"]
        ]
        view = _chat_view(store, r)
        view["message_count"] = len(msgs)
        items.append(view)
    return {"count": len(items), "items": items}


def _mask_chat_body(text: str) -> str:
    """연락처를 마스킹하고, 안전하게 가릴 수 없는 연락처 표현이면 전송을 막는다."""
    from app.check.service import mask_public_text
    from app.p0b import ocr_guard

    raw = str(text).strip()
    if not raw:
        raise MarketError(422, "empty_message", "메시지 내용이 비어 있어요")
    # 마스킹으로 안전하게 가릴 수 없는 형태(한글 숫자 낙서·메신저 아이디 안내)는 먼저 차단
    if has_hidden_contact(raw):
        raise MarketError(
            422,
            "masking_failed",
            "연락처를 안전하게 가릴 수 없어 메시지를 보내지 않았어요. "
            "연락처 안내는 지원하지 않아요",
        )
    masked = mask_public_text(raw)[:1000]
    if ocr_guard.scan_pii(masked):
        raise MarketError(
            422,
            "masking_failed",
            "메시지의 개인정보 마스킹을 확인하지 못해 보내지 않았어요",
        )
    # 마스킹 뒤에도 긴 숫자열이 남아 있으면(가릴 수 없는 번호) fail-closed
    if _LONG_DIGITS.search(masked):
        raise MarketError(
            422,
            "masking_failed",
            "숫자로 된 연락처를 안전하게 가릴 수 없어 메시지를 보내지 않았어요",
        )
    return masked


@_atomic
def send_message(store, chat_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    chat = _find_by_key(store, CHAT, "chat_id", chat_id)
    if chat.get("blocked") or chat.get("status") == "blocked":
        raise MarketError(409, "chat_blocked", "차단된 대화방에는 메시지를 보낼 수 없어요")
    try:
        body = MessageIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_message", f"메시지가 올바르지 않아요: {e}") from e
    sender = _require_role(store, chat, body.sender)
    masked = _mask_chat_body(body.body)
    mid = new_id("msg")
    now = _now_iso()
    row = {
        "message_id": mid,
        "chat_id": chat_id,
        **_parties(chat),
        "sender": sender,
        "body": masked,
        "masked": True,
        "created_at": now,
    }
    with store.lock:
        store.put_doc(CHAT_MESSAGE, mid, row)
        chat["updated_at"] = now
        store.put_doc(CHAT, chat_id, chat)
    # 대화마다 하루 한 번만 알린다. 메시지 내용은 알림에 넣지 않는다
    _notify_other(
        store,
        chat,
        code="MARKET_MESSAGE",
        ref=f"message-{chat_id}-{sender}-{now[:10]}",
        title="거래 대화에 새 메시지가 있어요",
        body="앱에서 내용을 확인해 주세요.",
        target={"type": "market_chat", "chat_id": chat_id},
    )
    return _message_view(store, row)


def _message_view(store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "message_id": row["message_id"],
        "chat_id": row.get("chat_id"),
        "sender": row.get("sender"),
        "is_mine": row.get("sender") == store.role_in(row),
        "body": row.get("body"),
        "masked": True,
        "created_at": row.get("created_at"),
    }


def list_messages(store, chat_id: str) -> dict[str, Any]:
    chat = _find_by_key(store, CHAT, "chat_id", chat_id)
    rows = [b for _i, _v, b in store.list_docs(CHAT_MESSAGE) if b.get("chat_id") == chat_id]
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    items = [_message_view(store, r) for r in rows]
    return {"chat_id": chat_id, "count": len(items), "items": items, "all_masked": True} | {
        "chat": _chat_view(store, chat)
    }


@_atomic
def block_chat(store, chat_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    chat = _find_by_key(store, CHAT, "chat_id", chat_id)
    now = _now_iso()
    chat.setdefault("blocked_by", store.role_in(chat))
    chat.update(
        status="blocked", blocked=True, blocked_at=chat.get("blocked_at") or now, updated_at=now
    )
    with store.lock:
        store.put_doc(CHAT, chat_id, chat)
    view = _chat_view(store, chat)
    view["blocked_at"] = chat.get("blocked_at")
    return view


# ---------------------------------------------------------------- A2A 협의 (F06-06)


class NegotiationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    application_id: str | None = Field(default=None, max_length=80)
    wanted_id: str | None = Field(default=None, max_length=80)
    buyer_max_budget: int | None = Field(default=None, ge=0)
    rounds: int = Field(default=3, ge=1, le=5)


def _round1000(value: Decimal) -> int:
    return int((value / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 1000)


@_atomic
def create_negotiation(store, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = NegotiationIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_negotiation", f"협의 요청이 올바르지 않아요: {e}") from e
    listing = _find_doc(store, LISTING, body.listing_id, "listing_id")
    asking = listing.get("price")
    if asking is None:
        raise MarketError(422, "price_required", "가격이 있는 매물만 협의할 수 있어요")
    asking = int(asking)
    application = _accepted_application(store, body.listing_id, body.application_id)
    if store.role_in(application) != "buyer":
        # 구매자 예산을 판매자가 대신 정하지 못하게, 가격 제안은 구매자가 시작한다
        raise MarketError(403, "buyer_only", "가격 협의는 구매자가 먼저 제안해요")
    _public_listing_for_apply(store, body.listing_id)
    _require_open_chat(store, application)
    if any(
        n.get("application_id") == application["application_id"]
        and n.get("status") in (NEGOTIATION_PENDING, NEGOTIATION_AGREED)
        for _i, _v, n in store.list_docs(NEGOTIATION)
    ):
        raise MarketError(409, "negotiation_exists", "이미 진행 중이거나 합의한 협의가 있어요")
    wanted = None
    if body.wanted_id:
        wanted = _find_doc(store, WANTED, body.wanted_id, "wanted_id")
        if not store.is_mine(wanted):
            raise MarketError(403, "not_owner", "내가 올린 희망 조건만 쓸 수 있어요")
    buyer_max = body.buyer_max_budget
    if buyer_max is None and wanted is not None and wanted.get("max_budget") is not None:
        buyer_max = int(wanted["max_budget"])
    if buyer_max is None:
        buyer_max = _round1000(Decimal(asking) * Decimal("0.9"))
    buyer_max = max(0, int(buyer_max))

    now = _now_iso()
    nid = new_id("ngt")
    messages: list[dict[str, Any]] = []
    seller_offer = Decimal(asking)
    buyer_offer = Decimal(min(buyer_max, asking))
    agreed_early = buyer_offer >= seller_offer
    if agreed_early:
        seller_offer = buyer_offer = Decimal(asking)
    else:
        for rnd in range(1, body.rounds + 1):
            messages.append(
                {
                    "round": rnd,
                    "from": "seller_agent",
                    "to": "buyer_agent",
                    "price": _round1000(seller_offer),
                    "message": f"{rnd}차 제안: 희망가 기준 {_round1000(seller_offer):,}원이에요.",
                    "at": now,
                }
            )
            messages.append(
                {
                    "round": rnd,
                    "from": "buyer_agent",
                    "to": "seller_agent",
                    "price": _round1000(buyer_offer),
                    "message": (
                        f"{rnd}차 제안: 예산 안에서 {_round1000(buyer_offer):,}원까지 가능해요."
                    ),
                    "at": now,
                }
            )
            if buyer_offer >= seller_offer:
                break
            gap = seller_offer - buyer_offer
            # 양측 에이전트가 간격의 20%씩 양보한다(결정형 규칙, LLM 없음)
            seller_offer = seller_offer - gap * Decimal("0.2")
            buyer_offer = buyer_offer + gap * Decimal("0.2")
            if abs(seller_offer - buyer_offer) <= Decimal(asking) * Decimal("0.05"):
                break
    if agreed_early:
        proposed = asking
    else:
        proposed = _round1000((seller_offer + buyer_offer) / Decimal(2))
        # 합의안은 구매자 예산과 판매 희망가 사이로 자른다
        proposed = min(max(proposed, buyer_max if buyer_max <= asking else 0), asking)
    messages.append(
        {
            "round": len(messages) // 2 + 1,
            "from": "facilitator",
            "to": "both_humans",
            "price": proposed,
            "message": (
                f"양측 에이전트 협의 결과 합의안은 {proposed:,}원이에요. "
                "양쪽 사람 승인 전에는 확정되지 않아요."
            ),
            "at": now,
        }
    )
    row = {
        "negotiation_id": nid,
        "kind": "market_negotiation",
        "application_id": application["application_id"],
        **_parties(application),
        "listing_id": body.listing_id,
        "wanted_id": body.wanted_id,
        "status": NEGOTIATION_PENDING,
        "is_final": False,
        "requires_human_approval": True,
        "asking_price": asking,
        "buyer_max_budget": buyer_max,
        "agreement": {
            "proposed_price": proposed,
            "currency": "KRW",
            "rounds": body.rounds,
            "basis": "결정형 에이전트 협의(LLM 0건)",
            "final": False,
            "note": "양쪽 사람이 모두 승인해야 확정돼요",
        },
        "approvals": {
            "seller": {"approved": None, "approved_at": None},
            "buyer": {"approved": None, "approved_at": None},
        },
        "messages": messages,
        "agreed_price": None,
        "agreed_at": None,
        "created_at": now,
        "updated_at": now,
    }
    with store.lock:
        store.put_doc(NEGOTIATION, nid, row)
    _notify_other(
        store,
        row,
        code="MARKET_NEGOTIATION",
        ref=f"negotiation-{nid}",
        title="가격 합의안이 나왔어요",
        body=f"합의안은 {proposed:,}원이에요. 양쪽이 모두 승인해야 확정돼요.",
        target=_deal_target(row["application_id"]),
    )
    return _negotiation_view(store, row)


def _negotiation_view(store, row: dict[str, Any]) -> dict[str, Any]:
    approvals = row.get("approvals") or {}
    seller_ok = bool((approvals.get("seller") or {}).get("approved"))
    buyer_ok = bool((approvals.get("buyer") or {}).get("approved"))
    return {
        "negotiation_id": row["negotiation_id"],
        "listing_id": row.get("listing_id"),
        "application_id": row.get("application_id"),
        "my_role": store.role_in(row),
        "wanted_id": row.get("wanted_id") if store.role_in(row) == "buyer" else None,
        "asking_price": row.get("asking_price"),
        "status": row.get("status"),
        "is_final": bool(row.get("is_final")),
        "requires_human_approval": True,
        "agreement": dict(row.get("agreement") or {}),
        "approvals": approvals,
        "both_approved": seller_ok and buyer_ok,
        "agreed_price": row.get("agreed_price"),
        "agreed_at": row.get("agreed_at"),
        "messages": list(row.get("messages") or []),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def get_negotiation(store, negotiation_id: str) -> dict[str, Any]:
    row = _find_by_key(store, NEGOTIATION, "negotiation_id", negotiation_id)
    return _negotiation_view(store, row)


def list_negotiations(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(NEGOTIATION)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_negotiation_view(store, r) for r in rows]}


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str | None = Field(default=None, pattern="^(seller|buyer)$")
    approve: bool = True
    consent: bool = True


def _recheck_before_approval(store, row: dict[str, Any]) -> None:
    """승인 직전에 지금 상태를 다시 본다: 매물 공개 여부·희망가·차단·다른 구매자와의 합의."""
    listing = _public_listing_for_apply(store, str(row.get("listing_id")))
    if listing.get("price") != row.get("asking_price"):
        raise MarketError(409, "snapshot_changed", "매물 가격이 바뀌었어요. 다시 제안해 주세요")
    _require_open_chat(
        store, _accepted_application(store, row["listing_id"], row.get("application_id"))
    )
    if store.listing_agreed_elsewhere(row["listing_id"], row["negotiation_id"]):
        raise MarketError(409, "listing_already_agreed", "이 매물은 다른 분과 먼저 합의했어요")


@_atomic
def approve_negotiation(store, negotiation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """사람 승인 게이트. 양쪽 모두 approve=True여야 ``agreed``로 확정된다."""
    row = _find_by_key(store, NEGOTIATION, "negotiation_id", negotiation_id)
    try:
        body = ApprovalIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_approval", f"승인 요청이 올바르지 않아요: {e}") from e
    party = _require_role(store, row, body.party)
    if body.approve is True and body.consent is not True:
        raise MarketError(422, "consent_required", "승인에는 명시적 동의(consent=true)가 필요해요")
    if row.get("status") == NEGOTIATION_AGREED:
        view = _negotiation_view(store, row)
        view["idempotent"] = True
        return view
    if row.get("status") == NEGOTIATION_DECLINED:
        raise MarketError(
            409, "negotiation_declined", "이미 거절된 합의안이에요. 새로 제안해 주세요"
        )
    if body.approve is True:
        _recheck_before_approval(store, row)
    now = _now_iso()
    approvals = row.setdefault("approvals", {})
    approvals[party] = {"approved": bool(body.approve), "approved_at": now}
    if body.approve is False:
        row["status"] = NEGOTIATION_DECLINED
        row["is_final"] = False
        row["agreement"]["final"] = False
    else:
        both = all(bool((approvals.get(p) or {}).get("approved")) for p in ("seller", "buyer"))
        if both:
            row["status"] = NEGOTIATION_AGREED
            row["is_final"] = True
            row["agreed_price"] = row["agreement"]["proposed_price"]
            row["agreed_at"] = now
            row["agreement"]["final"] = True
        else:
            # 한쪽만 승인 → 아직 확정 아님
            row["status"] = NEGOTIATION_PENDING
            row["is_final"] = False
            row["agreement"]["final"] = False
    row["updated_at"] = now
    with store.lock:
        store.put_doc(NEGOTIATION, row["negotiation_id"], row)
    if row["status"] == NEGOTIATION_AGREED and row.get("wanted_id"):
        # 양쪽 합의 확정 = 이 매칭이 실제 거래로 이어졌다는 정확도 기록 (F06-04)
        record_match_outcome_by_ids(
            store,
            str(row.get("listing_id") or ""),
            str(row.get("wanted_id")),
            outcome="deal_agreed",
            source="negotiation_agreed",
        )
    declined = row["status"] == NEGOTIATION_DECLINED
    _notify_other(
        store,
        row,
        code="MARKET_NEGOTIATION",
        ref=f"negotiation-{negotiation_id}-{party}-{'declined' if declined else 'approved'}",
        title=(
            "합의안이 거절됐어요"
            if declined
            else "가격에 합의했어요"
            if row["is_final"]
            else "상대방이 합의안을 승인했어요"
        ),
        body=(
            "다른 금액으로 다시 제안할 수 있어요."
            if declined
            else "인계 단계로 넘어가 주세요."
            if row["is_final"]
            else "내용을 보고 승인하면 금액이 확정돼요."
        ),
        target=_deal_target(row.get("application_id")),
    )
    out = _negotiation_view(store, row)
    out["idempotent"] = False
    return out


# ---------------------------------------------------------------- 인계·종료 (F06-08)


class HandoverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    application_id: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=300)


class HandoverConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str | None = Field(default=None, pattern="^(seller|buyer)$")
    consent: bool = True
    note: str | None = Field(default=None, max_length=300)


@_atomic
def create_handover(store, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = HandoverIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_handover", f"인계 요청이 올바르지 않아요: {e}") from e
    listing = _find_doc(store, LISTING, body.listing_id, "listing_id")
    application = _accepted_application(store, body.listing_id, body.application_id)
    for _i, _v, existing in store.list_docs(HANDOVER):
        if existing.get("application_id") == application["application_id"]:
            view = _handover_view(store, existing)  # 두 사람이 각자 열어도 인계 기록은 하나다
            view["idempotent"] = True
            return view
    if listing.get("status") != STATUS_ACTIVE:
        raise MarketError(409, "listing_closed", "이미 닫힌 매물이라 인계를 시작할 수 없어요")
    if store.listing_agreed_elsewhere(body.listing_id, None, application["application_id"]):
        raise MarketError(409, "listing_already_agreed", "이 매물은 다른 분과 먼저 합의했어요")
    hid = new_id("hnd")
    now = _now_iso()
    row = {
        "handover_id": hid,
        "kind": "market_handover",
        "listing_id": body.listing_id,
        "application_id": application["application_id"],
        **_parties(application),
        "created_by": store.role_in(application),
        "industry": listing.get("industry"),
        "region": listing.get("region"),
        "status": HANDOVER_PENDING,
        "completed": False,
        "confirmations": {
            "seller": {"confirmed": False, "confirmed_at": None, "note": None},
            "buyer": {"confirmed": False, "confirmed_at": None, "note": None},
        },
        "note": mask_or_fail(body.note, label="인계 메모", max_len=300),
        "created_at": now,
        "updated_at": now,
        "completed_at": None,
    }
    with store.lock:
        store.put_doc(HANDOVER, hid, row)
    return _handover_view(store, row)


def _handover_view(store, row: dict[str, Any]) -> dict[str, Any]:
    conf = row.get("confirmations") or {}
    waiting = [p for p in ("seller", "buyer") if not (conf.get(p) or {}).get("confirmed")]
    return {
        "handover_id": row["handover_id"],
        "listing_id": row.get("listing_id"),
        "application_id": row.get("application_id"),
        "status": row.get("status"),
        "transaction_status": row.get("status"),
        "my_role": store.role_in(row),
        "completed": bool(row.get("completed")),
        "confirmations": conf,
        "waiting_for": waiting,
        "note": row.get("note"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "completed_at": row.get("completed_at"),
    }


def get_handover(store, handover_id: str) -> dict[str, Any]:
    return _handover_view(store, _find_by_key(store, HANDOVER, "handover_id", handover_id))


def list_handovers(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(HANDOVER)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_handover_view(store, r) for r in rows]}


@_atomic
def confirm_handover(store, handover_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """한쪽 확인만으로는 완료되지 않는다. 양쪽 확인이 모두 있어야 COMPLETED."""
    row = _find_by_key(store, HANDOVER, "handover_id", handover_id)
    try:
        body = HandoverConfirmIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_confirmation", f"확인 요청이 올바르지 않아요: {e}") from e
    party = _require_role(store, row, body.party)
    if body.consent is not True:
        raise MarketError(
            422, "consent_required", "인계 확인에는 명시적 동의(consent=true)가 필요해요"
        )
    if row.get("status") == HANDOVER_COMPLETED:
        view = _handover_view(store, row)
        view["idempotent"] = True
        return view
    now = _now_iso()
    conf = row.setdefault("confirmations", {})
    slot = conf.setdefault(party, {"confirmed": False, "confirmed_at": None, "note": None})
    if not slot.get("confirmed"):
        slot["confirmed"] = True
        slot["confirmed_at"] = now
        slot["note"] = mask_or_fail(body.note, label="확인 메모", max_len=300)
    both = all(bool((conf.get(p) or {}).get("confirmed")) for p in ("seller", "buyer"))
    if both:
        row["status"] = HANDOVER_COMPLETED
        row["completed"] = True
        row["completed_at"] = now
        # 매물을 종료 처리한다(인계 완료)
        try:
            listing = _find_doc(store, LISTING, str(row.get("listing_id")), "listing_id")
            listing.update(
                status=STATUS_CLOSED,
                closed_reason="handover_completed",
                closed_at=listing.get("closed_at") or now,
                updated_at=now,
            )
            with store.lock:
                store.put_doc(LISTING, listing["listing_id"], listing)
        except MarketError:
            pass
    else:
        row["status"] = HANDOVER_PENDING
        row["completed"] = False
    row["updated_at"] = now
    with store.lock:
        store.put_doc(HANDOVER, row["handover_id"], row)
    _notify_other(
        store,
        row,
        code="MARKET_HANDOVER",
        ref=f"handover-{handover_id}-{party}",
        title="거래를 마쳤어요" if both else "상대방이 인계를 확인했어요",
        body=(
            "양쪽이 모두 인계를 확인했어요."
            if both
            else "입금·명의 변경·양도비를 확인한 뒤 내 확인도 눌러 주세요."
        ),
        target=_deal_target(row.get("application_id")),
    )
    out = _handover_view(store, row)
    out["idempotent"] = False
    return out


# ---------------------------------------------------------------- 매물 검색 최소 수집 (B09)

SEARCH_FILTER_KEYS = (
    "industry",
    "region",
    "district",
    "neighborhood",
    "min_price",
    "max_price",
    "min_remaining_sessions",
    "has_check",
)


def _looks_like_pii(value: Any) -> bool:
    if value is None or not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    from app.p0b import ocr_guard

    if ocr_guard.scan_pii(text):
        return True
    digits = re.sub(r"\D", "", text)
    return len(digits) >= 7 and len(digits) >= len(text.replace("-", "")) - 2


def search_listings(store, filters: dict[str, Any], *, as_of: date | None = None) -> dict[str, Any]:
    """허용된 필터만 받는 매물 검색. 개인정보가 섞인 검색어는 거부하고 수집하지 않는다."""
    clean: dict[str, Any] = {}
    for key, value in filters.items():
        if value is None:
            continue
        if key not in SEARCH_FILTER_KEYS:
            if isinstance(value, str) and _looks_like_pii(value):
                raise MarketError(
                    422,
                    "pii_not_allowed",
                    "검색 조건에 전화번호·이메일 같은 개인정보는 넣을 수 없어요",
                )
            raise MarketError(422, "filter_not_allowed", f"허용되지 않은 검색 조건이에요: {key}")
        if isinstance(value, str) and _looks_like_pii(value):
            raise MarketError(
                422,
                "pii_not_allowed",
                "검색 조건에 전화번호·이메일 같은 개인정보는 넣을 수 없어요",
            )
        clean[key] = value
    result = list_listings(
        store,
        industry=clean.get("industry"),
        region=clean.get("region"),
        district=clean.get("district"),
        neighborhood=clean.get("neighborhood"),
        min_price=clean.get("min_price"),
        max_price=clean.get("max_price"),
        min_remaining_sessions=clean.get("min_remaining_sessions"),
        has_check=clean.get("has_check"),
        status="active",
        as_of=as_of,
    )
    return {
        "count": result["count"],
        "items": result["items"],
        "filters": clean,
        "privacy": {
            "pii_collected": [],
            "fields_collected": list(SEARCH_FILTER_KEYS),
            "contact_fields_exposed": [],
            "raw_query_logged": False,
            "note": "검색은 업종·지역·가격 조건만 받고 연락처·개인정보는 받지도 저장하지도 않아요",
        },
    }


__all__ = [
    "APPLICATION",
    "CHAT",
    "CHAT_MESSAGE",
    "FAVORITE",
    "HANDOVER",
    "HANDOVER_COMPLETED",
    "HANDOVER_PENDING",
    "NEGOTIATION",
    "NEGOTIATION_AGREED",
    "NEGOTIATION_DECLINED",
    "NEGOTIATION_PENDING",
    "accept_application",
    "add_favorite",
    "apply_to_listing",
    "approve_negotiation",
    "block_chat",
    "confirm_handover",
    "create_handover",
    "create_negotiation",
    "get_handover",
    "get_negotiation",
    "list_applications",
    "list_chats",
    "list_favorites",
    "list_handovers",
    "list_messages",
    "list_negotiations",
    "reject_application",
    "remove_favorite",
    "search_listings",
    "send_message",
    "sync_favorites",
]
