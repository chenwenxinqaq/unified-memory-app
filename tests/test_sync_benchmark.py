"""Check benchmark isolation, real sync outcomes and the JSON report contract."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CODE = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, "-B", str(CODE / "benchmarks/sync.py")]


class SyncBenchmarkTests(unittest.TestCase):
    def test_real_clone_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The benchmark must not use Git settings or state paths inherited from a real session.
            env = dict(os.environ, HOME=tmp, UNIFIED_MEMORY_ROOT=tmp, UNIFIED_MEMORY_STATE_DIR=tmp,
                       UNIFIED_MEMORY_CONFIG_DIR=tmp, GIT_DIR=tmp, GIT_ALLOW_PROTOCOL="https")
            proc = subprocess.run([*COMMAND, "--source", str(CODE), "--rounds", "1"], cwd=tmp,
                                  env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(list(Path(tmp).iterdir()))
        report = json.loads(proc.stdout)
        self.assertEqual((report["rounds"], report["runs"], report["failures"]), (1, 4, 0), report)
        cases = report["cases"]
        self.assertEqual(set(cases), {"independent", "R6", "R7", "R13"})
        self.assertEqual(report["sync_calls"], sum(row["sync_calls"] for row in cases.values()))
        self.assertGreater(report["sync_seconds"], 0)
        for key, row in cases.items():
            self.assertGreater(row["first_sync_ms_median"], 0)
            self.assertGreater(row["median_sync_ms"], 0)
            self.assertTrue(all(n == 1 for n in row["passed_checks"].values()), key)
            if key != "independent":
                self.assertEqual(row["passed_checks"]["recovered"], 1)
        self.assertEqual(set(cases["independent"]["passed_checks"]),
                         {"converged", "recall_A", "recall_B", "isolated_A", "isolated_B"})

    def test_reject_empty_run(self):
        proc = subprocess.run([*COMMAND, "--rounds", "0"], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("positive", proc.stderr)


if __name__ == "__main__":
    unittest.main()
