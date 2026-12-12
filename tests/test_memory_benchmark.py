"""Check per-question isolation, answer coverage and product benchmark controls."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "benchmarks"))
import longmemeval


class BenchmarkTests(unittest.TestCase):
    def test_no_pooling_or_label_leakage(self):
        rows = [
            dict(question_id=str(i), question_type="single", question="keyword",
                 haystack_session_ids=["answer_same"], answer_session_ids=["answer_same"],
                 haystack_sessions=[[dict(role="user", content=value)]], haystack_dates=["2024-01-01"])
            for i, value in enumerate(("keyword", "other"))
        ]
        rows.append({"question_id": "ignored_abs"})
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            longmemeval.stage(base, rows[0])
            self.assertFalse(any("answer_same" in p.read_text() for p in base.rglob("*.md")))
            file = base / "data.json"
            file.write_text(json.dumps(rows))
            report = json.loads(subprocess.check_output(
                [sys.executable, "-B", str(CODE / "benchmarks/longmemeval.py"), "--data", str(file)],
                cwd=tmp, timeout=30))
        self.assertEqual(report["questions"], 2)
        self.assertEqual(report["excluded_abstentions"], 1)
        for result in report["rankers"].values():
            self.assertEqual(result["hit@1"], 0.5)

    def test_multi_evidence_needs_all_sources(self):
        result = longmemeval.scores([(["noise", "a"], {"a", "b"}), (["b", "a"], {"a", "b"})])
        self.assertEqual(result["hit@5"], 1.0)
        self.assertEqual(result["all_evidence@5"], 0.5)
        self.assertEqual(result["mrr@10"], 0.75)

    def test_isolation_and_recall_controls(self):
        report = json.loads(subprocess.check_output(
            [sys.executable, "-B", str(CODE / "benchmarks/memory.py"), "--strict", "--noise", "2", "--repeats", "1"],
            timeout=60))
        self.assertGreaterEqual(report["passed"], 17)
        self.assertEqual(report["total"], report["passed"])
        self.assertEqual(report["rankers"]["legacy"]["keywords"]["hit@5"], 1.0)


if __name__ == "__main__":
    unittest.main()
