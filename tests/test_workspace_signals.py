"""Workspace indicators must stay tied to the visible mount and the current revision."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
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
import audit_log
import server
from memory_entries import Entry, IndexedTopic
from memory_library import Library
from unimem.app.signals import ItemSignals, WorkspaceSignals, environment_label


class WorkspaceSignalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.current = "Mac-Work"
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_ENV_ID=self.current,
                         UNIFIED_MEMORY_STATE_DIR=str(self.home / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.home / "library"
        self.root.mkdir()
        (self.root / "MEMORY.md").write_text("# Memory\n\n## L1\n\n## L3\n", encoding="utf-8")
        (self.root / "methods").mkdir()
        (self.root / "projects").mkdir()
        self.library = Library(self.root, "个人库")
        self.now = datetime(2026, 12, 12, 12, tzinfo=timezone(timedelta(hours=8)))
        self.updated = self.now - timedelta(hours=1)
        self.topic = IndexedTopic("工作方法", "简介", "L1", "methods/demo.md",
                                  created_at="2026-11-01", updated_at=self.updated.isoformat())

    def log(self, tool, client="Codex", *, when=None, **overrides):
        event = dict(source="mcp", client=client, tool=tool, ok=True,
                     t=(when or self.updated).timestamp(), ref=self.topic.path)
        self.assertTrue(audit_log.record({**event, **overrides}, home=self.home))

    def signals(self, *items):
        return WorkspaceSignals(self.library, "primary", self.current, self.now, home=self.home,
                                items=items or [self.topic])

    def test_counts_each_memory_once_per_successful_ai_event_not_cli_or_lists(self):
        self.log("memory_search", "agy", refs=[self.topic.path, "personal:methods/demo.md",
                                               "team:methods/demo.md", self.topic.path])
        self.log("memory_read", "Antigravity", when=self.now - timedelta(days=7))
        self.log("memory_read", when=self.now - timedelta(days=7, seconds=1))
        self.log("memory_read", when=self.now + timedelta(seconds=1))
        self.log("memory_read", "Cursor", source="cli")
        self.log("memory_read", "Cursor", environment_id="Linux-Lab")
        self.log("memory_search", "Gemini", ok=False)
        self.log("memory_list", "Gemini")
        self.log("memory_read", "unknown")
        self.log("memory_read", "Claude Code", library="team")
        self.log("memory_read", "Codex", ref="methods/deleted.md")
        self.log("memory_read", "Codex", ref="user-managed/demo.md")
        signals = self.signals()
        row = signals.for_item(self.topic)
        self.assertEqual(signals.active_clients, 1)
        self.assertEqual((row.hits, row.clients, row.label), (2, "Antigravity", "Antigravity 命中 2 次"))
        self.assertFalse(row.attention)
        self.log("memory_read", "Codex", library="*")
        row = self.signals().for_item(self.topic)
        self.assertEqual((row.hits, row.clients), (3, "Antigravity、Codex"))

    def test_real_mount_excludes_hidden_layers_notes_foreign_environments_and_stale_refs(self):
        for layer, name, scope in (("L1", "demo", "global"), ("L1", "private", "local"), ("L3", "hidden", "global")):
            self.library.save_topic("", "", layer, name, "简介", "正文", slug=name, scope=scope)
        self.library.save(Entry(name="note", title="手记", body="正文", layer="L1"), scope="global")
        team = Library(self.root, "共享库", library_id="team", role="shared", mode="ro",
                       allowed_layers={"L1"}, allow_user_managed=False)
        now = datetime.now().astimezone() + timedelta(seconds=5)
        self.log("memory_read", "Codex", when=now, ref="team:methods/demo.md")
        self.log("memory_read", "Codex", when=now, library="team")
        self.log("memory_read", "Gemini", when=now)  # Unqualified legacy personal event
        self.log("memory_read", "Claude Code", when=now, ref="team:methods/private.md")
        self.log("memory_read", "Cursor", when=now, ref="team:projects/hidden.md")
        self.log("memory_read", "Claude Desktop", when=now, ref="team:user-managed/note.md")
        signals = WorkspaceSignals(team, "team", self.current, now, home=self.home)
        self.assertEqual(signals.active_clients, 1)
        self.assertEqual(signals.for_item(team.read_topic(self.topic.path)).hits, 2)
        for hidden in (self.library.read_topic("methods/private.md"), self.library.read_topic("projects/hidden.md"),
                       self.library.read("note")):
            self.assertEqual(signals.for_item(hidden), ItemSignals())
        self.assertEqual(WorkspaceSignals(team, "primary", self.current, now, home=self.home).active_clients, 0)

    def test_rank_after_visibility_and_order_by_deduplicated_hits(self):
        from unimem.app.signals import ranked_hits
        from unimem.app.browse import MemoryFilters, MemoryResults

        for slug in ("demo", "other"):
            self.library.save_topic("", "", "L1", slug, "简介", "正文", slug=slug, scope="global")
        team = Library(self.root, "团队", library_id="team", role="shared", mode="ro",
                       allowed_layers={"L1"}, allow_user_managed=False)
        now = datetime.now().astimezone() + timedelta(seconds=1)
        for _ in range(7):
            self.log("memory_read", when=now)
        for _ in range(2):
            self.log("memory_read", when=now, refs=[self.topic.path, "team:" + self.topic.path, self.topic.path])
        self.log("memory_search", when=now, ref="", refs=["methods/other.md"])
        self.log("memory_read", when=now, ref="methods/other.md")
        for _ in range(10):
            self.log("memory_read", when=now, refs=[f"methods/hide{i}.md" for i in range(8)], source="cli")
        with patch.object(audit_log, "read_events", wraps=audit_log.read_events) as read:
            rows = ranked_hits({"primary": self.library, "team": team}, now.timestamp(), home=self.home)
            read.assert_called_once()
        self.assertEqual([(row["library"], row["ref"], row["hits"]) for row in rows],
                         [("personal", self.topic.path, 9), ("personal", "methods/other.md", 2),
                          ("team", self.topic.path, 2)])
        topics = self.library.read_index()[1]
        filters = MemoryFilters.parse({"sort": "hits"})
        signals = WorkspaceSignals(self.library, "primary", self.current, now, home=self.home)
        results = MemoryResults(self.library, topics, [], filters, now, signals=signals)
        self.assertEqual([i.path for _, _, i in results.rows], [self.topic.path, "methods/other.md"])
        self.assertEqual(MemoryFilters.parse({"lens": "hits"}).order, "hits")

    def test_ai_review_is_version_bound_skips_proposals_and_honors_verification_day(self):
        self.log("memory_upsert", "Codex", when=self.updated + timedelta(seconds=2), ms=2100)
        self.log("memory_upsert", "Cursor", action="pending_approval", when=self.now)
        self.log("memory_upsert", "Gemini", ok=False, when=self.now)
        prior = replace(self.topic, verified_at="2026-12-11")
        signals = self.signals(prior)
        row = signals.for_item(prior)
        self.assertEqual((row.source, row.label), ("Codex", "AI 新写入 · 待核实"))
        self.assertTrue(row.needs_review and row.attention)
        self.assertEqual(signals.active_clients, 1)
        verified = replace(prior, verified_at="2026-12-12")
        self.assertFalse(self.signals(verified).for_item(verified).needs_review)
        for value in ("2026-12-12", "invalid", self.now.isoformat()):
            changed = replace(prior, updated_at=value)
            self.assertEqual(signals.for_item(changed), ItemSignals())
            self.assertEqual(self.signals(changed).for_item(changed), ItemSignals())

    def test_actual_mcp_audit_round_trip_in_list_and_detail_then_human_verification(self):
        with patch.object(server, "AUDIT_HOME", None), patch.object(server, "CLIENT_NAME", "Codex"):
            store = self.library.store
            server.handle_tool_call(store, "memory_upsert", dict(layer="L1", name="demo", title="合成资料",
                                                                description="合成示例", body="页面验收"))
            server.handle_tool_call(store, "memory_search", {"query": "合成资料", "compact": True})
            server.handle_tool_call(store, "memory_read", {"paths": [self.topic.path]})
        now = datetime.now().astimezone() + timedelta(seconds=1)
        topics = self.library.read_index()[1]
        signals = WorkspaceSignals(self.library, "primary", self.current, now, items=topics.values())
        item = self.library.read_topic(self.topic.path)
        row = signals.for_item(item)
        self.assertEqual(row, signals.for_item(topics[self.topic.path]))
        self.assertEqual((row.source, row.hits, row.needs_review), ("Codex", 2, True))
        self.library.verify_topic(item.path, item.revision)
        updated = self.library.read_topic(item.path)
        after = WorkspaceSignals(self.library, "primary", self.current, now, items=[updated])
        self.assertEqual(after.for_item(updated).label, "Codex 命中 2 次")

    def test_global_content_does_not_carry_mcp_hits_or_pending_reviews_across_environments(self):
        import upkeep
        with patch.object(server, "AUDIT_HOME", self.home), patch.object(server, "CLIENT_NAME", "Codex"):
            store = self.library.store
            server.handle_tool_call(store, "memory_upsert", dict(
                layer="L3", name="plan", title="测试计划", description="测试", body="版本 A",
                scope="global", valid_until="2020-02-02"))
            path = "projects/plan.md"
            def reads():
                rows = upkeep.suggestion_summaries(store, audit_home=self.home)
                return next(row["reads_recent"] for row in rows if row["kind"] == "archive_stale")

            self.assertEqual(reads(), 0)
            server.handle_tool_call(store, "memory_read", {"path": path})
            self.assertEqual(reads(), 1)
            when = datetime.now().astimezone() + timedelta(seconds=1)
            topic = self.library.read_topic(path)
            def signals():
                env = os.environ["UNIFIED_MEMORY_ENV_ID"]
                return WorkspaceSignals(self.library, "primary", env, when, home=self.home).for_item(topic)

            self.assertEqual((signals().hits, signals().needs_review), (1, True))
            with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="Linux-Lab"):
                self.assertEqual((signals().hits, signals().needs_review, reads()), (0, False, 0))
                self.assertFalse(audit_log.summarize(home=self.home, environment_id="Linux-Lab")["top_hits"])
            self.assertTrue(all(e["environment_id"] == self.current for e in audit_log.read_events(home=self.home)))

    def test_cli_is_never_ai_and_older_writes_do_not_create_new_review_tasks(self):
        self.log("memory_upsert", "Codex", source="cli")
        signals = self.signals()
        self.assertEqual(signals.for_item(self.topic), ItemSignals(source="CLI", source_kind="client"))
        self.assertEqual(signals.active_clients, 0)
        old = self.now - timedelta(days=8)
        older = replace(self.topic, path="methods/older.md", updated_at=old.isoformat())
        self.log("memory_upsert", "Cursor", when=old, ref=older.path)
        self.assertEqual(self.signals(older).for_item(older), ItemSignals(source="Cursor", source_kind="client"))

    def test_expiry_is_inclusive_and_archives_and_foreign_notes_stay_quiet(self):
        for until, expected in (("2026-12-11", "已过期"), ("2026-12-12", "今天到期"),
                                ("2026-12-19", "7 天后到期"), ("2026-12-20", ""), ("unparsable", "")):
            item = replace(self.topic, valid_until=until)
            row = self.signals(item).for_item(item)
            self.assertEqual((row.expiration, row.attention), (expected, bool(expected)))
        note = Entry(name="demo", environment_id=self.current, valid_until="2026-12-11")
        self.log("memory_search", "Claude Code", ref="user-managed/demo.md")
        self.log("memory_search", "Cursor", refs=["user-managed/demo.md"], ref="", ref_layers=["L3"])
        self.assertEqual(self.signals(note).for_item(note).hits, 1)
        archived_note = replace(note, status="archived")
        self.assertFalse(self.signals(archived_note).for_item(archived_note).attention)
        archived = replace(self.topic, layer="L4", path="archive/demo.md", valid_until="2026-12-11")
        self.assertFalse(self.signals(archived).for_item(archived).attention)
        foreign = replace(note, environment_id="Linux-Lab")
        self.assertEqual(self.signals(foreign).for_item(foreign), ItemSignals())
        self.assertEqual(self.signals(foreign).active_clients, 0)

    def test_corrupt_or_inaccessible_audit_cannot_break_expiry_or_surface_an_old_identity(self):
        self.log("memory_read", t="bad", refs=["broken"])
        self.log("memory_read", client=["Codex"])
        self.log("memory_read", refs="bad", ref="elsewhere")
        self.log("memory_read", when=self.now - timedelta(days=2))
        fresh = replace(self.topic, created_at=self.updated.isoformat(), valid_until="2026-12-11")
        with patch.object(self.library, "read_index", side_effect=AssertionError("rescanned index")):
            signals = self.signals(fresh)
            self.assertEqual(signals.active_clients, 0)
            self.assertTrue(signals.for_item(fresh).attention)
        with patch.object(audit_log, "read_events", side_effect=OSError):
            self.assertTrue(self.signals(fresh).for_item(fresh).attention)
        self.assertEqual(signals.environment_id, "Mac-Work")
        self.assertEqual(signals.environment_label, "Mac-Work")
        self.assertEqual(environment_label("env-0123456789abcdef01234567"), "env-0123…67")
        self.assertEqual(environment_label("<script>"), "")

    def test_unenriched_index_rows_are_not_treated_as_verified_global_entries(self):
        self.log("memory_read")
        bare = IndexedTopic("未读取", "占位", "L1", self.topic.path)
        self.assertEqual(self.signals(bare).active_clients, 0)
        self.assertEqual(self.signals(bare).for_item(bare), ItemSignals())
