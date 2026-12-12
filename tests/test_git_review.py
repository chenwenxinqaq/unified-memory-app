"""End-to-end regressions for sync, upgrade and conflict recovery in isolated clones."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("tests", "scripts", "mcp")]

import async_sync
import server
import sync_git
import test_sync_scope as fixtures
from test_sync_scope import document, git


class GitReviewTests(unittest.TestCase):
    def setUp(self):
        local = patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file", UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        local.start()
        self.addCleanup(local.stop)
        self.f = fixtures.ScopeSyncTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.a, self.b, self.remote = self.f.a, self.f.b, self.f.remote
        env = patch.dict(os.environ, UNIFIED_MEMORY_ROOT=str(self.a),
                         UNIFIED_MEMORY_CONFIG_DIR=str(self.a.parent / "config"))
        env.start()
        self.addCleanup(env.stop)

    def make_conflict(self, path="methods/topic.md"):
        self.f.write(self.a, path, document("local"))
        self.f.commit(self.a)
        self.f.write(self.b, path, document("remote"))
        self.f.publish()
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "needs_manual_merge", result)
        self.assertIsNone(result["push"])
        return result["pull"]["conflicts"][0]["remote_copy"]

    def test_conflict_protects_original_until_resolved(self):
        copy = self.make_conflict()
        store = server.MemoryStore(self.a)
        path = "methods/topic.md"
        version = store.read_entry(path)["updated_at"]
        before = {file: file.read_bytes() for file in self.a.rglob("*.md")}
        for change in (
            lambda: store.archive_entry("topic"),
            lambda: store.upsert_entry("L1", "topic", "Local", "Note", "Local only",
                                       scope="local", expected_updated_at=version),
            lambda: store.upsert_entry("L3", "topic", "Moved", "Note", "Body", scope="global"),
        ):
            with self.assertRaisesRegex(ValueError, "冲突"):
                change()
            self.assertEqual({file: file.read_bytes() for file in self.a.rglob("*.md")}, before)
        # A hand-written note with the same slug has an independent namespace.
        store.upsert_entry("L2", "topic", "My note", "Note", "Body", user_managed=True)
        with self.assertRaisesRegex(ValueError, "冲突"):
            sync_git.ensure_no_pending_conflict(self.a, "projects/Topic.md")
        sync_git.resolve_conflict(self.a, copy, "keep_local")
        self.assertFalse((self.a / copy).exists())
        store.archive_entry("topic")
        self.assertTrue((self.a / "archive/topic.md").is_file())
        self.assertEqual(sync_git.sync(self.a, browser_login=False)["status"], "ok")

    def test_old_moved_conflict_can_keep_a_unique_same_scope_original(self):
        copy = self.make_conflict()
        original = self.a / "methods/topic.md"
        moved = self.a / "archive/topic.md"
        moved.parent.mkdir(exist_ok=True)
        original.rename(moved)
        remote = (self.a / copy).read_bytes()
        for strategy in ("use_remote", "custom_merge"):
            with self.assertRaises(ValueError):
                sync_git.resolve_conflict(self.a, copy, strategy, merged_content=document("new"))
        self.f.write(self.a, "projects/topic.md", document("ambiguous"))
        with self.assertRaises(ValueError):
            sync_git.resolve_conflict(self.a, copy, "keep_local")
        (self.a / "projects/topic.md").unlink()
        moved.write_text(document("different scope", "A"), encoding="utf-8")
        with self.assertRaises(ValueError):
            sync_git.resolve_conflict(self.a, copy, "keep_local")
        self.assertEqual((self.a / copy).read_bytes(), remote)
        moved.write_text(document("local"), encoding="utf-8")
        result = sync_git.resolve_conflict(self.a, copy, "keep_local")
        self.assertEqual(result["original"], "archive/topic.md")
        self.assertEqual(moved.read_text(), document("local"))
        trash = server.MemoryStore(self.a).trash_dir
        self.assertIn(remote, [file.read_bytes() for file in trash.glob("*.md")])
        self.assertFalse(sync_git.find_conflict_files(self.a))

    def test_bundled_skill_conflict_remains_visible_and_blocks_retry(self):
        path = "skills/unified-memory/SKILL.md"
        copy = self.make_conflict(path)
        upstream = git(self.remote, "rev-parse", "HEAD")
        self.assertIn(copy, sync_git.find_conflict_files(self.a))
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "needs_manual_merge", result)
        self.assertIsNone(result["push"])
        with self.assertRaisesRegex(sync_git.GitSyncError, "Unresolved"):
            sync_git.push(self.a)
        self.assertEqual(git(self.remote, "rev-parse", "HEAD"), upstream)
        sync_git.resolve_conflict(self.a, copy, "use_remote")
        self.assertEqual((self.a / path).read_text(), document("remote"))
        self.assertEqual(sync_git.sync(self.a, browser_login=False)["status"], "ok")

    def test_conflict_discovery_tracks_sync_allowlist_without_following_symlinks(self):
        stamp = "20261212-101010"
        paths = sorted(sync_git.SYNC_SEED_FILES | sync_git.SYNC_ROOT_FILES | {"methods/nested/item.md"})
        copies = []
        for path in paths:
            self.f.write(self.a, path, "# Local\n")
            copy = sync_git._extract_theirs_conflict_copy(self.a.resolve(), path, stamp, text="# Remote\n")
            self.assertEqual(sync_git.original_path_for_conflict(copy), path)
            copies.append(copy)
        self.f.write(self.a, f"templates/other.conflict-{stamp}.md", "Not managed")
        outside = self.a.parent / "elsewhere"
        outside.mkdir()
        self.f.write(outside, f"collision.conflict-{stamp}.md", "Outside")
        (self.a / "methods/linked").symlink_to(outside, target_is_directory=True)
        self.assertEqual(sync_git.find_conflict_files(self.a), sorted(copies))

    def test_note_layer_change_and_concurrent_body_edit_stop_before_merge(self):
        local, remote = server.MemoryStore(self.a), server.MemoryStore(self.b)
        body = "one\ntwo\nthree\nfour\nfive\nOriginal"
        local.upsert_entry("L2", "demo", "Note", "Summary", body, user_managed=True)
        self.f.commit(self.a)
        git(self.a, "push", "origin", "main")
        git(self.b, "pull", "--ff-only")
        local.upsert_entry("L0", "demo", "Note", "Summary", body, user_managed=True)
        remote.upsert_entry("L2", "demo", "Note", "Summary", body + " amended", user_managed=True)
        self.f.commit(self.a)
        self.f.publish()
        self.f.assert_blocked("demo")

    def old_seed_library(self):
        root = self.a.parent / "fresh"
        fixture = CODE / "tests/fixtures/unmodified-library"
        old = {"MEMORY.md": fixture / "library.txt", "skills/unified-memory/SKILL.md": fixture / "skill.txt"}
        for dest, source in sync_git.library_seed_files().items():
            self.f.write(root, dest, old.get(dest, source).read_bytes())
        sync_git.ensure_repo(root, str(self.remote), branch="main")
        return root

    def test_unmodified_seeds_from_before_environment_scope_adopt_remote_history(self):
        initial = self.old_seed_library()
        upstream = git(self.remote, "rev-parse", "HEAD")
        result = sync_git.sync(initial, browser_login=False)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(git(initial, "merge-base", "HEAD", upstream), upstream)
        self.assertEqual((initial / "methods/topic.md").read_text(), document("base"))

    def test_modified_old_index_does_not_create_unrelated_history(self):
        initial = self.old_seed_library()
        index = initial / "MEMORY.md"
        original = index.read_bytes() + b"- [My note](methods/mine.md)\n"
        index.write_bytes(original)
        with self.assertRaisesRegex(sync_git.GitSyncError, "独立的提交历史"):
            sync_git.sync(initial, browser_login=False)
        self.assertEqual(index.read_bytes(), original)
        self.assertFalse(sync_git._has_commits(initial))
        self.assertFalse(git(initial, "ls-files"))

    def test_cli_preserves_json_and_prioritizes_errors_over_scope_conflicts(self):
        self.f.write(self.a, "methods/topic.md", document("base", "A"))
        self.f.commit(self.a)
        self.f.write(self.b, "methods/topic.md", document("other"))
        self.f.publish()
        upstream = git(self.remote, "rev-parse", "HEAD")

        def cli(*args, code):
            proc = subprocess.run([sys.executable, "-B", str(CODE / "scripts/memoryctl.py"), *args],
                                  cwd=self.a.parent, capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, code, proc)
            return json.loads(proc.stdout)

        rows = cli("sync", "run", "personal", code=2)["results"]
        self.assertEqual(rows[0]["status"], "scope_conflict")
        self.assertIsNone(rows[0]["push"])
        # A second clone points at an unavailable local remote.
        cli("mount", "add", "other", "--path", str(self.b), "--mode", "ro", code=0)
        git(self.b, "remote", "set-url", "origin", str(self.a.parent / "missing.git"))
        rows = cli("sync", "run", "all", code=1)["results"]
        self.assertEqual({r["library"]: r["status"] for r in rows},
                         {"personal": "scope_conflict", "other": "error"})
        self.assertEqual(sync_git.sync_exit_code(list(reversed(rows))), 1)
        self.assertEqual(sync_git.sync_exit_code([{"skipped": True}, {"status": "ok"}]), 0)
        self.assertEqual(git(self.remote, "rev-parse", "HEAD"), upstream)

    def test_async_index_only_rebuild_is_a_success(self):
        for root, owner in ((self.a, "A"), (self.b, "B")):
            self.f.write(root, f"projects/device-{owner}.md", document("local", owner))
            sync_git.rebuild_index(root)
        self.f.commit(self.a)
        self.f.publish()
        worker = async_sync.AsyncSyncScheduler(debounce_seconds=0, max_retries=0)
        self.addCleanup(worker.shutdown)
        worker.enqueue(self.a, sync_config={"driver": "git", "auto_push": True})
        state = worker.wait_for_idle(self.a, timeout=20)
        self.assertEqual(state["status"], "success", state)
        self.assertTrue(state["result"]["pull"]["index_rebuilt"])
        self.assertEqual(state["result"]["pull"]["conflicts"], [])
        self.assertTrue(state["result"]["push"]["pushed"])
        self.assertEqual(git(self.a, "rev-parse", "HEAD"), git(self.remote, "rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
