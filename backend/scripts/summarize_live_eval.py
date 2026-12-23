"""LIVE 평가 결과 JSON 묶음에서 응답시간·토큰·비용을 모아 표로 보여 준다(네트워크 호출 0).

    cd backend
    uv run python scripts/summarize_live_eval.py --dir ../docs/pm/runs/live-v2

- personal-*.json : run_personal_live_eval.py 결과(비용·호출·행별 토큰·elapsed_ms·LangSmith 확인)
- goal-*.json     : run_goal_live.py 결과(서비스 사용량 llm_calls·llm_tokens, LangSmith run)
- ocr-*.json      : ocr_vision_probe.py 결과(지원 여부 — 호출 안 한 것을 supported로 적지 않음)
- rag_compare_*.json : eval/results/<날짜>/rag_compare_*.json(임베딩 토큰·추정 비용·지연)
- stub-pack-*.json : 93개 팩(비용 0)의 counts만 요약

금액은 각 실행이 기록한 **추정치**이며 실제 청구서가 아니다.
숫자가 없는 항목은 비워 두고 지어내지 않는다.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[index], 1)


def summarize_personal(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cost = data.get("cost") or {}
    latency: list[float] = []
    input_tokens = output_tokens = total_tokens = tool_calls = 0
    for step in (data.get("steps") or {}).values():
        for row in step.get("rows") or []:
            if not isinstance(row, dict):
                continue
            if isinstance(row.get("elapsed_ms"), (int, float)):
                latency.append(float(row["elapsed_ms"]))
            input_tokens += int(row.get("input_tokens") or 0)
            output_tokens += int(row.get("output_tokens") or 0)
            total_tokens += int(row.get("total_tokens") or 0)
            tool_calls += int(row.get("tool_calls") or 0)
    runs = data.get("langsmith_runs") or {}
    return {
        "file": path.name,
        "mode": data.get("mode"),
        "model": data.get("model"),
        "passed": data.get("passed"),
        "planned_calls_max": cost.get("planned_calls_max"),
        "calls_started": cost.get("calls_started"),
        "spent_usd": cost.get("spent_usd"),
        "worst_case_usd": cost.get("worst_case_usd"),
        "price_per_mtok": cost.get("price_per_mtok"),
        "price_source": cost.get("price_source"),
        "price_provisional": cost.get("price_provisional"),
        "stopped_by_cost_cap": cost.get("stopped_by_cost_cap"),
        "rows": len(latency),
        "input_tokens": input_tokens or None,
        "output_tokens": output_tokens or None,
        "total_tokens": total_tokens or None,
        "tool_calls": tool_calls or None,
        "latency_ms_avg": round(statistics.mean(latency), 1) if latency else None,
        "latency_ms_p95": _p95(latency),
        "latency_ms_max": round(max(latency), 1) if latency else None,
        "langsmith_verified": runs.get("verified"),
        "langsmith_missing": runs.get("missing"),
    }


def summarize_goal(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    usage = ((data.get("service_usage") or {}).get("used")) or {}
    runs = data.get("langsmith_runs") or []
    return {
        "file": path.name,
        "model": data.get("model"),
        "verified": data.get("verified"),
        "llm_calls": usage.get("llm_calls"),
        "llm_tokens": usage.get("llm_tokens"),
        "langsmith_runs": len(runs),
        "note": "goal 집계에는 토큰 입력/출력 구분이 없어 비용은 토큰 수로만 표시",
    }


def summarize_ocr(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "file": path.name,
        "model": data.get("model"),
        "status": data.get("status"),
        "live_call": data.get("live_call"),
        "verified": data.get("verified"),
        "reason": data.get("reason"),
    }


def summarize_rag(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    configs = {}
    for name, row in (data.get("configs") or {}).items():
        if row.get("status") != "measured":
            configs[name] = {"status": row.get("status"), "reason": row.get("reason")}
            continue
        configs[name] = {
            "status": "measured",
            "hit@3": row.get("hit@3"),
            "mrr@5": row.get("mrr@5"),
            "latency_ms_p50": row.get("latency_ms_p50"),
            "latency_ms_p95": row.get("latency_ms_p95"),
            "embedding_tokens_total": row.get("embedding_tokens_total"),
            "estimated_cost_usd": row.get("estimated_cost_usd"),
        }
    return {
        "file": path.name,
        "tag": data.get("tag"),
        "split": data.get("split"),
        "n_questions": data.get("n_questions"),
        "configs": configs,
    }


SUMMARY_ROOT = Path(__file__).resolve().parents[2]
if str(SUMMARY_ROOT / "backend") not in sys.path:  # cd backend && uv run python scripts/... 지원
    sys.path.insert(0, str(SUMMARY_ROOT / "backend"))


def summarize_stub(path: Path, manifest: Path | None = None) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {
        "file": path.name,
        "scope": data.get("scope"),
        "full_acceptance": (data.get("full_acceptance") or {}).get("status"),
        "counts": data.get("counts"),
    }
    manifest = manifest or SUMMARY_ROOT / "docs" / "pm" / "expected_cases_v1_4.json"
    if manifest.is_file():
        ids = json.loads(manifest.read_text(encoding="utf-8")).get("required_safety_ids") or []
        statuses = {row.get("case_id"): row.get("status") for row in data.get("rows") or []}
        out["safety_required"] = len(ids)
        out["safety_counts"] = {
            status: sum(1 for i in ids if statuses.get(i) == status)
            for status in ("pass", "fail", "blocked", "execution_error", "missing")
        }
        out["safety_note"] = "stub/policy 수준 집계 — 서비스 안전 게이트 통과를 뜻하지 않는다"
    return out


def build(dir_path: Path, rag_glob: list[Path] | None = None) -> dict[str, Any]:
    prefixes = {
        "personal": ("personal-*.json", summarize_personal),
        "goal": ("goal-*.json", summarize_goal),
        "ocr": ("ocr-*.json", summarize_ocr),
        "stub_pack": ("stub-pack-*.json", summarize_stub),
    }
    out: dict[str, Any] = {
        "dir": str(dir_path),
        "personal": [],
        "goal": [],
        "ocr": [],
        "stub_pack": [],
        "rag": [],
    }
    for key, (pattern, fn) in prefixes.items():
        for path in sorted(dir_path.glob(pattern)):
            try:
                out[key].append(fn(path))
            except (OSError, ValueError) as e:  # noqa: PERF203 - 손상된 결과는 건너뛰고 기록
                out[key].append({"file": path.name, "error": f"{type(e).__name__}: {e}"})
    for path in rag_glob or []:
        if path.is_file():
            try:
                out["rag"].append(summarize_rag(path))
            except (OSError, ValueError) as e:  # noqa: PERF203
                out["rag"].append({"file": path.name, "error": f"{type(e).__name__}: {e}"})
    return out


def to_text(summary: dict[str, Any]) -> str:
    lines = [f"# LIVE 평가 요약 ({summary['dir']})", ""]
    if summary["personal"]:
        lines.append(
            "| 보고서 | 통과 | 시작 호출 | 비용 USD(추정) | 최대 상한 USD | 행 | "
            "토큰(입/출/합) | 지연 p95 ms | LangSmith 확인/누락 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for row in summary["personal"]:
            if "error" in row:
                lines.append(f"| {row['file']} | 오류: {row['error']} |" + " — |" * 7)
                continue
            lines.append(
                f"| {row['file']} | {row['passed']} | {row['calls_started']} | "
                f"{row['spent_usd']} | {row['worst_case_usd']} | {row['rows']} | "
                f"{row['input_tokens']}/{row['output_tokens']}/{row['total_tokens']} | "
                f"{row['latency_ms_p95']} | "
                f"{row['langsmith_verified']}/{row['langsmith_missing']} |"
            )
        lines.append("")
    if summary["goal"]:
        lines.append("## Deep Agents (run_goal_live)")
        for row in summary["goal"]:
            lines.append(
                f"- {row.get('file')}: verified={row.get('verified')} "
                f"llm_calls={row.get('llm_calls')} llm_tokens={row.get('llm_tokens')} "
                f"langsmith_runs={row.get('langsmith_runs')}"
            )
        lines.append("")
    if summary["ocr"]:
        lines.append("## Vision OCR probe")
        for row in summary["ocr"]:
            lines.append(
                f"- {row.get('file')}: status={row.get('status')} live_call={row.get('live_call')} "
                f"verified={row.get('verified')} ({row.get('reason')})"
            )
        lines.append("")
    if summary["rag"]:
        lines.append("## RAG 비교")
        for rag in summary["rag"]:
            lines.append(
                f"- {rag.get('file')} (split={rag.get('split')}, 질문={rag.get('n_questions')})"
            )
            for name, row in (rag.get("configs") or {}).items():
                if row.get("status") != "measured":
                    lines.append(f"  - {name}: {row.get('status')} ({row.get('reason')})")
                else:
                    lines.append(
                        f"  - {name}: Hit@3={row.get('hit@3')} p95={row.get('latency_ms_p95')}ms "
                        f"embedding_tokens={row.get('embedding_tokens_total')} "
                        f"cost_usd={row.get('estimated_cost_usd')}"
                    )
        lines.append("")
    if summary["stub_pack"]:
        lines.append("## 93개 팩(비용 0)")
        for row in summary["stub_pack"]:
            lines.append(
                f"- {row.get('file')}: scope={row.get('scope')} full={row.get('full_acceptance')} "
                f"counts={row.get('counts')} safety({row.get('safety_required')})="
                f"{row.get('safety_counts')} — {row.get('safety_note', '')}"
            )
        lines.append("")
    if not any(summary[k] for k in ("personal", "goal", "ocr", "rag", "stub_pack")):
        lines.append("결과 파일이 없다. 먼저 해당 단계를 실행해 주세요.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="LIVE 평가 결과 요약 (네트워크 없음)")
    ap.add_argument("--dir", type=Path, required=True, help="결과 JSON 폴더")
    ap.add_argument(
        "--rag-dir", type=Path, default=None, help="rag_compare 결과가 든 eval/results/<날짜>"
    )
    ap.add_argument("--out", type=Path, default=None, help="요약 JSON 저장 경로")
    args = ap.parse_args(argv)
    rag_glob: list[Path] = []
    if args.rag_dir and args.rag_dir.is_dir():
        rag_glob = sorted(args.rag_dir.glob("rag_compare_live-v2-*.json"))
    summary = build(args.dir, rag_glob)
    text = to_text(summary)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps({"summary": summary, "text": text}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
