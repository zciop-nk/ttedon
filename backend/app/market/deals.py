"""양도·양수 장터의 신청·대화·합의·인계·찜 (F06-03 · F06-05 · F06-06 · F06-08 · B09).

기존 매물 등록·조회·매칭(`app.market.service`) 위에 거래 진행 흐름을 더한다.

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
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import new_id
from app.v15.common import now_kst

from .community import mask_or_fail
from .service import (
    LISTING,
    STATUS_ACTIVE,
    STATUS_CLOSED,
    WANTED,
    MarketError,
    _find_doc,
    list_listings,
)

FAVORITE = "market_favorite"
APPLICATION = "market_application"
CHAT = "market_chat"
CHAT_MESSAGE = "market_chat_message"
NEGOTIATION = "market_negotiation"
HANDOVER = "market_handover"

APP_PENDING = "pending"
APP_ACCEPTED = "accepted"
APP_REJECTED = "rejected"

HANDOVER_PENDING = "PENDING_CONFIRMATION"
HANDOVER_COMPLETED = "COMPLETED"

NEGOTIATION_PENDING = "pending_human_approval"
NEGOTIATION_AGREED = "agreed"
NEGOTIATION_DECLINED = "declined"

# 마스킹으로 안전하게 가릴 수 없는 연락처 표현(한글 숫자 낱말·메신저 아이디 안내)
_KOREAN_DIGITS = "공영일이삼사오육칠팔구"
_OBFUSCATED_PHONE = re.compile(rf"(?:[{_KOREAN_DIGITS}])(?:[\s\-_.]*[{_KOREAN_DIGITS}]){{6,}}")
_MESSENGER_ID = re.compile(
    r"(?:카\s*톡|카카오톡|텔레그램|인스타(?:그램)?|오픈\s*채팅|위챗)"
    r"[^\n]{0,25}?(?:아이디|ID|id|@|[A-Za-z][A-Za-z0-9_.]{2,})",
)
_LONG_DIGITS = re.compile(r"\d[\d\s\-_.]{9,}\d")


def _now_iso() -> str:
    return now_kst().isoformat()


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
    sender: str = Field(default="buyer", pattern="^(buyer|seller)$")


def _public_listing_for_apply(store, listing_id: str) -> dict[str, Any]:
    row = _find_doc(store, LISTING, listing_id, "listing_id")
    if row.get("status") != STATUS_ACTIVE or not row.get("publish_consent"):
        raise MarketError(422, "listing_not_active", "공개 동의된 활성 매물에만 신청할 수 있어요")
    return row


def apply_to_listing(
    store, listing_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    listing = _public_listing_for_apply(store, listing_id)
    try:
        body = ApplicationIn.model_validate(payload or {})
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_application", f"신청 내용이 올바르지 않아요: {e}") from e
    masked_message = mask_or_fail(body.message, label="신청 문구", max_len=500)
    with store.lock:
        for _i, _v, existing in store.list_docs(APPLICATION):
            if existing.get("listing_id") == listing_id and existing.get("status") == APP_PENDING:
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
    return _application_view(row)


def _application_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "application_id": row["application_id"],
        "listing_id": row.get("listing_id"),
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
    return {"count": len(rows), "items": [_application_view(r) for r in rows]}


def accept_application(store, application_id: str) -> dict[str, Any]:
    app_row = _find_by_key(store, APPLICATION, "application_id", application_id)
    if app_row.get("status") == APP_REJECTED:
        raise MarketError(409, "application_rejected", "이미 거절한 신청이에요")
    if app_row.get("status") == APP_ACCEPTED and app_row.get("chat_id"):
        chat = _find_by_key(store, CHAT, "chat_id", str(app_row["chat_id"]))
        return {
            "application": _application_view(app_row),
            "chat": _chat_view(chat),
            "idempotent": True,
        }
    now = _now_iso()
    chat_id = new_id("cht")
    chat = {
        "chat_id": chat_id,
        "kind": "market_chat",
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
    return {
        "application": _application_view(app_row),
        "chat": _chat_view(chat),
        "idempotent": False,
    }


def reject_application(store, application_id: str) -> dict[str, Any]:
    app_row = _find_by_key(store, APPLICATION, "application_id", application_id)
    if app_row.get("status") == APP_ACCEPTED:
        raise MarketError(409, "application_accepted", "이미 수락한 신청이에요")
    app_row.update(status=APP_REJECTED, updated_at=_now_iso())
    with store.lock:
        store.put_doc(APPLICATION, app_row["application_id"], app_row)
    return _application_view(app_row)


def _chat_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "chat_id": row["chat_id"],
        "application_id": row.get("application_id"),
        "listing_id": row.get("listing_id"),
        "status": row.get("status"),
        "blocked": bool(row.get("blocked")),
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
        view = _chat_view(r)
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
    if _OBFUSCATED_PHONE.search(raw) or _MESSENGER_ID.search(raw):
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


def send_message(store, chat_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    chat = _find_by_key(store, CHAT, "chat_id", chat_id)
    if chat.get("blocked") or chat.get("status") == "blocked":
        raise MarketError(409, "chat_blocked", "차단된 대화방에는 메시지를 보낼 수 없어요")
    try:
        body = MessageIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_message", f"메시지가 올바르지 않아요: {e}") from e
    masked = _mask_chat_body(body.body)
    mid = new_id("msg")
    now = _now_iso()
    row = {
        "message_id": mid,
        "chat_id": chat_id,
        "sender": body.sender,
        "body": masked,
        "masked": True,
        "created_at": now,
    }
    with store.lock:
        store.put_doc(CHAT_MESSAGE, mid, row)
        chat["updated_at"] = now
        store.put_doc(CHAT, chat_id, chat)
    return _message_view(row)


def _message_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "message_id": row["message_id"],
        "chat_id": row.get("chat_id"),
        "sender": row.get("sender"),
        "body": row.get("body"),
        "masked": True,
        "created_at": row.get("created_at"),
    }


def list_messages(store, chat_id: str) -> dict[str, Any]:
    _find_by_key(store, CHAT, "chat_id", chat_id)
    rows = [b for _i, _v, b in store.list_docs(CHAT_MESSAGE) if b.get("chat_id") == chat_id]
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    items = [_message_view(r) for r in rows]
    return {"chat_id": chat_id, "count": len(items), "items": items, "all_masked": True}


def block_chat(store, chat_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    chat = _find_by_key(store, CHAT, "chat_id", chat_id)
    now = _now_iso()
    chat.update(
        status="blocked", blocked=True, blocked_at=chat.get("blocked_at") or now, updated_at=now
    )
    with store.lock:
        store.put_doc(CHAT, chat_id, chat)
    view = _chat_view(chat)
    view["blocked_at"] = chat.get("blocked_at")
    return view


# ---------------------------------------------------------------- A2A 협의 (F06-06)


class NegotiationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: str = Field(min_length=1, max_length=80)
    wanted_id: str | None = Field(default=None, max_length=80)
    buyer_max_budget: int | None = Field(default=None, ge=0)
    rounds: int = Field(default=3, ge=1, le=5)


def _round1000(value: Decimal) -> int:
    return int((value / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 1000)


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
    wanted = None
    if body.wanted_id:
        wanted = _find_doc(store, WANTED, body.wanted_id, "wanted_id")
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
    return _negotiation_view(row)


def _negotiation_view(row: dict[str, Any]) -> dict[str, Any]:
    approvals = row.get("approvals") or {}
    seller_ok = bool((approvals.get("seller") or {}).get("approved"))
    buyer_ok = bool((approvals.get("buyer") or {}).get("approved"))
    return {
        "negotiation_id": row["negotiation_id"],
        "listing_id": row.get("listing_id"),
        "wanted_id": row.get("wanted_id"),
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
    return _negotiation_view(row)


def list_negotiations(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(NEGOTIATION)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_negotiation_view(r) for r in rows]}


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str = Field(pattern="^(seller|buyer)$")
    approve: bool = True
    consent: bool = True


def approve_negotiation(store, negotiation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """사람 승인 게이트. 양쪽 모두 approve=True여야 ``agreed``로 확정된다."""
    row = _find_by_key(store, NEGOTIATION, "negotiation_id", negotiation_id)
    try:
        body = ApprovalIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_approval", f"승인 요청이 올바르지 않아요: {e}") from e
    if body.approve is True and body.consent is not True:
        raise MarketError(422, "consent_required", "승인에는 명시적 동의(consent=true)가 필요해요")
    if row.get("status") == NEGOTIATION_AGREED:
        view = _negotiation_view(row)
        view["idempotent"] = True
        return view
    now = _now_iso()
    approvals = row.setdefault("approvals", {})
    approvals[body.party] = {"approved": bool(body.approve), "approved_at": now}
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
    out = _negotiation_view(row)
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
    party: str = Field(pattern="^(seller|buyer)$")
    consent: bool = True
    note: str | None = Field(default=None, max_length=300)


def create_handover(store, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = HandoverIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_handover", f"인계 요청이 올바르지 않아요: {e}") from e
    listing = _find_doc(store, LISTING, body.listing_id, "listing_id")
    hid = new_id("hnd")
    now = _now_iso()
    row = {
        "handover_id": hid,
        "kind": "market_handover",
        "listing_id": body.listing_id,
        "application_id": body.application_id,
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
    return _handover_view(row)


def _handover_view(row: dict[str, Any]) -> dict[str, Any]:
    conf = row.get("confirmations") or {}
    waiting = [p for p in ("seller", "buyer") if not (conf.get(p) or {}).get("confirmed")]
    return {
        "handover_id": row["handover_id"],
        "listing_id": row.get("listing_id"),
        "application_id": row.get("application_id"),
        "status": row.get("status"),
        "transaction_status": row.get("status"),
        "completed": bool(row.get("completed")),
        "confirmations": conf,
        "waiting_for": waiting,
        "note": row.get("note"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "completed_at": row.get("completed_at"),
    }


def get_handover(store, handover_id: str) -> dict[str, Any]:
    return _handover_view(_find_by_key(store, HANDOVER, "handover_id", handover_id))


def list_handovers(store) -> dict[str, Any]:
    rows = [b for _i, _v, b in store.list_docs(HANDOVER)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": [_handover_view(r) for r in rows]}


def confirm_handover(store, handover_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """한쪽 확인만으로는 완료되지 않는다. 양쪽 확인이 모두 있어야 COMPLETED."""
    row = _find_by_key(store, HANDOVER, "handover_id", handover_id)
    try:
        body = HandoverConfirmIn.model_validate(payload)
    except Exception as e:  # noqa: BLE001
        raise MarketError(422, "invalid_confirmation", f"확인 요청이 올바르지 않아요: {e}") from e
    if body.consent is not True:
        raise MarketError(
            422, "consent_required", "인계 확인에는 명시적 동의(consent=true)가 필요해요"
        )
    if row.get("status") == HANDOVER_COMPLETED:
        view = _handover_view(row)
        view["idempotent"] = True
        return view
    now = _now_iso()
    conf = row.setdefault("confirmations", {})
    slot = conf.setdefault(body.party, {"confirmed": False, "confirmed_at": None, "note": None})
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
    out = _handover_view(row)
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
