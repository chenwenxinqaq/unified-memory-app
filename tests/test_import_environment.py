"""A shared HOME must not conflate review queues, receipts or import targets."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
for directory in ("scripts", "manager", "mcp"):
    sys.path.insert(0, str(CODE / directory))

import memory_import  # noqa: E402
from manager import InvalidEntry, Library, approve_import  # noqa: E402


from unimem.app.import_service import inbox_state
from tests.native_page import view


class EnvironmentImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "library"
        self.root.mkdir()
        env = patch.dict(os.environ, HOME=str(self.home), UNIFIED_MEMORY_ENV_ID="A",
                         UNIFIED_MEMORY_STATE_DIR=str(self.home / "state"))
        env.start()
        self.addCleanup(env.stop)
        (self.root / "MEMORY.md").write_text("# M\n\n## L3\n", encoding="utf-8")
        (self.root / "projects").mkdir()
        self.lib = Library(self.root, "demo")
        self.note = self.home / ".claude/projects/demo/memory/note.md"
        self.note.parent.mkdir(parents=True)
        self.directory = memory_import.inbox(self.root, "claude")

    def pending(self):
        return memory_import.pending(self.root, "claude")

    def scan(self, text, increment=0):
        self.note.write_text(text, encoding="utf-8")
        stamp = 1_700_000_000 + increment
        os.utime(self.note, (stamp, stamp))
        return memory_import.import_memories(self.root, "claude", home=self.home)

    def approve(self, item, merge_target=""):
        draft = dict(layer="L3", title=item["title"], description="摘要", body=item["body"])
        return approve_import(self.lib, "claude", item["id"], memory_import.revision(item), draft,
                              merge_target=merge_target)

    def test_read_only_personal_library_cannot_acknowledge_candidates(self):
        library = Library(self.root, "Read only", mode="ro")
        with patch.object(memory_import, "review_lock") as lock:
            with self.assertRaises(InvalidEntry):
                approve_import(library, "claude", "test", "revision", {})
            lock.assert_not_called()
        self.assertIn("error", inbox_state(library, "claude"))

    def test_snapshot_sends_only_selected_body_and_preserves_retry_fields(self):
        memory_import.import_text(self.root, "claude", "First", "selected body")
        memory_import.import_text(self.root, "claude", "Second", "unrelated body")
        queue = inbox_state(self.lib, "claude")
        self.assertEqual(queue["total"], 2)
        self.assertNotIn("selected body", json.dumps(queue))
        selected = next(row["id"] for row in queue["rows"] if row["title"] == "First")
        detail = inbox_state(self.lib, "claude", selected, "selected body")
        self.assertEqual(len(detail["rows"]), 1)
        self.assertEqual(detail["candidate"]["body"], "selected body")
        self.assertNotIn("unrelated body", json.dumps(detail))
        draft = {"title": "draft", "body": "</textarea><script>example</script>", "layer": "L4"}
        retry = inbox_state(self.lib, "claude", selected, draft=draft)
        self.assertTrue(retry["candidate"]["retry"])
        html = view("inbox", retry, lang="en")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("Review and categorize", html)
        self.assertIn('value="L4" checked', html)

    def test_switching_environment_isolates_identical_drafts_and_receipts(self):
        memory_import.import_text(self.root, "claude", "转录", "原文")
        first, = self.pending()
        self.assertEqual(first["environment_id"], "A")
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
            self.assertEqual(self.pending(), [])
            with self.assertRaises(ValueError):
                memory_import.read_candidate(self.root, "claude", first["id"])
            with self.assertRaises(ValueError):
                memory_import.mark_approved(self.root, "claude", first, "projects/x.md")
            self.assertEqual(memory_import.import_text(self.root, "claude", "转录", "原文")["added"], 1)
            other, = self.pending()
            self.assertNotEqual(first["id"], other["id"])
            saved = self.approve(other)
            self.assertEqual(self.lib.read_topic(saved).environment_id, "B")
        self.assertEqual(self.pending(), [first])
        self.assertNotEqual(self.approve(first), saved)

    def test_file_scans_and_unfiled_status_follow_own_receipt(self):
        self.scan("初版")
        first, = self.pending()
        saved = self.approve(first)
        self.assertEqual(memory_import.unfiled_sources("claude", self.root, self.home), [])
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
            self.assertEqual(memory_import.unfiled_sources("claude", self.root, self.home), [str(self.note)])
            self.assertEqual(self.scan("第二版", 1)["added"], 1)
            other, = self.pending()
            self.assertNotIn("previously_approved", other)
        for version in (2, 3):
            self.assertEqual(self.scan(f"第 {version} 版", version)["updated"], 1)
            reopened, = self.pending()
            self.assertEqual(reopened["previously_approved"], saved)
        self.assertEqual(self.approve(reopened), saved)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
            self.assertEqual(self.pending(), [other])

    def test_legacy_draft_requires_review_before_any_refresh(self):
        item = memory_import._candidate("claude", str(self.note), 1_700_000_000, "旧文", "Claude Code")
        self.directory.mkdir(parents=True)
        path = self.directory / (item["id"] + ".json")
        path.write_text(json.dumps(item), encoding="utf-8")
        self.assertEqual(self.scan("新文", 1)["updated"], 0)
        self.assertEqual(self.pending(), [item])
        saved = self.approve(item)
        self.assertEqual(self.lib.read_topic(saved).environment_id, "A")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["environment_id"], "A")
        self.assertEqual(self.scan("新文", 1)["updated"], 1)
        reopened, = self.pending()
        self.assertEqual(reopened["previously_approved"], saved)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
            self.assertEqual(self.pending(), [])
            self.assertEqual(self.scan("新文", 1)["added"], 1)

    def test_legacy_receipt_keeps_old_semantics_without_carrying_a_target(self):
        self.directory.mkdir(parents=True)
        legacy_id = "claude-import-" + sha256(str(self.note).encode()).hexdigest()[:32]
        path = self.directory / (legacy_id + ".json")
        old = {"approved": f"projects/{legacy_id}.md"}
        path.write_text(json.dumps(old), encoding="utf-8")
        self.scan("新版本")
        self.assertEqual(self.pending(), [])
        old["source_date"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(self.scan("新版本")["updated"], 1)
        new, = self.pending()
        self.assertNotEqual(new["id"], legacy_id)
        self.assertNotIn("previously_approved", new)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), old)

    def test_foreign_and_global_targets_cannot_swallow_local_imports(self):
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
            foreign = self.lib.save_topic("", "", "L3", "外部", "摘要", "旧文", slug="other")
        public = self.lib.save_topic("", "", "L3", "公共", "摘要", "旧文", slug="all", scope="global")
        self.scan("仅当前环境")
        item, = self.pending()
        for target in (foreign, public):
            with self.assertRaises(InvalidEntry):
                self.approve(item, target)
            self.assertEqual(self.lib.read_topic(target).body, "旧文")
            self.assertEqual(self.pending(), [item])
        saved = self.approve(item)
        topic = self.lib.read_topic(saved)
        self.lib.save_topic(saved, topic.revision, "L3", "公开", "摘要", "通用版", scope="global")
        self.scan("本机新版", 1)
        reopened, = self.pending()
        with self.assertRaises(InvalidEntry):
            self.approve(reopened)
        self.assertEqual(self.pending(), [reopened])
        self.assertEqual(self.lib.read_topic(saved).body, "通用版")

    def test_different_imports_can_merge_without_replacing_original(self):
        saved = self.lib.save_topic("", "", "L3", "原文", "摘要", "保留我", slug="existing")
        self.scan("文件初稿")
        item, = self.pending()
        self.approve(item, saved)
        for body in ("第一条粘贴", "第二条粘贴"):
            memory_import.import_text(self.root, "claude", "标题", body)
            item, = self.pending()
            self.approve(item, saved)
        self.scan("文件新版", 1)
        changed, = self.pending()
        self.assertNotIn("previously_approved", changed)
        self.assertNotEqual(self.approve(changed), saved)
        previous = self.lib.read_topic(saved).body
        for text in ("保留我", "文件初稿", "第一条粘贴", "第二条粘贴"):
            self.assertIn(text, previous)

    def test_refresh_preserves_other_import_and_allows_explicit_append(self):
        self.scan("初稿")
        topic = self.approve(self.pending()[0])
        memory_import.import_text(self.root, "claude", "另一份", "保留补充")
        self.approve(self.pending()[0], merge_target=topic)
        before = self.lib.read_topic(topic)
        self.scan("新稿", 1)
        self.scan("再次更新", 2)
        reopened, = self.pending()
        with self.assertRaisesRegex(InvalidEntry, "另存"):
            self.approve(reopened)
        self.assertEqual(self.lib.read_topic(topic), before)
        self.assertEqual(self.pending(), [reopened])
        html = view("inbox", inbox_state(self.lib, "claude", reopened["id"], "", {}), "token")
        self.assertIn("保留补充", html)
        self.assertIn("追加", html)
        self.assertEqual(self.approve(reopened, merge_target=topic), topic)
        updated = self.lib.read_topic(topic).body
        self.assertIn("保留补充", updated)
        self.assertIn("再次更新", updated)
        self.scan("下一次导入", 3)
        with self.assertRaises(InvalidEntry):
            self.approve(self.pending()[0])
        self.assertEqual(self.lib.read_topic(topic).body, updated)

    def test_receipt_version_excludes_an_edit_after_the_file_was_saved(self):
        self.scan("原文")
        original = memory_import.mark_approved

        def interleave(root, client, item, path, **kwargs):
            current = self.lib.read_topic(path)
            self.lib.save_topic(path, current.revision, "L3", "改后", "摘要", "人工编辑")
            original(root, client, item, path, **kwargs)

        with patch.object(memory_import, "mark_approved", side_effect=interleave):
            saved = self.approve(self.pending()[0])
        self.scan("来源变化", 1)
        reopened, = self.pending()
        with self.assertRaises(InvalidEntry):
            self.approve(reopened)
        separate = self.approve(reopened, merge_target=":new:")
        self.assertNotEqual(separate, saved)
        self.assertEqual(self.lib.read_topic(saved).body, "人工编辑")
        self.scan("另存后再更新", 2)
        self.assertEqual(self.approve(self.pending()[0]), separate)
        self.assertIn("另存后再更新", self.lib.read_topic(separate).body)

    def test_moved_and_recreated_import_target_are_not_replaced(self):
        self.lib.index.write_text("# M\n\n## L1\n\n## L3\n", encoding="utf-8")
        self.scan("原文")
        topic = self.approve(self.pending()[0])
        current = self.lib.read_topic(topic)
        moved = self.lib.save_topic(topic, current.revision, "L1", "迁层", "摘要", current.body)
        self.scan("改版", 1)
        reopened, = self.pending()
        with self.assertRaises(InvalidEntry):
            self.approve(reopened)
        self.assertEqual(current.body, self.lib.read_topic(moved).body)
        self.lib.delete_topic(moved, self.lib.read_topic(moved).revision)
        with self.assertRaises(InvalidEntry):
            self.approve(reopened)
        self.lib.save_topic("", "", "L3", "重建", "摘要", "其他条目", slug=current.slug)
        with self.assertRaises(InvalidEntry):
            self.approve(reopened)
        self.assertEqual(self.lib.read_topic(topic).body, "其他条目")
        self.assertEqual(self.pending(), [reopened])

    def test_legacy_receipt_without_a_target_revision_requires_explicit_review(self):
        self.scan("旧版")
        item, = self.pending()
        saved = self.approve(item)
        path = self.directory / (item["id"] + ".json")
        receipt = json.loads(path.read_text())
        self.assertEqual(receipt.pop("target_revision"), self.lib.read_topic(saved).revision)
        path.write_text(json.dumps(receipt))
        self.scan("新版", 1)
        with self.assertRaises(InvalidEntry):
            self.approve(self.pending()[0])
        self.assertIn("旧版", self.lib.read_topic(saved).body)
        self.assertEqual(len(self.pending()), 1)

    def test_stopped_receipt_write_can_retry_without_losing_edits(self):
        self.scan("原文")
        item, = self.pending()
        with patch.object(memory_import, "mark_approved", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.approve(item)
        saved = self.approve(item)
        self.assertEqual(self.pending(), [])
        self.scan("新稿", 1)
        self.assertEqual(self.approve(self.pending()[0]), saved)


if __name__ == "__main__":
    unittest.main()
