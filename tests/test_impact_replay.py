"""Validate the frozen synthetic experiment using only source distribution files."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    from package_release import BENCHMARK_FILES, PUBLIC_FILES
finally:
    sys.path.pop(0)

PREFIX = "benchmarks/impact/"
FILES = [name for name in BENCHMARK_FILES if name.startswith(PREFIX)]
SNAPSHOT_SHA256 = "d263f934993665fe3e59abf73a1af2f71f0efc1584433b844c57e4fd1623162e"


class ImpactReplayTests(unittest.TestCase):
    def test_snapshot_is_source_only_and_frozen(self):
        self.assertFalse(any(name.startswith(PREFIX) for name in PUBLIC_FILES))
        self.assertIn(PREFIX + "snapshot.zip", FILES)
        snapshot = ROOT / PREFIX / "snapshot.zip"
        self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(), SNAPSHOT_SHA256)
        with zipfile.ZipFile(snapshot) as archive:
            self.assertIsNone(archive.testzip())
            self.assertTrue(all(name.endswith((".json", ".jsonl")) for name in archive.namelist()))
            for name in FILES:
                if name.endswith(".sha256"):
                    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
                        expected, relative = line.split(None, 1)
                        if relative == "data/tasks.json":
                            data = archive.read(relative)
                        else:
                            self.assertIn(PREFIX + relative, FILES)
                            data = (ROOT / PREFIX / relative).read_bytes()
                        self.assertEqual(hashlib.sha256(data).hexdigest(), expected, relative)

    @unittest.skipIf(sys.version_info < (3, 12), "The offline replay kit requires Python 3.12+")
    def test_report_and_grading_replay_without_git_or_model(self):
        with tempfile.TemporaryDirectory() as directory:
            kit = Path(directory) / "offline kit"
            for name in FILES:
                dest = kit / name[len(PREFIX):]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, dest)
            env = {"HOME": directory, "PATH": os.defpath, "PYTHONUTF8": "1"}
            for script, args in (("replay.py", ["--only", "report"]), ("test_design.py", [])):
                result = subprocess.run(
                    [sys.executable, "-B", str(kit / "src" / script), *args],
                    cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding="utf-8", timeout=90,
                )
                self.assertEqual(result.returncode, 0, result.stdout)
            report = kit / "report"
            self.assertEqual(json.loads((report / "results.json").read_text())["invocations"], 1496)
            self.assertTrue((report / "index.html").is_file())
            self.assertFalse((kit / "run/rev46").exists())
            self.assertFalse((kit / "run/rev45").exists())


if __name__ == "__main__":
    unittest.main()
