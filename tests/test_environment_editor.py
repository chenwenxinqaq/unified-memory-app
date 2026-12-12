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
from ui.editor import entry_link, render_memory_editor_html, render_scope_badge  # noqa: E402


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
        return render_memory_editor_html(
            mode=mode, scope="index", token="csrf", library_key="primary", layer="L1",
            title="demo", description="summary", body="content", cancel_link="/", **kwargs,
        )

    def test_new_form_and_validation_retry_keep_storage_and_environment_separate(self):
        form = self.editor()
        self.assertIn(ENV_A, form)
        self.assertIn('name="scope" value="index" checked', form)
        self.assertIn('name="memory_scope" value="local" checked', form)
        self.assertIn('name="memory_scope" value="local"', form)
        self.assertIn('name="memory_scope" value="global"', form)
        self.assertIn('name="memory_scope" value="local" checked', self.editor(memory_scope="local"))
        self.assertNotIn('name="environment_id"', form)

    def test_edit_defaults_to_existing_scope_and_foreign_entries_are_view_only(self):
        self.assertIn('name="memory_scope" value="global" checked', self.editor(mode="edit_topic"))
        self.assertIn('name="memory_scope" value="local" checked', self.editor(mode="edit", environment_id=ENV_A))
        other = self.editor(mode="edit_topic", environment_id=ENV_B)
        self.assertIn("其他环境", other)
        self.assertNotIn('action="/save', other)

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
        self.assertIn("本环境", entry_link(indexed, "/", False, False))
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
            self.assertIn("其他环境", entry_link(note, "/", True, False))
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
        self.assertEqual(render_scope_badge(""), "")
        self.assertNotIn('"><script>', render_scope_badge('"><script>'))
