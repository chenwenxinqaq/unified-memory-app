"""Review-queue imports must survive stopped saves, odd input, and changing sources."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))

import memory_import  # noqa: E402
import server as mcp_server  # noqa: E402
from manager import InvalidEntry, Library, approve_import  # noqa: E402


from unimem.app.import_service import inbox_state
from tests.native_page import view


class MemoryImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        previous = os.environ.get("UNIFIED_MEMORY_STATE_DIR")
        os.environ["UNIFIED_MEMORY_STATE_DIR"] = str(self.base / "state")
        self.addCleanup(self._restore_env, previous)

        self.root = self.base / "lib"
        self.root.mkdir()
        (self.root / "MEMORY.md").write_text(
            "# M\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8"
        )
        for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
            (self.root / folder).mkdir()
        self.library = Library(self.root, "demo")
        self.home = self.base / "home"
        self.home.mkdir()

    @staticmethod
    def _restore_env(previous):
        if previous is None:
            os.environ.pop("UNIFIED_MEMORY_STATE_DIR", None)
        else:
            os.environ["UNIFIED_MEMORY_STATE_DIR"] = previous

    def queue_text(self, body, title="样本", client="cursor"):
        memory_import.import_text(self.root, client, title, body)
        (item,) = [entry for entry in memory_import.pending(self.root, client) if entry["title"] == title]
        return item

    def approve(self, item, client="cursor", **draft):
        fields = dict(layer="L3", title=item["title"], description="摘要", body=item["body"])
        fields.update(draft)
        return approve_import(self.library, client, item["id"], memory_import.revision(item), fields)

    def test_approval_recovers_from_file_left_without_index_line(self):
        item = self.queue_text("白鹭候选记忆")
        orphan = self.root / "projects" / f'{item["id"]}.md'
        with patch.object(self.library.store, "_upsert_index_line", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.approve(item)
        interrupted = orphan.read_text(encoding="utf-8")
        self.assertIn("白鹭候选记忆", interrupted)
        self.assertNotIn(item["id"], self.library.index.read_text())

        saved = self.approve(item)

        self.assertEqual(saved, f'projects/{item["id"]}.md')
        self.assertIn("白鹭候选记忆", orphan.read_text(encoding="utf-8"))
        self.assertIn(f"]({saved})", (self.root / "MEMORY.md").read_text(encoding="utf-8"))
        backups = [path.read_text(encoding="utf-8") for path in self.library.trash_dir.glob("*.md")]
        self.assertIn(interrupted, backups)
        self.assertEqual(memory_import.pending(self.root, "cursor"), [])

    def test_unrelated_local_orphan_is_not_replaced_or_removed(self):
        item = self.queue_text("白鹭候选记忆")
        orphan = self.root / "projects" / f'{item["id"]}.md'
        original = f"---\nname: x\nenvironment_id: {item['environment_id']}\n---\n\n另一篇尚未索引的手工正文\n"
        orphan.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            self.approve(item)
        self.assertEqual(orphan.read_text(encoding="utf-8"), original)
        self.assertEqual(memory_import.pending(self.root, "cursor"), [item])
        self.assertFalse(list(self.library.trash_dir.glob("*.md")))

    def test_approval_leaves_an_unbound_orphan_for_manual_review(self):
        item = self.queue_text("新内容")
        orphan = self.root / "projects" / f'{item["id"]}.md'
        original = "---\nname: x\n---\n\n旧文件，来源环境未知\n"
        orphan.write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "通用条目"):
            self.approve(item)
        self.assertEqual(orphan.read_text(encoding="utf-8"), original)
        self.assertEqual(memory_import.pending(self.root, "cursor"), [item])
        self.assertFalse(list(self.library.trash_dir.glob("*.md")))

    def test_indexed_topic_with_the_same_slug_is_not_discarded(self):
        item = self.queue_text("杜鹃候选记忆")
        self.library.save_topic("", "", "L3", "已有条目", "摘要", "用户自己的正文", slug=item["id"])

        with self.assertRaises(InvalidEntry):
            self.approve(item)

        kept = (self.root / "projects" / f'{item["id"]}.md').read_text(encoding="utf-8")
        self.assertIn("用户自己的正文", kept)

    def test_crlf_input_is_stored_with_lf_line_endings(self):
        item = self.queue_text("第一行\r\n第二行\r第三行")
        self.assertEqual(item["body"], "第一行\n第二行\n第三行")

        saved = self.approve(item, body="甲\r\n乙\r丙")

        text = (self.root / saved).read_bytes().decode("utf-8")
        self.assertNotIn("\r", text)
        self.assertIn("甲\n乙\n丙", text)

    def test_candidate_at_the_size_limit_can_be_approved_unchanged(self):
        item = self.queue_text("字" * memory_import.MAX_TEXT)

        saved = self.approve(item)

        text = (self.root / saved).read_text(encoding="utf-8")
        self.assertIn("字" * memory_import.MAX_TEXT, text)
        self.assertIn("> 来源：", text)

    def claude_note(self, text, stamp):
        note = self.home / ".claude" / "projects" / "demo" / "memory" / "note.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(text, encoding="utf-8")
        os.utime(note, (stamp, stamp))
        return note

    def scan_claude(self):
        return memory_import.import_memories(self.root, "claude", home=self.home)

    def test_source_edited_after_approval_reopens_and_updates_the_same_entry(self):
        self.claude_note("白鹭旧结论", 1_700_000_000)
        self.assertEqual(self.scan_claude()["added"], 1)
        (item,) = memory_import.pending(self.root, "claude")
        saved = self.approve(item, client="claude")

        # Scanning the unchanged source again must not reopen it.
        report = self.scan_claude()
        self.assertEqual((report["added"], report["updated"]), (0, 0))
        self.assertEqual(memory_import.pending(self.root, "claude"), [])

        self.claude_note("白鹭新结论", 1_700_000_500)
        self.assertEqual(self.scan_claude()["updated"], 1)
        (reopened,) = memory_import.pending(self.root, "claude")
        self.assertEqual(reopened["previously_approved"], saved)
        self.assertEqual(reopened["body"], "白鹭新结论")

        self.assertEqual(self.approve(reopened, client="claude"), saved)
        text = (self.root / saved).read_text(encoding="utf-8")
        self.assertIn("白鹭新结论", text)
        self.assertNotIn("白鹭旧结论", text)
        index = (self.root / "MEMORY.md").read_text(encoding="utf-8")
        self.assertEqual(index.count(f"]({saved})"), 1)
        self.assertEqual(memory_import.pending(self.root, "claude"), [])

    def test_touched_but_identical_source_and_legacy_receipts_stay_closed(self):
        note = self.claude_note("杜鹃结论", 1_700_000_000)
        self.scan_claude()
        (item,) = memory_import.pending(self.root, "claude")
        self.approve(item, client="claude")

        os.utime(note, (1_700_000_900, 1_700_000_900))
        self.assertEqual(self.scan_claude()["updated"], 0)

        receipt = memory_import.inbox(self.root, "claude") / (item["id"] + ".json")
        receipt.write_text('{"approved": "projects/x.md"}', encoding="utf-8")
        self.claude_note("杜鹃改动", 1_700_001_000)
        self.assertEqual(self.scan_claude()["updated"], 0)
        self.assertEqual(memory_import.pending(self.root, "claude"), [])

    def test_stray_scan_follows_the_importer_and_clears_after_approval(self):
        import memoryctl

        note = self.claude_note("海燕结论", 1_700_000_000)
        index = note.with_name("MEMORY.md")
        index.write_text("- [note](note.md)\n", encoding="utf-8")
        # The importer skips MEMORY.md when topic files sit next to it; so must the warning.
        self.assertEqual(memoryctl.scan_stray_agent_memories(home=self.home, root=self.root), [str(note)])
        self.assertEqual(memoryctl.scan_stray_agent_memories(home=self.home), [str(note)])

        self.scan_claude()
        (item,) = memory_import.pending(self.root, "claude")
        # Queued but unreviewed content is still outside the library.
        self.assertEqual(memoryctl.scan_stray_agent_memories(home=self.home, root=self.root), [str(note)])

        self.approve(item, client="claude")
        self.assertEqual(memoryctl.scan_stray_agent_memories(home=self.home, root=self.root), [])

        self.claude_note("海燕新结论", 1_700_000_500)
        self.assertEqual(memoryctl.scan_stray_agent_memories(home=self.home, root=self.root), [str(note)])

    def test_claude_frontmatter_is_stripped_and_populates_title_and_description(self):
        raw = (
            "---\n"
            "name: agent-analysis-feature-plan\n"
            "description: Perfetto 框选触发 AI Agent 分析规划，插件已完成 MVP\n"
            "metadata:\n"
            "  node_type: memory\n"
            "  type: project\n"
            "  originSessionId: 242a940d-37de-4992-ab26-a380373d1b52\n"
            "---\n\n"
            "# Perfetto AI Agent 分析功能规划\n\n"
            "2026-06-14 验证结论：浏览器端到端回归通过。\n"
        )
        self.claude_note(raw, 1_700_000_000)
        self.assertEqual(self.scan_claude()["added"], 1)
        (item,) = memory_import.pending(self.root, "claude")
        self.assertEqual(item["title"], "Perfetto AI Agent 分析功能规划")
        self.assertEqual(item["description"], "Perfetto 框选触发 AI Agent 分析规划，插件已完成 MVP")
        self.assertNotIn("originSessionId", item["body"])
        self.assertNotIn("---", item["body"])

        html = view("inbox", inbox_state(self.library, "claude", item["id"], "", {}), "tok")
        self.assertIn('value="Perfetto 框选触发 AI Agent 分析规划，插件已完成 MVP"', html)
        self.assertIn('data-retry="0"', html)
        retry = view("inbox", inbox_state(self.library, "claude", item["id"], "", {"body": "待保存的修订"}), "tok")
        self.assertEqual(retry.count('data-retry="1"'), 1)
        self.assertIn("待保存的修订</textarea>", retry)

        saved = approve_import(
            self.library,
            "claude",
            item["id"],
            memory_import.revision(item),
            {
                "layer": "L3",
                "title": item["title"],
                "description": item.get("description", ""),
                "body": item["body"],
            },
        )
        lint = mcp_server.MemoryStore(self.root).lint()
        dup_fm = [f for f in lint["findings"] if f["check"] == "duplicate-frontmatter"]
        self.assertEqual(dup_fm, [], lint["findings"])
        saved_text = (self.root / saved).read_text(encoding="utf-8")
        self.assertEqual(saved_text.count("\n---\n"), 1)

    def test_horizontal_rules_in_prose_are_preserved_and_provenance_is_not_duplicated(self):
        prose = "前言段落\n---\n分隔线下方内容\n---\n结尾"
        item = self.queue_text(prose, title="分隔线测试")
        self.assertEqual(item["body"], prose)

        self.claude_note("海鸥初版结论", 1_700_000_000)
        self.scan_claude()
        (first,) = memory_import.pending(self.root, "claude")
        saved = self.approve(first, client="claude")
        prior_body = self.library.read_topic(saved).body
        self.assertEqual(prior_body.count("> 来源："), 1)

        self.claude_note("海鸥二版结论", 1_700_000_500)
        self.scan_claude()
        (reopened,) = memory_import.pending(self.root, "claude")
        # Even if a reviewer pastes or retains the previous provenance footer, only the latest one is stored.
        self.approve(reopened, client="claude", body=f"海鸥二版结论\n\n{prior_body.splitlines()[-1]}")
        updated_text = (self.root / saved).read_text(encoding="utf-8")
        self.assertEqual(updated_text.count("> 来源："), 1)


if __name__ == "__main__":
    unittest.main()
