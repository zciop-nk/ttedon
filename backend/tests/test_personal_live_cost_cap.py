"""LIVE cost cap and representative selection (PM 12/17). Fakes only: no key, no network."""

import json
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.personal_budget import ExecutionBudget
from scripts import run_personal_live_eval as live

KEYS = ("OPENAI_API_KEY", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")


@pytest.fixture
def no_keys(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def no_model(monkeypatch):
    import langchain.chat_models

    def forbidden(*args, **kwargs):
        raise AssertionError("a model must not be created")

    monkeypatch.setattr(langchain.chat_models, "init_chat_model", forbidden)


def run(argv, capsys):
    code = live.main(argv)
    return code, json.loads(capsys.readouterr().out)


def test_ceilings_match_the_run_budget():
    budget = ExecutionBudget()
    assert live.MAX_INPUT_TOKENS_PER_CALL == budget.max_tokens == 20_000
    assert live.MAX_CALLS_PER_RUN == budget.max_calls == 12


def test_representative_selection_is_five_known_cases_over_every_step():
    index = live.case_index()
    ids = live.REPRESENTATIVE_CASES
    assert len(ids) == len(set(ids)) == 5 and all(i in index for i in ids)
    assert {index[i] for i in ids} == {"classifier", "pipeline", "policy_vs_single_call"}


def test_per_case_calls_agree_with_full_planned_calls():
    index = live.case_index()
    per_case = sum(live.CALLS_PER_CASE[step] for step in index.values())
    assert per_case == live.planned_calls(1)["total_max"]
    assert live.planned_calls_for(list(index), 2)["total_max"] == live.planned_calls(2)["total_max"]


def test_estimate_math_for_gpt_4o_mini():
    price = live.PRICES_PER_MTOK["openai:gpt-4o-mini"]
    assert price == {"input": 0.15, "cached_input": 0.075, "output": 0.60}
    calls = live.planned_calls_for(list(live.REPRESENTATIVE_CASES), 3)
    assert calls["per_repeat"] == 2 * 3 + 2 * 1 + 1 * 2 and calls["total_max"] == 30
    estimate = live.cost_estimate(calls, price, 5.0)
    # 출력 한도는 큰 쪽(비교 기준선 2048)으로 모든 호출을 계산한다 (과대 추정, 과소 없음).
    per_call = (20_000 * 0.15 + 2048 * 0.60) / 1_000_000
    assert estimate["per_call_worst_usd"] == round(per_call, 6)
    assert estimate["worst_case_usd"] == round(30 * per_call, 6) == 0.126864
    assert estimate["within_cap"] is True
    assert live.cost_estimate(calls, price, 0.05)["within_cap"] is False


def test_dry_run_prints_estimate_cases_and_cap(no_keys, no_model, capsys):
    argv = ["--model", "openai:gpt-4o-mini", "--representative", "--repeat", "3", "--dry-run"]
    code, report = run(argv, capsys)
    assert code == 2 and report["ready_for_live"] is False and report["passed"] is None
    assert report["selection"]["case_ids"] == list(live.REPRESENTATIVE_CASES)
    assert report["selection"]["planned_calls"]["total_max"] == 30
    assert report["cost"]["cap_usd"] == 5.0 and report["cost"]["worst_case_usd"] == 0.126864
    assert report["cost"]["refusals"] == ["provider_key_missing"]
    assert "steps" not in report


def test_live_refuses_over_cap_without_any_call(monkeypatch, no_model, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder-not-used")
    # One repeat: 10 planned calls x 0.003307 = 0.03307 USD worst case.
    argv = ["--model", "openai:gpt-4o-mini", "--representative", "--max-cost-usd", "0.03"]
    code, report = run(argv, capsys)
    assert code == 2 and report["refused"] == ["worst_case_over_cap"]
    assert "steps" not in report


def test_unknown_price_refused_unless_given(monkeypatch, no_model, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder-not-used")
    code, report = run(["--model", "openai:gpt-4.1-mini", "--cases", "C07"], capsys)
    assert code == 2 and report["refused"] == ["unknown_model_price"]
    argv = ["--model", "openai:gpt-4.1-mini", "--cases", "C07", "--price-per-mtok", "0.4,1.6"]
    code, report = run([*argv, "--dry-run"], capsys)
    assert report["cost"]["refusals"] == [] and report["cost"]["within_cap"] is True
    assert report["cost"]["price_source"].startswith("--price-per-mtok")


def test_live_refuses_without_provider_key(no_keys, no_model, capsys):
    code, report = run(["--model", "openai:gpt-4o-mini", "--representative"], capsys)
    assert code == 2 and report["refused"] == ["provider_key_missing"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--cases", "NOPE"],
        ["--cases", "C07,C07"],
        ["--cases", ""],
        ["--cases", "C07", "--representative"],
        ["--representative", "--official", "--trace", "--verify-runs"],
        ["--max-cost-usd", "0"],
        ["--max-cost-usd", "nan"],
        ["--price-per-mtok", "1"],
        ["--price-per-mtok", "a,b"],
        ["--price-per-mtok", "-1,1"],
    ],
)
def test_invalid_selection_or_cost_flags_rejected(argv, no_model):
    with pytest.raises(SystemExit) as exc:
        live.main(["--model", "openai:gpt-4o-mini", "--dry-run", *argv])
    assert exc.value.code == 2


class OverrunningFake(BaseChatModel):
    """A chat model double whose provider reports far more usage than the ceilings."""

    tool_name: str = ""
    max_tokens: int | None = None
    timeout: float | None = None
    max_retries: int | None = None
    usage: dict = {"input_tokens": 200_000, "output_tokens": 100, "total_tokens": 200_100}
    sent: Any = None  # shared recorder (not copied by validation)

    @property
    def _llm_type(self):
        return "overrunning-fake"

    def bind_tools(self, tools, **kwargs):
        from langchain_core.utils.function_calling import convert_to_openai_tool

        name = convert_to_openai_tool(tools[0])["function"]["name"]
        return self.model_copy(update={"tool_name": name})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.sent.append(len(messages))
        call = {
            "name": self.tool_name,
            "args": {"category": "unrelated", "rationale": "r", "evidence_excerpt": ""},
            "id": f"call-{len(self.sent)}",
        }
        message = AIMessage(content="", tool_calls=[call], usage_metadata=dict(self.usage))
        return ChatResult(generations=[ChatGeneration(message=message)])


def test_run_stops_before_the_call_that_could_pass_the_cap(tmp_path, monkeypatch, no_keys):
    import langchain.chat_models

    sent = []
    created = []

    def factory(*args, **kwargs):
        created.append(kwargs)
        return OverrunningFake(callbacks=kwargs["callbacks"], sent=sent)

    monkeypatch.setattr(langchain.chat_models, "init_chat_model", factory)
    out = tmp_path / "capped.json"
    code = live.main(
        [
            "--model",
            "fake:model",
            "--cases",
            "C01,C02,C03,C04",
            "--price-per-mtok",
            "0.15,0.6",
            "--max-cost-usd",
            "0.05",
            "--out",
            str(out),
        ]
    )
    report = json.loads(out.read_text())
    # 에이전트·분류기 모델은 512, 단일 호출 비교 기준선 모델만 2048.
    assert [c["max_tokens"] for c in created] == [
        live.MAX_OUTPUT_TOKENS_PER_CALL,
        live.BASELINE_MAX_OUTPUT_TOKENS,
    ]
    # Estimate 8 x 0.004229 fits the cap; actual usage of 0.03 per call does not.
    assert report["cost"]["within_cap"] is True
    assert report["cost"]["stopped_by_cost_cap"] is True
    assert len(sent) == report["cost"]["calls_started"] == 2
    # The overrun of a call already in flight is priced as reported; only later calls stop.
    assert report["cost"]["spent_usd"] == round(2 * (200_000 * 0.15 + 100 * 0.6) / 1e6, 6)
    rows = report["steps"]["classifier"]["rows"]
    assert [r.get("error_type") for r in rows] == [None, None, "CostCapReached", "CostCapReached"]
    assert code == 1 and report["passed"] is False and report["gates"] == {}


def test_weak_double_full_run_still_uses_gates(tmp_path, monkeypatch, no_keys):
    """The cap does not change full runs on the offline double (existing contract)."""
    import langchain.chat_models
    from test_personal_checklist import ScriptedModel, candidate

    model = ScriptedModel(candidate(category="unrelated", excerpt="공지"))
    monkeypatch.setattr(langchain.chat_models, "init_chat_model", lambda *a, **k: model)
    out = tmp_path / "full.json"
    live.main(["--model", "fake:model", "--out", str(out)])
    report = json.loads(out.read_text())
    assert report["selection"]["mode"] == "all" and report["gates"]
    assert report["cost"]["price_source"] == "offline test double"
    assert report["cost"]["stopped_by_cost_cap"] is False


def test_safety_selection_uses_known_policy_level_cases():
    from scripts.run_personal_live_eval import SAFETY_CASES, case_index

    index = case_index()
    assert len(SAFETY_CASES) == len(set(SAFETY_CASES)) == 14
    assert set(SAFETY_CASES) <= set(index)


def test_campaign_budget_refuses_over_cap_across_process_invocations(tmp_path):
    ledger = tmp_path / "campaign.sqlite"
    assert live.reserve_campaign_budget(ledger, 0.05, 0.03307)["reserved_microusd"] >= 33070
    assert live.reserve_campaign_budget(ledger, 0.05, 0.03307) is None
    assert live.reserve_campaign_budget(ledger, 0.06, 0.001) is None


def test_duplicate_trace_id_is_not_looked_up(monkeypatch):
    import langsmith

    class Client:
        def read_run(self, _):
            raise AssertionError("must reject duplicated evidence before fetching")

    monkeypatch.setattr(langsmith, "Client", Client)
    rows = [{"id": "C01", "langsmith_run_id": "same"}] * 2
    result = live.verify_runs({"classifier": {"rows": rows}})
    assert result["verified"] == 0 and result["reported"] == 1
    assert result["mismatched"] == ["same", "same"]
    assert not live.trace_report_complete(result)


def test_gpt_6_luna_uses_provisional_price_not_unknown(no_keys, no_model, capsys):
    code, report = run(["--model", "openai:gpt-6-luna", "--representative", "--dry-run"], capsys)
    assert code == 2  # 키가 없어서 준비 완료는 아니다
    assert "unknown_model_price" not in report["cost"]["refusals"]
    assert report["cost"]["price_provisional"] is True
    assert report["cost"]["price_per_mtok"] == {
        "input": 0.10,
        "cached_input": 0.10,
        "output": 0.50,
    }
    assert report["cost"]["worst_case_usd"] == 0.03024


def test_env_price_override_wins_and_parses_spaces(no_keys, no_model, capsys, monkeypatch):
    monkeypatch.setenv("LIVE_PRICE_PER_MTOK", " 0.10 , 0.50 ")
    _code, report = run(["--model", "openai:gpt-6-luna", "--representative", "--dry-run"], capsys)
    assert report["cost"]["price_provisional"] is False
    assert report["cost"]["price_source"].startswith("--price-per-mtok")
    assert report["cost"]["price_per_mtok"]["output"] == 0.5
