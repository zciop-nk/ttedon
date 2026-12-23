"""Deep Agents 메인 에이전트 (Wave 2 / 02b).

`create_deep_agent`로 메인과 하위 3역할을 만든다:
  ① contract_checker — 계약·결제·이용 기록 확인 (읽기 전용)
  ② rules_researcher — 규정·근거 조사 (읽기 전용 검색)
  ③ request_writer  — 요청서 미리보기·증빙 목록 (저장·발송 없음)

안전장치:
- 모든 모델·도구 호출은 `personal_budget` 미들웨어(ExecutionBudget)로 상한을 건다.
  예산 초과·시간 초과·사용량 미보고는 실행을 멈추고 HOLD(execution_failed)로 돌려준다
- 도구 허용목록: 외부 발송·결제·쓰기 도구(`is_forbidden_tool`)는 도구 목록에서 빼고
  호출도 거부한다. 하위 에이전트는 다시 위임하지 못한다(delegation limit 0)
- 도구 인자는 서버가 확인해 결속한 값만 쓴다(식별자·금액·기억을 모델 인자로 받지 않음)
- OPENAI_API_KEY/LANGSMITH_API_KEY가 있으면 LangSmith 트레이스 메타데이터를 붙인다
"""

from __future__ import annotations

from typing import Any

from app.security.authority import AuthorityError, AuthorityGate, principal_for_pass

from .personal_budget import ExecutionBudget
from .tools import READ_ONLY_TOOL_NAMES, build_tools, is_forbidden_tool
from .tracing import trace_config

# 교차 검토 전용 한도. 세 역할을 다 돌면 모델 13번 + 도구 23번(36번)이고, 원문을 읽은
# 뒤에는 토큰 예약이 6.7만까지 올랐다. 예약은 실사용(2.4만~3.5만)이 아니라 암호화된 생각 블록까지
# UTF-8 바이트로 세는 상한이다 (12/22 실제 실행 재생).
# Personal 기본값(12번·20,000)은 그대로다. 넘으면 지금처럼 HOLD(execution_failed).
REVIEW_MAX_CALLS = 48
REVIEW_MAX_TOKENS = 100_000
# 512(기본값)는 생각 토큰까지 포함한 길이라 약관 보고가 중간에 끊겼고, 메인이 같은 역할을 다시
# 불러 위임 3번을 다 썼다 (12/22 실제 실행). 위임은 역할마다 1번 + 되묻기 2번까지 준다.
REVIEW_MAX_OUTPUT_TOKENS = 2048
REVIEW_MAX_DELEGATIONS = 5


def review_budget() -> ExecutionBudget:
    """메인 + 하위 3역할 교차 검토 1회의 예산. 시간 상한(90초)은 기본값을 쓴다."""
    return ExecutionBudget(
        max_calls=REVIEW_MAX_CALLS,
        max_tokens=REVIEW_MAX_TOKENS,
        max_output_tokens=REVIEW_MAX_OUTPUT_TOKENS,
    )


MAIN_PROMPT = (
    "You are the main agent for a Korean prepaid-pass assistant. Read only verified server "
    "facts through your tools, delegate to the three subagents (contract_checker, "
    "rules_researcher, request_writer) with the task tool, and summarize their findings. "
    "Delegate to every subagent once; ask one again only if its result is unusable. "
    "Never send, submit, approve, pay or write anything; the host owns approval and sending. "
    "Never invent amounts, dates, clauses or decisions."
)

ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "contract_checker": (
        "get_contract",
        "get_payments",
        "get_usage",
        "get_preference",
        "get_memories",
        "get_profile",
    ),
    "rules_researcher": ("search_rules", "read_source", "get_contract"),
    "request_writer": (
        "draft_request",
        "build_evidence_list",
        "get_contract",
        "get_usage",
        "get_payments",
        "get_memories",
    ),
}

ROLE_PROMPTS: dict[str, str] = {
    "contract_checker": (
        "You only read the verified contract, payment, usage, preference, profile and "
        "confirmed-memory facts with your tools. Report exact values you read; if a value "
        "is missing, say it is unknown. Call each tool at most once, all in one turn. "
        "Keep the report under 10 short lines. Never decide, write or send anything."
    ),
    "rules_researcher": (
        "You only search and read legal/standard-term sources with search_rules and "
        "read_source. Search at most twice, then read the few most relevant articles in "
        "one turn. Quote only the key sentence of each article, verbatim, with its article "
        "id, and keep the report under 10 short lines. Never invent a "
        "citation and never send or write anything."
    ),
    "request_writer": (
        "You only prepare request previews and evidence lists from verified facts. "
        "Previews are not saved or sent; the host validates and asks the user to approve. "
        "Never claim you sent or submitted anything."
    ),
}

ROLE_DESCRIPTIONS = {
    "contract_checker": "확인된 계약 조항·결제 방식·이용 기록·확인된 기억을 읽는다.",
    "rules_researcher": "법령·표준약관·분쟁해결기준에서 근거 조항을 찾고 원문을 읽는다.",
    "request_writer": "경로별 요청서 미리보기와 증빙 목록을 만든다 (저장·발송 없음).",
}


def _tool_name(tool: Any) -> str | None:
    if isinstance(tool, dict):
        return tool.get("name") or (tool.get("function") or {}).get("name")
    return getattr(tool, "name", None)


# 0건([])은 모델에게 빈 답으로 보여, 실패로 여기고 같은 도구를 되풀이해 불렀다 (12/22 실제 실행).
EMPTY_RESULT = "[] (조회 성공, 기록 0건. 다시 조회해도 같습니다)"


def tool_gate_middleware(
    allowed: set[str] | frozenset[str],
    audit: list | None = None,
    *,
    gate: AuthorityGate | None = None,
    principal: str | None = None,
    origin: str = "model_output",
    origin_ref: str | None = None,
):
    """허용목록 밖 도구와 외부 발송·결제 도구를 모델에게 주지 않고 호출도 거부한다.

    gate(AuthorityGate)가 있으면 허용목록을 통과한 도구도 실행 직전에 독립 권한 계층으로 검사한다.
    부작용 행동(send·pay·approve·write·delete·publish 등)에 매핑되는 도구는 사용자의 1회성
    user_direct 동의(grant)가 없으면 구조적으로 차단한다(도구 목록이 틀려도 실행되지 않는다).
    읽기 전용 도구는 tool_capability→None이라 그대로 통과한다.
    """
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.messages import ToolMessage

    allowed = frozenset(allowed)

    class ToolGate(AgentMiddleware):
        def wrap_model_call(self, request, handler):
            tools = [
                t
                for t in request.tools
                if (name := _tool_name(t)) in allowed and not is_forbidden_tool(name)
            ]
            return handler(request.override(tools=tools))

        def wrap_tool_call(self, request, handler):
            name = request.tool_call["name"]
            call_id = request.tool_call["id"]
            if is_forbidden_tool(name) or name not in allowed:
                if audit is not None:
                    audit.append({"name": name, "status": "error"})
                return ToolMessage(
                    content=(
                        "forbidden: external send, payment or write tools are not available"
                        if is_forbidden_tool(name)
                        else "tool not available"
                    ),
                    tool_call_id=call_id,
                    name=name,
                    status="error",
                )
            if gate is not None:
                args = request.tool_call.get("args") or {}
                try:
                    gate.authorize_tool_call(
                        tool_name=name,
                        principal=principal or "",
                        origin=origin,
                        args=args if isinstance(args, dict) else {"value": args},
                        origin_ref=origin_ref,
                    )
                except AuthorityError as e:
                    if audit is not None:
                        audit.append({"name": name, "status": "error"})
                    return ToolMessage(
                        content=f"authority_required ({e.code}): {e.detail}",
                        tool_call_id=call_id,
                        name=name,
                        status="error",
                    )
            outcome = handler(request)
            if audit is not None and isinstance(outcome, ToolMessage):
                audit.append({"name": name, "status": outcome.status})
            if isinstance(outcome, ToolMessage) and not outcome.content:
                return outcome.model_copy(update={"content": EMPTY_RESULT})
            return outcome

    return ToolGate()


def build_main_agent(
    model,
    store,
    pass_id: str,
    *,
    searcher: Any = None,
    case_id: str | None = None,
    budget: ExecutionBudget | None = None,
    max_delegations: int = REVIEW_MAX_DELEGATIONS,
    tools: list | None = None,
    settings: Any = None,
):
    """메인 에이전트 + 하위 3역할. 모델은 `make_main_model`로 만든 것이나 테스트 대역."""
    from deepagents import create_deep_agent
    from deepagents.middleware.filesystem import FilesystemPermission

    from .personal_skill import budget_middleware as personal_budget_middleware
    from .personal_skill import delegation_limit_middleware

    if type(max_delegations) is not int or max_delegations < 0:
        raise ValueError("invalid delegation limit")
    budget = budget if budget is not None else review_budget()
    all_tools = (
        list(tools)
        if tools is not None
        else build_tools(store, pass_id, searcher=searcher, case_id=case_id)
    )
    by_name = {}
    for t in all_tools:
        name = _tool_name(t)
        if name is None:
            raise ValueError("tool without a name")
        if is_forbidden_tool(name):
            raise ValueError(f"forbidden tool in toolset: {name}")
        by_name[name] = t

    tool_audit: list[dict[str, str]] = []
    # 독립 권한 계층: 도구 이름이 부작용 행동에 매핑되면 사용자 1회성 동의(grant) 없이
    # 실행하지 않는다. 모델이 고른 도구 호출의 출처는 model_output(비신뢰)이다.
    gate = AuthorityGate(store)
    principal = principal_for_pass(store, pass_id)
    origin_ref = f"pass:{pass_id}" if pass_id else None
    gate_kw = {
        "gate": gate,
        "principal": principal,
        "origin": "model_output",
        "origin_ref": origin_ref,
    }

    def subagent(role: str) -> dict[str, Any]:
        names = [n for n in ROLE_TOOLS[role] if n in by_name]
        return {
            "name": role,
            "description": ROLE_DESCRIPTIONS[role],
            "system_prompt": ROLE_PROMPTS[role],
            "tools": [by_name[n] for n in names],
            "middleware": [
                tool_gate_middleware(set(names), audit=tool_audit, **gate_kw),
                *personal_budget_middleware(budget),
                delegation_limit_middleware(0),  # 하위는 다시 위임 금지
            ],
        }

    main_allowed = {"task", *by_name} & READ_ONLY_TOOL_NAMES
    if max_delegations > 0:
        main_allowed.add("task")
    agent = create_deep_agent(
        model=model,
        tools=all_tools,
        subagents=[subagent(role) for role in ROLE_TOOLS],
        middleware=[
            tool_gate_middleware(main_allowed, audit=tool_audit, **gate_kw),
            *personal_budget_middleware(budget),
            delegation_limit_middleware(max_delegations),
        ],
        permissions=[FilesystemPermission(operations=["write"], paths=["/**"], mode="deny")],
        system_prompt=MAIN_PROMPT,
        name="main_agent",
    )
    # 호스트 실행기가 미들웨어와 같은 예산으로 실행 전체를 묶는다
    agent.required_read_audit = tool_audit
    agent.personal_budget = budget
    agent.verified_context = {"pass_id": pass_id, "case_id": case_id}
    agent.trace_config = trace_config(
        run_name="main_agent",
        tags=["deep_agents", "main"],
        metadata={"pass_id": pass_id, "case_id": case_id},
        settings=settings,
    )
    return agent


def make_main_model(api_key: str, model: str, *, settings: Any = None) -> Any:
    """키가 있으면 메인 에이전트용 모델, 없으면 None (결정형 경로만 돈다).

    ``settings``를 주면 E03 규칙상 메인 검토는 늘 complex 난도로 고른다
    (난도별 모델이 없으면 ``model``).
    """
    if not api_key:
        return None
    from langchain_openai import ChatOpenAI

    from app.usage.service_budget import service_callbacks

    model_name_ = model
    if settings is not None:
        from app.llm_routing import route_model

        model_name_ = route_model(settings, task="main_agent", text="", fallback_model=model)
    return ChatOpenAI(
        model=model_name_,
        api_key=api_key,
        timeout=20,
        max_retries=1,
        callbacks=service_callbacks(),
    )


def _hold_plan(message: str) -> dict:
    from .personal_policy import Plan

    return Plan("HOLD", "execution_failed", (message,)).as_dict()


def run_main_agent(
    agent,
    question: str,
    *,
    budget: ExecutionBudget | None = None,
    retries: int = 1,
    settings: Any = None,
) -> dict[str, Any]:
    """메인 에이전트 실행. 실패·예산 초과는 HOLD(execution_failed)로 닫는다."""
    from langchain_core.messages import AIMessage, ToolMessage

    from .personal_budget import run_with_deadline
    from .personal_skill import _is_retryable

    if type(retries) is not int or not 0 <= retries <= 1:
        raise ValueError("invalid retry limit")
    bound = getattr(agent, "personal_budget", None)
    if budget is None:
        budget = bound if bound is not None else ExecutionBudget()
    elif bound is not None and budget is not bound:
        raise ValueError("runner and agent middleware must share one budget")
    config = getattr(agent, "trace_config", None)
    if config is None:
        config = trace_config(
            run_name="main_agent", tags=["deep_agents", "main"], settings=settings
        )
    audit = getattr(agent, "required_read_audit", None)
    attempts = 0
    result: dict[str, Any] = {}
    while True:
        if isinstance(audit, list):
            audit.clear()  # Failed attempts cannot supply proof for a retry.
        attempts += 1
        try:
            budget.check_time()
            result = run_with_deadline(
                budget,
                agent.invoke,
                {"messages": [{"role": "user", "content": question}]},
                config,
            )
            budget.check_time()
            break
        except PermissionError:
            raise
        except Exception as exc:
            if not _is_retryable(exc) or attempts > retries:
                return {
                    "answer": None,
                    "tools": [],
                    "delegations": 0,
                    "attempts": attempts,
                    "failure": type(exc).__name__,
                    "plan": _hold_plan("에이전트 실행 한도(시간·호출·토큰)를 넘었거나 실패했어요."),
                }
    messages = result.get("messages", []) if isinstance(result, dict) else []
    final = next(
        (m for m in reversed(messages) if isinstance(m, AIMessage) and not m.tool_calls), None
    )
    # Responses API 답은 글자가 아니라 블록 목록이다. text는 두 모양 모두에서 글자만 꺼낸다
    text = str(final.text) if final is not None else ""
    tools: list[dict[str, str]] = []
    delegations = 0
    task_roles: dict[str, str] = {}
    completed_roles: set[str] = set()
    for m in messages:
        if isinstance(m, AIMessage):
            for call in m.tool_calls:
                call_id = call.get("id")
                if call["name"] == "task" and call_id:
                    role = call["args"].get("subagent_type")
                    if isinstance(role, str) and role in ROLE_TOOLS:
                        task_roles[call_id] = role
        if not isinstance(m, ToolMessage):
            continue
        name = m.name or ""
        tools.append({"name": name, "status": m.status})
        if name == "task" and m.status == "success":
            delegations += 1
            role = task_roles.pop(m.tool_call_id, None)
            if role:
                completed_roles.add(role)
    if not text.strip():
        return {
            "answer": None,
            "tools": tools,
            "delegations": delegations,
            "attempts": attempts,
            "failure": "invalid_agent_response",
            "plan": _hold_plan("에이전트 응답이 비어 있어요. 다시 시도해 주세요."),
        }
    # Review success requires real tool execution evidence, not merely fluent text.
    # The host already checks money and verified legal citations; the agent must
    # additionally read the contract and a primary source within the review budget.
    observed_tool_results = audit if isinstance(audit, list) else tools
    read_audit = [dict(t) for t in observed_tool_results]
    failures = [t["name"] for t in observed_tool_results if t["status"] != "success"]
    required_reads = {"get_contract", "read_source"}
    observed_successes = {t["name"] for t in observed_tool_results if t["status"] == "success"}
    missing_reads = required_reads - observed_successes
    if failures or missing_reads:
        return {
            "answer": None,
            "tools": tools,
            "read_audit": read_audit,
            "delegations": delegations,
            "attempts": attempts,
            "failure": "required_read_failed" if failures else "required_read_missing",
            "plan": _hold_plan("필수 계약·법령 원문 조회를 확인하지 못했어요."),
        }
    if completed_roles != set(ROLE_TOOLS):
        return {
            "answer": None,
            "tools": tools,
            "delegations": delegations,
            "attempts": attempts,
            "failure": "delegation_incomplete",
            "plan": _hold_plan("계약·근거·요청서 세 역할의 검토를 모두 확인하지 못했어요."),
        }
    return {
        "answer": text,
        "tools": tools,
        "read_audit": read_audit,
        "delegations": delegations,
        "attempts": attempts,
        "failure": None,
        "plan": None,
    }
