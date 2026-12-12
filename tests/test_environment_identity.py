"""A copied memory library must not transfer the identity of the originating machine."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import environment_scope as env  # noqa: E402


class EnvironmentIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        override = patch.dict(os.environ, UNIFIED_MEMORY_STATE_DIR=str(self.base))
        override.start()
        self.addCleanup(override.stop)
        os.environ.pop(env.ENV_VAR, None)

    def test_first_start_is_stable_across_processes_and_libraries(self):
        def start(i):
            return subprocess.check_output(
                [sys.executable, "-B", "-c", "import environment_scope as e; print(e.current_environment_id())"],
                cwd=SCRIPTS, text=True, env=dict(os.environ, UNIFIED_MEMORY_ROOT=str(self.base / f"lib-{i}"))
            ).strip()
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = set(pool.map(start, range(6)))
        current = env.current_environment_id()
        self.assertEqual(ids, {current})
        self.assertRegex(current, r"^env-[0-9a-f]{24}$")
        if os.name != "nt":
            self.assertEqual((self.base / "global/environment-id").stat().st_mode & 0o777, 0o600)
        with patch.dict(os.environ, UNIFIED_MEMORY_STATE_DIR=str(self.base / "other")):
            self.assertNotEqual(current, env.current_environment_id())
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="project-dev-2"):
            self.assertEqual("project-dev-2", env.current_environment_id())
        self.assertEqual(current, env.current_environment_id())

    def test_invalid_id_does_not_reassign_an_environment(self):
        for raw in ("", "../dev", "a b", "a" * 65):
            with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID=raw), self.assertRaises(ValueError):
                env.current_environment_id()
        env.current_environment_id()
        bad = self.base / "global/environment-id"
        bad.write_text("bad id")
        with self.assertRaises(ValueError):
            env.current_environment_id()
        self.assertEqual(bad.read_text(), "bad id")

    def test_scope_choice_and_portability_hints(self):
        for text in ("项目在/Users/example/src", "主机192.168.20.2使用", "本机工具", "run on this machine",
                     "/home/user/work", r"C:\Users\demo\src", "ssh demo@testbox"):
            self.assertTrue(env.has_local_hints(text), text)
        for text in ("https://example.org/home/docs", "打包前跑测试", "1.2.3.4", "example.com"):
            self.assertFalse(env.has_local_hints(text), text)
        local = env.current_environment_id()
        self.assertEqual(env.resolve_scope(None, None), local)
        self.assertEqual(env.resolve_scope("global", None), "")
        self.assertEqual(env.resolve_scope("local", None), local)
        self.assertEqual(env.resolve_scope(None, {}), "")
        self.assertEqual(env.resolve_scope(None, {"environment_id": local}), local)
        with self.assertRaises(ValueError):
            env.resolve_scope(None, None, role="shared")
        self.assertEqual(env.resolve_scope("global", None, role="shared"), "")
        with self.assertRaises(ValueError):
            env.resolve_scope("unrecognized", None)
