"""Regression tests for cross-library links in the global activity dashboard."""

from pathlib import Path
import sys
import tempfile
import unittest


CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))

import audit_log  # noqa: E402
from tests.native_page import reference_link  # noqa: E402


class ActivityRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def record(self, **event):
        audit_log.record({"source": "mcp", "ok": True, **event}, home=self.home)

    def test_top_hits_keep_library_ownership_for_bare_and_qualified_refs(self):
        # Personal refs are intentionally bare for backward compatibility,
        # while mounted-library refs carry their library id in the ref itself.
        self.record(tool="memory_search", library="personal", refs=["projects/shared.md"])
        self.record(tool="memory_search", library="team-mymem", refs=["team-mymem:projects/shared.md"])
        self.record(tool="memory_read", ref="projects/legacy.md")

        summary = audit_log.summarize(home=self.home)
        self.assertEqual(
            {(hit["library"], hit["ref"]) for hit in summary["top_hits"]},
            {
                ("personal", "projects/shared.md"),
                ("team-mymem", "team-mymem:projects/shared.md"),
                ("personal", "projects/legacy.md"),
            },
        )

    def test_ref_link_uses_event_library_instead_of_selected_page_library(self):
        personal = reference_link(
            "projects/personal-only.md",
            key="team-mymem",
            event_library="personal",
        )
        self.assertIn("library=primary", personal)
        self.assertNotIn("library=team-mymem", personal)

        shared = reference_link(
            "team-mymem:projects/shared.md",
            key="primary",
            event_library="personal",
        )
        self.assertIn("library=team-mymem", shared)
        self.assertNotIn("library=primary", shared)

        # Old audit events without a library field retain the current fallback.
        legacy = reference_link("projects/legacy.md", key="team-mymem")
        self.assertIn("library=team-mymem", legacy)

    def test_normalize_client_distinguishes_claude_desktop_from_claude_code(self):
        for name in ("claude-ai", "claude.ai", "Claude AI", "claude-desktop", "claude_desktop", "Claude Desktop"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Claude Desktop")
        for name in ("claude-code", "claude_code", "Claude Code", "Claude"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Claude Code")
        self.assertEqual(audit_log.normalize_client("workbuddy"), "WorkBuddy")
        for name in ("deepseek", "dsh", "DeepSeek Harness", "deepseek-harness"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "DeepSeek Harness")
        for name in ("cursor", "cursor-vscode", "Cursor IDE"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Cursor")
        for name in ("codex", "codex-cli", "OpenAI Codex"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Codex")
        self.assertEqual(audit_log.normalize_client("strategy-bot"), "strategy-bot")

    def test_normalize_client_distinguishes_gemini_cli_from_antigravity(self):
        for name in ("gemini", "gemini-cli", "Gemini CLI", "Google Gemini CLI/0.35.0"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Gemini CLI")
        for name in ("antigravity", "Antigravity IDE", "Gemini Antigravity", "agy", "agy/gemini"):
            with self.subTest(name=name):
                self.assertEqual(audit_log.normalize_client(name), "Antigravity")

    def test_activity_summary_keeps_gemini_and_antigravity_separate(self):
        self.record(tool="memory_search", client=audit_log.normalize_client("gemini-cli"),
                    query="synthetic gemini note", hits=1)
        self.record(tool="memory_read", client=audit_log.normalize_client("Gemini Antigravity"),
                    ref="methods/synthetic.md")
        clients = {item["client"]: item for item in audit_log.summarize(home=self.home)["clients"]}
        self.assertEqual(set(clients), {"Gemini CLI", "Antigravity"})
        self.assertEqual(clients["Gemini CLI"]["calls_7d"], 1)
        self.assertEqual(clients["Antigravity"]["calls_7d"], 1)


if __name__ == "__main__":
    unittest.main()
