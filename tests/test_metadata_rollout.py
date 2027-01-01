"""Exercise the opt-in path in isolated local libraries and a synthetic MCP process."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "manager", "mcp", "tests")]

import audit_log
import entry_fields
import l0_guard
import library_actions
import manager
import memory_import
import server
from memory_entries import StaleEntry
from memory_library import Library
from test_search_resilience import _store
from unimem.app.signals import WorkspaceSignals


class RolloutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "personal"
        env = patch.dict(os.environ, HOME=temp.name, UNIFIED_MEMORY_ENV_ID="env-a", UNIFIED_MEMORY_CLIENT="Codex",
                         UNIFIED_MEMORY_ROOT=str(self.root), UNIFIED_MEMORY_CONFIG_DIR=str(self.base / "config"),
                         UNIFIED_MEMORY_STATE_DIR=str(self.base / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(self.base, "personal")
        self.lib = Library(self.root, "个人库")
        self.path = "methods/demo.md"

    def enable(self):
        entry_fields.configure(self.root, terms=True, attribution=True)

    def mcp(self, client="codex", **changes):
        payload = dict(name="demo", title="主题", layer="L1", description="检索摘要", body="正文")
        with patch.object(server, "CLIENT_NAME", client), patch.object(server, "AUDIT_HOME", None):
            return server.handle_tool_call(self.store, "memory_upsert", {**payload, **changes})

    def test_per_directory_opt_in_and_roll_back(self):
        self.assertFalse(any(entry_fields.settings(self.root).values()))
        self.mcp()
        self.assertNotIn("updated_by", self.store.read_entry(self.path))
        with self.assertRaises(ValueError):
            self.mcp(aliases=["青禾发版时间"])
        self.enable()
        self.mcp(aliases=["青禾发版时间", "Ｍac  Work", "Mac Work"])
        self.assertEqual(self.lib.read_topic(self.path).aliases, ("青禾发版时间", "Ｍac  Work"))
        self.assertFalse(entry_fields.settings(self.root)["recall"])
        entry_fields.configure(self.root, attribution=False, terms=False)
        self.mcp(mode="append", body="兼容追加")
        self.assertEqual(self.lib.read_topic(self.path).updated_by, "codex")
        with self.assertRaises(ValueError):
            self.mcp(aliases=[])
        self.enable()
        self.root.rename(self.base / "previous")
        _store(self.base, "personal")
        self.assertFalse(any(entry_fields.settings(self.root).values()))

    def test_cli_flags_never_trust_inherited_client(self):
        def cli(*args):
            out = subprocess.check_output([sys.executable, str(CODE / "scripts/memoryctl.py"), *args], text=True)
            return json.loads(out)

        self.assertFalse(cli("metadata")["terms"])
        self.assertTrue(cli("metadata", "--terms", "on", "--attribution", "on")["terms"])
        args = ("write", "--layer", "L1", "--name", "demo", "--title", "主题", "--body", "正文")
        cli(*args, "--alias", "青禾发版", "--alias", "青禾时间", "--keyword", "青禾")
        self.assertEqual(cli("read", self.path)["aliases"], ["青禾发版", "青禾时间"])
        cli(*args, "--clear-aliases")
        item = self.lib.read_topic(self.path)
        self.assertEqual((item.updated_by, item.aliases, item.keywords), ("cli", (), ("青禾",)))

    def test_illegal_terms_do_not_write_or_stage(self):
        self.enable()
        for kwargs in ({"updated_by": "user"}, {"aliases": None}, {"keywords": "青禾"},
                       {"aliases": ["ghp_" + "1" * 25]}, {"aliases": ["abc\u2028def"]},
                       {"keywords": ["项目"]}, {"keywords": ["对象"] * 9}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.mcp(layer="L0", **kwargs)
        self.assertFalse(l0_guard.list_proposals(self.root))
        self.assertFalse(self.store.collect_entries())

    def test_l0_approval_revision_and_clear(self):
        self.enable()
        self.mcp(client="Claude Code", layer="L0", aliases=["青禾发版红线"])
        first, = l0_guard.list_proposals(self.root)
        self.assertEqual(first["aliases"], ["青禾发版红线"])
        approved = self.store.approve_l0_proposal(first["id"])
        self.assertEqual(self.lib.read_topic(approved["path"]).updated_by, "claude_code")
        self.mcp(layer="L0", aliases=[])
        second, = l0_guard.list_proposals(self.root)
        self.store.approve_l0_proposal(second["id"], body="人工修订正文")
        topic = self.lib.read_topic(approved["path"])
        self.assertEqual((topic.updated_by, topic.aliases), ("user", ()))
        self.assertTrue(any(event.get("tool") == "approve_l0" and event.get("revised")
                            for event in audit_log.read_events()))

    def test_same_day_verification_is_content_and_scope_bound(self):
        self.enable()
        def signals(days=0):
            topic = self.lib.read_index()[1][self.path]
            now = datetime.now().astimezone() + timedelta(seconds=1, days=days)
            return WorkspaceSignals(self.lib, "primary", "env-a", now, items=[topic]).for_item(topic)
        self.mcp(aliases=["青禾什么时候上线"])
        self.assertTrue(signals().needs_review)
        self.lib.verify_topic(self.path)
        self.assertFalse(signals().needs_review)
        self.assertEqual(self.lib.read_topic(self.path).updated_by, "codex")
        self.mcp(body="同日追加", mode="append")
        self.assertTrue(signals().needs_review)
        self.assertFalse(self.lib.read_topic(self.path).verified_at)
        self.lib.verify_topic(self.path)
        item = self.lib.read_topic(self.path)
        self.lib.save_topic(item.path, item.revision, item.layer, item.title, item.description, item.body, scope="global")
        self.assertTrue(signals().needs_review)
        self.assertFalse(signals(8).needs_review)
        self.assertEqual(self.lib.read_topic(self.path).updated_by, "codex")
        file = self.root / self.path
        file.write_text(file.read_text().replace("同日追加", "外部改动"))
        self.assertFalse(signals().needs_review)
        self.assertIn("未核对", signals().source)

    def test_ai_supplied_date_or_passive_save_never_counts_as_a_review(self):
        def pending():
            topic = self.lib.read_index()[1][self.path]
            now = datetime.now().astimezone() + timedelta(seconds=1)
            return WorkspaceSignals(self.lib, "primary", "env-a", now, items=[topic]).for_item(topic).needs_review

        today = datetime.now().astimezone().date().isoformat()
        self.mcp(verified_at=today)
        self.assertTrue(pending())
        self.lib.verify_topic(self.path)
        self.assertFalse(pending())
        self.mcp(body="当日新增内容", mode="append")
        self.assertTrue(pending())
        self.enable()
        self.mcp(body="有署名的内容", verified_at=today)
        self.assertTrue(pending())
        topic = self.lib.read_topic(self.path)
        self.lib.save_topic(topic.path, topic.revision, topic.layer, topic.title, topic.description,
                            topic.body, verified_at=topic.verified_at)
        self.assertTrue(pending())
        self.lib.verify_topic(self.path)
        self.assertFalse(pending())

    def test_note_and_restore_use_versioned_terms_and_authorship(self):
        self.enable()
        self.mcp(user_managed=True, client="mystery@work", aliases=["青禾项目"])
        note = self.lib.read("demo")
        self.assertEqual(note.updated_by, "mcp")
        with self.assertRaises(StaleEntry):
            self.lib.verify_note(note.name, "wrong")
        self.lib.verify_note(note.name, note.revision)
        self.assertEqual(self.lib.read("demo").updated_by, "mcp")
        self.mcp(user_managed=True, client="Cursor", body="修订", aliases=[])
        version = self.store.entry_history("demo")["versions"][0]["version"]
        self.store.restore_entry(version)
        restored = self.lib.read("demo")
        self.assertEqual((restored.updated_by, restored.aliases), ("mcp", ("青禾项目",)))

    def test_merge_union_and_share_require_target_compatibility(self):
        self.enable()
        self.mcp(aliases=["青禾时间"], scope="global")
        self.mcp(name="other", aliases=["青禾时间", "青禾进度"], scope="global")
        a, b = (self.lib.read_topic("methods/" + name + ".md") for name in ("demo", "other"))
        self.store.merge_and_archive(a.path, b.path, a.layer, "合并正文", keep_version=a.updated_at,
                                     source_version=b.updated_at)
        item = self.lib.read_topic(a.path)
        self.assertEqual((item.aliases, item.updated_by), (("青禾时间", "青禾进度"), "upkeep"))
        self.assertEqual(self.lib.read_topic("archive/other.md").aliases, b.aliases)
        team = Library(_store(self.base, "team").root, "团队", role="shared", library_id="team")
        fields = dict(topic=a.path, revision=item.revision, target_layer="L1")
        with self.assertRaises(ValueError):
            library_actions.share_topic(self.lib, team, fields)
        entry_fields.configure(team.root, attribution=True, terms=True)
        library_actions.share_topic(self.lib, team, fields)
        copied = team.read_topic(a.path)
        self.assertEqual((copied.aliases, copied.updated_by), (item.aliases, item.updated_by))
        with self.assertRaises(ValueError):
            entry_fields.merged_terms({"aliases": ["名称" + str(i) for i in range(5)]}, {"aliases": ["额外名称"]})

    def test_markdown_import_keeps_terms_and_distinguishes_authors(self):
        self.enable()
        for revised in (False, True):
            original = "原文" + str(revised)
            memory_import.import_text(self.root, "codex", "标题", '---\naliases: ["青禾计划"]\n---\n' + original)
            item, = memory_import.pending(self.root, "codex")
            draft = dict(title=item["title"], description="", body="改写" if revised else original, layer="L3")
            path = manager.approve_import(self.lib, "codex", item["id"], memory_import.revision(item), draft)
            saved = self.lib.read_topic(path)
            self.assertEqual((saved.aliases, saved.updated_by), (("青禾计划",), "user" if revised else "import"))


class FormRolloutTests(unittest.TestCase):
    def test_editor_and_scope_change_preserve_user_terms(self):
        from test_library_actions import LibraryActionTests
        from tests.native_page import rendered

        fixture = LibraryActionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        library = fixture.personal
        page = "/?view=edit_topic&topic=" + fixture.path
        self.assertNotIn('name="aliases"', rendered(fixture.request(page)))
        entry_fields.configure(library.root, terms=True, attribution=True)
        self.assertIn('name="aliases"', rendered(fixture.request(page)))
        item = library.read_topic(fixture.path)
        fixture.editor_post("/save", scope="index", orig_topic=item.path, revision=item.revision, layer=item.layer,
                            title=item.title, description=item.description, body=item.body, memory_scope="global",
                            aliases="青禾上线时间\r\n青禾排期", keywords="青禾")
        item = library.read_topic(fixture.path)
        self.assertEqual((item.aliases, item.updated_by), (("青禾上线时间", "青禾排期"), "user"))
        self.assertIn("青禾上线时间、青禾排期", rendered(fixture.request("/?topic=" + fixture.path)))
        fixture.request("/change_scope", library="primary", topic=item.path, revision=item.revision,
                        mount_revision=library_actions.mount_revision(library), environment_id="desk-a",
                        memory_scope="local")
        limited = library.read_topic(fixture.path)
        self.assertEqual((limited.aliases, limited.environment_id), (item.aliases, "desk-a"))
        fixture.editor_post("/save", scope="index", orig_topic=item.path, revision=limited.revision, layer=item.layer,
                            title=item.title, description=item.description, body=item.body, memory_scope="local",
                            aliases="", keywords="")
        self.assertEqual(library.read_topic(fixture.path).aliases, ())
