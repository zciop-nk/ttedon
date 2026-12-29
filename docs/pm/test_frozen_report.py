import json
from collections import Counter
from pathlib import Path

import pytest

from regression_gate import FROZEN, MANIFEST, gate


def report():
    ids = json.loads(Path(MANIFEST).read_text(encoding="utf-8"))["required_case_ids"]
    rows = [{"case_id": key, "status": "pass"} for key in ids]
    return {"rows": rows, "counts": {"pass": len(rows)}, "manifest_sha256": FROZEN}


def test_complete_report():
    assert not gate(report(), report())


@pytest.mark.parametrize("change", ["duplicate", "replace", "skip", "counts", "hash"])
def test_incomplete_report_cannot_pass(change):
    now = report()
    baseline = report()
    baseline["rows"][0]["status"] = "blocked"
    if change == "duplicate":
        now["rows"].append(now["rows"][0])
    elif change == "replace":
        now["rows"][0]["case_id"] = "different"
    elif change == "skip":
        now["rows"][0]["status"] = "not_run"
    elif change == "hash":
        now["manifest_sha256"] = "other"
    now["counts"] = Counter(row["status"] for row in now["rows"])
    if change == "counts":
        now["counts"]["pass"] -= 1
    assert gate(baseline, now)
