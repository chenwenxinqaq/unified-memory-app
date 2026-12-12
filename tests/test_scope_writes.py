"""Check environment isolation at the write boundary, independently of search and UI filters."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "mcp", "tests")]

import l0_guard  # noqa: E402
import server  # noqa: E402
import upkeep  # noqa: E402
from entry_metadata import parse_frontmatter  # noqa: E402
from test_search_resilience import _store  # noqa: E402


class ScopedWriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(os.environ, {"UNIFIED_MEMORY_ENV_ID": "env-a", "UNIFIED_MEMORY_STATE_DIR": str(root / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(root, "personal")

    def write(self, name="demo", body="原始正文", layer="L1", **options):
        return self.store.upsert_entry(layer, name, "示例", "摘要", body, **options)

    def test_approval_preserves_explicitly_cleared_dates(self):
        self.write(layer="L0", verified_at="2000-01-01", valid_until="2000-02-01")
        proposal = self.write(layer="L0", body="已复核", verified_at="", valid_until="", require_l0_approval=True)
        self.store.approve_l0_proposal(proposal["proposal_id"])
        rule, = self.store.list_entries(layer="L0")
        self.assertFalse(rule.get("valid_until"))
        self.assertFalse(rule.get("verified_at"))

    def assert_scope(self, path, expected="env-a"):
        meta, _ = parse_frontmatter((self.store.root / path).read_text(encoding="utf-8"))
        if expected:
            self.assertEqual(meta["environment_id"], expected)
        else:
            self.assertNotIn("environment_id", meta)

    def snapshot(self):
        """A refused write must leave live files, index and version history untouched."""
        return {
            path: path.read_bytes()
            for folder in (self.store.root, self.store.trash_dir)
            for path in folder.rglob("*.md")
        }

    def test_append_section_move_and_archive_preserve_local_scope(self):
        self.write(body="日志目录 /Users/demo/logs")
        self.store.upsert_entry("L1", "demo", body="补充", mode="append")
        self.store.upsert_entry("L1", "demo", body="修改", section="细节")
        self.assert_scope("methods/demo.md")
        moved = self.write(layer="L3")
        self.assertEqual(moved["environment_id"], "env-a")
        self.assert_scope(moved["path"])
        archived = self.store.archive_entry("demo")
        self.assertEqual(archived["environment_id"], "env-a")
        self.assert_scope(archived["to"])

    def test_explicit_rebinding_and_legacy_global_updates(self):
        for note in (False, True):
            with self.subTest(note=note):
                old = self.write(user_managed=note)
                self.assert_scope(old["path"])
                before = self.snapshot()
                for opts in ({}, {"expected_updated_at": "stale"}, {"mode": "append", "expected_updated_at": old["updated_at"]},
                             {"section": "更新", "expected_updated_at": old["updated_at"]}):
                    with self.assertRaises(ValueError):
                        self.write(user_managed=note, scope="global", **opts)
                self.assertEqual(before, self.snapshot())
                self.write(user_managed=note, scope="global", expected_updated_at=old["updated_at"])
                self.assert_scope(old["path"], "")
                before = self.snapshot()
                for opts in ({}, {"mode": "append"}, {"section": "更新"}, {"scope": "local"}):
                    with self.assertRaises(ValueError):
                        self.write(user_managed=note, body="本机目录 /Users/demo/cache", **opts)
                self.assertEqual(before, self.snapshot())
                updated = self.write(user_managed=note, scope="global", mode="append")
                self.assert_scope(old["path"], "")
                self.write(user_managed=note, scope="local", expected_updated_at=updated["updated_at"])
                self.assert_scope(old["path"])

    def test_legacy_missing_timestamp_uses_the_version_exposed_by_read(self):
        path = "methods/legacy.md"
        (self.store.root / path).write_text("# 旧条目\n\n原文", encoding="utf-8")
        version = self.store.read_entry(path)["updated_at"]
        self.assertTrue(version)
        with self.assertRaises(ValueError):
            self.write("legacy", scope="local")
        with self.assertRaises(ValueError):
            self.write("legacy", scope="auto")
        result = self.write("legacy", scope="local", expected_updated_at=version)
        self.assertEqual(result["previous"]["updated_at"], version)
        self.assert_scope(path)

    def test_other_environment_cannot_overwrite_move_or_remove_even_with_explicit_scope(self):
        topic = self.write(scope="local")
        note = self.write("note", user_managed=True, scope="local")
        before = self.snapshot()
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            actions = {
                "overwrite": lambda: self.write(scope="global"),
                "append": lambda: self.write(mode="append"),
                "move": lambda: self.write(layer="L3", scope="local"),
                "note": lambda: self.write("note", user_managed=True, scope="global"),
                "archive": lambda: self.store.archive_entry("demo"),
                "archive note": lambda: self.store.archive_entry("note", user_managed=True),
                "delete": lambda: self.store.delete_entry(topic["path"]),
                "delete note": lambda: self.store.delete_entry(note["path"], user_managed=True),
                "save topic": lambda: self.store.save_topic_entry(
                    layer="L1", slug="demo", title="标题", description="摘要", body="修改"
                ),
                "save note": lambda: self.store.save_user_entry(name="note", title="标题", description="", body="修改"),
            }
            for action, run in actions.items():
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, "其他环境"):
                    run()
        self.assertEqual(self.snapshot(), before)

    def test_unindexed_recovery_checks_all_sources_before_removing_any(self):
        topic = self.write(layer="L3", scope="local")
        self.store._remove_index_line(topic["path"])
        (self.store.root / "methods/demo.md").write_text("# 另一个同名文件\n", encoding="utf-8")
        before = self.snapshot()
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            with self.assertRaises(ValueError):
                self.store.discard_unindexed_topic("demo")
            with self.assertRaises(ValueError):
                self.write()
        self.assertEqual(self.snapshot(), before)

    def test_unindexed_global_topic_cannot_be_discarded_as_a_local_import(self):
        topic = self.write(scope="global")
        self.store._remove_index_line(topic["path"])
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.store.discard_unindexed_topic("demo")
        self.assertEqual(self.snapshot(), before)

    def test_local_backup_and_live_target_are_both_checked(self):
        self.write(scope="local")
        self.write(body="第二版")
        version = self.store.entry_history("demo")["versions"][0]["version"]
        self.assertEqual(self.store.restore_entry(version, dry_run=True)["environment_id"], "env-a")
        restored = self.store.restore_entry(version)
        self.assert_scope(restored["path"])
        shared = self.write("shared", scope="global")
        self.write("shared", scope="local", expected_updated_at=shared["updated_at"])
        shared_version = self.store.entry_history("shared")["versions"][0]["version"]
        before = self.snapshot()
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            history = self.store.entry_history("demo")
            self.assertEqual(history["versions"], [])
            self.assertIsNone(history["current"])
            for backup in (version, shared_version):
                for preview in (False, True):
                    with self.subTest(backup=backup, preview=preview), self.assertRaisesRegex(ValueError, "其他环境"):
                        self.store.restore_entry(backup, dry_run=preview)
        self.assertEqual(self.snapshot(), before)
        # Even in the original environment a local backup must not be published by restoration.
        self.write(scope="global", expected_updated_at=restored["updated_at"])
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.store.restore_entry(version)
        with self.assertRaises(ValueError):
            self.store.restore_entry(shared_version)
        self.assertEqual(self.snapshot(), before)

    def test_deleted_topic_and_archived_note_restore_their_original_scope(self):
        for note in (False, True):
            with self.subTest(note=note):
                name = "note" if note else "topic"
                original = self.write(name, user_managed=note, scope="local")
                if note:
                    archived = self.store.archive_entry(name, user_managed=True)
                    self.assertEqual(archived["environment_id"], "env-a")
                    self.assert_scope(original["path"])
                self.store.delete_entry(original["path"], user_managed=note)
                version = self.store.entry_history(name)["versions"][0]["version"]
                restored = self.store.restore_entry(version, layer="L1")
                self.assertEqual(restored["path"], original["path"])
                self.assert_scope(restored["path"])

    def test_l0_proposals_keep_scope_through_revisions_and_approval(self):
        pending = self.write(layer="L0", scope="local", require_l0_approval=True)
        pid = pending["proposal_id"]
        updated = self.write(layer="L0", body="修订", require_l0_approval=True)
        self.assertEqual(updated["environment_id"], "env-a")
        self.assertNotEqual(pid, updated["proposal_id"])
        for operation in (self.store.approve_l0_proposal, self.store.reject_l0_proposal):
            with self.assertRaises(ValueError):
                operation(pid)
        pid = updated["proposal_id"]
        proposal = l0_guard.read_proposal(self.store.root, pid)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            self.assertEqual(self.store.list_l0_proposals(), [])
            with self.assertRaises(ValueError):
                self.write(layer="L0", scope="global", require_l0_approval=True)
            with self.assertRaises(ValueError):
                self.store.approve_l0_proposal(pid)
            with self.assertRaises(ValueError):
                self.store.reject_l0_proposal(pid)
        approved = self.store.approve_l0_proposal(pid, proposal["revision"])
        self.assert_scope(approved["path"])
        widening = self.write(layer="L0", scope="global", require_l0_approval=True,
                              expected_updated_at=approved["updated_at"])
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            self.assertEqual(self.store.list_l0_proposals(), [])
            with self.assertRaises(ValueError):
                self.store.approve_l0_proposal(widening["proposal_id"])
        self.assert_scope(self.store.approve_l0_proposal(widening["proposal_id"])["path"], "")

    def test_merge_requires_matching_scope_and_environment(self):
        keep = self.write("keep", scope="local")
        source = self.write("source", scope="global")

        def merge():
            return self.store.merge_and_archive(
                keep["path"], source["path"], "L1", "合并结果",
                keep_version=keep["updated_at"], source_version=source["updated_at"],
            )

        before = self.snapshot()
        with self.assertRaises(ValueError):
            merge()
        self.assertEqual(self.snapshot(), before)
        source = self.write("source", scope="local", expected_updated_at=source["updated_at"])
        before = self.snapshot()
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"), self.assertRaises(ValueError):
            merge()
        self.assertEqual(self.snapshot(), before)
        updated, archived = merge()
        self.assert_scope(updated["path"])
        self.assert_scope(archived["to"])

    def test_shared_store_requires_global_and_rejects_existing_local_content(self):
        local = self.write("local")
        self.write("local", body="第二版")
        version = self.store.entry_history("local")["versions"][0]["version"]
        self.store.role = "shared"
        before = self.snapshot()
        for run in (lambda: self.write(), lambda: self.write(scope="local"),
                    lambda: self.write("local", scope="global"),
                    lambda: self.store.delete_entry(local["path"]), lambda: self.store.archive_entry("local"),
                    lambda: self.store.restore_entry(version, dry_run=True),
                    lambda: self.write(layer="L0", scope="global", require_l0_approval=True)):
            with self.assertRaises(ValueError):
                run()
        self.assertEqual(self.store.entry_history("local")["versions"], [])
        self.assertIsNone(self.store.entry_history("local")["current"])
        self.assertEqual(before, self.snapshot())
        created = self.write(scope="global")
        with self.assertRaises(ValueError):
            self.write()
        updated = self.write(scope="global", body="第二版")
        version = Path(updated["previous"]["backup"]).name
        restored = self.store.restore_entry(version)
        self.assertEqual(restored["path"], created["path"])
        self.assert_scope(created["path"], "")

    def test_scope_change_in_source_invalidates_l0_approval_even_with_same_timestamp(self):
        old = self.write(layer="L1", scope="global")
        staged = self.write(layer="L0", scope="global", require_l0_approval=True)
        path = self.store.root / old["path"]
        path.write_text(path.read_text().replace("---\n", "---\nenvironment_id: env-a\n", 1))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.store.approve_l0_proposal(staged["proposal_id"])
        self.assertEqual([item["id"] for item in self.store.list_l0_proposals()], [staged["proposal_id"]])
        self.assertEqual(before, self.snapshot())

    def test_global_proposal_is_reviewed_in_its_capture_environment(self):
        staged = self.write(layer="L0", scope="global", require_l0_approval=True)
        pid = staged["proposal_id"]
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            self.assertEqual(self.store.list_l0_proposals(), [])
            for operation in (self.store.approve_l0_proposal, self.store.reject_l0_proposal):
                with self.assertRaises(ValueError):
                    operation(pid)
            with self.assertRaises(ValueError):
                self.write(layer="L0", scope="global", require_l0_approval=True)
        approved = self.store.approve_l0_proposal(pid)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-b"):
            self.assertIn("原始正文", self.store.read_entry(approved["path"])["content"])

    @patch.dict(os.environ, UNIFIED_MEMORY_L0_GUARD="1")
    def test_mcp_l0_guard_covers_both_ends_of_moves_archives_notes_and_restores(self):
        self.write(layer="L0")
        self.write("note", layer="L0", user_managed=True)
        self.write("moved", layer="L0")
        from_rule = self.write("moved", layer="L1")
        self.write("into", layer="L1")
        into_rule = self.write("into", layer="L0")
        self.write("ordinary")
        ordinary = self.write("ordinary", body="修订")
        before = self.snapshot()
        for tool, args in (
            ("memory_upsert", dict(layer="L3", name="demo", body="移层")),
            ("memory_upsert", dict(layer="L0", name="new-note", title="红线", body="创建", user_managed=True)),
            ("memory_upsert", dict(layer="L2", name="note", body="移层", user_managed=True)),
            ("memory_archive", dict(name="demo")),
            ("memory_archive", dict(name="note", user_managed=True)),
            ("memory_restore", dict(version=Path(from_rule["previous"]["backup"]).name)),
            ("memory_restore", dict(version=Path(into_rule["previous"]["backup"]).name, layer="L1")),
            ("memory_restore", dict(version=Path(ordinary["previous"]["backup"]).name, layer="L0")),
        ):
            with self.subTest(tool=tool, args=args), self.assertRaisesRegex(ValueError, "L0"):
                server._handle_tool_call(self.store, tool, args)
        self.assertEqual(before, self.snapshot())

    def test_history_checks_original_layer_and_distinguishes_notes_from_topics(self):
        self.write("demo", layer="L0")
        moved = self.write("demo", layer="L1")
        note = self.write("demo", user_managed=True)
        self.write("demo", user_managed=True, body="手记修订")
        rule_version = Path(moved["previous"]["backup"]).name
        note_version = self.store.entry_history("demo", user_managed=True)["versions"][0]["version"]
        self.assertEqual(self.store.restore_entry(note_version)["path"], note["path"])
        self.store.allowed_layers = {"L1"}
        before = self.snapshot()
        versions = self.store.entry_history("demo")["versions"]
        self.assertEqual(versions, self.store.entry_history("demo", user_managed=True)["versions"])
        self.assertTrue(versions)
        for dry_run in (False, True):
            with self.assertRaises(ValueError):
                self.store.restore_entry(rule_version, dry_run=dry_run)
        self.store.allow_user_managed = False
        self.assertEqual(self.store.entry_history("demo")["versions"], [])
        with self.assertRaises(ValueError):
            self.store.restore_entry(note_version, dry_run=True)
        self.assertEqual(before, self.snapshot())

    def test_legacy_version_without_layer_can_be_viewed_but_requires_human_restore(self):
        entry = self.write()
        self.store.trash_dir.mkdir(parents=True, exist_ok=True)
        version = "20200101-000000-demo-abcd.md"
        (self.store.trash_dir / version).write_bytes((self.store.root / entry["path"]).read_bytes())
        self.assertEqual(self.store.entry_history("demo")["versions"][0]["version"], version)
        self.assertIn("原始正文", self.store.restore_entry(version, dry_run=True, require_l0_approval=True)["content"])
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "L0"):
            self.store.restore_entry(version, require_l0_approval=True)
        self.assertEqual(before, self.snapshot())
        self.assertTrue(self.store.restore_entry(version)["restored"])

    def test_duplicate_and_disallowed_layer_names_cannot_be_reused(self):
        self.write("Sensitive", layer="L3")
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.write("sensitive")
        self.store.allowed_layers = {"L1", "L4"}
        for operation in (lambda: self.write("Sensitive"),
                          lambda: self.store.archive_entry("Sensitive"),
                          lambda: self.store.delete_entry("projects/Sensitive.md"),
                          lambda: self.store.save_topic_entry(layer="L1", slug="Sensitive", title="覆盖",
                                                              description="摘要", body="修改")):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual(before, self.snapshot())

    def test_two_processes_with_different_environments_can_only_create_one_slug(self):
        script = """
import sys
from server import MemoryStore
store = MemoryStore(sys.argv[1])
sys.stdin.readline()
try:
    store.upsert_entry(sys.argv[2], 'racing', 'Example', 'Summary', 'body')
except ValueError as exc:
    assert '其他环境' in str(exc), exc
    sys.exit(2)
"""
        processes = [subprocess.Popen(
            [sys.executable, "-B", "-c", script, str(self.store.root), layer],
            cwd=CODE / "mcp", stdin=subprocess.PIPE,
            env={**os.environ, "UNIFIED_MEMORY_ENV_ID": env_id},
        ) for layer, env_id in (("L1", "env-a"), ("L3", "env-b"))]
        for process in processes:
            process.stdin.close()
        self.assertEqual(sorted(process.wait(timeout=15) for process in processes), [0, 2])
        self.assertEqual(len(list(self.store.root.rglob("racing.md"))), 1)
        self.assertEqual(len(self.store.parse_index()), 1)

    def test_related_merge_hints_match_the_intended_scope(self):
        def create(slug, scope):
            return self.store.upsert_entry("L1", slug, "Docker 构建缓存排查", "Docker BuildKit 构建缓存失效排查步骤",
                                           "Docker 构建缓存排查", scope=scope)

        local = create("local-a", "local")
        common = create("global-a", "global")
        self.assertNotIn("related", common)
        self.assertEqual([item["path"] for item in create("local-b", "local")["related"]], [local["path"]])
        self.assertEqual([item["path"] for item in create("global-b", "global")["related"]], [common["path"]])

    def test_upkeep_only_merges_same_scope_and_preserves_global(self):
        for name, scope in (("docker-a", "local"), ("docker-b", "global"), ("docker-c", "global")):
            self.store.upsert_entry("L1", name, "Docker 构建缓存排查", "Docker BuildKit 构建缓存失效排查步骤",
                                    f"记录 {name} 的内容", scope=scope)
        merges = [item for item in upkeep.public_morning_note(self.store)["suggestions"]
                  if item["kind"] == "merge_duplicate"]
        self.assertEqual(len(merges), 1)
        item = merges[0]
        self.assertEqual({item["target_name"], item["secondary_name"]}, {"docker-b", "docker-c"})
        applied = upkeep.apply_suggestion(self.store, item["id"], expected_fingerprint=item["fingerprint"])
        self.assert_scope(applied["path"], "")
        self.assert_scope(applied["archived_path"], "")
        self.assert_scope("methods/docker-a.md")
