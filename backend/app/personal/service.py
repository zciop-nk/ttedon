"""Personal 데이터 서비스 (Wave 1 / 02a): 프로필·선호(pass_pref)·기억(M1/M2).

저장은 모두 기존 세션/사용자 저장소의 범용 문서(docs)로 한다.
- `personal_profile` / doc_id `me`: PersonalProfile
  (이름·기본 말투·조용한 시간·일일 한도·preferences)
- `pass_pref` / doc_id `{pass_id}`: PR #49 선결제 기한 점검이 읽는 Preference 모양 그대로
- `memory` / doc_id `{memory_id}`: M1(전역)·M2(이용권별) 기억. confirmed_at이 있어야 판단에 쓴다

기존 `/api/profile`의 display_name(`profile`/`me`)과 이름을 맞춰 둔다.
"""

import copy
import unicodedata
from datetime import date, datetime
from typing import Any

from pydantic import ValidationError

from app.approval.store import VersionConflict, new_id, now
from app.schemas import (
    AgreementKind,
    AgreementRef,
    Goal,
    Memory,
    MemoryScope,
    MemoryTier,
    PersonalProfile,
    Preference,
    QuietHours,
    Tone,
)

OWNER = "me"
PROFILE = "personal_profile"
PROFILE_DOC = "me"
PASS_PREF = "pass_pref"
MEMORY = "memory"
LEGACY_PROFILE = "profile"
LEGACY_PROFILE_DOC = "me"

PROFANITY = ("시발", "씨발", "씨바", "ㅅㅂ", "병신", "ㅂㅅ", "개새", "좆", "fuck", "shit")
MAX_NAME = 20


class PersonalError(Exception):
    def __init__(self, status: int, code: str, detail: str, extra: dict | None = None) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail
        self.extra = extra or {}


def _errors(e: ValidationError) -> list[dict]:
    return [
        {
            "loc": ".".join(str(x) for x in err.get("loc", ())),
            "msg": err.get("msg", ""),
            "type": err.get("type", ""),
        }
        for err in e.errors(include_url=False)
    ]


def _at() -> datetime:
    return now()


def _default_quiet_hours() -> dict:
    return QuietHours().model_dump(mode="json")


def _clean_name(raw: str) -> str:
    name = unicodedata.normalize("NFC", raw).strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise PersonalError(422, "invalid_name", f"이름은 1~{MAX_NAME}자로 적어 주세요")
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in name):
        raise PersonalError(422, "invalid_name", "이름에 쓸 수 없는 문자가 있어요")
    folded = name.replace(" ", "").casefold()
    if any(w in folded for w in PROFANITY):
        raise PersonalError(422, "invalid_name", "이름으로 쓸 수 없는 말이 있어요")
    return name


# ---------------- 프로필 ----------------
def _default_profile() -> dict:
    return {
        "owner_id": OWNER,
        "profile_version": 0,
        "display_name": None,
        "default_tone": None,
        "quiet_hours": _default_quiet_hours(),
        "daily_notification_limit": 1,
        "preferences": [],
        "updated_at": _at().isoformat(),
    }


def get_profile(store) -> dict:
    """저장된 PersonalProfile. 아직 없으면 profile_version=0인 기본값을 돌려준다."""
    hit = store.get_doc(PROFILE, PROFILE_DOC)
    if hit is None:
        out = _default_profile()
        legacy = store.get_doc(LEGACY_PROFILE, LEGACY_PROFILE_DOC)
        if legacy is not None and legacy[1].get("display_name"):
            out["display_name"] = legacy[1]["display_name"]
        return out
    version, body = hit
    out = _default_profile()
    out.update(copy.deepcopy(body))
    legacy = store.get_doc(LEGACY_PROFILE, LEGACY_PROFILE_DOC)
    if legacy is not None:
        out["display_name"] = legacy[1].get("display_name")
    out["owner_id"] = OWNER
    out["profile_version"] = version
    out["quiet_hours"] = {
        **_default_quiet_hours(),
        **(body.get("quiet_hours") or {}),
    }
    if "daily_notification_limit" not in body:
        out["daily_notification_limit"] = 1
    out.setdefault("preferences", [])
    return out


def _store_profile(store, body: dict, current_version: int) -> int:
    """현재 버전을 확인하며 저장한다. body.profile_version도 새 버전으로 맞춘다."""
    new_version = current_version + 1
    to_save = {
        **body,
        "owner_id": OWNER,
        "profile_version": new_version,
        "updated_at": _at().isoformat(),
    }
    # 저장 전에 스키마 검사 (preferences의 owner/중복)
    PersonalProfile.model_validate(to_save)
    saved = store.put_doc(PROFILE, PROFILE_DOC, to_save, expected_version=current_version)
    return saved


def _merge_quiet_hours(current: Any, incoming: Any) -> QuietHours:
    if isinstance(incoming, QuietHours):
        return incoming
    if incoming is None:
        return QuietHours()
    if isinstance(current, QuietHours):
        base = current.model_dump(mode="json")
    elif isinstance(current, dict):
        base = {**_default_quiet_hours(), **current}
    else:
        base = _default_quiet_hours()
    if not isinstance(incoming, dict):
        raise PersonalError(422, "invalid_quiet_hours", "조용한 시간은 객체로 보내 주세요")
    try:
        return QuietHours.model_validate({**base, **incoming})
    except ValidationError as e:
        raise PersonalError(
            422, "invalid_quiet_hours", "조용한 시간을 확인해 주세요", {"errors": _errors(e)}
        ) from e


def patch_profile(store, updates: dict, expected_version: int | None = None) -> dict:
    """프로필 부분 수정. expected_version이 있으면 다를 때 409(stale)."""
    with store.lock:
        cur = get_profile(store)
        current_version = int(cur["profile_version"])
        if expected_version is not None and expected_version != current_version:
            raise VersionConflict(current_version)
        body = {
            "owner_id": OWNER,
            "display_name": cur.get("display_name"),
            "default_tone": cur.get("default_tone"),
            "quiet_hours": cur.get("quiet_hours"),
            "daily_notification_limit": cur.get("daily_notification_limit", 1),
            "preferences": cur.get("preferences", []),
        }
        if "display_name" in updates or "name" in updates:
            raw = updates.get("display_name", updates.get("name"))
            name = None if raw is None else _clean_name(str(raw))
            body["display_name"] = name
        if "default_tone" in updates:
            raw = updates["default_tone"]
            body["default_tone"] = None if raw is None else Tone(raw).value
        if "quiet_hours" in updates:
            qh = _merge_quiet_hours(body.get("quiet_hours"), updates["quiet_hours"])
            body["quiet_hours"] = qh.model_dump(mode="json")
        if "daily_notification_limit" in updates:
            limit = updates["daily_notification_limit"]
            if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= 10:
                raise PersonalError(
                    422, "invalid_daily_limit", "일일 알림 한도는 0~10 사이 정수여야 해요"
                )
            body["daily_notification_limit"] = limit
        try:
            _store_profile(store, body, current_version)
        except VersionConflict as e:
            raise VersionConflict(e.current) from e
        if "display_name" in updates or "name" in updates:
            store.put_doc(
                LEGACY_PROFILE, LEGACY_PROFILE_DOC, {"display_name": body["display_name"]}
            )
        return get_profile(store)


def _sync_profile_preference(store, pref: Preference) -> None:
    """pass_pref가 바뀌면 PersonalProfile.preferences도 같은 모양으로 맞춘다."""
    hit = store.get_doc(PROFILE, PROFILE_DOC)
    if hit is None:
        base = {
            "owner_id": OWNER,
            "display_name": None,
            "default_tone": None,
            "quiet_hours": _default_quiet_hours(),
            "daily_notification_limit": 1,
            "preferences": [],
        }
        current_version = 0
    else:
        current_version, saved = hit
        base = copy.deepcopy(saved)
        base["owner_id"] = OWNER
        base.setdefault("quiet_hours", _default_quiet_hours())
        base.setdefault("daily_notification_limit", 1)
        base.setdefault("preferences", [])
    prefs = [
        p
        for p in base["preferences"]
        if not (
            p.get("ref", {}).get("kind") == pref.ref.kind.value
            and p.get("ref", {}).get("ref_id") == pref.ref.ref_id
        )
    ]
    prefs.append(pref.model_dump(mode="json"))
    base["preferences"] = prefs
    _store_profile(store, base, current_version)


# ---------------- 이용권 선호 (pass_pref) ----------------
def _ensure_pass(store, pass_id: str) -> None:
    if store.get_pass(pass_id) is None:
        raise PersonalError(404, "not_found", f"이용권 없음: {pass_id}")


def get_pass_preference(store, pass_id: str) -> dict:
    """저장된 pass_pref. 없으면 version=0인 미설정 Preference 모양."""
    with store.lock:
        _ensure_pass(store, pass_id)
        hit = store.get_doc(PASS_PREF, pass_id)
        if hit is None:
            return {
                "ref": {"kind": "pass", "ref_id": pass_id, "owner_id": OWNER},
                "version": 0,
                "goal": None,
                "required_by": None,
                "reminder_enabled": None,
                "reminder_days": None,
                "tone": None,
                "quiet_hours": None,
                "confirmed_at": None,
                "updated_at": _at().isoformat(),
            }
        return Preference.model_validate(hit[1]).model_dump(mode="json")


def _apply_reminder_shortcut(values: dict, reminder: Any) -> None:
    if reminder == "d3":
        values["reminder_enabled"], values["reminder_days"] = True, 3
    elif reminder == "d0":
        values["reminder_enabled"], values["reminder_days"] = True, 0
    elif reminder == "off":
        values["reminder_enabled"], values["reminder_days"] = False, None
    elif reminder is None:
        values["reminder_enabled"], values["reminder_days"] = None, None
    else:
        raise PersonalError(422, "invalid_preference", "reminder는 d3·d0·off 중 하나예요")


def set_pass_preference(store, pass_id: str, updates: dict) -> dict:
    """PUT /api/passes/{pass_id}/preference. pass_pref 문서와 PersonalProfile을 함께 갱신한다."""
    with store.lock:
        _ensure_pass(store, pass_id)
        hit = store.get_doc(PASS_PREF, pass_id)
        old = Preference.model_validate(hit[1]) if hit else None
        current_version = old.version if old else 0
        expected = updates.get("expected_version")
        if expected is not None and expected != current_version:
            raise VersionConflict(current_version)

        values: dict[str, Any] = {
            "goal": old.goal if old else None,
            "required_by": old.required_by if old else None,
            "reminder_enabled": old.reminder_enabled if old else None,
            "reminder_days": old.reminder_days if old else None,
            "tone": old.tone if old else None,
            "quiet_hours": old.quiet_hours if old else None,
            "confirmed_at": old.confirmed_at if old else None,
        }
        if "reminder" in updates:
            _apply_reminder_shortcut(values, updates["reminder"])
        if "reminder_enabled" in updates:
            values["reminder_enabled"] = updates["reminder_enabled"]
        if "reminder_days" in updates:
            raw = updates["reminder_days"]
            values["reminder_days"] = int(raw) if raw is not None else None
        if "tone" in updates:
            raw = updates["tone"]
            values["tone"] = None if raw is None else Tone(raw)
        if "goal" in updates:
            raw = updates["goal"]
            values["goal"] = None if raw is None else Goal(raw)
        if "required_by" in updates:
            raw = updates["required_by"]
            if isinstance(raw, str) and raw:
                try:
                    raw = date.fromisoformat(raw)
                except ValueError as e:
                    raise PersonalError(
                        422, "invalid_preference", "날짜 모양을 확인해 주세요"
                    ) from e
            values["required_by"] = raw
        if "quiet_hours" in updates:
            raw = updates["quiet_hours"]
            values["quiet_hours"] = (
                None if raw is None else _merge_quiet_hours(old.quiet_hours if old else None, raw)
            )
        explicit_confirmed = "confirmed_at" in updates
        if explicit_confirmed:
            raw = updates["confirmed_at"]
            if isinstance(raw, str) and raw:
                try:
                    raw = datetime.fromisoformat(raw)
                except ValueError as e:
                    raise PersonalError(
                        422, "invalid_preference", "시각 모양을 확인해 주세요"
                    ) from e
            values["confirmed_at"] = raw
        elif any(
            k in updates
            for k in (
                "reminder",
                "reminder_enabled",
                "reminder_days",
                "tone",
                "goal",
                "required_by",
                "quiet_hours",
            )
        ):
            # 사용자가 직접 고른 선호 → 확인 시각을 남긴다
            values["confirmed_at"] = _at()

        at = _at()
        try:
            pref = Preference(
                ref=AgreementRef(kind=AgreementKind.PASS, ref_id=pass_id, owner_id=OWNER),
                version=current_version + 1,
                updated_at=at,
                **values,
            )
        except ValidationError as e:
            raise PersonalError(
                422,
                "invalid_preference",
                "이용권 선호 값을 확인해 주세요",
                {"errors": _errors(e)},
            ) from e
        try:
            store.put_doc(
                PASS_PREF,
                pass_id,
                pref.model_dump(mode="json"),
                expected_version=current_version,
            )
        except VersionConflict as e:
            raise VersionConflict(e.current) from e
        _sync_profile_preference(store, pref)
        from app.approval.service import invalidate_changed_goal  # 순환 import 방지

        invalidate_changed_goal(store, pass_id)
        return pref.model_dump(mode="json")


# ---------------- 기억 (M1/M2) ----------------
def _normalize_tier(raw: Any, scope: MemoryScope) -> MemoryTier:
    if raw is None:
        return MemoryTier.M1 if scope is MemoryScope.GLOBAL else MemoryTier.M2
    s = str(raw).strip()
    if s.upper() in ("M1", "M2"):
        return MemoryTier(s.upper())
    if s.lower() in ("global", "profile", "전역"):
        return MemoryTier.M1
    if s.lower() in ("pass", "agreement", "이용권"):
        return MemoryTier.M2
    raise PersonalError(422, "invalid_memory", "tier는 M1 또는 M2여야 해요")


def _confirmed_value(payload: dict) -> Any:
    """명시한 confirmed_at이 있으면 문자열/None을 그대로 넘긴다 (Memory가 시각 검사)."""
    if "confirmed_at" in payload:
        return payload.get("confirmed_at")
    if "confirmed" in payload and payload["confirmed"] is not None:
        return _at() if payload["confirmed"] else None
    return None


def create_memory(store, payload: dict) -> Memory:
    """기억 추가. AI가 만든 기억은 confirmed_at을 비워 두면 판단에 쓰이지 않는다."""
    content = (
        payload.get("content")
        or payload.get("text")
        or payload.get("value")
        or payload.get("memory")
    )
    if not isinstance(content, str) or not content.strip():
        raise PersonalError(422, "invalid_memory", "기억 내용(content)을 적어 주세요")
    scope_raw = payload.get("scope") or "global"
    try:
        scope = MemoryScope(scope_raw)
    except ValueError as e:
        raise PersonalError(422, "invalid_memory", "scope는 global 또는 pass여야 해요") from e
    pass_id = payload.get("pass_id")
    if scope is MemoryScope.PASS:
        if not pass_id:
            raise PersonalError(422, "invalid_memory", "scope=pass 기억에는 pass_id가 필요해요")
        with store.lock:
            _ensure_pass(store, str(pass_id))
    else:
        if pass_id:
            raise PersonalError(
                422, "invalid_memory", "scope=global 기억에는 pass_id를 넣지 마세요"
            )
        pass_id = None
    tier = _normalize_tier(
        payload.get("tier") or payload.get("memory_type") or payload.get("type"), scope
    )
    kind = payload.get("kind") or payload.get("key") or payload.get("category") or "fact"
    at = _at()
    try:
        mem = Memory(
            memory_id=payload.get("memory_id") or new_id("mem"),
            owner_id=OWNER,
            tier=tier,
            scope=scope,
            pass_id=str(pass_id) if pass_id else None,
            kind=str(kind)[:40],
            content=content.strip()[:2000],
            confirmed_at=_confirmed_value(payload),
            created_at=at,
            updated_at=at,
            source=payload.get("source"),
        )
    except ValidationError as e:
        raise PersonalError(
            422, "invalid_memory", "기억 값을 확인해 주세요", {"errors": _errors(e)}
        ) from e
    with store.lock:
        store.put_doc(MEMORY, mem.memory_id, mem.model_dump(mode="json"), expected_version=0)
    return mem


def list_memories(
    store,
    *,
    scope: str | None = None,
    pass_id: str | None = None,
    confirmed: bool | None = None,
    usable: bool | None = None,
    tier: str | None = None,
    kind: str | None = None,
) -> list[Memory]:
    out: list[Memory] = []
    with store.lock:
        rows = store.list_docs(MEMORY)
    for _doc_id, _version, body in rows:
        try:
            mem = Memory.model_validate(body)
        except ValidationError:
            continue
        if scope is not None and mem.scope.value != scope:
            continue
        if pass_id is not None and mem.pass_id != pass_id:
            continue
        if confirmed is not None and (mem.confirmed_at is not None) != confirmed:
            continue
        if usable is not None and (mem.confirmed_at is not None) != usable:
            continue
        if tier is not None and mem.tier.value != tier.upper():
            continue
        if kind is not None and mem.kind != kind:
            continue
        out.append(mem)
    return out


def get_memory(store, memory_id: str) -> Memory:
    hit = store.get_doc(MEMORY, memory_id)
    if hit is None:
        raise PersonalError(404, "not_found", f"기억 없음: {memory_id}")
    return Memory.model_validate(hit[1])


def active_memories(store, pass_id: str | None = None) -> list[Memory]:
    """판단에 실제로 넘길 기억: 확인된 것만, global + 해당 pass 것."""
    return [
        m
        for m in list_memories(store, confirmed=True)
        if m.scope is MemoryScope.GLOBAL or (pass_id is not None and m.pass_id == pass_id)
    ]


def update_memory(store, memory_id: str, updates: dict) -> Memory:
    with store.lock:
        hit = store.get_doc(MEMORY, memory_id)
        if hit is None:
            raise PersonalError(404, "not_found", f"기억 없음: {memory_id}")
        old = Memory.model_validate(hit[1])
        data = old.model_dump()
        if any(k in updates for k in ("content", "text", "value", "memory")):
            raw = updates.get(
                "content", updates.get("text", updates.get("value", updates.get("memory")))
            )
            if not isinstance(raw, str) or not raw.strip():
                raise PersonalError(422, "invalid_memory", "기억 내용을 비울 수 없어요")
            data["content"] = raw.strip()[:2000]
        if any(k in updates for k in ("kind", "key", "category")):
            raw = updates.get("kind", updates.get("key", updates.get("category")))
            if not isinstance(raw, str) or not raw.strip():
                raise PersonalError(422, "invalid_memory", "kind를 비울 수 없어요")
            data["kind"] = raw.strip()[:40]
        if "scope" in updates:
            try:
                data["scope"] = MemoryScope(updates["scope"])
            except ValueError as e:
                raise PersonalError(422, "invalid_memory", "scope는 global 또는 pass예요") from e
            if data["scope"] is MemoryScope.GLOBAL:
                if updates.get("pass_id") is not None:
                    raise PersonalError(
                        422, "invalid_memory", "scope=global 기억에는 pass_id를 넣지 마세요"
                    )
                data["pass_id"] = None
        if "pass_id" in updates:
            new_pass_id = updates["pass_id"]
            current_scope = (
                data["scope"]
                if isinstance(data["scope"], MemoryScope)
                else MemoryScope(data["scope"])
            )
            if current_scope is MemoryScope.GLOBAL and new_pass_id is not None:
                raise PersonalError(
                    422, "invalid_memory", "scope=global 기억에는 pass_id를 넣지 마세요"
                )
            data["pass_id"] = new_pass_id
            if new_pass_id is not None and "scope" not in updates:
                data["scope"] = MemoryScope.PASS
        if "tier" in updates or "memory_type" in updates or "type" in updates:
            raw = updates.get("tier", updates.get("memory_type", updates.get("type")))
            data["tier"] = _normalize_tier(
                raw,
                data["scope"]
                if isinstance(data["scope"], MemoryScope)
                else MemoryScope(data["scope"]),
            )
        if data["scope"] == MemoryScope.PASS or data.get("scope") == "pass":
            if not data.get("pass_id"):
                raise PersonalError(422, "invalid_memory", "scope=pass 기억에는 pass_id가 필요해요")
            _ensure_pass(store, str(data["pass_id"]))
        if "source" in updates:
            data["source"] = updates["source"]
        # 확인은 당시의 내용과 적용 범위에만 유효하다.
        fields = ("content", "kind", "scope", "pass_id", "tier", "source")
        if any(data.get(key) != getattr(old, key) for key in fields):
            data["confirmed_at"] = None
        if "confirmed" in updates and updates["confirmed"] is not None:
            data["confirmed_at"] = _at() if updates["confirmed"] else None
        if "confirmed_at" in updates:
            data["confirmed_at"] = updates["confirmed_at"]
        data["updated_at"] = _at()
        try:
            mem = Memory.model_validate(data)
        except ValidationError as e:
            raise PersonalError(
                422, "invalid_memory", "기억 값을 확인해 주세요", {"errors": _errors(e)}
            ) from e
        store.put_doc(MEMORY, memory_id, mem.model_dump(mode="json"), expected_version=hit[0])
        return mem


def delete_memory(store, memory_id: str) -> bool:
    """삭제는 즉시 목록·판단 경로에서 빠진다."""
    with store.lock:
        if not store.delete_doc(MEMORY, memory_id):
            raise PersonalError(404, "not_found", f"기억 없음: {memory_id}")
    return True
