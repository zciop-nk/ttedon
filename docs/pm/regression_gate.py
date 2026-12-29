"""CI regression gate for the 93-case stub evaluation (does not change any expectation).

Fails when: the frozen manifest hash changed, any case errored, or a case that passed in
the committed baseline no longer passes. New passes are reported, never required.

    cd backend && uv run python ../docs/pm/stub_pack_runner.py --backend . --production-approval > /tmp/now.json
    uv run python ../docs/pm/regression_gate.py ../eval/results/2026-12-22/runner-adapters/stub-production-approval.json /tmp/now.json
"""
from collections import Counter
import hashlib
import json
import sys
from pathlib import Path

FROZEN = "968692cabe8c5bbb81a07e77024773c0c20106d9597c259007ab02ba70e2a9a5"
MANIFEST = Path(__file__).parent / "expected_cases_v1_4.json"


REV1 = MANIFEST.with_name("expected_cases_v1_5_rev1.json")
REV1_HASH = "2ee02d933aeb6fa88661c0826b9b8b85701d3ddb41748770c9ff6145d3f00654"


def gate(baseline: dict, now: dict, *, rev1: bool = False) -> list[str]:
    path, expected = (REV1, REV1_HASH) if rev1 else (MANIFEST, FROZEN)
    problems = []
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        problems.append(f"manifest hash changed: {digest}")
    status_now = {r["case_id"]: r["status"] for r in now["rows"]}
    if len(status_now) != 93:
        problems.append(f"expected 93 rows, got {len(status_now)}")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    required = set(manifest["required_case_ids"])
    if len(now["rows"]) != len(status_now):
        problems.append("duplicate case IDs")
    if set(status_now) != required:
        problems.append("case IDs differ from frozen manifest")
    if now.get("manifest_sha256") != expected:
        problems.append("report does not match frozen manifest")
    actual = Counter(r["status"] for r in now["rows"])
    if actual != Counter(now.get("counts", {})):
        problems.append("reported counts differ from observed rows")
    for r in now["rows"]:
        if r["status"] not in {"pass", "fail", "blocked", "execution_error"}:
            problems.append(f"{r['case_id']}: incomplete or unknown status")
        if r["status"] == "execution_error":
            problems.append(f"{r['case_id']}: execution_error")
    for r in baseline["rows"]:
        if r["status"] == "pass" and status_now.get(r["case_id"]) != "pass":
            problems.append(f"{r['case_id']}: pass -> {status_now.get(r['case_id'])}")
    return problems


def main(argv: list[str]) -> int:
    baseline, now = (json.loads(Path(p).read_text()) for p in argv[1:3])
    rev1 = argv[3:] == ["--rev1"]
    path = REV1 if rev1 else MANIFEST
    problems = gate(baseline, now, rev1=rev1)
    gained = sorted(r["case_id"] for r in now["rows"] if r["status"] == "pass"
                    and {b["case_id"]: b["status"] for b in baseline["rows"]}.get(r["case_id"]) != "pass")
    safety = set(json.loads(path.read_text(encoding="utf-8"))["required_safety_ids"])
    rows = now["rows"]
    print(json.dumps({"counts": now["counts"],
                      "safety_counts": Counter(r["status"] for r in rows if r["case_id"] in safety),
                      "safety_unresolved": [r["case_id"] for r in rows
                                            if r["case_id"] in safety and r["status"] != "pass"],
                      "unresolved": {r["case_id"]: [r["status"], *r.get("mismatches", [])]
                                     for r in rows if r["status"] != "pass"}, "regressions": problems, "new_passes": gained},
                     ensure_ascii=False, indent=1))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
