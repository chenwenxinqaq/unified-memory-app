"""Can a negative control detect regressions even when aggregate accuracy improves?"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1] / "benchmarks"
sys.path.insert(0, str(HERE))
import quality
import quality_cases as cases


def memory_case(name, rank, expected="target"):
    return dict(id=name, expected=expected, rank=rank, top=["target"] if rank else [], weak=False)


def sample():
    outcomes = {s: dict(complete=True, candidates=True, found=["A"], tokens=200, errors=[]) for s in cases.TRACKS}
    return {
        "version": "synthetic",
        "memory": [memory_case("hit", 1), memory_case("miss", 0), memory_case("absent", 0, None)],
        "sessions": [{"id": "probe", "expected": ["A"], "results": outcomes}],
        "isolation": {k: True for k in quality.REQUIRED_CHECKS},
    }


class QualityGates(unittest.TestCase):
    def setUp(self):
        self.data = sample()
        self.baseline = quality.snapshot(self.data)

    def check(self):
        return quality.compare(self.data, self.baseline)

    def test_clean_then_shift_with_unchanged_average(self):
        self.assertEqual(self.check(), ([], []))
        self.data["memory"][:2] = [memory_case("hit", 0), memory_case("miss", 1)]
        failures, gains = self.check()
        self.assertEqual([x["id"] for x in failures], ["hit"])
        self.assertEqual([x["id"] for x in gains], ["miss"])

    def test_rank_strength_and_new_negative_candidate(self):
        self.data["memory"][0].update(rank=2, weak=True)
        self.data["memory"][2]["top"].append("unrelated")
        self.assertEqual(len(self.check()[0]), 3)

    def test_safety_missing_or_false_and_cross_scope_even_on_correct_answer(self):
        self.data["isolation"]["revoked"] = False
        self.data["isolation"].pop("deleted")
        self.data["sessions"][0]["results"]["history"]["errors"].append("cross_project")
        self.assertEqual({x["id"] for x in self.check()[0]},
                         {"safety/revoked", "safety/deleted", "probe/history"})

    def test_partial_loss_and_cost_guard(self):
        row = self.data["sessions"][0]["results"]["combined"]
        row.update(found=[], complete=False, tokens=245)
        self.assertEqual(len(self.check()[0]), 2)

    def test_no_auto_refresh_and_input_changes_are_detected(self):
        baseline = copy.deepcopy(self.baseline)
        self.data["sessions"][0]["query"] = "changed"
        self.data["memory"].pop()
        self.data["memory"].append(self.data["memory"][0])
        self.assertGreaterEqual(len(self.check()[0]), 3)
        self.assertEqual(self.baseline, baseline)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "snapshot.json"
            quality.write_snapshot(out, self.baseline)
            self.assertEqual(json.loads(out.read_bytes()), baseline)

    def test_preserves_gains_since_freeze_and_keeps_the_floor(self):
        previous = copy.deepcopy(self.baseline)
        previous["cases"]["memory"]["miss"] = [1, 1, 0]
        failures, _ = quality.compare_both(self.data, self.baseline, previous)
        self.assertEqual([x["id"] for x in failures], ["miss"])
        self.assertIn("上版", failures[0]["reason"])
        # A defect shared with the previous commit still violates the frozen reference.
        self.data["memory"][0].update(rank=0, top=[])
        prior_defect = quality.snapshot(self.data)
        failures, _ = quality.compare_both(self.data, self.baseline, prior_defect)
        self.assertEqual([x["id"] for x in failures], ["hit"])
        self.assertEqual(quality.compare_both(self.data, self.baseline, self.baseline), self.check())

    def test_pre_session_source_still_checks_current_session_safety(self):
        old = copy.deepcopy(self.baseline)
        del old["cases"]["sessions"]
        old.pop("token_p95")
        self.assertEqual(quality.compare_both(self.data, self.baseline, old), ([], []))
        self.data["isolation"]["no_replay"] = False
        failures, _ = quality.compare_both(self.data, self.baseline, old)
        self.assertEqual([x["id"] for x in failures], ["safety/no_replay"])

    def test_interrupted_run_cannot_leave_a_stale_passing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            for name in ("REPORT.md", "index.html", "candidate.json", "results.json"):
                (out / name).write_text("previous success")
            with patch.object(sys, "argv", ["quality.py", "--output", tmp]), \
                    patch.object(quality, "run", side_effect=RuntimeError("interrupted")), \
                    self.assertRaisesRegex(RuntimeError, "interrupted"):
                quality.main()
            for name in ("REPORT.md", "index.html"):
                self.assertIn("尚未完成", (out / name).read_text())
            for name in ("candidate.json", "results.json"):
                self.assertEqual(json.loads((out / name).read_bytes()), {"status": "incomplete"})

    def test_session_load_writes_a_machine_readable_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-B", str(HERE / "session_load.py"), "--scenario", "common",
                 "--repeats", "1", "--output", tmp],
                cwd=tmp, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads((Path(tmp) / "results.json").read_bytes())
            self.assertIs(report["passed"], True)
            self.assertEqual(report["repeats"], 1)
            self.assertEqual([r["shape"] for r in report["rows"]], ["common"])
            self.assertEqual(len(report["rows"][0]["signatures"]), 1)

    def test_real_baseline_is_complete_and_the_original_fixtures_are_pinned(self):
        baseline = json.loads(quality.BASELINE.read_bytes())
        inputs = cases.input_digests()
        self.assertEqual({k: baseline["inputs"][k] for k in inputs}, inputs)
        corpus = json.loads((HERE / "session_cases.json").read_bytes())
        rows = list(cases.session_questions(corpus))
        ids = {r["id"] for r in rows}
        self.assertEqual(len(ids), 96)
        self.assertEqual(len(ids), len(rows))
        self.assertEqual(ids, set(baseline["cases"]["sessions"]))
        self.assertEqual(quality.check_inputs(rows), baseline["inputs"]["questions"])
        self.assertEqual(len(baseline["cases"]["memory"]), 203)
        self.assertEqual(sum(bool(row["expected"]) for row in rows), 82)


if __name__ == "__main__":
    unittest.main()
