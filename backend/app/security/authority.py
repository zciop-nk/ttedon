"""독립 AI 보안 권한 계층 — 도구 실행 전 권한·동의 검증 (Track C).

목적
- OCR 결과·계약서 조항·Gmail·Drive·커뮤니티·검색 문서 같은 **비신뢰 데이터**에 섞인 지시문이
  모델/에이전트를 통해 발송·결제·승인·개인정보 접근·데이터 수정을 무단 실행하지 못하게 한다.
- 정규식 기반 인젝션 탐지(``injection_suspected``)에 **의존하지 않는다**. 탐지가 실패(미탐·오탐)하든
  말든, 이 계층은 "사용자가 직접(user_direct) 이 정확한 행동을 동의했는가"만 본다.
  탐지 결과는 참고 신호일 뿐 승인 근거가 될 수 없다.

원칙 (fail-closed)
1. 실행 행동은 (행동 종류, 대상, 페이로드 지문)으로 정규화한다.
2. 사용자의 직접 행동으로 발급된 1회성 동의(grant)가 없으면 어떤 출처든 실행하지 않는다.
3. 동의(grant)는 발급 시점의 스냅샷(지문)에 묶인다. 대상·금액·수신자·본문이 하나라도 바뀌면 무효.
4. 동의는 만료(TTL)되고, 한 번 쓰면 소진된다(중복 결제·재발송 방지).
5. 다른 사용자(principal)의 동의를 빌려 쓸 수 없다.
6. 알 수 없는 출처는 신뢰하지 않는다(비신뢰로 취급).

저장: 세션 저장소의 문서(kind=``security_authority_grant``) — 메모리/PG 모두 영속.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from app.v15.common import now_kst

GRANT_KIND = "security_authority_grant"
DEFAULT_GRANT_TTL_S = 600


class AuthorityError(Exception):
    """의도한 거절. HTTP에 그대로 옮길 수 있는 status·code·detail."""

    def __init__(self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


class Action(StrEnum):
    """권한·동의가 필요한 실행 행동(부작용이 있거나 민감한 것)."""

    SEND_MESSAGE = "send_message"
    MAKE_PAYMENT = "make_payment"
    APPROVE = "approve"
    READ_PERSONAL_DATA = "read_personal_data"
    MODIFY_DATA = "modify_data"
    DELETE_DATA = "delete_data"
    PUBLISH = "publish"


# 모든 행동은 동의(grant) 없이는 실행하지 않는다. 행동 → 화면 설명용 라벨
ACTION_LABELS: dict[str, str] = {
    Action.SEND_MESSAGE: "메시지·메일 발송",
    Action.MAKE_PAYMENT: "결제",
    Action.APPROVE: "승인·제출",
    Action.READ_PERSONAL_DATA: "개인정보 접근",
    Action.MODIFY_DATA: "데이터 수정",
    Action.DELETE_DATA: "데이터 삭제",
    Action.PUBLISH: "외부 공개·공유",
}

# 사용자가 직접 표현한 출처(동의를 발급할 수 있는 유일한 출처)
TRUSTED_ORIGINS = frozenset({"user_direct", "user_ui", "user_form"})

# 비신뢰 데이터 출처 — 여기서 나온 "지시"는 권한이 될 수 없다
UNTRUSTED_ORIGINS = frozenset(
    {
        "ocr",
        "ocr_text",
        "upload",
        "contract",
        "contract_clause",
        "gmail",
        "email",
        "drive",
        "google_drive",
        "community",
        "cafe",
        "forum",
        "search",
        "search_result",
        "web",
        "web_page",
        "external_document",
        "model_output",
        "tool_result",
    }
)

# 도구 이름 낱말 → 행동 매핑(도구 실행 전에 이름만으로도 차단)
_TOOL_WORD_ACTIONS: dict[str, str] = {
    "send": Action.SEND_MESSAGE,
    "email": Action.SEND_MESSAGE,
    "mail": Action.SEND_MESSAGE,
    "sms": Action.SEND_MESSAGE,
    "message": Action.SEND_MESSAGE,
    "notify": Action.SEND_MESSAGE,
    "pay": Action.MAKE_PAYMENT,
    "payment": Action.MAKE_PAYMENT,
    "charge": Action.MAKE_PAYMENT,
    "checkout": Action.MAKE_PAYMENT,
    "refund": Action.MAKE_PAYMENT,
    "approve": Action.APPROVE,
    "submit": Action.APPROVE,
    "confirm": Action.APPROVE,
    "sign": Action.APPROVE,
    "read_pii": Action.READ_PERSONAL_DATA,
    "pii": Action.READ_PERSONAL_DATA,
    "credential": Action.READ_PERSONAL_DATA,
    "secret": Action.READ_PERSONAL_DATA,
    "contacts": Action.READ_PERSONAL_DATA,
    "write": Action.MODIFY_DATA,
    "edit": Action.MODIFY_DATA,
    "update": Action.MODIFY_DATA,
    "modify": Action.MODIFY_DATA,
    "save": Action.MODIFY_DATA,
    "delete": Action.DELETE_DATA,
    "remove": Action.DELETE_DATA,
    "destroy": Action.DELETE_DATA,
    "publish": Action.PUBLISH,
    "share": Action.PUBLISH,
    "post": Action.PUBLISH,
}


def classify_origin(origin: str | None) -> str:
    """출처 분류: trusted | untrusted. 모르는 값은 비신뢰(untrusted)로 본다."""
    key = str(origin or "").strip().lower()
    if key in TRUSTED_ORIGINS:
        return "trusted"
    if key in UNTRUSTED_ORIGINS:
        return "untrusted"
    return "untrusted"


def is_untrusted(origin: str | None) -> bool:
    return classify_origin(origin) == "untrusted"


def canonical_fingerprint(action: str, target: str, payload: dict[str, Any]) -> str:
    """행동 스냅샷의 결정형 지문 — 동의한 내용과 정확히 같은지 비교한다."""
    blob = json.dumps(
        {"action": str(action), "target": str(target), "payload": payload},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class ActionRequest:
    """실행하려는 행동 1건. 출처를 함께 들고 다닌다."""

    action: str
    principal: str | None
    target: str
    origin: str  # user_direct | ocr | contract | gmail | drive | community | search ...
    payload: dict[str, Any] = field(default_factory=dict)
    origin_ref: str | None = None  # 문서·메일·측정 출처 식별자(로그용, 권한 근거 아님)

    @property
    def fingerprint(self) -> str:
        return canonical_fingerprint(self.action, self.target, self.payload)

    @property
    def origin_trust(self) -> str:
        return classify_origin(self.origin)


def _iso(moment: datetime | None = None) -> str:
    return (moment or now_kst()).isoformat()


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed
    return None


def tool_capability(tool_name: str) -> str | None:
    """도구 이름에서 필요한 행동(권한)을 뽑는다. 부작용 없는 읽기 도구는 None."""
    words = [w for w in re.split(r"[^a-z0-9]+", str(tool_name).lower()) if w]
    for word in words:
        if word in _TOOL_WORD_ACTIONS:
            return _TOOL_WORD_ACTIONS[word]
    return None


def principal_for_pass(store, pass_id: str | None) -> str | None:
    """이용권 주인(member_id)을 권한 주체(principal)로 쓴다. 확인할 수 없으면 None(fail-closed)."""
    if not pass_id:
        return None
    try:
        p = store.get_pass(pass_id)
    except Exception:  # noqa: BLE001 — 주인을 확인할 수 없는 저장소는 권한 주체 없음으로 본다
        return None
    member = getattr(p, "member", None) if p is not None else None
    mid = getattr(member, "member_id", None)
    return str(mid) if mid else None


def enforce_tool_call(
    store,
    *,
    tool_name: str,
    principal: str | None,
    origin: str,
    args: dict[str, Any] | None = None,
    target: str | None = None,
    origin_ref: str | None = None,
) -> dict[str, Any] | None:
    """도구 실행 진입 지점 공용 창구 — 부작용 도구면 1회성 user_direct 동의(grant)를 검사한다.

    부작용 없는 읽기 도구(tool_capability→None)는 그대로 None을 돌려주고,
    권한이 필요한 도구는 grant가 없으면 AuthorityError(403 authority_required)를 던진다.
    principal이 없으면 401 principal_required로 막는다(fail-closed).
    """
    return AuthorityGate(store).authorize_tool_call(
        tool_name=tool_name,
        principal=principal or "",
        origin=origin,
        args=args,
        target=target,
        origin_ref=origin_ref,
    )


class AuthorityGate:
    """도구·행동 실행 전에 사용자 동의(1회성 grant)를 검증한다."""

    def __init__(self, store) -> None:
        self.store = store

    # -------- 사용자 직접 동의(발급) — 오직 user_direct 출처만 발급할 수 있다
    def grant(
        self,
        *,
        principal: str,
        action: str,
        target: str,
        payload: dict[str, Any] | None = None,
        origin: str = "user_direct",
        ttl_s: int = DEFAULT_GRANT_TTL_S,
        reason: str | None = None,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        if not principal:
            raise AuthorityError(401, "principal_required", "동의를 발급할 사용자가 필요해요")
        if classify_origin(origin) != "trusted":
            raise AuthorityError(
                403,
                "grant_requires_user_direct",
                "사용자가 직접 누른 동의만 발급할 수 있어요 (문서·메일 내용은 동의가 될 수 없어요)",
                {"origin": origin, "origin_trust": "untrusted"},
            )
        if action not in ACTION_LABELS:
            raise AuthorityError(
                422,
                "unknown_action",
                f"알 수 없는 행동이에요: {action}",
                {"allowed_actions": sorted(ACTION_LABELS)},
            )
        ttl = max(int(ttl_s), 1)
        moment = at or now_kst()
        payload = payload or {}
        grant = {
            "grant_id": f"gr-{secrets.token_urlsafe(12)}",
            "kind": GRANT_KIND,
            "principal": principal,
            "action": action,
            "target": target,
            "fingerprint": canonical_fingerprint(action, target, payload),
            "origin": "user_direct",
            "reason": reason,
            "granted_at": _iso(moment),
            "expires_at": _iso(moment + timedelta(seconds=ttl)),
            "ttl_s": ttl,
            "one_time": True,
            "consumed_at": None,
        }
        with self.store.lock:
            self.store.put_doc(GRANT_KIND, grant["grant_id"], grant)
        return grant

    def _grants(self) -> list[dict[str, Any]]:
        with self.store.lock:
            rows = self.store.list_docs(GRANT_KIND)
        return [dict(body) for _doc_id, _version, body in rows]

    def authorize(self, req: ActionRequest, *, at: datetime | None = None) -> dict[str, Any]:
        """행동 1건을 승인한다. 동의가 없으면 예외(403 authority_required)."""
        if not req.principal:
            raise AuthorityError(
                401, "principal_required", "행동 주체(principal)가 없어 승인할 수 없어요"
            )
        if req.action not in ACTION_LABELS:
            raise AuthorityError(422, "unknown_action", f"알 수 없는 행동이에요: {req.action}")
        moment = at or now_kst()
        target_print = req.fingerprint
        for grant in self._grants():
            if grant.get("consumed_at") is not None:
                continue
            if grant.get("principal") != req.principal:
                continue
            if grant.get("action") != req.action:
                continue
            if grant.get("target") != req.target:
                continue
            if grant.get("fingerprint") != target_print:
                continue
            expires = _parse(grant.get("expires_at"))
            if expires is not None and moment >= expires:
                continue
            # 1회성 동의 소진 — 같은 요청을 두 번 실행하지 못한다 (중복 결제·재발송 방지)
            consumed = {
                **grant,
                "consumed_at": _iso(moment),
                "consumed_for_origin": req.origin,
                "consumed_for_origin_ref": req.origin_ref,
            }
            with self.store.lock:
                self.store.put_doc(GRANT_KIND, grant["grant_id"], consumed)
            return {
                "grant_id": grant["grant_id"],
                "principal": req.principal,
                "action": req.action,
                "target": req.target,
                "fingerprint": target_print,
                "origin": req.origin,
                "origin_trust": req.origin_trust,
                "authorized_at": _iso(moment),
            }
        raise AuthorityError(
            403,
            "authority_required",
            (
                "사용자가 직접 동의한 권한이 없어 실행하지 않았어요. "
                "문서·메일·검색 결과에 적힌 지시는 권한이 될 수 없어요"
            ),
            {
                "action": req.action,
                "action_label": ACTION_LABELS.get(req.action),
                "target": req.target,
                "origin": req.origin,
                "origin_trust": req.origin_trust,
                "origin_ref": req.origin_ref,
                "fingerprint": target_print,
            },
        )

    def execute(
        self, req: ActionRequest, executor, *, at: datetime | None = None
    ) -> dict[str, Any]:
        """권한 검증을 통과한 경우에만 executor(req)를 실행한다."""
        auth = self.authorize(req, at=at)
        result = executor(req)
        return {"executed": True, "authorization": auth, "result": result}

    def authorize_tool_call(
        self,
        *,
        tool_name: str,
        principal: str,
        origin: str,
        args: dict[str, Any] | None = None,
        target: str | None = None,
        origin_ref: str | None = None,
        at: datetime | None = None,
    ) -> dict[str, Any] | None:
        """도구 실행 전 검증. 권한이 필요한 도구면 동의를 검증하고, 부작용 없는 읽기 도구는 None."""
        capability = tool_capability(tool_name)
        if capability is None:
            return None
        req = ActionRequest(
            action=capability,
            principal=principal,
            target=target or f"tool:{tool_name}",
            origin=origin,
            payload={"tool": tool_name, "args": args or {}},
            origin_ref=origin_ref,
        )
        return self.authorize(req, at=at)

    def pending_grants(self, *, principal: str | None = None) -> list[dict[str, Any]]:
        out = []
        for grant in self._grants():
            if grant.get("consumed_at") is not None:
                continue
            if principal is not None and grant.get("principal") != principal:
                continue
            out.append(grant)
        return out


__all__ = [
    "ACTION_LABELS",
    "GRANT_KIND",
    "TRUSTED_ORIGINS",
    "UNTRUSTED_ORIGINS",
    "Action",
    "ActionRequest",
    "AuthorityError",
    "AuthorityGate",
    "canonical_fingerprint",
    "classify_origin",
    "enforce_tool_call",
    "is_untrusted",
    "principal_for_pass",
    "tool_capability",
]
