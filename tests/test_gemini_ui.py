"""Gemini CLI's UI and explicit import queue stay separate from Antigravity."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))

import memory_import  # noqa: E402
from tests.native_page import rendered
from manager import Library  # noqa: E402


from unimem.app.import_service import inbox_state
from tests.native_page import view


class GeminiUIImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "private library"
        self.environment = {
            **os.environ,
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.root),
            "UNIFIED_MEMORY_STATE_DIR": str(self.base / "state"),
            "UNIFIED_MEMORY_CONFIG_DIR": str(self.base / "config"),
            "UNIFIED_MEMORY_DISABLE_APP_FALLBACK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        isolated = patch.dict(os.environ, self.environment)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.cli("init")

    def cli(self, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, str(CODE / "scripts/memoryctl.py"), *args],
            cwd=self.home, env=self.environment, text=True, timeout=15,
        ))

    def test_gemini_is_explicit_import_only(self):
        self.assertEqual(memory_import.CLIENTS["gemini"], "Gemini CLI")
        self.assertNotIn("gemini", memory_import.AUTOMATIC_CLIENTS)
        instructions = self.home / ".gemini/GEMINI.md"
        instructions.parent.mkdir(parents=True)
        instructions.write_text("# Synthetic client instructions\n\nDo not import automatically.\n", encoding="utf-8")
        before = (self.root / "MEMORY.md").read_bytes()
        with self.assertRaisesRegex(ValueError, "请选择记忆文件或粘贴原文"):
            memory_import.import_memories(self.root, "gemini", home=self.home)
        self.assertEqual(memory_import.pending(self.root, "gemini"), [])
        self.assertEqual((self.root / "MEMORY.md").read_bytes(), before)
        self.assertIn("Do not import automatically", instructions.read_text(encoding="utf-8"))

    def test_pasted_text_stays_in_local_review_queue(self):
        before = (self.root / "MEMORY.md").read_bytes()
        result = memory_import.import_text(self.root, "gemini", "Synthetic Gemini note", "Reviewed source only.")
        self.assertEqual(result["added"], 1)
        (item,) = memory_import.pending(self.root, "gemini")
        self.assertEqual(item["source"], "Gemini CLI")
        self.assertEqual(item["body"], "Reviewed source only.")
        self.assertTrue(item["id"].startswith("gemini-import-"))
        self.assertFalse(memory_import.inbox(self.root, "gemini").is_relative_to(self.root))
        self.assertEqual((self.root / "MEMORY.md").read_bytes(), before)
        self.assertEqual(list((self.root / "projects").iterdir()), [])
        self.assertEqual(memory_import.pending(self.root, "antigravity"), [])

    def test_import_ui_offers_file_and_text_without_automatic_scan(self):
        html = view("inbox", inbox_state(Library(self.root, "Test"), "gemini", "", "", {}), "synthetic-csrf")
        self.assertIn("Gemini CLI", html)
        self.assertIn('name="client" value="gemini"', html)
        self.assertIn("从文件或文本导入", html)
        self.assertIn("data-import-file", html)
        self.assertIn("不会自动扫描 Gemini CLI 会话或 GEMINI.md 指令文件", html)
        self.assertNotIn("一键导入记忆", html)

    def test_cli_accepts_explicit_gemini_file_without_changing_source(self):
        source = self.home / "explicit-note.md"
        original = "# Synthetic file note\n\nUser-selected content.\n"
        source.write_text(original, encoding="utf-8")
        result = self.cli("import-memory", "gemini", "--file", str(source))
        self.assertEqual(result["added"], 1)
        (item,) = memory_import.pending(self.root, "gemini")
        self.assertIn("User-selected content", item["body"])
        self.assertEqual(source.read_text(encoding="utf-8"), original)
        self.assertEqual(list((self.root / "projects").iterdir()), [])

    def test_one_click_connection_guides_verification_and_preserves_user_policy(self):
        config = self.home / ".gemini/settings.json"
        config.parent.mkdir()
        original = {
            "mcpServers": {
                "other": {"command": "synthetic-other"},
                "unified-memory": {"command": "synthetic-previous", "trust": False},
            },
            "mcp": {"excluded": ["unified-memory"]},
            "skills": {"enabled": False},
            "hooksConfig": {"enabled": False},
        }
        config.write_text(json.dumps(original), encoding="utf-8")
        command = [sys.executable, str(CODE / "manager/manager.py"), "--port", "0"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, cwd=self.home,
                              env=self.environment) as manager:
            try:
                base = manager.stdout.readline().strip().rstrip("/")
                with urlopen(base + "/?view=clients", timeout=5) as response:
                    page = rendered(response.read().decode())
                self.assertIn("<strong>Gemini CLI</strong>", page)
                csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]

                def click(op):
                    data = urlencode({"csrf": csrf, "target": "gemini", "op": op}).encode()
                    with urlopen(Request(base + "/agent", data=data, headers={"Origin": base}),
                                 timeout=10) as response:
                        self.assertIn("view=clients", response.geturl())
                        return response.read().decode()

                # Existing same-name servers require an explicit replacement decision.
                from urllib.error import HTTPError
                with self.assertRaises(HTTPError) as conflict:
                    click("connect")
                self.assertEqual(conflict.exception.code, 409)
                self.assertEqual(json.loads(config.read_text()), original)
                import memoryctl
                original["mcpServers"]["unified-memory"]["command"] = str(memoryctl.shim_path("umem-mcp"))
                config.write_text(json.dumps(original), encoding="utf-8")
                connected = rendered(click("connect"))
                self.assertIn("请重新打开 Gemini CLI", connected)
                self.assertIn("gemini mcp list", connected)
                self.assertIn("禁用设置均保留", connected)
                updated = json.loads(config.read_text(encoding="utf-8"))
                for key in ("mcp", "skills", "hooksConfig"):
                    self.assertEqual(updated[key], original[key])
                self.assertEqual(updated["mcpServers"]["other"], original["mcpServers"]["other"])
                self.assertFalse(updated["mcpServers"]["unified-memory"]["trust"])
                click("disconnect")
                self.assertEqual(json.loads(config.read_text(encoding="utf-8")), original)
            finally:
                manager.terminate()


if __name__ == "__main__":
    unittest.main()
