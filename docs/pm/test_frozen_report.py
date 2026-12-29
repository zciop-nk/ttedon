import json
import unittest
from collections import Counter

from regression_gate import FROZEN, MANIFEST, gate


def report():
    ids = json.loads(MANIFEST.read_text(encoding="utf-8"))["required_case_ids"]
    rows = [{"case_id": key, "status": "pass"} for key in ids]
    return {"rows": rows, "counts": {"pass": len(rows)}, "manifest_sha256": FROZEN}


class FrozenReportTests(unittest.TestCase):
    def test_complete(self):
        self.assertEqual(gate(report(), report()), [])

    def test_invalid_reports(self):
        for change in ("duplicate", "replace", "skip", "counts", "hash"):
            with self.subTest(change=change):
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
                self.assertTrue(gate(baseline, now))
