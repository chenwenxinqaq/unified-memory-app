"""Single-topic reads and revision checks for the console's library adapter."""

from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("manager", "scripts", "mcp")]

from memory_entries import Entry, InvalidEntry, StaleEntry  # noqa: E402
from memory_library import Library  # noqa: E402
import unimem_engine as engine  # noqa: E402


class MemoryLibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        env = patch.dict(os.environ, UNIFIED_MEMORY_STATE_DIR=str(base / "state"))
        env.start()
        self.addCleanup(env.stop)
        root = base / "library"
        root.mkdir()
        (root / "MEMORY.md").write_text("# M\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8")
        for folder in engine.LAYER_DIRS.values():
            (root / folder).mkdir()
        self.lib = Library(root, "demo")
        self.path = self.lib.save_topic("", "", "L1", "主题", "摘要", "正文", slug="demo", verified_at="2025-01-01")

    def test_single_topic_reads_and_updates_skip_full_library_enrichment(self):
        other = self.lib.save_topic("", "", "L3", "其他记录", "项目摘要", "项目正文", slug="other")
        index_text, enriched = self.lib.read_index()
        self.assertEqual(enriched[self.path].verified_at, "2025-01-01")
        expected = self.lib.read_topic(self.path, enriched)
        with patch.object(engine, "load_entry", wraps=engine.load_entry) as load_entry:
            text, parsed = self.lib.read_index(enrich=False)
            load_entry.assert_not_called()
            self.assertEqual(text, index_text)
            self.assertEqual(list(parsed), list(enriched))
            self.assertEqual(parsed[self.path].verified_at, "")
            self.assertEqual(self.lib.read_topic(self.path), expected)
            self.lib.verify_topic(self.path)
            current = self.lib.read_topic(self.path)
            moved = self.lib.archive_topic(self.path, current.revision)
            self.lib.delete_topic(moved, self.lib.read_topic(moved).revision)
        self.assertNotIn(self.lib.root / other, [call.args[0] for call in load_entry.call_args_list])

    def test_only_quick_verification_accepts_a_missing_topic_revision(self):
        with self.assertRaises(StaleEntry):
            self.lib.save_topic(self.path, "", "L1", "主题", "摘要", "新正文")
        for action in (self.lib.archive_topic, self.lib.delete_topic):
            with self.subTest(action=action.__name__), self.assertRaises(StaleEntry):
                action(self.path, "")
        self.assertEqual(self.lib.verify_topic(self.path), self.path)

    def test_index_only_edit_invalidates_all_open_forms(self):
        old = self.lib.read_topic(self.path)
        text, revision = self.lib.read_index_with_revision()
        self.lib.save_index_markdown(text.replace("[主题]", "[新标题]"), revision)
        for action in (self.lib.archive_topic, self.lib.delete_topic, self.lib.verify_topic):
            with self.subTest(action=action.__name__), self.assertRaises(StaleEntry):
                action(self.path, old.revision)
        with self.assertRaises(StaleEntry):
            self.lib.save_topic(self.path, old.revision, old.layer, old.title, old.description, "新正文")
        self.assertEqual(self.lib.read_topic(self.path).title, "新标题")

    def test_quick_verification_rechecks_the_body_once_locked(self):
        write_lock = self.lib.store.write_lock
        path = self.lib.root / self.path

        @contextmanager
        def concurrent_edit():
            # A writer wins the race between the initial read and save.
            path.write_text(path.read_text(encoding="utf-8") + "\n另一处更新\n", encoding="utf-8")
            with write_lock():
                yield

        with patch.object(self.lib.store, "write_lock", concurrent_edit), self.assertRaises(StaleEntry):
            self.lib.verify_topic(self.path)
        self.assertIn("另一处更新", self.lib.read_topic(self.path).body)

    def test_stale_note_cannot_replace_or_delete_newer_body(self):
        self.lib.save(Entry(name="note", title="手记", description="摘要", body="原文"))
        old = self.lib.read("note")
        self.lib.save(replace(old, body="更新"))
        with self.assertRaises(StaleEntry):
            self.lib.save(replace(old, body="过时修改"))
        with self.assertRaises(StaleEntry):
            self.lib.delete_user_entry("note", old.revision)
        self.assertEqual(self.lib.read("note").body, "更新")

    def test_conflict_blocks_scope_layer_archive_and_delete_in_manager(self):
        current = self.lib.read_topic(self.path)
        self.lib.save(Entry(name="note", title="手记", description="说明", body="第一版"))
        note = self.lib.read("note")
        for name in (self.path, "user-managed/note.md"):
            original = self.lib.root / name
            original.with_suffix(".conflict-20261212-120000.md").write_bytes(original.read_bytes())
        before = {p: p.read_bytes() for p in self.lib.root.rglob("*.md")}
        for action in (
            lambda: self.lib.save_topic(self.path, current.revision, "L1", "改范围", "摘要", "正文", scope="global"),
            lambda: self.lib.save_topic(self.path, current.revision, "L3", "迁层", "摘要", "正文"),
            lambda: self.lib.archive_topic(self.path, current.revision),
            lambda: self.lib.delete_topic(self.path, current.revision),
            lambda: self.lib.save(note, scope="global"),
            lambda: self.lib.save(replace(note, layer="L3")),
            lambda: self.lib.save(replace(note, status="archived")),
            lambda: self.lib.delete_user_entry(note.name, note.revision),
        ):
            with self.subTest(line=action.__code__.co_firstlineno), self.assertRaisesRegex(InvalidEntry, "冲突"):
                action()
        self.assertEqual(before, {p: p.read_bytes() for p in self.lib.root.rglob("*.md")})
