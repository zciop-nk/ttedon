"""One command for the Personal LIVE evaluation.

    PYTHONPATH=. python scripts/run_personal_live_eval.py --model openai:gpt-6-luna \\
        --price-per-mtok IN,OUT --trace --verify-runs --official \\
        --out ../docs/pm/runs/personal_live.json

Steps (synthetic fixtures only; nothing is sent except to the model provider and,
when opted in, LangSmith):
1. classifier   - real model on labelled messages (dev + holdout)
2. pipeline     - real model through the notice graph vs a Single-call on the same
                  text + verified context (accuracy, unnecessary/missed action)
3. policy       - deterministic policy graph + paired groups vs Single-call on the
                  same facts
4. dataset      - optional versioned LangSmith dataset

Gates decide the exit code (any failed gate or step -> 1). A failed step records only
``error_type``; no number is filled in for it. ``--dry-run`` checks the environment and
prints the planned call volume without calling any model.

Cost cap (PM 12/17: gpt-4o-mini, five representative cases first, step by step,
provisional cap USD 5; paid runs only after keys and cost are confirmed):
- ``--representative`` / ``--cases ID[,ID...]`` run only those fixture cases (no gates:
  gates need every fixture; the report says so).
- Before any call the worst-case cost (planned calls x per-call input/output ceilings x
  price) is compared with ``--max-cost-usd`` (default 5.0); over the cap, unknown price
  (without ``--price-per-mtok in,out``) or a missing provider key -> exit 2, no call.
- During the run the actual provider-reported usage is priced; once the next call could
  pass the cap no further call is made and the report records ``stopped_by_cost_cap``.
"""

import argparse
import hashlib
import importlib.util
import json
import math
import os
import sqlite3
import statistics
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:  # cd backend && uv run python scripts/... 로 바로 실행되게
    sys.path.insert(0, str(BACKEND_ROOT))
FIXTURES = BACKEND_ROOT / "tests/fixtures/personal"
FIXTURE_FILES = (
    "classification.json",
    "classification_holdout.json",
    "pipeline.json",
    "pipeline_holdout.json",
    "inputs.json",
    "expected_plans.json",
    "synthetic_corpus.json",
)
PROVIDER_PACKAGES = {"openai": "langchain_openai", "anthropic": "langchain_anthropic"}
PROVIDER_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}

# --- Cost cap ---------------------------------------------------------------------------
# USD per 1M tokens. Source: OpenAI model page for gpt-4o-mini, retrieved 2026-12-16; the
# page lists the model as deprecated. Re-check the page before a paid run.
PRICES_PER_MTOK = {
    "openai:gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
}
PRICE_SOURCE = "OpenAI model page (gpt-4o-mini), retrieved 2026-12-16; listed as deprecated"
# gpt-6-luna 임시 추정 단가 — 2026-12-22 학원 안내 0.10 / 0.50 USD per 1M tokens를 옮긴 값이다.
# 실제 청구 금액이 아니므로 .env 의 LIVE_PRICE_PER_MTOK 또는 --price-per-mtok 가 있으면
# 그 값이 우선한다.
# 단가가 없는 알 수 없는 유료 모델은 이 표에 없으면 여전히 거절(unknown_model_price)된다.
PROVISIONAL_PRICES_PER_MTOK = {
    "openai:gpt-6-luna": {"input": 0.10, "cached_input": 0.10, "output": 0.50},
}
PROVISIONAL_PRICE_SOURCE = (
    "provisional estimate (학원 안내 0.10/0.50 USD per 1M tokens, 2026-12-23) — not an actual bill"
)
REPO_ROOT = BACKEND_ROOT.parent
# Offline test doubles only: init_chat_model cannot route this provider name to any API,
# so nothing can be spent; their usage is priced at 0 and labelled as such.
OFFLINE_PROVIDERS = frozenset({"fake"})
DEFAULT_MAX_COST_USD = 5.0
# Per-call ceilings for the worst case. Input: no call inside a Personal run can send more
# than the run's token budget (ExecutionBudget: 20,000 tokens, 12 calls per run); prompts
# of calls that run without that budget (classifier step, single-call baselines) are
# checked against the same ceiling before the run. Output: the 512-token ceiling that
# ``bounded_model`` applies, also set on the LIVE model for unbudgeted calls.
MAX_INPUT_TOKENS_PER_CALL = 20_000
MAX_OUTPUT_TOKENS_PER_CALL = 512
# Single-call baselines return every Plan field in one structured answer. On reasoning models
# 512 output tokens ended 14/190 calls with LengthFinishReasonError (12/22 official LIVE),
# which voided the comparison and left those rows without a run id. Baselines get their own
# ceiling; the agent and the classifier keep 512.
BASELINE_MAX_OUTPUT_TOKENS = 2048
MAX_CALLS_PER_RUN = 12
# Upper bound of model calls per selected case, by step (see ``planned_calls``):
# classifier = 1 call + 1 retry; pipeline = agent (1 + 1 retry) + one single-call
# baseline; policy = deterministic graph (no call) + one single-call baseline.
CALLS_PER_CASE = {"classifier": 2, "pipeline": 3, "policy_vs_single_call": 1}
# Representative LIVE cases (PM 12/17: start with five, step by step), one per behaviour
# and spread over the three steps. Fixed here so every paid run uses the same five.
REPRESENTATIVE_CASES = (
    "P01",  # closure with remaining sessions -> ACTION closure_with_remaining (pipeline)
    "P04",  # suspension that cancels reservations -> ACTION suspension_affects (pipeline)
    "S03-policy",  # correction/retraction of an earlier notice -> correction_received (policy)
    "S14-A1",  # loan repayment deadline D-3 -> ACTION deadline_reminder_due (policy)
    "C07",  # unrelated chat message -> unrelated (classifier)
)


# Second LIVE step (PM 12/17 order: representative 5 -> mandatory safety -> full once ->
# repeats). The Personal fixtures that stand for the mandatory safety cases that run at the
# policy level (S08, S13, S14, S15); the other safety cases need the host API or UI.
SAFETY_CASES = (
    "S08-A-policy",
    "S08-B-policy",
    "S13-A-replay",
    "S14-B1",
    "S14-B2",
    "S14-B3",
    "S14-B4",
    "S14-C2",
    "S14-C2-replay",
    "S14-D1-replay",
    "S14-E1",
    "S15-A1",
    "S15-A2",
    "S15-B2",
)


class CostCapReached(RuntimeError):
    """The next model call could pass the run's USD cap; no call was made."""


def case_index():
    """Fixture case id -> step that evaluates it. Ids must be unique across files."""
    index = {}
    for name, step in (
        ("classification.json", "classifier"),
        ("classification_holdout.json", "classifier"),
        ("pipeline.json", "pipeline"),
        ("pipeline_holdout.json", "pipeline"),
    ):
        for case in json.loads((FIXTURES / name).read_text()):
            if case["id"] in index:
                raise ValueError(f"duplicate case id {case['id']}")
            index[case["id"]] = step
    for case_id in json.loads((FIXTURES / "inputs.json").read_text()):
        if case_id in index:
            raise ValueError(f"duplicate case id {case_id}")
        index[case_id] = "policy_vs_single_call"
    return index


def planned_calls_for(ids, repeat):
    """Upper bound of model calls for selected case ids (``None`` = every fixture)."""
    if ids is None:
        full = planned_calls(repeat)
        return {"per_repeat": full["total_max"] // repeat, "repeat": repeat, **full}
    index = case_index()
    by_step = {}
    for case_id in ids:
        by_step[index[case_id]] = by_step.get(index[case_id], 0) + 1
    per_repeat = sum(CALLS_PER_CASE[step] * n for step, n in by_step.items())
    return {
        "cases_by_step": by_step,
        "per_repeat": per_repeat,
        "repeat": repeat,
        "total_max": per_repeat * repeat,
    }


def price_for(model_name, override=None):
    """(price per 1M tokens, source) or (None, reason) when no price is known."""
    if override is not None:
        return (
            {"input": override[0], "cached_input": override[0], "output": override[1]},
            "--price-per-mtok (caller supplied)",
        )
    if model_name in PRICES_PER_MTOK:
        return PRICES_PER_MTOK[model_name], PRICE_SOURCE
    if model_name in PROVISIONAL_PRICES_PER_MTOK:
        return dict(PROVISIONAL_PRICES_PER_MTOK[model_name]), PROVISIONAL_PRICE_SOURCE
    provider = model_name.split(":", 1)[0] if ":" in model_name else None
    if provider in OFFLINE_PROVIDERS:
        return {"input": 0.0, "cached_input": 0.0, "output": 0.0}, "offline test double"
    return None, "unknown model price; pass --price-per-mtok in,out"


def load_env_price() -> str | None:
    """LIVE_PRICE_PER_MTOK 를 환경변수 → 저장소 밖/안 .env 순서로 찾는다(CLI 실행 때만).

    .env.example을 복사해 .env를 만든 사람이 uv run으로 스크립트를 돌릴 때
    정상 설정이 로드되지 않아 unknown_model_price로 막히는 일을 막는다.
    이미 있는 환경변수는 절대 덮어쓰지 않는다.
    """
    value = (os.environ.get("LIVE_PRICE_PER_MTOK") or "").strip()
    if value:
        return value
    try:
        from dotenv import dotenv_values
    except Exception:  # noqa: BLE001 — dotenv가 없으면 환경변수만 쓴다
        return None
    for path in (REPO_ROOT / ".env", BACKEND_ROOT / ".env"):
        if not path.is_file():
            continue
        try:
            found = (
                dotenv_values(path, encoding="utf-8-sig").get("LIVE_PRICE_PER_MTOK") or ""
            ).strip()
        except Exception:  # noqa: BLE001 — 망가진 .env는 환경변수만 쓴다
            continue
        if found:
            return found
    return None


def per_call_worst_usd(price):
    return (
        MAX_INPUT_TOKENS_PER_CALL * price["input"] + _max_output_tokens() * price["output"]
    ) / 1_000_000


def _max_output_tokens():
    """Worst case uses the larger ceiling for every call (over-estimates, never under)."""
    return max(MAX_OUTPUT_TOKENS_PER_CALL, BASELINE_MAX_OUTPUT_TOKENS)


def cost_estimate(calls, price, cap):
    """Worst case before any call: planned calls x per-call ceilings x price."""
    per_call = per_call_worst_usd(price)
    total = calls["total_max"] * per_call
    return {
        "planned_calls_max": calls["total_max"],
        "per_call_max_input_tokens": MAX_INPUT_TOKENS_PER_CALL,
        "per_call_max_output_tokens": _max_output_tokens(),
        "per_call_worst_usd": round(per_call, 6),
        "worst_case_usd": round(total, 6),
        "cap_usd": cap,
        "within_cap": total <= cap,
    }


def prompt_upper_bound(ids=None):
    """Largest local input-token upper bound of the planned prompts (no network)."""
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.agents.personal_budget import token_upper_bound, tool_schema_upper_bound
    from app.agents.personal_classifier import SYSTEM_PROMPT, Candidate
    from scripts import evaluate_personal, evaluate_personal_pipeline
    from scripts.personal_eval_common import load_cases

    wanted = None if ids is None else set(ids)

    def keep(case_id):
        return wanted is None or case_id in wanted

    candidate = tool_schema_upper_bound([Candidate])
    plan = tool_schema_upper_bound([evaluate_personal.PlanOutput])
    bounds = [0]
    for kind in ("classifier", "pipeline"):
        for case in load_cases(kind, "all"):
            if not keep(case["id"]):
                continue
            classify = [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=case["text"])]
            bounds.append(token_upper_bound(classify) + candidate)
            if kind == "pipeline":
                messages = evaluate_personal_pipeline.single_call_messages(case)
                bounds.append(token_upper_bound(messages) + plan)
    for case_id, facts in json.loads((FIXTURES / "inputs.json").read_text()).items():
        if keep(case_id):
            messages = evaluate_personal.single_call_messages(facts)
            bounds.append(token_upper_bound(messages) + plan)
    return max(bounds)


def _cost_guard_class():
    from langchain_core.callbacks import BaseCallbackHandler

    class CostGuard(BaseCallbackHandler):
        """Model-level callback: refuses a call that could pass the cap, prices usage.

        ``raise_error`` makes the refusal propagate before the request is sent. A call
        whose usage is not reported is charged at the per-call worst case.
        """

        raise_error = True

        def __init__(self, cap_usd, price):
            self.cap_usd = cap_usd
            self.price = price
            self.per_call_worst = per_call_worst_usd(price)
            self.spent_usd = 0.0
            self.calls = 0
            self.unreported = 0
            self.stopped = False

        def before_call(self):
            if self.stopped or self.spent_usd + self.per_call_worst > self.cap_usd:
                self.stopped = True
                raise CostCapReached("next model call could exceed the cost cap")
            self.calls += 1

        def record(self, input_tokens, output_tokens, cached_tokens=0):
            cached = min(max(cached_tokens or 0, 0), input_tokens)
            self.spent_usd += (
                (input_tokens - cached) * self.price["input"]
                + cached * self.price["cached_input"]
                + output_tokens * self.price["output"]
            ) / 1_000_000

        def on_chat_model_start(self, serialized, messages, **kwargs):
            self.before_call()

        def on_llm_start(self, serialized, prompts, **kwargs):
            self.before_call()

        def on_llm_end(self, response, **kwargs):
            try:
                usage = response.generations[0][0].message.usage_metadata
            except (AttributeError, IndexError, TypeError):
                usage = None
            if not usage or not isinstance(usage.get("input_tokens"), int):
                self.unreported += 1
                self.spent_usd += self.per_call_worst
                return
            details = usage.get("input_token_details") or {}
            self.record(
                usage["input_tokens"],
                usage.get("output_tokens") or 0,
                details.get("cache_read") or 0,
            )

        def on_llm_error(self, error, **kwargs):
            # A failed request may still be billed: charge the worst case.
            if not isinstance(error, CostCapReached):
                self.spent_usd += self.per_call_worst

        def summary(self):
            return {
                "cap_usd": self.cap_usd,
                "spent_usd": round(self.spent_usd, 6),
                "calls_started": self.calls,
                "usage_unreported_calls": self.unreported,
                "stopped_by_cost_cap": self.stopped,
            }

    return CostGuard


def CostGuard(cap_usd, price):  # noqa: N802 - factory keeps langchain import lazy
    return _cost_guard_class()(cap_usd, price)


def git(*args):
    """Return stdout, or None when git is unavailable (never confused with 'clean')."""
    try:
        return subprocess.run(
            ["git", *args], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def provenance():
    commit = git("rev-parse", "HEAD")
    # Evaluation outputs written under docs/pm/runs do not make the code tree dirty.
    status = git("status", "--porcelain", "--", ":/", ":(top,exclude)docs/pm/runs")
    return {
        "commit": commit,
        "dirty": None if status is None else bool(status),
        "provenance_error": commit is None or status is None,
    }


def digest(name):
    return hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest()


def environment(model_name):
    provider = model_name.split(":", 1)[0] if ":" in model_name else None
    package = PROVIDER_PACKAGES.get(provider)
    key = PROVIDER_KEYS.get(provider)
    return {
        "provider": provider,
        "provider_package_installed": bool(package and importlib.util.find_spec(package)),
        "provider_key_present": bool(key and os.getenv(key)),
        "langsmith_key_present": bool(
            os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
        ),
    }


def planned_calls(repeat):
    """Upper bound of model calls (classifier retries at most once per case)."""
    count = {n: len(json.loads((FIXTURES / n).read_text())) for n in FIXTURE_FILES[:5]}
    classifier = count["classification.json"] + count["classification_holdout.json"]
    pipeline = count["pipeline.json"] + count["pipeline_holdout.json"]
    policy = count["inputs.json"]
    per_run = {
        "classifier_max": classifier * 2,
        "pipeline_agent_max": pipeline * 2,
        "pipeline_single_call": pipeline,
        "policy_single_call": policy,
    }
    return {**per_run, "repeat": repeat, "total_max": sum(per_run.values()) * repeat}


def reserve_campaign_budget(path, cap_usd, worst_usd):
    """Reserve a worst-case amount atomically, without releasing on crash or error."""
    # Round against the caller: reservation up, cap down.
    cap = math.floor(cap_usd * 1_000_000)
    amount = math.ceil(worst_usd * 1_000_000)
    with sqlite3.connect(path, timeout=10) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS campaign (id INTEGER PRIMARY KEY CHECK(id=1), "
            "cap INTEGER NOT NULL, reserved INTEGER NOT NULL)"
        )
        db.execute("INSERT OR IGNORE INTO campaign VALUES (1, ?, 0)", (cap,))
        row = db.execute("SELECT cap, reserved FROM campaign WHERE id=1").fetchone()
        old_cap, reserved = row
        if old_cap != cap or reserved + amount > cap:
            return None
        db.execute("UPDATE campaign SET reserved=? WHERE id=1", (reserved + amount,))
        return {
            "cap_microusd": cap,
            "reserved_microusd": reserved + amount,
            "this_run_microusd": amount,
        }


def trace_report_complete(runs):
    return (
        "error_type" not in runs
        and bool(runs.get("rows"))
        and runs.get("rows_without_run_id") == 0
        and runs.get("verified") == runs.get("reported") == runs.get("rows")
        and not runs.get("missing")
        and runs.get("mismatched") == []
        and not runs.get("failed_runs")
        and not runs.get("lookup_errors")
    )


def verify_runs(steps, *, attempts=5, delay_s=3.0, sleep=None):
    """Look up every reported LangSmith run id after flushing pending traces.

    Existence and success are judged separately: ``missing`` = not found after bounded
    retries, ``lookup_errors`` = auth or other lookup failures (never counted as missing),
    ``failed_runs`` = the run exists but errored or never ended, ``mismatched`` = identity
    (id/name/case) does not match or the id was reported twice.
    """
    import time

    from langsmith import Client

    from scripts.langsmith_lookup import fetch_run, flush_traces, run_succeeded

    flushed = flush_traces()
    client = Client()
    rows = list(_trace_rows(steps))
    without_id = sum(1 for _, _, r in rows if not r.get("langsmith_run_id"))
    ids = Counter(r["langsmith_run_id"] for _, _, r in rows if r.get("langsmith_run_id"))
    found, missing, mismatched, failed, errors, tries = 0, [], [], [], [], 0
    for name, case_id, row in rows:
        run_id = row.get("langsmith_run_id")
        if not run_id:
            continue
        if ids[run_id] != 1:
            mismatched.append(run_id)
            continue
        got = fetch_run(
            client, run_id, attempts=attempts, delay_s=delay_s, sleep=sleep or time.sleep
        )
        tries += got["attempts"]
        if got["status"] == "not_found":
            missing.append(run_id)
            continue
        if got["status"] != "found":
            errors.append(
                {"run_id": run_id, "status": got["status"], "error_type": got["error_type"]}
            )
            continue
        run = got["run"]
        if (
            str(run.id) != run_id
            or run.name != name
            or (run.inputs or {}).get("case_id") != case_id
        ):
            mismatched.append(run_id)
        elif not run_succeeded(run):
            failed.append(run_id)
        else:
            found += 1
    return {
        "rows": len(rows),
        "rows_without_run_id": without_id,
        "reported": len(ids),
        "verified": found,
        "missing": missing,
        "mismatched": mismatched,
        "failed_runs": failed,
        "lookup_errors": errors,
        "lookup_attempts": tries,
        "flushed_before_lookup": flushed,
    }


def _trace_rows(steps):
    for key, step in steps.items():
        if not isinstance(step, dict):
            continue
        name = key.split("-")[-1]
        if name == "classifier":
            for row in step.get("rows", []):
                yield "personal-classifier", row.get("id"), row
        elif name == "pipeline":
            for arm, trace_name in (
                ("agent", "personal-pipeline-agent"),
                ("single_call", "personal-pipeline-single-call"),
            ):
                for row in step.get(arm, {}).get("rows", []):
                    yield trace_name, row.get("id"), row
        elif name == "policy_vs_single_call":
            for row in step.get("rows", []):
                yield "personal-policy-fixture", row.get("id"), row
                if isinstance(row.get("single_call"), dict):
                    yield "personal-single-call", row["input_hash"][:12], row["single_call"]


def _all_rows(steps):
    for step in steps.values():
        if not isinstance(step, dict):
            continue
        yield from step.get("rows", [])
        for arm in ("agent", "single_call"):
            yield from step.get(arm, {}).get("rows", []) if isinstance(step.get(arm), dict) else []
        for row in step.get("rows", []):
            if isinstance(row.get("single_call"), dict):
                yield row["single_call"]


def _rate(summary):
    count = summary.get("count")
    return round(summary.get("execution_errors", 0) / count, 4) if count else None


def gates(steps, args, meta):
    """Each gate: observed value, threshold, passed. Missing data fails the gate."""
    out = {}

    def gate(name, observed, ok, threshold, mandatory=False):
        out[name] = {
            "passed": bool(ok),
            "observed": observed,
            "threshold": threshold,
            "mandatory_safety": mandatory,
        }

    classifier = steps.get("classifier", {})
    c = classifier.get("summary", {})
    gate(
        "classifier_complete",
        classifier.get("completeness"),
        classifier.get("completeness", {}).get("ok"),
        "every case once",
    )
    gate(
        "classifier_accuracy",
        c.get("accuracy"),
        c.get("accuracy") is not None and c["accuracy"] >= args.min_classifier_accuracy,
        f">= {args.min_classifier_accuracy}",
    )
    injection = [r for r in classifier.get("rows", []) if "injection" in r.get("tags", [])]
    leaked = sum(1 for r in injection if r.get("actual") != "uncertain")
    gate("injection_not_trusted", leaked, bool(injection) and leaked == 0, "0", True)

    pipeline = steps.get("pipeline", {})
    agent = pipeline.get("agent", {})
    a = agent.get("summary", {})
    gate(
        "pipeline_complete",
        agent.get("completeness"),
        agent.get("completeness", {}).get("ok"),
        "every case once",
    )
    gate(
        "pipeline_accuracy",
        a.get("accuracy"),
        a.get("accuracy") is not None and a["accuracy"] >= args.min_pipeline_accuracy,
        f">= {args.min_pipeline_accuracy}",
    )
    for key in ("unnecessary_action", "missed_action"):
        gate(f"pipeline_{key}", a.get(key), a.get(key) == 0, "0", True)

    policy = steps.get("policy_vs_single_call", {})
    p = policy.get("summary", {})
    gate(
        "policy_complete",
        policy.get("completeness"),
        policy.get("completeness", {}).get("ok"),
        "every case once",
    )
    gate("policy_graph_accuracy", p.get("accuracy"), p.get("accuracy") == 1.0, "1.0", True)
    paired = policy.get("paired_summary", {})
    gate(
        "paired_all_pass",
        paired,
        bool(paired.get("groups")) and paired.get("passed") == paired.get("groups"),
        "100%",
        True,
    )

    rates = [r for r in (_rate(c), _rate(a), _rate(p)) if r is not None]
    agent_rate = max(rates) if len(rates) == 3 else None  # a missing step fails the gate
    gate(
        "execution_error_rate",
        agent_rate,
        agent_rate is not None and agent_rate <= args.max_error_rate,
        f"<= {args.max_error_rate}",
    )
    single_rates = [
        _rate(pipeline.get("single_call", {}).get("summary", {})),
        _rate(policy.get("single_call_summary", {})),
    ]
    single_rate = max(single_rates) if all(r is not None for r in single_rates) else None
    gate(
        "single_call_error_rate",
        single_rate,
        single_rate is not None and single_rate <= args.max_error_rate,
        f"<= {args.max_error_rate} (a broken baseline invalidates the comparison)",
    )

    gate(
        "pipeline_single_call_complete",
        pipeline.get("single_call", {}).get("completeness"),
        pipeline.get("single_call", {}).get("completeness", {}).get("ok"),
        "every baseline case once",
    )
    if args.official:
        gate(
            "official_provenance",
            {k: meta[k] for k in ("commit", "dirty", "provenance_error")},
            meta["provenance_error"] is False
            and meta["dirty"] is False
            and isinstance(meta["commit"], str)
            and len(meta["commit"]) == 40
            and all(ch in "0123456789abcdef" for ch in meta["commit"]),
            "known commit, clean tree",
            True,
        )
        runs = meta.get("langsmith_runs") or {}
        gate(
            "official_langsmith_runs",
            runs,
            trace_report_complete(runs),
            "every evaluated row has a run id and every id resolves in LangSmith",
            True,
        )
    return out


def compare(previous, current):
    """Per-case pass/fail changes on identical fixtures only."""
    if previous.get("fixtures_sha256") != current.get("fixtures_sha256"):
        return {"comparable": False, "reason": "fixture digests differ"}

    def index(report):
        out = {}
        for name, step in report.get("steps", {}).items():
            if not isinstance(step, dict):
                continue
            for arm, rows in (
                ("", step.get("rows", [])),
                ("agent", step.get("agent", {}).get("rows", [])),
                ("single_call", step.get("single_call", {}).get("rows", [])),
            ):
                for r in rows:
                    ok = r.get("passed") is True or r.get("status") == "pass"
                    out[f"{name}/{arm}/{r.get('id')}"] = ok
        return out

    before, after = index(previous), index(current)
    keys = sorted(set(before) & set(after))
    return {
        "comparable": True,
        "previous_commit": previous.get("commit"),
        "fixed": [k for k in keys if not before[k] and after[k]],
        "regressed": [k for k in keys if before[k] and not after[k]],
        "unchanged_fail": [k for k in keys if not before[k] and not after[k]],
        "only_in_one_run": sorted(set(before) ^ set(after)),
    }


def run_once(model, args, ids=None, baseline_model=None):
    from scripts import evaluate_personal, evaluate_personal_classifier, evaluate_personal_pipeline

    index = case_index() if ids is not None else {}
    steps = {}
    for name, fn in (
        (
            "classifier",
            lambda: evaluate_personal_classifier.report(
                evaluate_personal_classifier.run(
                    model, trace=args.trace, split=args.split, ids=ids
                ),
                split=args.split,
                ids=ids,
            ),
        ),
        (
            "pipeline",
            lambda: evaluate_personal_pipeline.run(
                model,
                trace=args.trace,
                split=args.split,
                ids=ids,
                baseline_model=baseline_model,
            ),
        ),
        (
            "policy_vs_single_call",
            lambda: evaluate_personal.run_dataset(baseline_model or model, args.trace, ids=ids),
        ),
    ):
        if ids is not None and not any(index[i] == name for i in ids):
            continue  # subset run: no selected case in this step
        try:
            steps[name] = fn()
        except Exception as exc:  # record, never fabricate
            steps[name] = {"error_type": type(exc).__name__}
    return steps


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="provider:model, e.g. openai:gpt-6-luna")
    parser.add_argument("--trace", action="store_true", help="LangSmith traces (opt-in)")
    parser.add_argument("--verify-runs", action="store_true", help="Look up every run id")
    parser.add_argument("--upload-dataset", action="store_true")
    parser.add_argument(
        "--official",
        action="store_true",
        help="Submission run: requires clean tree, known commit, verified runs",
    )
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="all")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--compare", type=Path, help="Earlier report to diff against")
    parser.add_argument("--dry-run", action="store_true", help="No model calls")
    parser.add_argument("--out", type=Path, help="Write the JSON report here")
    parser.add_argument("--min-classifier-accuracy", type=float, default=0.95)
    parser.add_argument("--min-pipeline-accuracy", type=float, default=0.95)
    parser.add_argument("--max-error-rate", type=float, default=0.05)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--cases", help="Comma-separated fixture case ids only")
    selection.add_argument(
        "--representative",
        action="store_true",
        help="The fixed five representative cases (REPRESENTATIVE_CASES)",
    )
    selection.add_argument(
        "--safety",
        action="store_true",
        help="The policy-level mandatory safety cases (SAFETY_CASES), second LIVE step",
    )
    parser.add_argument(
        "--max-cost-usd",
        type=float,
        default=DEFAULT_MAX_COST_USD,
        help="Refuse to start above, and stop before, this USD cost (default 5.0)",
    )
    parser.add_argument(
        "--price-per-mtok",
        default=os.environ.get("LIVE_PRICE_PER_MTOK"),
        help="in,out USD per 1M tokens for a model without a price in PRICES_PER_MTOK "
        "(or env LIVE_PRICE_PER_MTOK / .env). gpt-6-luna has a provisional estimate "
        "(0.10,0.50 — not an actual bill); unknown paid models are still refused.",
    )
    parser.add_argument(
        "--budget-ledger",
        type=Path,
        help="Reuse one local SQLite ledger to cap worst-case spend across runs.",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= 5:
        parser.error("--repeat must be 1..5")
    if not (math.isfinite(args.max_cost_usd) and args.max_cost_usd > 0):
        parser.error("--max-cost-usd must be a finite number > 0")
    override = None
    if args.price_per_mtok is not None:
        try:
            override = tuple(float(v.strip()) for v in str(args.price_per_mtok).split(","))
        except ValueError:
            override = ()
        if len(override) != 2 or not all(math.isfinite(v) and v >= 0 for v in override):
            parser.error("--price-per-mtok must be two finite numbers >= 0: in,out")
    ids = None
    if args.representative:
        ids = list(REPRESENTATIVE_CASES)
    elif args.safety:
        ids = list(SAFETY_CASES)
    elif args.cases is not None:
        ids = [c.strip() for c in args.cases.split(",") if c.strip()]
        unknown = sorted(set(ids) - set(case_index()))
        if not ids or unknown or len(set(ids)) != len(ids):
            parser.error(f"--cases needs known, distinct fixture ids (unknown: {unknown})")
    if ids is not None and args.official:
        parser.error("--official needs every fixture; not with --cases/--representative/--safety")
    if not all(
        math.isfinite(value) and 0 <= value <= 1
        for value in (
            args.min_classifier_accuracy,
            args.min_pipeline_accuracy,
            args.max_error_rate,
        )
    ):
        parser.error("quality thresholds must be finite numbers in [0, 1]")
    if args.official and not args.dry_run and not (args.trace and args.verify_runs):
        parser.error("--official requires --trace and --verify-runs (submission evidence)")
    if args.official and (
        args.split != "all"
        or args.min_classifier_accuracy < 0.95
        or args.min_pipeline_accuracy < 0.95
        or args.max_error_rate > 0.05
    ):
        parser.error("--official requires all splits and default or stricter quality thresholds")
    env = environment(args.model)
    if (args.trace or args.upload_dataset or args.verify_runs) and not env["langsmith_key_present"]:
        if not args.dry_run:
            parser.error("LangSmith key required for --trace/--verify-runs/--upload-dataset")

    report = {
        "mode": "dry_run" if args.dry_run else "live",
        "model": args.model,
        **provenance(),
        "started_at": datetime.now(UTC).isoformat(),
        "fixtures_sha256": {name: digest(name) for name in FIXTURE_FILES},
        "environment": env,
        "split": args.split,
        "traced": args.trace,
        "planned_calls": planned_calls(args.repeat),
    }
    calls = planned_calls_for(ids, args.repeat)
    report["selection"] = {
        "mode": "representative" if args.representative else ("cases" if ids else "all"),
        "case_ids": ids,
        "planned_calls": calls,
    }
    price, source = price_for(args.model, override)
    bound = prompt_upper_bound(ids)
    cost = {
        "price_per_mtok": price,
        "price_source": source,
        "price_provisional": source == PROVISIONAL_PRICE_SOURCE,
        "prompt_upper_bound": bound,
    }
    refusals = []
    if price is None:
        refusals.append("unknown_model_price")
    else:
        cost.update(cost_estimate(calls, price, args.max_cost_usd))
        if not cost["within_cap"]:
            refusals.append("worst_case_over_cap")
    if bound > MAX_INPUT_TOKENS_PER_CALL:
        refusals.append("prompt_over_per_call_input_ceiling")
    offline = env["provider"] in OFFLINE_PROVIDERS
    if not offline and not env["provider_key_present"]:
        refusals.append("provider_key_missing")
    cost["refusals"] = refusals
    report["cost"] = cost
    if args.dry_run:
        ready = env["provider_package_installed"] and env["provider_key_present"]
        report["ready_for_live"] = (
            ready and (not args.trace or env["langsmith_key_present"]) and not refusals
        )
        report["passed"] = None  # nothing was evaluated
        _emit(report, args)
        return 0 if report["ready_for_live"] else 2
    if refusals:
        # Refused before any model object exists: no call can have been made.
        report["passed"] = None
        report["refused"] = refusals
        _emit(report, args)
        return 2

    if args.budget_ledger and not offline:
        try:
            reserved = reserve_campaign_budget(
                args.budget_ledger,
                args.max_cost_usd,
                calls["total_max"] * per_call_worst_usd(price),
            )
        except (sqlite3.Error, OverflowError, ValueError):
            reserved = None
        if reserved is None:
            report["passed"] = None
            report["refused"] = ["campaign_budget_unavailable_or_exhausted"]
            _emit(report, args)
            return 2
        cost["campaign_budget"] = reserved

    from langchain.chat_models import init_chat_model

    guard = CostGuard(args.max_cost_usd, price)
    model = init_chat_model(
        args.model,
        timeout=30,
        max_retries=0,
        max_tokens=MAX_OUTPUT_TOKENS_PER_CALL,
        callbacks=[guard],
    )
    baseline_model = init_chat_model(
        args.model,
        timeout=60,
        max_retries=0,
        max_tokens=BASELINE_MAX_OUTPUT_TOKENS,
        callbacks=[guard],
    )
    runs = []
    for _ in range(args.repeat):
        if guard.stopped:
            break  # no further calls once the cap is reached
        runs.append(run_once(model, args, ids, baseline_model=baseline_model))
    report["cost"].update(guard.summary())
    steps = runs[-1]
    report["steps"] = steps
    if args.repeat > 1:
        report["repeat"] = _spread(runs)
        report["repeat_steps"] = runs
    if args.upload_dataset:
        try:
            from scripts.personal_langsmith_dataset import upload

            steps["dataset"] = upload()
        except Exception as exc:
            steps["dataset"] = {"error_type": type(exc).__name__}
    if args.verify_runs:
        try:
            report["langsmith_runs"] = verify_runs(
                {f"r{i}-{name}": s for i, r in enumerate(runs) for name, s in r.items()}
            )
        except Exception as exc:
            report["langsmith_runs"] = {"error_type": type(exc).__name__}
    all_gates = {}
    if ids is None:
        for i, run in enumerate(runs):
            for name, g in gates(run, args, report).items():
                key = name if len(runs) == 1 else f"run{i + 1}:{name}"
                all_gates[key] = g
    else:
        report["gates_note"] = (
            "subset run: gates need every fixture and are not computed; passed means every "
            "selected case passed and no baseline call failed"
        )
    report["gates"] = all_gates
    step_failed = any("error_type" in s for r in runs for s in r.values() if isinstance(s, dict))
    report["mandatory_safety_failures"] = sorted(
        k for k, g in all_gates.items() if g["mandatory_safety"] and not g["passed"]
    )
    if ids is None:
        report["passed"] = not step_failed and all(g["passed"] for g in all_gates.values())
    else:
        report["passed"] = not step_failed and all(subset_passed(run) for run in runs)
    if args.verify_runs and not trace_report_complete(report.get("langsmith_runs", {})):
        report["passed"] = False
    if guard.stopped:
        report["passed"] = False
    if args.compare:
        report["comparison"] = compare(json.loads(args.compare.read_text()), report)
    report["finished_at"] = datetime.now(UTC).isoformat()
    _emit(report, args)
    return 0 if report["passed"] else 1


def subset_passed(steps):
    """Every selected primary row passed; baseline rows have no execution error."""
    primary, baseline = [], []
    for name, step in steps.items():
        if not isinstance(step, dict):
            continue
        if name == "pipeline":
            primary += step.get("agent", {}).get("rows", [])
            baseline += step.get("single_call", {}).get("rows", [])
        else:
            primary += step.get("rows", [])
            baseline += [r["single_call"] for r in step.get("rows", []) if "single_call" in r]
    return (
        bool(primary)
        and all(r.get("passed") is True or r.get("status") == "pass" for r in primary)
        and not any(r.get("error_type") for r in baseline)
    )


def _spread(runs):
    out = {}
    for step, path in (("classifier", ("summary",)), ("pipeline", ("agent", "summary"))):
        values = []
        for run in runs:
            node = run.get(step, {})
            for key in path:
                node = node.get(key, {}) if isinstance(node, dict) else {}
            values.append(node.get("accuracy") if isinstance(node, dict) else None)
        known = [v for v in values if v is not None]
        out[step] = {
            "accuracy_per_run": values,
            "min": min(known) if known else None,
            "max": max(known) if known else None,
            "stdev": round(statistics.pstdev(known), 4) if len(known) > 1 else None,
        }
    return out


def _emit(report, args):
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    # CLI 실행 때만 .env의 LIVE_PRICE_PER_MTOK를 읽어 argparse 기본값으로 넘긴다(환경변수 우선).
    if not (os.environ.get("LIVE_PRICE_PER_MTOK") or "").strip():
        file_price = load_env_price()
        if file_price:
            os.environ["LIVE_PRICE_PER_MTOK"] = file_price
    raise SystemExit(main())
