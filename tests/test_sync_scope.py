"""Exercise logical-key scope conflicts using two real clones and an isolated bare remote."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))

import sync_git  # noqa: E402
from async_sync import AsyncSyncScheduler  # noqa: E402


def document(body, owner=""):
    scope = f'environment_id: "{owner}"\n' if owner else ""
    return f"---\nname: topic\n{scope}type: reference\n---\n\n# 示例\n\n第一段\n第二段\n第三段\n{body}\n"


def git(folder, *args):
    return subprocess.check_output(["git", *args], cwd=folder, text=True, stderr=subprocess.PIPE).strip()


class ScopeSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.remote = root / "remote.git"
        self.a, self.b = root / "a", root / "b"
        env = patch.dict(os.environ, {
            "HOME": str(root),
            "UNIFIED_MEMORY_ENV_ID": "A",
            "UNIFIED_MEMORY_STATE_DIR": str(root / "state"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Demo", "GIT_AUTHOR_EMAIL": "demo@example.org",
            "GIT_COMMITTER_NAME": "Demo", "GIT_COMMITTER_EMAIL": "demo@example.org",
        })
        env.start()
        self.addCleanup(env.stop)
        git(root, "init", "--bare", "-b", "main", str(self.remote))
        git(root, "clone", str(self.remote), str(self.a))
        self.write(self.a, "methods/topic.md", document("base"))
        self.write(self.a, "MEMORY.md", "# Test\n\n## L0 Rules\n")
        self.commit(self.a)
        git(self.a, "push", "-u", "origin", "main")
        git(root, "clone", str(self.remote), str(self.b))

    @staticmethod
    def write(folder, rel, content):
        path = folder / rel
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())

    @staticmethod
    def commit(folder):
        git(folder, "add", "--all")
        git(folder, "commit", "-m", "edit")

    def publish(self):
        self.commit(self.b)
        git(self.b, "push", "origin", "main")

    def assert_blocked(self, key):
        before = git(self.a, "rev-parse", "HEAD")
        upstream = git(self.remote, "rev-parse", "HEAD")
        status = git(self.a, "status", "--porcelain")
        files = {file: file.read_bytes() for file in self.a.rglob("*.md")}
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "scope_conflict", result)
        self.assertTrue(AsyncSyncScheduler._is_conflict(result))
        self.assertIsNone(result["push"])
        for value in (key, before[:12], upstream[:12], "另存"):
            self.assertIn(value, result["error"])
        self.assertEqual(git(self.a, "rev-parse", "HEAD"), before)
        self.assertEqual(git(self.remote, "rev-parse", "HEAD"), upstream)
        self.assertEqual(git(self.a, "status", "--porcelain"), status)
        self.assertEqual({file: file.read_bytes() for file in self.a.rglob("*.md")}, files)
        self.assertFalse((self.a / ".git/MERGE_HEAD").exists())

    def test_skill_overrides_remain_local_across_real_clones(self):
        import skills_hub

        self.write(self.a, "skills/custom/SKILL.md", "local helper")
        skills_hub.set_enabled(self.a / "skills", ["custom"], False, "codex")
        self.write(self.a, "methods/new.md", document("new"))
        self.assertEqual(sync_git.sync(self.a, browser_login=False)["status"], "ok")
        sync_git.pull(self.b)
        self.assertTrue((self.b / "methods/new.md").exists())
        self.assertFalse((self.b / "skills/custom/SKILL.md").exists())
        self.assertEqual(skills_hub.disabled_skills(self.b / "skills", "codex"), set())
        self.assertEqual(skills_hub.disabled_skills(self.a / "skills", "claude"), set())
        self.assertEqual(skills_hub.disabled_skills(self.a / "skills", "codex"), {"custom"})
        with patch.dict(os.environ, UNIFIED_MEMORY_STATE_DIR=str(self.b.parent / "other-state")):
            self.assertEqual(skills_hub.disabled_skills(self.a / "skills", "codex"), set())

    def test_nonoverlapping_header_and_body_would_merge_cleanly(self):
        self.write(self.a, "methods/topic.md", document("base", "A"))
        self.commit(self.a)
        self.write(self.b, "methods/topic.md", document("remote"))
        self.publish()
        # Git would ordinarily synthesize a scoped copy of the other device's text.
        git(self.a, "fetch", "origin")
        base = git(self.a, "merge-base", "HEAD", "origin/main")
        merged = git(self.a, "merge-tree", base, "HEAD", "origin/main")
        self.assertNotIn("<<<<<<<", merged)
        self.assert_blocked("topic")
        self.write(self.a, "methods/topic-a.md", document("local", "A"))
        self.write(self.a, "methods/topic.md", document("base"))
        self.assertEqual(sync_git.sync(self.a, browser_login=False)["status"], "ok")
        sync_git.pull(self.b)
        self.assertEqual((self.b / "methods/topic-a.md").read_text(), document("local", "A"))
        self.assertEqual((self.a / "methods/topic.md").read_text(), document("remote"))

    def test_moving_an_entry_while_another_clone_edits_it(self):
        self.write(self.a, "projects/topic.md", document("moved"))
        (self.a / "methods/topic.md").unlink()
        self.commit(self.a)
        self.write(self.b, "methods/topic.md", document("changed"))
        self.publish()
        self.assert_blocked("topic")

    def test_different_layers_same_casefolded_key_and_scope(self):
        self.write(self.a, "projects/Demo.md", document("left"))
        self.commit(self.a)
        self.write(self.b, "methods/demo.md", document("right"))
        self.publish()
        self.assert_blocked("demo")

    def test_uncommitted_new_note_conflicts_before_local_snapshot(self):
        self.write(self.a, "user-managed/demo.md", document("left", "A"))
        self.write(self.b, "user-managed/demo.md", document("right", "B"))
        self.publish()
        self.assert_blocked("demo")

    def test_bad_encoding_and_malformed_binding_on_shared_key_are_not_global(self):
        self.write(self.b, "methods/topic.md", document("remote"))
        self.publish()
        for invalid in (b"\xff\xfe", "---\nenvironment_id: A", "---\nenvironment_id:\n---\n",
                        "---\nenvironment_id: A\nenvironment_id: A\n---\n"):
            with self.subTest(invalid=invalid):
                self.write(self.a, "methods/topic.md", invalid)
                self.commit(self.a)
                self.assert_blocked("topic")

    def test_note_and_topic_with_the_same_name_remain_independent_and_fast_forward(self):
        self.write(self.a, "user-managed/shared.md", document("note", "A"))
        self.commit(self.a)
        self.write(self.b, "projects/shared.md", document("project", "B"))
        self.publish()
        self.assertEqual(sync_git.sync(self.a, browser_login=False)["status"], "ok")
        sync_git.pull(self.b)
        for folder in (self.a, self.b):
            self.assertIn('environment_id: "B"', (folder / "projects/shared.md").read_text())
            self.assertIn('environment_id: "A"', (folder / "user-managed/shared.md").read_text())

    def test_remote_deletion_of_same_scope_keeps_explicit_resolution(self):
        self.write(self.a, "methods/topic.md", document("local edit"))
        self.commit(self.a)
        (self.b / "methods/topic.md").unlink()
        self.publish()
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "needs_manual_merge", result)
        conflict = result["pull"]["conflicts"][0]
        self.assertEqual(conflict["kind"], "remote_deleted")
        sync_git.resolve_conflict(self.a, conflict["remote_copy"], "use_remote")
        self.assertFalse((self.a / "methods/topic.md").exists())

    def test_independent_entries_rebuild_the_physical_index_for_both_environments(self):
        for folder, owner in ((self.a, "A"), (self.b, "B")):
            self.write(folder, f"projects/device-{owner}.md", document("local", owner))
            sync_git.rebuild_index(folder)
        self.commit(self.a)
        self.publish()
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "ok", result)
        index = (self.a / "MEMORY.md").read_text()
        self.assertIn("projects/device-A.md", index)
        self.assertIn("projects/device-B.md", index)

    def test_text_conflicts_preserve_matching_scope_and_validate_custom_merge(self):
        self.write(self.a, "methods/new.md", document("left", "A"))
        self.commit(self.a)
        self.write(self.b, "methods/new.md", document("right", "A"))
        self.publish()
        result = sync_git.sync(self.a, browser_login=False)
        self.assertEqual(result["status"], "needs_manual_merge", result)
        copy = result["pull"]["conflicts"][0]["remote_copy"]
        for output in (document("global"), document("reassigned", "B")):
            with self.assertRaises(ValueError):
                sync_git.resolve_conflict(self.a, copy, "custom_merge", merged_content=output)
        self.assertTrue((self.a / copy).is_file())
        self.assertEqual((self.a / "methods/new.md").read_text(), document("left", "A"))
        sync_git.resolve_conflict(self.a, copy, "custom_merge", merged_content=document("combined", "A"))
        self.assertFalse((self.a / copy).exists())
        self.assertEqual((self.a / "methods/new.md").read_text(), document("combined", "A"))
        self.assertIn("methods/new.md", (self.a / "MEMORY.md").read_text())

    def test_conflicts_cannot_reassign_or_discard_other_environments(self):
        conflict = "methods/topic.conflict-20261212-111111.md"
        for local, remote, role in (("A", "B", "personal"), ("B", "B", "personal"), ("A", "A", "shared")):
            self.write(self.a, "methods/topic.md", document("local", local))
            self.write(self.a, conflict, document("remote", remote))
            for strategy in ("use_remote", "keep_local", "custom_merge"):
                with self.subTest(strategy=strategy, role=role, local=local, remote=remote):
                    with self.assertRaises(ValueError):
                        sync_git.resolve_conflict(self.a, conflict, strategy, library_role=role,
                                                  merged_content=document("merged", local))
                    self.assertEqual((self.a / "methods/topic.md").read_text(), document("local", local))
                    self.assertEqual((self.a / conflict).read_text(), document("remote", remote))
