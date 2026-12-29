"""능동형 Personal Agent의 작업 위임·지속 추적·재계획 (후속 고도화 04·05 최우선 묶음).

사용자가 사건 하나(예: 운영 종료 → 환불)를 떼돈에게 맡기면 '목표(goal)'가 만들어지고,
계획(steps)을 세워 실제 도구를 실행하고, 이후 상황(승인·환불 예정일·부분 입금·정정 공지)을
다시 관측해 단계 상태를 갱신하거나 재계획한다. 목표 달성(남은 환불 0원)이면 끝낸다.

재사용하는 것 (새로 만들지 않음)
- 도구: `app.agents.tools.build_tools` — Deep Agents가 쓰는 같은 읽기 전용 도구를 직접 실행
- 하위 에이전트: `app.agents.main_agent` (contract_checker·rules_researcher·request_writer)
- 판단·요청서: 기존 공지 그래프가 만든 사건·초안. 승인은 사용자만(기존 /api/drafts/{id}/approve)
- 환불 추적: `app.passes.refund_check` 문서(예정일·누적·남은 금액), 재요청서 준비 경로
- 저장: store 문서(kind="agent_goal") — 메모리·Postgres 같은 계약, 버전 충돌 감지
- 실행: 스케줄러 tick이 진행 중 목표를 다시 관측(재시작 후에도 저장된 상태에서 이어짐)

하지 않는 것: 승인·발송·결제·금전 이동. 에이전트는 초안을 준비하고 사용자의 승인을 기다린다.
진행 상태는 화면 연출이 아니라 아래 단계 상태(실제 도구 결과·저장소 관측)에서 나온다.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

KIND = "agent_goal"
MAX_STEP_ATTEMPTS = 2

# 목표 상태와 작업(단계) 상태는 분리한다
GOAL_STATES = (
    "running",  # 지금 단계를 실행하는 중 (한 번의 advance 안에서만 보임)
    "waiting_approval",  # 사용자 승인 대기
    "waiting_external",  # 가게·카드사 응답 / 환불 입금 대기
    "partial",  # 일부 환불됨, 남은 금액 추적 중
    "replan_needed",  # 상황이 바뀌어 다시 계획해야 함 (다음 advance에서 새 계획)
    "retrying",  # 도구가 한 번 실패 → 다음 확인 때 한 번 더 시도 (그 전 단계에서 멈춤)
    "on_hold",  # 근거 부족·도구 반복 실패 → 사람 확인 필요, 더 진행하지 않음
    "paused",  # 사용자가 잠시 멈춤 (재개 가능)
    "completed",  # 완료 조건 충족
    "cancelled",  # 사용자가 취소 (이후 실행 없음)
)
STEP_STATES = (
    "pending",
    "running",
    "done",
    "waiting_approval",
    "waiting_external",
    "blocked",
    "failed",
    "skipped",
    "cancelled",
)
FINAL = {"completed", "cancelled"}

STEP_TITLES = {
    "confirm_contract": "계약·결제·이용 기록 확인",
    "search_evidence": "근거 조항 찾기",
    "check_preferences": "확인된 선호·기억 반영",
    "agent_review": "하위 에이전트 교차 검토",
    "prepare_request": "요청서 준비",
    "await_approval": "민지님 승인 기다리기",
    "track_refund": "환불 예정일·입금 추적",
    "prepare_follow_up": "미응답 후속 요청서 준비",
    "verify_completion": "전액 환불 확인",
}
STEP_TOOLS = {  # 단계 → 실제로 실행하는 도구 (Deep Agents와 같은 도구)
    "confirm_contract": ("get_contract", "get_payments", "get_usage"),
    "search_evidence": ("search_rules", "read_source"),
    "check_preferences": ("get_preference", "get_memories"),
}
BASE_PLAN = (
    "confirm_contract",
    "search_evidence",
    "check_preferences",
    "agent_review",
    "prepare_request",
    "await_approval",
    "track_refund",
    "verify_completion",
)


class GoalError(Exception):
    def __init__(self, code: str, detail: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.detail, self.status = code, detail, status


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _step(kind: str) -> dict:
    return {
        "step_id": kind,
        "kind": kind,
        "title": STEP_TITLES[kind],
        "status": "pending",
        "tools": list(STEP_TOOLS.get(kind, ())),
        "evidence": [],
        "result": {},
        "attempts": 0,
        "error": None,
        "started_at": None,
        "finished_at": None,
    }


def _log(goal: dict, now: datetime, message: str, **extra: Any) -> None:
    goal["history"].append({"at": _iso(now), "message": message, **extra})
    goal["history"] = goal["history"][-80:]


# ── 저장 ─────────────────────────────────────────────────────────────


def get_goal(store, goal_id: str) -> tuple[int, dict] | None:
    return store.get_doc(KIND, goal_id)


def list_goals(store) -> list[dict]:
    rows = [body for _id, _v, body in store.list_docs(KIND)]
    return sorted(rows, key=lambda g: g.get("created_at", ""), reverse=True)


def _save(store, goal: dict, expected_version: int | None) -> int:
    return store.put_doc(KIND, goal["goal_id"], goal, expected_version=expected_version)


# ── 목표 만들기 ─────────────────────────────────────────────────────


def create_goal(
    store,
    case_id: str,
    *,
    now: datetime,
    idempotency_key: str | None = None,
    start_paused: bool = False,
) -> tuple[dict, bool]:
    """사건 하나를 맡는다. 같은 사건에 끝나지 않은 목표가 있으면 그것을 돌려준다 (중복 방지).

    (goal, created) — created=False면 기존 목표.
    """
    with store.lock:
        case = store.get_case(case_id)
        if case is None:
            raise GoalError("case_not_found", "사건을 찾지 못했어요", 404)
        for g in list_goals(store):
            same_key = idempotency_key and g.get("idempotency_key") == idempotency_key
            if same_key or (g["case_ids"][-1] == case_id and g["status"] not in FINAL):
                return g, False
        goal = {
            "goal_id": f"goal-{uuid.uuid4().hex[:12]}",
            "kind": "refund_recovery",
            "title": "선결제 이용권 환불 끝까지 챙기기",
            "pass_id": case.pass_id,
            "case_ids": [case_id],
            "done_condition": {"type": "refund_received_full", "remaining_amount": 0},
            "status": "replan_needed",  # 첫 advance에서 계획을 세운다
            "plan_version": 0,
            "steps": [],
            "plan_history": [],
            "replan_reasons": [],
            "approval": {"draft_ids": [], "plan_version": None, "approved_draft_ids": []},
            "next_check_on": None,
            "last_signature": None,
            "triggers_seen": [],
            "planner": {"kind": "rules", "model_calls": 0},
            "idempotency_key": idempotency_key,
            "created_at": _iso(now),
            "updated_at": _iso(now),
            "completed_at": None,
            "history": [],
        }
        _log(goal, now, "떼돈이 이 일을 맡았어요")
        if start_paused:
            goal["paused_from"] = "replan_needed"
            goal["status"] = "paused"
            _log(goal, now, "첫 실행 전에 위임 범위를 검토해 주세요")
        _save(store, goal, 0)
        return goal, True


# ── 관측 (저장소에서 실제 상태 읽기) ─────────────────────────────────


def _latest_case_id(store, case_id: str) -> str:
    seen = {case_id}
    current = case_id
    while True:
        nxt = store.successor_case(current)
        if nxt is None or nxt.case_id in seen:
            return current
        seen.add(nxt.case_id)
        current = nxt.case_id


def _observe(store, goal: dict) -> dict:
    from app.passes.refund_check import get_check

    case_id = goal["case_ids"][-1]
    latest = _latest_case_id(store, case_id)
    case = store.get_case(latest)
    drafts = store.drafts_of(case) if case is not None else []
    outbox = [o for o in store.list_outbox() if o.draft_id in {d.draft_id for d in drafts}]
    check = get_check(store, latest)
    return {
        "case_id": latest,
        "superseded_from": case_id if latest != case_id else None,
        "decision": str(case.decision.value) if case is not None else None,
        "drafts": [
            {"draft_id": d.draft_id, "route": str(d.route.value), "status": str(d.status.value)}
            for d in drafts
        ],
        "outbox_draft_ids": sorted({o.draft_id for o in outbox}),
        "refund": None
        if check is None
        else {
            "status": str(check.status.value),
            "expected_refund_on": check.expected_refund_on.isoformat(),
            "expected_amount": check.expected_refund_amount,
            "received": check.received_amount or 0,
            "remaining": check.remaining_amount,
        },
    }


def _signature(obs: dict) -> str:
    return hashlib.sha256(json.dumps(obs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[
        :16
    ]


# ── 계획 ─────────────────────────────────────────────────────────────


def _replan(
    goal: dict, now: datetime, reason: str, steps: tuple[str, ...], *, keep_done: bool
) -> None:
    """새 계획 버전. 끝난 단계 결과는 남기고(keep_done), 승인은 새 버전 기준으로 다시 받는다."""
    old = {s["kind"]: s for s in goal["steps"]}
    goal["plan_history"].append(
        {
            "version": goal["plan_version"],
            "steps": [(s["kind"], s["status"]) for s in goal["steps"]],
        }
    )
    goal["plan_history"] = goal["plan_history"][-20:]
    goal["plan_version"] += 1
    new_steps = []
    for kind in steps:
        prev = old.get(kind)
        if keep_done and prev is not None and prev["status"] in ("done", "skipped"):
            new_steps.append(prev)
        else:
            new_steps.append(_step(kind))
    goal["steps"] = new_steps
    if goal["plan_version"] > 1:
        goal["replan_reasons"].append(
            {"at": _iso(now), "version": goal["plan_version"], "reason": reason}
        )
        _log(goal, now, f"계획을 바꿨어요: {reason}", plan_version=goal["plan_version"])
    else:
        _log(goal, now, "할 일을 나눠 계획을 세웠어요", plan_version=1)


def _follow_up_due(goal: dict, obs: dict, now: datetime | None) -> bool:
    """다음 후속 회차(또는 상한 안내)를 볼 때가 됐는지 — 부작용 없음."""
    r = obs.get("refund")
    step = next((s for s in goal["steps"] if s["kind"] == "prepare_follow_up"), None)
    if not (r and r["status"] == "not_received" and step and step["status"] == "done" and now):
        return False
    if not step.get("finished_at") or goal.get("follow_up_limit_noted"):
        return False
    gap = timedelta(days=policy(goal)["follow_up_gap_days"])
    return now >= datetime.fromisoformat(step["finished_at"]) + gap


def _next_follow_up(goal: dict, obs: dict, now: datetime | None):
    """보낸 후속 요청 뒤에도 미입금이 이어지고 간격이 지났으면 다음 회차(2·3차) 계획."""
    r = obs.get("refund")
    step = next((s for s in goal["steps"] if s["kind"] == "prepare_follow_up"), None)
    if not (r and r["status"] == "not_received" and step and step["status"] == "done" and now):
        return None
    pol = policy(goal)
    sent = goal.get("follow_ups", 1)
    finished = step.get("finished_at")
    if not finished:
        return None
    due = datetime.fromisoformat(finished) + timedelta(days=pol["follow_up_gap_days"])
    if now < due:
        return None
    if sent >= pol["max_follow_ups"]:
        if goal.get("follow_up_limit_noted"):
            return None
        goal["follow_up_limit_noted"] = True
        return ("limit", sent)
    return ("next", sent + 1)


def _detect_change(
    goal: dict, obs: dict, now: datetime | None = None
) -> tuple[str, tuple[str, ...], bool] | None:
    """(이유, 단계, 끝난 단계 유지) 또는 None. 관측이 계획의 전제를 바꿨는지 본다."""
    prev = goal.get("last_observed") or {}
    if obs["superseded_from"]:
        return (
            "정정 공지로 사건이 다시 판단됐어요. 이전 승인은 쓰지 않고 새 요청서를 확인해요",
            BASE_PLAN,
            False,
        )
    # 환불 일정 변경으로 미승인 경로를 건너뛰지 않는다.
    if any(s["kind"] == "await_approval" and s["status"] != "done" for s in goal["steps"]):
        return None
    r, pr = obs.get("refund"), prev.get("refund")
    if r and pr:
        if r["expected_refund_on"] != pr["expected_refund_on"] and r["status"] not in (
            "received",
            "superseded",
        ):
            return (
                f"환불 예정일이 {pr['expected_refund_on']} → {r['expected_refund_on']}로 "
                "바뀌었어요",
                _after_send(goal),
                True,
            )
    if r and r["status"] == "partial" and (not pr or r["received"] != pr["received"]):
        return (
            f"일부 입금 확인 — 누적 {r['received']:,}원, "
            f"남은 {r['remaining'] or 0:,}원으로 다시 계산했어요",
            _after_send(goal),
            True,
        )
    if r and r["status"] == "not_received" and (not pr or pr["status"] != "not_received"):
        goal.setdefault("follow_ups", 1)
        return ("예정일이 지나도 입금이 없어 후속 요청서를 준비해요", FOLLOW_UP_PLAN, True)
    nxt = _next_follow_up(goal, obs, now)
    if nxt and nxt[0] == "next":
        goal["follow_ups"] = nxt[1]
        goal["follow_up_round"] = True
        return (
            f"후속 요청 뒤에도 입금이 없어 {nxt[1]}차 후속 요청서를 준비해요",
            FOLLOW_UP_PLAN,
            True,
        )
    if nxt and nxt[0] == "limit":
        goal["follow_up_exhausted"] = True
        return (
            f"후속 요청 {nxt[1]}회에도 입금이 없어요. "
            "더 보내지 않고 소비자원·카드사 분쟁 경로를 안내해요",
            FOLLOW_UP_PLAN,
            True,
        )
    return None


def _after_send(goal: dict) -> tuple[str, ...]:
    return (
        FOLLOW_UP_PLAN
        if any(s["kind"] == "prepare_follow_up" for s in goal["steps"])
        else BASE_PLAN
    )


FOLLOW_UP_PLAN = tuple(k for k in BASE_PLAN if k not in ("track_refund", "verify_completion")) + (
    "prepare_follow_up",
    "track_refund",
    "verify_completion",
)


# ── 단계 실행 ────────────────────────────────────────────────────────


def _tools(store, goal: dict, case_id: str, searcher=None) -> dict:
    from app.agents.tools import build_tools

    return {
        t.name: t for t in build_tools(store, goal["pass_id"], searcher=searcher, case_id=case_id)
    }


def _run_tool(tools: dict, name: str, args: dict, audit: list) -> Any:
    try:
        out = tools[name].invoke(args)
    except Exception as e:  # 도구 실패는 단계 실패로 기록 (다른 단계·목표는 안전하게 멈춤)
        audit.append({"tool": name, "ok": False, "error": type(e).__name__})
        raise
    audit.append({"tool": name, "ok": True})
    return out


def _gated_runner(gate, principal: str | None, origin: str = "system"):
    """도구 실행 직전에 독립 권한 계층(AuthorityGate)을 검사하는 실행기.

    부작용 행동에 매핑되는 도구는 사용자의 1회성 user_direct 동의(grant)가 없으면 실행하지 않는다.
    읽기 전용 도구(tool_capability→None)는 그대로 지나 _run_tool을 부른다.
    """
    from app.security.authority import AuthorityError

    def run(tools: dict, name: str, args: dict, audit: list) -> Any:
        try:
            gate.authorize_tool_call(
                tool_name=name,
                principal=principal or "",
                origin=origin,
                args=args,
                origin_ref="lifecycle:goal",
            )
        except AuthorityError as e:
            audit.append({"tool": name, "ok": False, "error": e.code})
            raise
        return _run_tool(tools, name, args, audit)

    return run


def _evidence_query(store, case_id: str) -> str:
    case = store.get_case(case_id)
    kind = case.classification.notice_type.value if case is not None and case.classification else ""
    return {
        "closure": "폐업 운영 종료 선불 이용권 환불 할부 항변",
        "transfer": "양도 승계 이용권 남은 횟수 환불",
    }.get(kind, "선불 이용권 환불 기준 계약 해지")


def _exec_step(store, goal: dict, step: dict, obs: dict, now: datetime, ctx: dict) -> str:
    """단계 하나 실행. 반환 = 새 단계 상태."""
    from app.security.authority import AuthorityGate, principal_for_pass

    kind = step["kind"]
    case_id = obs["case_id"]
    audit: list = []
    # 맡긴 일의 도구 실행도 같은 권한 계층을 지난다 (지금 도구는 모두 읽기 전용이라 그대로 통과)
    gate = AuthorityGate(store)
    run_tool = _gated_runner(gate, principal_for_pass(store, goal.get("pass_id")))
    if kind in ("confirm_contract", "check_preferences"):
        tools = ctx.setdefault("tools", _tools(store, goal, case_id, ctx.get("searcher")))
        res = {n: run_tool(tools, n, {}, audit) for n in STEP_TOOLS[kind]}
        step["evidence"] = audit
        if kind == "confirm_contract":
            contract = res["get_contract"] if isinstance(res["get_contract"], dict) else {}
            usage = res["get_usage"] if isinstance(res["get_usage"], dict) else {}
            case = store.get_case(case_id)
            money = case.money if case is not None else None
            step["result"] = {
                "total_sessions": contract.get("total_sessions"),
                "price": contract.get("price"),
                "used_sessions": (usage.get("usage") or {}).get("used_sessions"),
                "remaining_sessions": usage.get("remaining_sessions"),
                "unused_value": getattr(money, "unused_value", None),
                "remaining_installment_principal": getattr(
                    money, "remaining_installment_principal", None
                ),
            }
        else:
            pref = res["get_preference"] if isinstance(res["get_preference"], dict) else {}
            mem = res["get_memories"]
            step["result"] = {
                "confirmed_tone": pref.get("tone") or pref.get("default_tone"),
                "confirmed_memories": len(mem) if isinstance(mem, list) else 0,
            }
        return "done"
    if kind == "search_evidence":
        tools = ctx.setdefault("tools", _tools(store, goal, case_id, ctx.get("searcher")))
        found = run_tool(
            tools,
            "search_rules",
            {"query": _evidence_query(store, case_id), "k": 3},
            audit,
        )
        rows = (found or {}).get("results", []) if isinstance(found, dict) else []
        if not rows:
            step["evidence"] = audit
            step["result"] = {"citations": []}
            step["error"] = "근거 조항을 찾지 못해 요청서를 만들지 않아요"
            return "blocked"
        top = rows[0]["id"]
        src = run_tool(tools, "read_source", {"article_id": top}, audit)
        step["evidence"] = audit
        step["result"] = {
            "citations": [r["id"] for r in rows[:3]],
            "read": top,
            "read_ok": isinstance(src, dict)
            and bool(src.get("found", True))
            and bool(src.get("text") or any(r.get("text") for r in src.get("results", []))),
        }
        return "done" if step["result"]["read_ok"] else "blocked"
    if kind == "agent_review":
        model = ctx.get("model")
        if model is None:
            step["result"] = {
                "reason": "no_model_key",
                "note": "OpenAI 키가 없어 하위 에이전트 검토는 건너뛰었어요",
            }
            return "skipped"
        from app.agents import main_agent

        budget = main_agent.review_budget()
        agent = main_agent.build_main_agent(
            model,
            store,
            goal["pass_id"],
            case_id=case_id,
            budget=budget,
            searcher=ctx.get("searcher"),
        )
        # LangSmith에서 맡긴 일·계획 판·단계로 찾을 수 있게 (민감 정보 없음)
        cfg = getattr(agent, "trace_config", None)
        if isinstance(cfg, dict):
            cfg.setdefault("metadata", {}).update(
                goal_id=goal["goal_id"], plan_version=goal["plan_version"], step="agent_review"
            )
            cfg["tags"] = [*cfg.get("tags", []), "goal", f"goal:{goal['goal_id']}"]
        out = main_agent.run_main_agent(
            agent, "계약·결제와 근거 조항을 확인하고 요청서 방향을 검토해 주세요", budget=budget
        )
        goal["planner"] = {
            "kind": "deep_agents",
            "model_calls": goal["planner"].get("model_calls", 0) + 1,
        }
        step["evidence"] = [
            {"tool": t["name"], "ok": t["status"] == "success"} for t in out.get("tools", [])
        ]
        step["result"] = {
            "delegations": out.get("delegations", 0),
            "failure": out.get("failure"),
            "answer": (out.get("answer") or "")[:400],
            "verified_reads": sorted(
                {
                    t["name"]
                    for t in (getattr(agent, "required_read_audit", None) or [])
                    if t.get("status") == "success"
                }
            ),
        }
        if out.get("failure"):
            step["error"] = f"하위 에이전트 검토 실패({out['failure']}) — 규칙 확인 결과로 계속해요"
            return "failed"
        return "done"
    if kind == "prepare_request":
        if obs["decision"] != "ACTION":
            step["error"] = "근거가 확인된 ACTION 판단이 아니라 요청서를 만들지 않아요"
            step["result"] = {"decision": obs["decision"]}
            return "blocked"
        live = [
            d for d in obs["drafts"] if d["status"] in ("pending_approval", "approved", "mock_sent")
        ]
        if not live:
            step["error"] = "준비된 요청서가 없어요"
            return "blocked"
        goal["approval"] = {
            "draft_ids": [d["draft_id"] for d in live],
            "plan_version": goal["plan_version"],
            "approved_draft_ids": [],
        }
        step["result"] = {"drafts": live}
        return "done"
    if kind == "await_approval":
        wanted = set(goal["approval"]["draft_ids"])
        valid = goal["approval"]["plan_version"] == goal["plan_version"]
        sent = sorted(wanted & set(obs["outbox_draft_ids"])) if valid else []
        goal["approval"]["approved_draft_ids"] = sent
        step["result"] = {"waiting_for": sorted(wanted - set(sent)), "mock_sent": sent}
        if wanted and set(sent) == wanted:
            return "done"
        _notify(
            store,
            goal,
            now,
            "N25",
            "요청서 승인이 필요해요",
            "떼돈이 준비한 요청서를 확인하고 승인해 주세요. 승인 전에는 아무것도 보내지 않아요.",
        )
        return "waiting_approval"
    if kind == "track_refund":
        r = obs["refund"]
        if r is None:
            # 응답 여부는 사용자가 확인한다. 확인일 경과만으로 미입금을 확정하지 않는다.
            today = now.astimezone(ZoneInfo("Asia/Seoul")).date()
            days = policy(goal)["reply_days"]
            check = goal.setdefault(
                "reply_check",
                {
                    "on": (today + timedelta(days=days)).isoformat(),
                    "from": today.isoformat(),
                    "asked": False,
                },
            )
            goal["next_check_on"] = check["on"]
            if today.isoformat() >= check["on"]:
                if not check["asked"]:
                    check["asked"] = True
                    _log(goal, now, "환불 예정일이 아직 없어요. 업체 답변을 확인해 주세요")
                step["result"] = {"need": "check_reply"}
                return "waiting_external"
            step["result"] = {
                "need": "refund_plan",
                "note": "가게가 알려 준 환불 예정일을 적어 주시면 그날까지 지켜볼게요",
            }
            return "waiting_external"
        goal["next_check_on"] = r["expected_refund_on"]
        step["result"] = dict(r)
        if r["status"] == "received" or (r["remaining"] == 0 and r["received"] > 0):
            return "done"
        if r["status"] == "superseded":
            step["error"] = "대체된 사건의 예정일이에요"
            return "blocked"
        return "waiting_external"
    if kind == "prepare_follow_up":
        if not step["result"].get("draft_id"):
            if (obs.get("refund") or {}).get("status") == "received":
                step["result"] = {"not_needed": "입금이 확인돼 후속 요청을 보내지 않아요"}
                return "skipped"
            if goal.get("follow_up_exhausted"):
                step["error"] = LIMIT_NOTE
                step["result"] = {"dispute_routes": ["한국소비자원 1372", "카드사 할부 항변"]}
                return "blocked"
        if step["result"].get("draft_id"):
            if step["result"]["draft_id"] in obs["outbox_draft_ids"]:
                return "done"  # 사용자가 승인해 모의 발송함에 저장됨
            if (obs.get("refund") or {}).get("status") == "received":
                # 승인 전에 전액 입금이 확인되면 후속 요청은 필요 없다 (초안은 보내지 않은 채로 둠)
                step["result"]["not_needed"] = "입금이 확인돼 후속 요청을 보내지 않아요"
                return "skipped"
            return "waiting_approval"
        from app.api.refunds import prepare_re_request

        out = prepare_re_request(case_id, store)
        draft_id = getattr(out, "draft_id", None)
        if draft_id is None:
            body = getattr(out, "body", b"")
            step["error"] = "후속 요청서를 준비하지 못했어요"
            step["result"] = {
                "response": body.decode("utf-8", "replace")[:200]
                if isinstance(body, bytes)
                else None
            }
            return "failed"
        step["result"] = {"draft_id": draft_id}
        goal["approval"] = {
            "draft_ids": [draft_id],
            "plan_version": goal["plan_version"],
            "approved_draft_ids": [],
        }
        _notify(
            store,
            goal,
            now,
            "N26",
            "후속 요청서를 준비했어요",
            "환불 예정일이 지나 다시 요청할 문구를 준비했어요. 확인 후 승인해 주세요.",
        )
        return "waiting_approval"
    if kind == "verify_completion":
        r = obs["refund"]
        done = bool(r) and (
            r["status"] == "received" or (r["remaining"] == 0 and r["received"] > 0)
        )
        step["result"] = {
            "remaining": None if not r else r["remaining"],
            "received": None if not r else r["received"],
        }
        return "done" if done else "pending"
    raise ValueError(kind)


def _notify(store, goal: dict, now: datetime, code: str, title: str, body: str) -> None:
    """사용자 행동이 필요한 상태에서만, 계획 버전·단계마다 한 번 (같은 id는 다시 만들지 않음)."""
    from app.notifications import store as nstore

    if not goal.get("limits", {}).get("notify", True):
        return
    nid = f"ntf-goal-{goal['goal_id']}-v{goal['plan_version']}-{code}"
    rec = nstore.NotificationRecord(
        notification_id=nid,
        code=code,
        kind="action",
        title=title,
        body=body,
        target={"type": "goal", "goal_id": goal["goal_id"], "case_id": goal["case_ids"][-1]},
        created_at=now,
    )
    nstore.put_notification(store, rec)


# ── 진행 ─────────────────────────────────────────────────────────────


def _goal_status(goal: dict) -> str:
    states = [s["status"] for s in goal["steps"]]
    if any(s == "blocked" for s in states):
        return "on_hold"
    if any(
        s["status"] == "failed"
        and s["attempts"] >= MAX_STEP_ATTEMPTS
        and s["kind"] != "agent_review"
        for s in goal["steps"]
    ):
        return "on_hold"
    if any(
        s["status"] == "failed"
        and s["attempts"] < MAX_STEP_ATTEMPTS
        and s["kind"] != "agent_review"
        for s in goal["steps"]
    ):
        return "retrying"
    if all(s in ("done", "skipped") for s in states):
        return "completed"
    if "waiting_approval" in states:
        return "waiting_approval"
    refund = next((s for s in goal["steps"] if s["kind"] == "track_refund"), None)
    if refund and refund["status"] == "waiting_external":
        r = refund["result"]
        if r.get("status") == "partial":
            return "partial"
        return "waiting_external"
    return "waiting_external"


def advance(
    store,
    goal_id: str,
    *,
    now: datetime,
    trigger: str | None = None,
    model: Any = None,
    searcher: Any = None,
    billing=None,
) -> dict:
    """저장된 목표를 다시 관측하고 할 수 있는 단계까지 진행한다 (멱등).

    - 끝났거나(완료·취소) 멈춘(paused) 목표는 아무것도 하지 않는다
    - 같은 trigger(예: 같은 날 tick, 같은 이벤트 id)는 한 번만 처리
    - 관측이 지난번과 같고 기다리는 중이면 도구·모델을 다시 부르지 않는다(중복 실행·비용 방지)
    """
    with store.lock:
        hit = get_goal(store, goal_id)
        if hit is None:
            raise GoalError("goal_not_found", "맡긴 일을 찾지 못했어요", 404)
        version, goal = hit
        if goal["status"] in FINAL or goal["status"] == "paused":
            return goal
        from app.billing.pilot import may_advance

        if restricted(goal, now) or not may_advance(billing, goal, now):
            goal["paused_from"] = goal["status"]
            goal["status"] = "paused"
            goal["updated_at"] = _iso(now)
            _log(goal, now, "위임 범위 또는 기한에 따라 멈췄어요")
            _save(store, goal, version)
            return goal
        if trigger and trigger in goal["triggers_seen"]:
            return goal
        obs = _observe(store, goal)
        sig = _signature(obs)
        waiting = goal["status"] in ("waiting_approval", "waiting_external", "partial", "on_hold")
        if trigger:
            goal["triggers_seen"] = (goal["triggers_seen"] + [trigger])[-50:]
        reply = goal.get("reply_check")
        due = (
            reply
            and not reply["asked"]
            and not obs["refund"]
            and now.astimezone(ZoneInfo("Asia/Seoul")).date().isoformat() >= reply["on"]
        )
        due = due or _follow_up_due(goal, obs, now)
        if not due and sig == goal.get("last_signature") and waiting and goal["steps"]:
            if trigger:
                _save(store, goal, version)
            return goal
        if goal["status"] == "on_hold" and not goal.get("resume_requested"):
            if sig == goal.get("last_signature"):
                return goal
        goal.pop("resume_requested", None)

        change = _detect_change(goal, obs, now) if goal["steps"] else None
        if not goal["steps"] or goal["status"] == "replan_needed":
            _replan(goal, now, "첫 계획", BASE_PLAN, keep_done=False)
        elif change is not None:
            reason, steps, keep = change
            if obs["superseded_from"]:
                goal.pop("reply_check", None)
                goal["next_check_on"] = None
                goal["case_ids"].append(obs["case_id"])
                goal["approval"] = {"draft_ids": [], "plan_version": None, "approved_draft_ids": []}
            _replan(goal, now, reason, steps, keep_done=keep)
            # 승인 이후 재계획이면 이미 보낸 단계는 유지하고 추적 단계만 다시
            if keep:
                for s in goal["steps"]:
                    if s["kind"] in ("prepare_request", "await_approval") and goal["approval"].get(
                        "approved_draft_ids"
                    ):
                        s["status"] = "done"
                    if s["kind"] in ("track_refund", "verify_completion"):
                        s.update(_step(s["kind"]))
                    if s["kind"] == "prepare_follow_up" and goal.pop("follow_up_round", False):
                        s.update(_step(s["kind"]))  # 새 회차: 새 초안·새 승인
                    if s["kind"] == "prepare_follow_up" and goal.get("follow_up_exhausted"):
                        s.update(_step(s["kind"]))
                        s["status"] = "blocked"
                        s["error"] = LIMIT_NOTE

        ctx = {"model": model, "searcher": searcher}
        goal["status"] = "running"
        for step in goal["steps"]:
            if step["status"] in ("done", "skipped", "cancelled"):
                continue
            if step["status"] == "failed" and not goal.get("limits", {}).get("retry", True):
                goal["paused_from"] = "retrying"
                goal["status"] = "paused"
                goal["updated_at"] = _iso(now)
                _log(goal, now, "재시도를 허용하지 않아 멈췄어요")
                _save(store, goal, version)
                return goal
            if step["status"] == "failed" and step["attempts"] >= MAX_STEP_ATTEMPTS:
                if step["kind"] == "agent_review":
                    continue
                break
            if step["kind"] == "agent_review" and step["attempts"] >= 1:
                continue  # 하위 에이전트 검토는 계획 버전마다 한 번만 (모델 비용)
            denied = denied_permission(goal, step["kind"])
            if denied:
                step["status"] = "blocked"
                step["error"] = (
                    f"위임 범위에서 '{PERMISSION_LABEL[denied]}'을 꺼서 이 단계는 하지 않아요"
                )
                _log(goal, now, f"{step['title']}: {step['error']}", step=step["kind"])
                break
            step["attempts"] += 1
            step["started_at"] = step["started_at"] or _iso(now)
            step["error"] = None
            try:
                new = _exec_step(store, goal, step, obs, now, ctx)
            except Exception as e:
                new = "failed"
                step["error"] = (
                    f"도구 실행 실패({type(e).__name__}) — 다음 확인 때 한 번 더 시도해요"
                )
            step["status"] = new
            if new in ("done", "skipped"):
                step["finished_at"] = _iso(now)
                _log(
                    goal,
                    now,
                    f"{step['title']} 완료" if new == "done" else f"{step['title']} 건너뜀",
                    step=step["kind"],
                )
                continue
            if new == "failed" and step["kind"] == "agent_review":
                _log(goal, now, step["error"] or "검토 실패", step=step["kind"])
                continue
            if new in ("waiting_approval", "waiting_external", "blocked", "failed", "pending"):
                if new != "pending":
                    _log(goal, now, f"{step['title']}: {STATE_LABEL[new]}", step=step["kind"])
                break
        goal["status"] = _goal_status(goal)
        if goal["status"] == "completed":
            goal["completed_at"] = _iso(now)
            goal["next_check_on"] = None
            _log(goal, now, "전액 환불을 확인했어요. 이 일은 끝났어요")
        goal["last_observed"] = obs
        goal["last_signature"] = sig
        goal["updated_at"] = _iso(now)
        _save(store, goal, version)
        return goal


STATE_LABEL = {
    "waiting_approval": "승인을 기다려요",
    "waiting_external": "응답·입금을 기다려요",
    "blocked": "근거가 부족해 멈췄어요",
    "failed": "실패했어요",
    "pending": "아직이에요",
}


def set_paused(
    store, goal_id: str, paused: bool, *, now: datetime, expected_version: int | None = None
) -> dict:
    with store.lock:
        hit = get_goal(store, goal_id)
        if hit is None:
            raise GoalError("goal_not_found", "맡긴 일을 찾지 못했어요", 404)
        version, goal = hit
        if expected_version is not None and expected_version != version:
            raise GoalError("stale", "다른 곳에서 바뀌었어요")
        if goal["status"] in FINAL:
            raise GoalError("goal_finished", "이미 끝난 일이에요")
        if paused:
            goal["paused_from"] = goal["status"]
            goal["status"] = "paused"
            _log(goal, now, "잠시 멈췄어요. 다시 시작하기 전까지 아무것도 하지 않아요")
        else:
            if goal["status"] != "paused" and goal["status"] != "on_hold":
                return goal
            if restricted(goal, now):
                raise GoalError("restricted", "위임 범위와 종료일을 먼저 확인해 주세요")
            goal["status"] = goal.pop("paused_from", None) or "waiting_external"
            goal["resume_requested"] = True
            goal["last_signature"] = None  # 다시 관측해서 이어 가기
            _log(goal, now, "다시 이어서 챙겨요")
        goal["updated_at"] = _iso(now)
        _save(store, goal, version)
        return goal


def cancel(store, goal_id: str, *, now: datetime) -> dict:
    with store.lock:
        hit = get_goal(store, goal_id)
        if hit is None:
            raise GoalError("goal_not_found", "맡긴 일을 찾지 못했어요", 404)
        version, goal = hit
        if goal["status"] in FINAL:
            return goal
        goal["status"] = "cancelled"
        goal["next_check_on"] = None
        for s in goal["steps"]:
            if s["status"] not in ("done", "skipped"):
                s["status"] = "cancelled"
        _log(goal, now, "맡긴 일을 취소했어요. 더 이상 확인하거나 준비하지 않아요")
        goal["updated_at"] = _iso(now)
        _save(store, goal, version)
        return goal


def advance_all(
    store, *, as_of: datetime, model_factory: Callable[[], Any] | None = None, billing=None
) -> dict:
    """스케줄러 tick: 끝나지 않은 목표를 하루 한 번(trigger=날짜) 다시 관측."""
    from app.approval.store import KST

    day = as_of.astimezone(KST).date().isoformat()
    moved = 0
    failures = 0
    for g in list_goals(store):
        if g["status"] in FINAL or g["status"] == "paused":
            continue
        before = (g["status"], g["plan_version"])
        try:
            model = model_factory() if model_factory and not g["steps"] else None
            out = advance(
                store, g["goal_id"], now=as_of, trigger=f"tick:{day}", model=model, billing=billing
            )
        except Exception:
            # Leave the durable checkpoint untouched. Next tick retries the same daily key.
            failures += 1
            continue
        moved += int((out["status"], out["plan_version"]) != before)
    result = {"goals_changed": moved}
    if failures:
        result["goals_retry_pending"] = failures
    return result


def _next_action(goal: dict) -> dict | None:
    """지금 사용자가 해야 할 다음 행동(서버 계산). 사용자 행동이 필요 없으면 None.

    UI가 상태 이름으로 추측하지 않도록 kind·label·대상 id를 함께 돌려준다.
    - waiting_approval → approve_draft (요청서 검토·승인)
    - on_hold → resolve_blocker (막힌 단계의 error/need)
    - paused → resume (다시 이어 가기)
    """
    status = goal.get("status")
    case_id = (goal.get("case_ids") or [None])[-1]
    if status == "waiting_approval":
        approval = goal.get("approval") or {}
        approved = set(approval.get("approved_draft_ids") or [])
        waiting = [d for d in (approval.get("draft_ids") or []) if d not in approved]
        return {
            "kind": "approve_draft",
            "label": "요청서 검토하고 승인하기",
            "draft_id": waiting[0] if waiting else None,
            "case_id": case_id,
            "step_id": next(
                (s["step_id"] for s in goal["steps"] if s["status"] == "waiting_approval"), None
            ),
            "href": f"/cases/{case_id}" if case_id else None,
        }
    if status == "on_hold":
        step = next((s for s in goal["steps"] if s["status"] in ("blocked", "failed")), None)
        result = (step or {}).get("result") or {}
        label = (step or {}).get("error") or result.get("need") or "확인할 정보를 알려 주세요"
        return {
            "kind": "resolve_blocker",
            "label": str(label),
            "draft_id": None,
            "case_id": case_id,
            "step_id": (step or {}).get("step_id"),
            "href": f"/goals/{goal['goal_id']}",
        }
    if status == "paused":
        return {
            "kind": "resume",
            "label": "다시 이어 가기",
            "draft_id": None,
            "case_id": case_id,
            "step_id": None,
            "href": f"/goals/{goal['goal_id']}",
        }
    return None


def view(goal: dict, version: int | None = None) -> dict:
    """화면용: 내부 관측·trigger 기록은 빼고 보여 준다."""
    out = {
        k: v
        for k, v in goal.items()
        if k
        not in (
            "work_payment_id",
            "last_signature",
            "triggers_seen",
            "last_observed",
            "resume_requested",
            "paused_from",
        )
    }
    steps = goal["steps"]
    from .insights import report

    if goal.get("work_payment_id"):
        out["work_bound"] = True
    out["report"] = report(goal)
    out["policy"] = policy(goal)
    out["follow_ups_sent"] = goal.get("follow_ups", 0)
    current = next((s for s in steps if s["status"] not in ("done", "skipped", "cancelled")), None)
    out["progress"] = {
        "done": sum(s["status"] in ("done", "skipped") for s in steps),
        "total": len(steps),
        "current": current["kind"] if current else None,
        "current_title": current["title"] if current else None,
    }
    out["needs_approval"] = goal["status"] == "waiting_approval"
    out["needs_user_confirmation"] = goal["status"] in ("waiting_approval", "on_hold")
    out["next_action"] = _next_action(goal)
    if version is not None:
        out["version"] = version
    return out


def set_limits(store, goal_id, version, limits, now):
    with store.lock:
        hit = get_goal(store, goal_id)
        if not hit:
            raise GoalError("goal_not_found", "맡긴 일을 찾지 못했어요", 404)
        current, g = hit
        if current != version or g["status"] in FINAL:
            raise GoalError("stale", "최신 상태를 다시 확인해 주세요")
        g["limits"] = limits
        g["updated_at"] = _iso(now)
        off = [PERMISSION_LABEL[k] for k in PERMISSION_LABEL if limits.get(k) is False]
        _log(g, now, "위임 범위를 변경했어요" + (f" (끔: {', '.join(off)})" if off else ""))
        if not off and g["status"] == "on_hold":
            g["resume_requested"] = True  # 권한을 되돌리면 막혔던 단계부터 다시
            g["last_signature"] = None
        if restricted(g, now) and g["status"] != "paused":
            g["paused_from"] = g["status"]
            g["status"] = "paused"
            _log(g, now, "위임 범위에 따라 멈췄어요")
        _save(store, g, current)


# 답변 확인·후속 요청 정책 (사용자가 바꿀 수 있음, 1222 QA: 임시 7일 정책 명시·설정 가능)
LIMIT_NOTE = "후속 요청 상한에 도달했어요. 소비자원(1372)·카드사 분쟁 경로를 확인해 주세요"
DEFAULT_POLICY = {"reply_days": 7, "max_follow_ups": 3, "follow_up_gap_days": 7}


def policy(goal: dict) -> dict:
    return {**DEFAULT_POLICY, **(goal.get("policy") or {})}


def set_policy(store, goal_id: str, version: int, new: dict, now: datetime) -> dict:
    with store.lock:
        hit = get_goal(store, goal_id)
        if not hit:
            raise GoalError("goal_not_found", "맡긴 일을 찾지 못했어요", 404)
        current, g = hit
        if current != version or g["status"] in FINAL:
            raise GoalError("stale", "최신 상태를 다시 확인해 주세요")
        g["policy"] = {**policy(g), **new}
        check = g.get("reply_check")
        if check and not check.get("asked") and check.get("from"):
            base = date.fromisoformat(check["from"])
            check["on"] = (base + timedelta(days=g["policy"]["reply_days"])).isoformat()
            g["next_check_on"] = check["on"]
        g["updated_at"] = _iso(now)
        _log(
            g,
            now,
            f"확인 정책을 바꿨어요: 답변 확인 {g['policy']['reply_days']}일, "
            f"후속 요청 최대 {g['policy']['max_follow_ups']}회",
        )
        _save(store, g, current)
        return g


# 단계 → 필요한 위임 권한. 권한 하나를 끄면 그 권한이 필요한 단계만 멈추고 나머지는 계속한다
STEP_PERMISSION = {
    "confirm_contract": "read",
    "check_preferences": "read",
    "search_evidence": "search",
    "agent_review": "search",
    "prepare_request": "prepare",
    "prepare_follow_up": "prepare",
    "track_refund": "track",
    "verify_completion": "track",
}
PERMISSION_LABEL = {
    "read": "계약 조회",
    "search": "근거 검색",
    "prepare": "요청서 준비",
    "track": "추적",
}


def denied_permission(g, kind: str) -> str | None:
    """이 단계에 필요한 권한을 사용자가 껐으면 그 권한 이름."""
    need = STEP_PERMISSION.get(kind)
    limits = g.get("limits") or {}
    if need and limits.get(need, True) is False:
        return need
    return None


def restricted(g, now):
    """종료일이 지난 경우에만 목표 전체를 멈춘다 (권한별 차단은 단계 단위)."""
    from app.approval.store import KST

    limits = g.get("limits")
    if not limits:
        return False
    until = limits.get("until")
    return bool(until and now.astimezone(KST).date().isoformat() > until)
