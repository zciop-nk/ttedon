"""Deep Agents 읽기 전용 도구 (Wave 2 / 02b).

- 계약·결제·이용·선호·확인된 기억·근거 검색을 **읽기만** 한다. 저장·발송·결제 도구는 없다
- 모든 사실은 서버가 확인해 결속한 값이다. 모델은 pass_id·owner_id 같은 식별자를 인자로 넘기지
  못하고, 도구는 이 저장소(세션)와 이 이용권 밖의 데이터를 읽을 수 없다 (사용자 간 격리)
- 기억은 확인된 것(confirmed_at != None, `active_memories`)만 돌려준다. 미확인 기억은 빠진다
- 근거 검색은 `searcher`(HybridSearcher 모양)를 주입한다. 없으면 기본 색인을 처음 쓸 때 만든다
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from langchain_core.tools import BaseTool, tool

from app.rag.evidence_gate import DEFAULT_POLICY
from app.rag.query_expand import guess_applies_to
from app.schemas import Pass, Route
from app.verify.money import summarize
from app.verify.routes import plan_routes

# 모델에 열어 주는 읽기 전용 도구 이름
READ_ONLY_TOOL_NAMES = frozenset(
    {
        "get_contract",
        "get_payments",
        "get_usage",
        "get_preference",
        "get_memories",
        "get_profile",
        "search_rules",
        "read_source",
        "draft_request",
        "build_evidence_list",
        "check_personal_policy",
        "task",  # Deep Agents 하위 위임 (허용목록에 있을 때만)
    }
)

# 외부 발송·결제·쓰기 도구. 이름에 이 낱말이 들어가면 도구 목록에서 빼고 호출도 거부한다
_FORBIDDEN_WORDS = frozenset(
    {
        "send",
        "email",
        "mail",
        "sms",
        "pay",
        "payment",
        "transfer",
        "approve",
        "submit",
        "publish",
        "post",
        "delete",
        "write",
        "edit",
        "execute",
        "shell",
        "bash",
        "webhook",
        "http",
        "drive",
        "gmail",
        "slack",
    }
)


def is_forbidden_tool(name: str) -> bool:
    """외부 발송·결제·쓰기 도구 이름인가. 모델이 이름을 지어내도 호출 전에 거부한다."""
    if not isinstance(name, str):
        return True
    words = [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w]
    return any(w in _FORBIDDEN_WORDS for w in words)


def _json(value: Any) -> Any:
    """도구 반환값은 JSON 직렬화 가능한 모양으로 맞춘다."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _get_pass(store, pass_id: str) -> Pass:
    p = store.get_pass(pass_id)
    if p is None:
        raise ValueError(f"verified context pass not found: {pass_id}")
    return p


def _confirmed_memories(store, pass_id: str) -> list[dict[str, Any]]:
    from app.personal import service as personal

    out = []
    for m in personal.active_memories(store, pass_id):
        if m.confirmed_at is None:  # 방어: 확인된 기억만
            continue
        out.append(
            {
                "memory_id": m.memory_id,
                "tier": m.tier.value,
                "scope": m.scope.value,
                "kind": m.kind,
                "content": m.content,
                "confirmed_at": m.confirmed_at.isoformat(),
            }
        )
    return out


def _profile_facts(store) -> dict[str, Any]:
    from app.personal import service as personal

    with store.lock:
        prof = personal.get_profile(store)
    return {
        "profile_version": prof.get("profile_version", 0),
        "default_tone": prof.get("default_tone"),
        "quiet_hours": prof.get("quiet_hours"),
        "daily_notification_limit": prof.get("daily_notification_limit", 1),
    }


def _preference_facts(store, pass_id: str) -> dict[str, Any]:
    from app.personal import service as personal

    with store.lock:
        pref = personal.get_pass_preference(store, pass_id)
    confirmed = pref.get("confirmed_at") is not None
    return {
        "version": pref.get("version", 0),
        "confirmed": confirmed,
        "goal": pref.get("goal") if confirmed else None,
        "tone": pref.get("tone") if confirmed else None,
        "reminder_enabled": pref.get("reminder_enabled") if confirmed else None,
        "reminder_days": pref.get("reminder_days") if confirmed else None,
    }


def build_tools(
    store,
    pass_id: str,
    *,
    searcher: Any = None,
    case_id: str | None = None,
) -> list[BaseTool]:
    """이 세션·이 이용권에 결속된 읽기 전용 도구 묶음.

    `pass_id`는 서버가 저장소에서 확인한 값이어야 한다(없으면 ValueError).
    """
    _get_pass(store, pass_id)

    @tool
    def get_contract() -> dict:
        """확인된 이용권 계약(상품·횟수·금액·기간·환불 조항)을 읽는다."""
        p = _get_pass(store, pass_id)
        return _json(p.contract.model_dump(mode="json"))

    @tool
    def get_payments() -> dict:
        """확인된 결제 방식·할부·청구일 정보를 읽는다."""
        p = _get_pass(store, pass_id)
        return _json(p.payment.model_dump(mode="json"))

    @tool
    def get_usage() -> dict:
        """확인된 이용 횟수와 남은 횟수(코드 계산)를 읽는다."""
        p = _get_pass(store, pass_id)
        money = summarize(p)
        return _json(
            {
                "usage": p.usage.model_dump(mode="json"),
                "total_sessions": p.contract.total_sessions,
                "remaining_sessions": money.remaining_sessions,
                "unused_value": money.unused_value,
                "remaining_installment_principal": money.remaining_installment_principal,
                "basis": money.basis,
            }
        )

    @tool
    def get_preference() -> dict:
        """이 이용권에 사용자가 확인한 선호(목표·알림·말투)만 읽는다."""
        return _json(_preference_facts(store, pass_id))

    @tool
    def get_memories() -> list[dict]:
        """사용자가 확인한 기억만 읽는다. 확인 전 기억은 돌려주지 않는다."""
        return _json(_confirmed_memories(store, pass_id))

    @tool
    def get_profile() -> dict:
        """사용자 프로필의 확인된 기본 설정(기본 말투·조용한 시간·일일 한도)을 읽는다."""
        return _json(_profile_facts(store))

    @tool
    def search_rules(query: str, k: int = 3, applies_to: list[str] | None = None) -> dict:
        """법령·표준약관·분쟁해결기준 원문에서 근거 조항을 찾는다 (읽기 전용).

        applies_to: 약속 종류 제한. 빌려준 돈·차용은 ["loan"], 이용권·할부는 ["pass"].
        비우면 질문 말로 짐작한다(차용 말만 있으면 loan, 이용권 말만 있으면 pass,
        둘 다 있거나 없으면 제한 없음).
        """
        if searcher is None:
            from app.rag.tools import get_default_searcher

            s = get_default_searcher()
        else:
            s = searcher
        scope = applies_to or guess_applies_to(query)
        # 근거 게이트(동결 정책)를 켠다: 근거가 없으면 엉뚱한 조항 대신 빈 결과와 이유를 돌려준다.
        kw: dict[str, Any] = {"evidence_policy": DEFAULT_POLICY}
        if scope:
            kw["applies_to"] = scope
        res = s.search(query, k, **kw)
        if hasattr(res, "as_dict"):
            res = res.as_dict()
        return _json(res if isinstance(res, dict) else {"results": res})

    @tool
    def read_source(article_id: str) -> dict:
        """search_rules가 돌려준 id의 조항 원문을 읽는다 (읽기 전용)."""
        if searcher is None:
            from app.rag.tools import get_default_searcher

            s = get_default_searcher()
        else:
            s = searcher
        return _json(s.read(article_id))

    @tool
    def build_evidence_list() -> list[dict]:
        """이 사건에 연결된 요청서들의 증빙 목록을 읽는다 (수정·전송 없음)."""
        with store.lock:
            if case_id is None:
                return []
            c = store.get_case(case_id)
            if c is None or c.pass_id != pass_id or store.successor_case(case_id) is not None:
                return []
            items: list[dict[str, Any]] = []
            from app.v15 import evidence_links

            linked = {}
            for eid, _, link in store.list_docs(evidence_links.LINK):
                if not isinstance(link, dict) or link.get("case_id") not in (None, case_id):
                    continue
                if link.get("pass_id") != pass_id or link.get("status") != "linked":
                    continue
                if link.get("conflicts") or link.get("evidence_id") != eid:
                    continue
                hit = store.get_doc(evidence_links.EVIDENCE, eid)
                item = hit[1] if hit else None
                if (
                    isinstance(item, dict)
                    and item.get("status") == "linked"
                    and item.get("pass_id") == pass_id
                    and item.get("evidence_id") == eid
                ):
                    linked[eid] = link.get("case_id")
            seen = set()
            for d in store.drafts_of(c):
                if d.case_id != case_id:
                    continue
                for e in d.evidence:
                    if isinstance(e.source_ref, str) and e.source_ref.startswith("evd-"):
                        if e.source_ref not in linked or e.source_ref in seen:
                            continue
                        seen.add(e.source_ref)
                    items.append({"label": e.label, "source_ref": e.source_ref})
            for eid in sorted(linked):
                if linked[eid] == case_id and eid not in seen:
                    items.append({"label": "사건 연결 증빙", "source_ref": eid})
        return _json(items)

    @tool
    def draft_request(route: Route) -> dict:  # Route라야 모델이 쓸 수 있는 경로 이름을 본다
        """경로 하나의 요청서 미리보기를 만든다. 저장·승인·발송은 하지 않는다."""
        p = _get_pass(store, pass_id)
        r = Route(route)
        money = summarize(p)
        plan = plan_routes(p)
        biz = f"{p.business.name} {p.business.branch or ''}".strip()
        return _json(
            {
                "route": r.value,
                "preview_only": True,
                "title": f"{p.business.name} {r.value} 요청서 초안",
                "recipient_hint": biz,
                "body_outline": [
                    f"상품: {p.contract.product_name} ({p.contract.total_sessions}회)",
                    f"남은 횟수: {money.remaining_sessions}",
                    f"받지 못한 금액(단순 환산): {money.unused_value}",
                    "요청 내용과 근거 조항은 승인 전 서버 검증을 거친다",
                ],
                "checklist": list(plan.checklist) + [e.reason for e in plan.excluded],
            }
        )

    return [
        get_contract,
        get_payments,
        get_usage,
        get_preference,
        get_memories,
        get_profile,
        search_rules,
        read_source,
        build_evidence_list,
        draft_request,
    ]


def load_verified_context(store, pass_id: str) -> dict[str, Any]:
    """도구를 만들기 전에 서버가 확인한 구조화 사실 묶음 (기록·테스트용)."""
    p = _get_pass(store, pass_id)
    return {
        "owner_id": p.member.member_id,
        "pass_id": p.pass_id,
        "profile": _profile_facts(store),
        "preference": _preference_facts(store, pass_id),
        "memories": _confirmed_memories(store, pass_id),
    }


def tool_names(tools: Iterable[Any]) -> set[str]:
    out: set[str] = set()
    for t in tools or ():
        name = t.get("name") if isinstance(t, dict) else getattr(t, "name", None)
        if isinstance(name, str):
            out.add(name)
    return out
