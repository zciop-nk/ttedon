"""자동 수집 서비스 — 수신 토큰 발급·폐기, 이벤트 받기(멱등·한도·마스킹·분류), 타임라인, 파기.

규칙:
- 토큰 원문은 발급 응답에서 한 번만 보여 준다. 저장소에는 SHA-256 해시만 둔다.
- 계정·세션·토큰이 지워지면 그 소유자의 토큰·이벤트·타임라인·중복표를 바로 파기한다.
- 같은 external_id(또는 같은 내용)가 다시 오면 새로 쌓지 않고 기존 결과를 돌려준다.
- 원문 텍스트는 저장하지 않는다. 마스킹한 근거 한 줄만 남긴다.
- 보낸 사람 자리의 전화번호·이메일은 가린다. 돈과 상관없는 알림은 보낸 사람도 남기지 않는다.
- 타임라인 업데이트는 자동, 답장·송금 같은 외부 동작은 하지 않는다(초안/승인 대기만).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import Any

from app.approval.store import KST, new_id

from . import timeline as timeline_mod
from .classify import GENERAL_IGNORE, classify
from .masking import EVIDENCE_MAX, clean_sender_name, display_sender, mask_text, person_key
from .store import COLLECTIONS, IngestRegistry

DEFAULT_DAILY_LIMIT = 100
MAX_DAILY_LIMIT = 500
MAX_LABEL_LEN = 40
MAX_ACTIVE_TOKENS = 5  # 한 사람이 동시에 쓸 수 있는 토큰
MAX_TOKENS_PER_DAY = 10  # 폐기하고 다시 만들기를 되풀이해 한도를 피하지 못하게
MAX_OWNER_DAILY_EVENTS = 500  # 토큰을 여러 개 만들어도 한 사람이 하루에 보낼 수 있는 수
EVENT_RETENTION_DAYS = 90  # 받은 알림 기록·폐기한 토큰
TIMELINE_RETENTION_DAYS = 365  # 사람별 기록
DEFAULT_LABEL = "내 기기"
TOKEN_PREFIX = "tdi_"

AUTO_EXECUTED = False
NOTE = "기록과 타임라인 업데이트만 했어요. 답장·송금은 사용자가 승인하기 전에는 실행하지 않아요."
IGNORED_NOTE = "돈과 상관없는 알림이에요. 보낸 사람과 내용은 저장하지 않고 받은 시각만 남겨요."
# 메시지 번호도 시각도 없이 온 같은 내용은 이 시간 안이면 다시 보낸 것으로 본다
RESEND_WINDOW = timedelta(minutes=10)


class IngestError(Exception):
    def __init__(self, status: int, code: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra


def _locked(fn):
    """읽고-고치고-쓰는 동안 다른 수신·폐기·파기가 끼어들지 못하게 한다."""

    @wraps(fn)
    def run(registry: IngestRegistry, *args: Any, **kwargs: Any):
        with registry.lock:
            return fn(registry, *args, **kwargs)

    return run


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat()


def _day(dt: datetime) -> str:
    return dt.astimezone(KST).date().isoformat()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_plain_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _owned(rec: dict[str, Any], user_id: str | None, session_id: str) -> bool:
    return (user_id is not None and rec.get("owner_user_id") == user_id) or (
        rec.get("owner_session_id") == session_id
    )


def _owner_key(user_id: str | None, session_id: str) -> str:
    return f"u:{user_id}" if user_id else f"s:{session_id}"


# --- 토큰 ---
@_locked
def issue_token(
    registry: IngestRegistry,
    *,
    user_id: str | None,
    session_id: str,
    label: str | None = None,
    daily_limit: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    at = now or _now()
    cleaned_label = (label or "").strip() or DEFAULT_LABEL
    if len(cleaned_label) > MAX_LABEL_LEN:
        raise IngestError(422, "invalid_label", f"이름은 {MAX_LABEL_LEN}자 이하로 적어 주세요")
    limit = DEFAULT_DAILY_LIMIT if daily_limit is None else int(daily_limit)
    if limit < 1 or limit > MAX_DAILY_LIMIT:
        raise IngestError(
            422,
            "invalid_daily_limit",
            f"하루 한도는 1~{MAX_DAILY_LIMIT}번 사이로 골라 주세요",
        )
    today = _day(at)
    mine = [t for t in registry.list("token") if _owned(t, user_id, session_id)]
    if sum(1 for t in mine if not t.get("revoked_at")) >= MAX_ACTIVE_TOKENS:
        raise IngestError(
            409,
            "too_many_tokens",
            f"수신 토큰은 {MAX_ACTIVE_TOKENS}개까지 쓸 수 있어요. "
            "쓰지 않는 토큰을 폐기하고 다시 만들어 주세요",
            limit=MAX_ACTIVE_TOKENS,
        )
    if sum(1 for t in mine if str(t.get("created_at"))[:10] == today) >= MAX_TOKENS_PER_DAY:
        raise IngestError(
            429,
            "token_daily_limit",
            f"수신 토큰은 하루에 {MAX_TOKENS_PER_DAY}개까지 만들 수 있어요. "
            "내일 다시 만들어 주세요",
            limit=MAX_TOKENS_PER_DAY,
            retry_after_s=_retry_after_s(at),
        )
    token = _new_plain_token()
    token_id = new_id("itk")
    record = {
        "token_id": token_id,
        "owner_user_id": user_id,
        "owner_session_id": session_id,
        "label": cleaned_label,
        "created_at": _iso(at),
        "daily_limit": limit,
        "revoked_at": None,
        "last_used_at": None,
        "last_used_on": None,
        "last_source": None,
        "total_events": 0,
    }
    registry.put("token", hash_token(token), record)
    return {
        "token": token,
        "token_id": token_id,
        "label": cleaned_label,
        "created_at": record["created_at"],
        "daily_limit": limit,
        "note": "이 토큰은 지금 한 번만 보여요. 저장소에는 해시만 남아 나중에 다시 볼 수 없어요.",
    }


def _used_today(registry: IngestRegistry, token_id: str, today: str) -> int:
    return sum(
        1 for e in registry.list_where("event", token_id=token_id) if e.get("received_on") == today
    )


def _owner_used_today(
    registry: IngestRegistry, user_id: str | None, session_id: str, today: str
) -> int:
    owner = {"owner_user_id": user_id} if user_id else {"owner_session_id": session_id}
    return len(registry.list_where("event", received_on=today, **owner))


def _public_token(registry: IngestRegistry, rec: dict[str, Any], today: str) -> dict[str, Any]:
    used = _used_today(registry, rec["token_id"], today)
    return {
        "token_id": rec["token_id"],
        "label": rec["label"],
        "created_at": rec["created_at"],
        "daily_limit": rec["daily_limit"],
        "revoked_at": rec.get("revoked_at"),
        "last_used_at": rec.get("last_used_at"),
        "last_used_on": rec.get("last_used_on"),
        "last_source": rec.get("last_source"),
        "total_events": rec.get("total_events", 0),
        "used_today": used,
        "remaining_today": max(0, int(rec["daily_limit"]) - used),
    }


def list_tokens(
    registry: IngestRegistry,
    *,
    user_id: str | None,
    session_id: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    today = _day(now or _now())
    rows = [
        _public_token(registry, rec, today)
        for rec in registry.list("token")
        if _owned(rec, user_id, session_id)
    ]
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return rows


@_locked
def revoke_token(
    registry: IngestRegistry,
    *,
    user_id: str | None,
    session_id: str,
    token_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    at = now or _now()
    for key in registry.keys("token"):
        rec = registry.get("token", key)
        if rec is None or rec.get("token_id") != token_id:
            continue
        if not _owned(rec, user_id, session_id):
            break
        if rec.get("revoked_at") is None:
            rec["revoked_at"] = _iso(at)
            registry.put("token", key, rec)
        return {"revoked": True, "token_id": token_id, "revoked_at": rec["revoked_at"]}
    raise IngestError(404, "token_not_found", "그 수신 토큰을 찾을 수 없어요")


def _live_token(registry: IngestRegistry, key: str) -> dict[str, Any]:
    rec = registry.get("token", key)
    if rec is None:
        raise IngestError(401, "invalid_ingest_token", "수신 토큰이 올바르지 않아요")
    if rec.get("revoked_at"):
        raise IngestError(401, "token_revoked", "폐기한 수신 토큰이에요")
    return rec


def authenticate(registry: IngestRegistry, raw_token: str | None) -> tuple[str, dict[str, Any]]:
    """Bearer 토큰 → (해시 키, 토큰 레코드). 없거나 폐기됐으면 IngestError."""
    if not raw_token or not raw_token.strip():
        raise IngestError(401, "missing_ingest_token", "수신 토큰이 필요해요")
    key = hash_token(raw_token.strip())
    return key, _live_token(registry, key)


def _retry_after_s(now: datetime) -> int:
    local = now.astimezone(KST)
    tomorrow = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - local).total_seconds()))


# --- 이벤트 받기 ---
def _dedupe_key(
    *,
    user_id: str | None,
    session_id: str,
    source: str,
    external_id: str | None,
    sender_name: str,
    occurred: datetime | None,
    raw_text: str,
) -> str:
    if external_id and external_id.strip():
        body = f"ext|{source}|{external_id.strip()}"
    else:
        digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        when = occurred.astimezone(KST).isoformat() if occurred else "unknown"
        body = f"auto|{source}|{sender_name}|{when}|{digest}"
    return hashlib.sha256(f"{_owner_key(user_id, session_id)}|{body}".encode()).hexdigest()


def _public_event(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event["event_id"],
        "source": event["source"],
        "sender_name": event["sender_name"],
        "category": event["category"],
        "intent": event["intent"],
        "ignored": event["ignored"],
        "reason": event["reason"],
        "extracted": dict(event.get("extracted") or {}),
        "masked_text": event.get("masked_text") or None,
        "occurred_at": event["occurred_at"],
        "received_at": event["received_at"],
        "received_on": event["received_on"],
        "timeline_id": event.get("timeline_id"),
        "timeline_entry_id": event.get("timeline_entry_id"),
    }


@_locked
def ingest_event(
    registry: IngestRegistry,
    *,
    token_key: str,
    token: dict[str, Any],
    source: str,
    sender_name: str | None,
    text: str,
    occurred_at: datetime | None = None,
    external_id: str | None = None,
    now: datetime | None = None,
) -> tuple[int, dict[str, Any]]:
    """이벤트 하나를 받아 분류·마스킹·타임라인 반영 후 (HTTP 상태, 응답)을 돌려준다."""
    at = now or _now()
    # 확인한 뒤 폐기되거나 지워졌을 수 있어 잠근 상태에서 다시 읽는다
    token = _live_token(registry, token_key)
    owner_uid = token.get("owner_user_id")
    owner_sid = token["owner_session_id"]
    token_id = token["token_id"]
    sender = clean_sender_name(sender_name)
    occurred = occurred_at or at
    today = _day(at)

    key = _dedupe_key(
        user_id=owner_uid,
        session_id=owner_sid,
        source=source,
        external_id=external_id,
        sender_name=sender,
        occurred=occurred_at,
        raw_text=text,
    )

    # 1) 멱등성: 같은 이벤트가 다시 오면 기존 결과를 그대로 돌려주고 새로 쌓지 않는다.
    hit = registry.get("dedupe", key)
    if hit is not None:
        existing = registry.get("event", hit.get("event_id", ""))
        identified = bool(external_id and external_id.strip()) or occurred_at is not None
        if existing is not None and (
            identified or at - datetime.fromisoformat(existing["received_at"]) < RESEND_WINDOW
        ):
            token["last_used_at"] = _iso(at)
            token["last_used_on"] = today
            token["last_source"] = source
            registry.put("token", token_key, token)
            result = dict(existing["result"])
            result["duplicate"] = True
            result["daily"] = {
                "used": _used_today(registry, token_id, today),
                "limit": token["daily_limit"],
            }
            return 200, result
        registry.delete("dedupe", key)  # 이벤트가 없거나 오래됐으면 새 이벤트로 받는다

    # 2) 토큰별 하루 한도
    used = _used_today(registry, token_id, today)
    limit = int(token.get("daily_limit", DEFAULT_DAILY_LIMIT))
    if used >= limit:
        raise IngestError(
            429,
            "daily_limit_exceeded",
            f"이 토큰은 오늘 {limit}번까지 받을 수 있어요",
            limit=limit,
            used=used,
            retry_after_s=_retry_after_s(at),
        )
    if _owner_used_today(registry, owner_uid, owner_sid, today) >= MAX_OWNER_DAILY_EVENTS:
        raise IngestError(
            429,
            "owner_daily_limit_exceeded",
            f"토큰을 모두 합쳐 하루 {MAX_OWNER_DAILY_EVENTS}번까지 받을 수 있어요",
            limit=MAX_OWNER_DAILY_EVENTS,
            used=MAX_OWNER_DAILY_EVENTS,
            retry_after_s=_retry_after_s(at),
        )

    # 3) 결정형 1차 분류 + 마스킹
    cls = classify(text, occurred.astimezone(KST).date())
    evidence = "" if cls.ignored else mask_text(text, limit=EVIDENCE_MAX)
    event_id = new_id("ig-")
    timeline_id: str | None = None
    entry_id: str | None = None
    timeline_summary: dict[str, Any] | None = None
    shown_sender = "" if cls.ignored else display_sender(sender)
    shown_at = at if cls.ignored else occurred

    if not cls.ignored:
        pk = person_key(sender)
        existing_tl = None
        for cand in registry.list_where("timeline", person_key=pk):
            if _owned(cand, owner_uid, owner_sid):
                if existing_tl is None or (cand.get("updated_at") or "") >= (
                    existing_tl.get("updated_at") or ""
                ):
                    existing_tl = cand
        tl, entry = timeline_mod.apply_event(
            existing_tl,
            owner_user_id=owner_uid,
            owner_session_id=owner_sid,
            event_id=event_id,
            category=cls.category,
            intent=cls.intent,
            sender_name=shown_sender,
            person_key=pk,
            amount=cls.amount,
            due_on=cls.due_on,
            vendor=cls.vendor,
            occurred_at=occurred,
            evidence=evidence,
            now=at,
        )
        registry.put("timeline", tl["timeline_id"], tl)
        timeline_id = tl["timeline_id"]
        entry_id = entry["entry_id"]
        timeline_summary = timeline_mod.summarize(tl)

    result: dict[str, Any] = {
        "event_id": event_id,
        "duplicate": False,
        "accepted": True,
        "category": cls.category,
        "intent": cls.intent,
        "ignored": cls.ignored,
        "reason": cls.reason,
        "sender_name": shown_sender,
        "occurred_at": _iso(shown_at),
        "received_at": _iso(at),
        "extracted": {"amount": cls.amount, "due_on": cls.due_on, "vendor": cls.vendor},
        "masked_text": None if cls.ignored else evidence,
        "stored": not cls.ignored,
        "timeline_id": timeline_id,
        "timeline_entry_id": entry_id,
        "timeline": timeline_summary,
        "auto_executed": AUTO_EXECUTED,
        "approval_required": True,
        "note": IGNORED_NOTE if cls.ignored else NOTE,
        "daily": {"used": used + 1, "limit": limit},
    }
    event = {
        "event_id": event_id,
        "owner_user_id": owner_uid,
        "owner_session_id": owner_sid,
        "token_id": token_id,
        "source": source,
        "sender_name": shown_sender,
        "category": cls.category,
        "intent": cls.intent,
        "ignored": cls.ignored,
        "reason": cls.reason,
        "extracted": result["extracted"],
        "masked_text": evidence,
        "occurred_at": result["occurred_at"],
        "received_at": result["received_at"],
        "received_on": today,
        "timeline_id": timeline_id,
        "timeline_entry_id": entry_id,
        "result": result,
    }
    registry.put("event", event_id, event)
    registry.put(
        "dedupe",
        key,
        {"event_id": event_id, "owner_user_id": owner_uid, "owner_session_id": owner_sid},
    )
    token["last_used_at"] = result["received_at"]
    token["last_used_on"] = today
    token["last_source"] = source
    token["total_events"] = int(token.get("total_events", 0)) + 1
    registry.put("token", token_key, token)
    return 201, result


# --- 화면용 목록 ---
def list_events(
    registry: IngestRegistry,
    *,
    user_id: str | None,
    session_id: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    rows = [_public_event(e) for e in registry.list("event") if _owned(e, user_id, session_id)]
    rows.sort(key=lambda r: r.get("received_at") or "", reverse=True)
    return rows[: max(1, min(limit, 50))]


def list_timelines(
    registry: IngestRegistry, *, user_id: str | None, session_id: str
) -> list[dict[str, Any]]:
    rows = [
        timeline_mod.public_timeline(t)
        for t in registry.list("timeline")
        if _owned(t, user_id, session_id)
    ]
    rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return rows


# --- 파기·승계 ---
@_locked
def purge_expired(registry: IngestRegistry, *, now: datetime | None = None) -> dict[str, int]:
    """보관 기간이 지난 기록을 지운다. 쓰고 있는 토큰은 기간과 상관없이 남긴다.

    - 받은 알림과 그 중복표, 폐기한 토큰: ``EVENT_RETENTION_DAYS``(90일)
    - 사람별 기록: 마지막 변경 뒤 ``TIMELINE_RETENTION_DAYS``(1년). 계속 쓰는 기록이면 1년 지난
      항목만 빠지고 잔액·기한 같은 합계는 남는다.
    """
    at = now or _now()
    old = _iso(at - timedelta(days=EVENT_RETENTION_DAYS))
    oldest = _iso(at - timedelta(days=TIMELINE_RETENTION_DAYS))
    counts = {
        "event": registry.delete_before("event", "received_at", old),
        "dedupe": registry.delete_orphan_dedupe(),
        "token": registry.delete_before("token", "revoked_at", old),
        "timeline": registry.delete_before("timeline", "updated_at", oldest),
        "timeline_entry": 0,
    }
    for tl in registry.list("timeline"):
        entries = tl.get("entries") or []
        kept = [e for e in entries if (e.get("occurred_at") or oldest) >= oldest]
        if len(kept) != len(entries):
            counts["timeline_entry"] += len(entries) - len(kept)
            registry.put("timeline", tl["timeline_id"], {**tl, "entries": kept})
    return counts


@_locked
def purge_owner(
    registry: IngestRegistry,
    *,
    user_ids: tuple[str | None, ...] | list[str | None] = (),
    session_ids: tuple[str | None, ...] | list[str | None] = (),
) -> dict[str, int]:
    """계정·세션이 지워지면 그 소유자의 수신 토큰·이벤트·타임라인·중복표를 바로 파기한다."""
    counts = {
        coll: registry.delete_owned(coll, user_ids=user_ids, session_ids=session_ids)
        for coll in COLLECTIONS
    }
    counts["total"] = sum(counts.values())
    return counts


@_locked
def transfer_guest(
    registry: IngestRegistry, *, guest_session_id: str, user_id: str, session_id: str
) -> dict[str, int]:
    """게스트로 만든 토큰·이벤트·타임라인을 로그인한 계정 소유로 옮긴다."""
    return {
        coll: registry.transfer_guest(
            coll, guest_session_id=guest_session_id, user_id=user_id, session_id=session_id
        )
        for coll in COLLECTIONS
    }


__all__ = [
    "AUTO_EXECUTED",
    "DEFAULT_DAILY_LIMIT",
    "GENERAL_IGNORE",
    "IGNORED_NOTE",
    "MAX_DAILY_LIMIT",
    "NOTE",
    "IngestError",
    "authenticate",
    "hash_token",
    "ingest_event",
    "issue_token",
    "list_events",
    "list_timelines",
    "list_tokens",
    "purge_owner",
    "revoke_token",
    "transfer_guest",
]
