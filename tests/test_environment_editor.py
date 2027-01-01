"""Exercise the desktop models and scope control with two simulated environments."""

from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))

from manager import Entry, InvalidEntry, Library  # noqa: E402
from tests.native_page import entry_card, selected, view
from unimem.app.editor import editor_state
from unimem.app.browse import MemoryFilters  # noqa: E402


ENV_A = "env-5a6978d450ae"
ENV_B = "env-79b0360ccfba"


class EnvironmentEditorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID=ENV_A, UNIFIED_MEMORY_STATE_DIR=str(root / "state"))
        env.start()
        self.addCleanup(env.stop)
        (root / "MEMORY.md").write_text("# Memory\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8")
        for folder in ("methods", "projects", "archive"):
            (root / folder).mkdir()
        self.library = Library(root, "个人库")

    def editor(self, mode="new", **kwargs):
        entry = Entry(name="sample" if mode == "edit" else "", title="demo", body="content", layer="L1",
                      environment_id=kwargs.get("environment_id", ""))
        if mode == "edit_topic":
            from memory_entries import TopicEntry
            item = TopicEntry(path="methods/demo.md", environment_id=entry.environment_id, body="content")
            with patch.object(self.library, "read_topic", return_value=item), patch.object(
                    self.library, "_canonical_topic_path", return_value=item.path):
                data = editor_state(self.library, "primary", MemoryFilters(), mode, entry, item.path)
        else:
            data = editor_state(self.library, "primary", MemoryFilters(), mode, entry,
                                draft_memory_scope=kwargs.get("memory_scope", ""))
        return view("editor", data)

    def test_new_form_and_validation_retry_keep_storage_and_environment_separate(self):
        form = self.editor()
        self.assertIn(ENV_A, form)
        self.assertIn('name="scope" value="index" checked', form)
        self.assertEqual(selected(form, "memory_scope"), ["local"])
        self.assertIn('<option value="global"', form)
        self.assertEqual(selected(self.editor(memory_scope="local"), "memory_scope"), ["local"])
        self.assertNotIn('name="environment_id"', form)

    def test_edit_defaults_to_existing_scope_and_foreign_entries_are_view_only(self):
        self.assertEqual(selected(self.editor(mode="edit_topic"), "memory_scope"), ["global"])
        self.assertEqual(selected(self.editor(mode="edit", environment_id=ENV_A), "memory_scope"), ["local"])
        other = self.editor(mode="edit_topic", environment_id=ENV_B)
        self.assertIn("其他环境", other)
        self.assertNotIn('action="/save', other)
        self.assertNotIn('content', other)

    def test_default_local_and_explicit_global_regardless_of_path(self):
        paths = {}
        for scope in (None, "global"):
            paths[scope] = self.library.save_topic(
                "", "", "L1", "示例", "目录", "日志目录 /Users/demo/logs", slug=scope or "demo", scope=scope,
            )
        indexed = self.library.read_index()[1]
        self.assertEqual(indexed[paths[None]].environment_id, ENV_A)
        self.assertEqual(indexed[paths["global"]].environment_id, "")

    def test_topic_scope_survives_edit_and_layer_change_until_explicitly_cleared(self):
        path = self.library.save_topic("", "", "L1", "测试", "摘要", "原文", slug="demo", scope="local")
        topic = self.library.read_topic(path)
        self.assertEqual(topic.environment_id, ENV_A)
        indexed = self.library.read_index()[1][path]
        self.assertEqual(indexed.environment_id, ENV_A)
        self.assertIn("仅本机", entry_card(self.library, indexed))
        moved = self.library.save_topic(path, topic.revision, "L3", "测试", "摘要", "新正文")
        self.library.verify_topic(moved)
        changed = self.library.read_topic(moved)
        self.assertEqual(changed.environment_id, ENV_A)
        self.library.save_topic(moved, changed.revision, "L3", "测试", "摘要", "新正文", scope="global")
        self.assertEqual(self.library.read_topic(moved).environment_id, "")
        self.assertNotIn("environment_id:", (self.library.root / moved).read_text(encoding="utf-8"))

    def test_note_scope_round_trips_and_old_notes_stay_global_on_edit(self):
        note = Entry(name="demo", title="手记", description="摘要", body="原文")
        self.library.save(note, scope="local")
        saved = self.library.read(note.name)
        self.assertEqual(saved.environment_id, ENV_A)
        self.assertEqual(Entry.from_file(note.name, saved.markdown().encode()).environment_id, ENV_A)
        self.library.save(replace(saved, body="新正文", environment_id=""))
        self.assertEqual(self.library.read(note.name).environment_id, ENV_A)
        self.library.save(replace(self.library.read(note.name), body="通用"), scope="global")
        old = self.library.read(note.name)
        self.assertEqual(old.environment_id, "")
        self.library.save(replace(old, body="样例目录 /Users/demo/project"))
        self.assertEqual(self.library.read(note.name).environment_id, "")

    def test_other_environment_can_inspect_but_cannot_reassign_or_remove(self):
        path = self.library.save_topic("", "", "L1", "测试", "摘要", "原文", slug="demo", scope="local")
        self.library.save(Entry(name="private-note", title="手记", body="原文"), scope="local")
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID=ENV_B):
            topic = self.library.read_topic(path)
            note = self.library.read("private-note")
            self.assertEqual(topic.environment_id, ENV_A)
            self.assertIn("只读", entry_card(self.library, note))
            with self.assertRaises(InvalidEntry):
                self.library.save_topic(path, topic.revision, "L1", "测试", "摘要", "修改", scope="global")
            with self.assertRaises(InvalidEntry):
                self.library.save(replace(note, body="修改"), scope="local")
            with self.assertRaises(InvalidEntry):
                self.library.delete_topic(path, topic.revision)
            with self.assertRaises(InvalidEntry):
                self.library.delete_user_entry(note.name, note.revision)
        self.assertEqual(self.library.read_topic(path).body, "原文")
        self.assertEqual(self.library.read(note.name).body, "原文")

    def test_scope_badge_escapes_external_identifiers_and_skips_legacy_entries(self):
        note = Entry(name="memo", title="sample")
        self.assertNotIn("memory-remote", entry_card(self.library, note))
        bad = entry_card(self.library, replace(note, environment_id='"><script>'))
        self.assertNotIn('"><script>', bad)
        self.assertIn('&lt;script&gt;', bad)
