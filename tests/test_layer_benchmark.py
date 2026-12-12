"""Verify layer coverage scoring and the isolated two-library benchmark."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
sys.path.insert(0, str(BENCHMARKS))
import layers


class LayerBenchmarkTests(unittest.TestCase):
    def test_coverage_counts_exact_refs_at_the_requested_limits(self):
        required = {"L0": "policy", "L1": "team:guide", "L2": "style", "L3": "now"}
        row = {
            "expected": required,
            "results": {"1": ["now"], "3": ["now", "policy", "guide"],
                        "5": ["now", "team:guide", "policy", "style", "earlier"]},
            "control": {"expected": ["check"], "results": ["check", "unrelated"]},
        }
        report = layers.summarize([row])
        self.assertEqual(report["hits"]["3"]["L1"], 0)
        self.assertEqual(report["hits"]["5"]["L1"], 1)
        self.assertEqual(report["complete@5"], 1)
        self.assertEqual(report["off_topic@5"], 1)
        row["results"]["5"][0] = "previous"
        self.assertEqual(layers.summarize([row])["complete@5"], 0)

    def test_all_rankers_exercise_real_mount_and_filters(self):
        with tempfile.TemporaryDirectory() as temp:
            report = json.loads(subprocess.check_output(
                [sys.executable, "-B", str(BENCHMARKS / "layers.py"), "--strict"],
                cwd=temp, timeout=60))
        self.assertEqual(report["failures"], [])
        self.assertEqual(set(report["rankers"]), {"legacy", "hybrid", "bm25f"})
        default = report["rankers"]["legacy"]
        for k, layer in (("3", "L0"), ("3", "L1"), ("5", "L2")):
            self.assertEqual(default["hits"][k][layer], default["questions"])
        self.assertEqual(default["project@1"], default["questions"])
        self.assertEqual(default["complete@5"], default["questions"])
        self.assertEqual(default["off_topic@5"], 0)
        for result in report["rankers"].values():
            rows = result["rows"]
            self.assertEqual(result["questions"], 4)
            self.assertEqual(sum(row["expected"]["L1"].startswith("team:") for row in rows), 2)
            for row in rows:
                self.assertIn("other_env", row["checks"])
                self.assertTrue(all(row["checks"].values()))
                self.assertEqual(set(row["results"]), {"1", "3", "5"})
                self.assertTrue(set(row["expected"].values()).isdisjoint(row["control"]["expected"]))


if __name__ == "__main__":
    unittest.main()
