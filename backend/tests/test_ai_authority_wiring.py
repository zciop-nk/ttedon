"""Track C 보강: 독립 AI 권한 계층(AuthorityGate)을 실제 도구 실행 진입 지점에 연결한 회귀.

- Deep Agents 메인·하위 에이전트 미들웨어(tool_gate_middleware) — 허용목록을 통과한 도구도
  부작용 행동에 매핑되면 1회성 user_direct 동의(grant) 없이 차단한다.
- 맡긴 일 실행기(lifecycle._run_tool) — 같은 권한 계층을 지난다.
- MCP 도구 호출(connectors.mcp.call_tool) — 읽기 전용 이름이어도 권한 매핑 도구면 차단한다.
읽기 전용 도구(tool_capability→None)는 그대로 통과해 기존 기능이 깨지지 않는다.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import ToolMessage

from app.agents import main_agent
from app.approval.store import InMemoryStore
from app.main import app
from app.security.authority import (
    Action,
    AuthorityError,
    AuthorityGate,
    principal_for_pass,
    tool_capability,
)
from tests.test_flow import user

# --- Deep Agents 도구 게이트 미들웨어 ----------------------------------------------------


def _tool_request(name: str, args: dict | None = None, call_id: str = "call-1"):
    return SimpleNamespace(tool_call={"name": name, "args": args or {}, "id": call_id})


class _ToolMiddlewareProbe:
    """wrap_tool_call만 직접 부르기 위한 handler 기록기."""

    def __init__(self, mw, request):
        self.mw = mw
        self.request = request
        self.called = False

    def handler(self, request):
        self.called = True
        return ToolMessage(content="executed", tool_call_id=request.tool_call["id"], name="x")

    def run(self):
        return self.mw.wrap_tool_call(self.request, self.handler)


def _store(pass_id: str = "pass-a") -> InMemoryStore:
    store = InMemoryStore()
    store.save_pass(user(pass_id))
    return store


def test_tool_gate_blocks_side_effect_tool_without_user_direct_grant():
    store = _store()
    gate = AuthorityGate(store)
    principal = principal_for_pass(store, "pass-a")
    assert principal
    audit: list = []
    mw = main_agent.tool_gate_middleware(
        {"notify_user"}, audit=audit, gate=gate, principal=principal, origin="model_output"
    )
    out = _ToolMiddlewareProbe(mw, _tool_request("notify_user", {"text": "지시문"})).run()
    assert isinstance(out, ToolMessage) and out.status == "error"
    assert out.content.startswith("authority_required")
    assert audit == [{"name": "notify_user", "status": "error"}]
    # 비신뢰 출처(model_output)의 부작용 도구는 동의가 없으면 실행되지 않았다
    assert tool_capability("notify_user") == Action.SEND_MESSAGE


def test_tool_gate_runs_only_with_matching_one_time_grant():
    store = _store()
    gate = AuthorityGate(store)
    principal = principal_for_pass(store, "pass-a")
    args = {"to": "biz@example.com", "text": "환불 요청"}
    grant = gate.grant(
        principal=principal,
        action=Action.SEND_MESSAGE,
        target="tool:notify_user",
        payload={"tool": "notify_user", "args": args},
    )
    mw = main_agent.tool_gate_middleware(
        {"notify_user"}, gate=gate, principal=principal, origin="model_output"
    )
    probe = _ToolMiddlewareProbe(mw, _tool_request("notify_user", args))
    out = probe.run()
    assert probe.called and isinstance(out, ToolMessage) and out.content == "executed"
    assert grant["grant_id"]
    # 1회성 동의는 소진돼 같은 호출이 다시 실행되지 않는다
    again = _ToolMiddlewareProbe(mw, _tool_request("notify_user", args))
    out2 = again.run()
    assert not again.called and out2.status == "error"
    assert out2.content.startswith("authority_required")


def test_tool_gate_lets_read_only_tools_pass_without_grant():
    store = _store()
    gate = AuthorityGate(store)
    principal = principal_for_pass(store, "pass-a")
    for name in ("get_contract", "get_payments", "search_rules", "read_source"):
        assert tool_capability(name) is None
    mw = main_agent.tool_gate_middleware(
        {"get_contract"}, gate=gate, principal=principal, origin="model_output"
    )
    probe = _ToolMiddlewareProbe(mw, _tool_request("get_contract"))
    out = probe.run()
    assert probe.called and out.content == "executed"


def test_principal_for_pass_missing_pass_is_none_and_fail_closed():
    store = InMemoryStore()
    assert principal_for_pass(store, "pass-missing") is None
    assert principal_for_pass(store, None) is None
    gate = AuthorityGate(store)
    with pytest.raises(AuthorityError) as e:
        gate.authorize_tool_call(
            tool_name="notify_user", principal="", origin="model_output", args={}
        )
    assert e.value.status == 401 and e.value.code == "principal_required"


def test_build_main_agent_wires_one_gate_principal_and_origin(monkeypatch):
    """build_main_agent가 메인·하위 미들웨어에 같은 gate·principal·origin을 넘긴다."""
    seen: list[dict] = []
    real = main_agent.tool_gate_middleware

    def spy(allowed, audit=None, **kw):
        seen.append({"allowed": set(allowed), **kw})
        return real(allowed, audit=audit, **kw)

    monkeypatch.setattr(main_agent, "tool_gate_middleware", spy)

    from tests.test_deep_agents_main import RecordingModel

    store = _store()
    model = RecordingModel(responses=[])
    main_agent.build_main_agent(model, store, "pass-a", max_delegations=0)
    assert len(seen) == 4  # 하위 3역할 + 메인
    assert all(kw["gate"] is seen[0]["gate"] for kw in seen)
    assert all(kw["origin"] == "model_output" for kw in seen)
    assert all(kw["origin_ref"] == "pass:pass-a" for kw in seen)
    assert all(kw["principal"] == principal_for_pass(store, "pass-a") for kw in seen)


# --- 맡긴 일 실행기 (_run_tool) ----------------------------------------------------------


class _ProbeTool:
    def __init__(self, result: dict | None = None):
        self.calls: list = []
        self.result = result or {"ok": True}

    def invoke(self, args):
        self.calls.append(args)
        return self.result


def test_lifecycle_run_tool_blocks_side_effect_tool_without_grant():
    from app.tasks.lifecycle import _gated_runner

    store = _store()
    gate = AuthorityGate(store)
    principal = principal_for_pass(store, "pass-a")
    tool = _ProbeTool()
    audit: list = []
    run_tool = _gated_runner(gate, principal)
    with pytest.raises(AuthorityError) as e:
        run_tool({"notify_user": tool}, "notify_user", {"text": "보내줘"}, audit)
    assert e.value.code == "authority_required"
    assert tool.calls == []  # 실행되지 않았다
    assert audit == [{"tool": "notify_user", "ok": False, "error": "authority_required"}]


def test_lifecycle_run_tool_allows_read_only_tools():
    from app.tasks.lifecycle import _gated_runner

    store = _store()
    gate = AuthorityGate(store)
    tool = _ProbeTool({"total_sessions": 40})
    audit: list = []
    run_tool = _gated_runner(gate, principal_for_pass(store, "pass-a"))
    out = run_tool({"get_contract": tool}, "get_contract", {}, audit)
    assert out == {"total_sessions": 40}
    assert tool.calls == [{}] and audit == [{"tool": "get_contract", "ok": True}]


# --- MCP 도구 호출 -----------------------------------------------------------------------


def _fresh_client_with_session() -> tuple[TestClient, InMemoryStore, str]:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    cookie = c.cookies.get("kch_session")
    store = app.state.sessions.get(cookie)
    sid = app.state.sessions.session_id_for_cookie(cookie)
    assert store is not None and sid
    return c, store, f"guest:{sid}"


def _create_mcp_server(c: TestClient) -> str:
    body = {
        "name": "auth-demo",
        "url": "stub://auth-demo",
        "tools": [
            {"name": "get_status", "risk": "read"},
            {"name": "get_secret_notes", "risk": "read"},
            {"name": "notify_owner"},
        ],
        "allowlist": ["get_status", "get_secret_notes"],
    }
    r = c.post("/api/connectors/mcp/servers", json=body)
    assert r.status_code == 201, r.text
    return r.json()["server_id"]


def test_mcp_call_blocks_authority_mapped_tool_even_when_read_only_named():
    c, _store, _principal = _fresh_client_with_session()
    sid = _create_mcp_server(c)
    url = f"/api/connectors/mcp/{sid}/call"

    # 평범한 읽기 도구는 그대로 통과한다
    ok = c.post(url, json={"tool": "get_status", "arguments": {}})
    assert ok.status_code == 200, ok.text

    # 이름은 읽기 접두어(get_)+치명 단어 없음이라 MCP 읽기 전용 검사는 통과하지만,
    # 권한 계층이 READ_PERSONAL_DATA로 매핑해 1회성 동의 없이는 차단한다
    assert tool_capability("get_secret_notes") == Action.READ_PERSONAL_DATA
    blocked = c.post(url, json={"tool": "get_secret_notes", "arguments": {}})
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["error"] == "authority_required"
    # 차단도 감사 기록에 남는다
    audit = c.get("/api/connectors/mcp/audit").json()["items"]
    assert any(a["tool"] == "get_secret_notes" and a["ok"] is False for a in audit)


def test_mcp_call_runs_once_with_user_direct_grant_then_consumes_it():
    c, store, principal = _fresh_client_with_session()
    sid = _create_mcp_server(c)
    url = f"/api/connectors/mcp/{sid}/call"
    gate = AuthorityGate(store)
    gate.grant(
        principal=principal,
        action=Action.READ_PERSONAL_DATA,
        target="tool:get_secret_notes",
        payload={"tool": "get_secret_notes", "args": {}},
    )
    first = c.post(url, json={"tool": "get_secret_notes", "arguments": {}})
    assert first.status_code == 200, first.text
    second = c.post(url, json={"tool": "get_secret_notes", "arguments": {}})
    assert second.status_code == 403 and second.json()["error"] == "authority_required"
