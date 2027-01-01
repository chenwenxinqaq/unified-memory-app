"""L0 approvals must recheck the same source and destination index rows."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "manager", "tests")]

import l0_guard
from memory_library import Library
from test_search_resilience import _store
from unimem.app.review_service import proposal_state, review_proposal


class ProposalIndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "personal"
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_ENV_ID="env-a",
                         UNIFIED_MEMORY_ROOT=str(self.root), UNIFIED_MEMORY_CONFIG_DIR=str(base / "config"),
                         UNIFIED_MEMORY_STATE_DIR=str(base / "state"))
        env.start()
        self.addCleanup(env.stop)
        _store(base, "personal")
        self.lib = Library(self.root, "个人库")
        self.store = self.lib.store
        self.index = self.store.index_path

    def stage(self):
        self.store.upsert_entry("L0", "policy", "规则", "新摘要", "拟生效正文", require_l0_approval=True)
        item, = self.store.list_l0_proposals()
        return item

    def snapshot(self):
        return {path: path.read_bytes() for directory in (self.root, self.store.trash_dir)
                for path in directory.rglob("*.md")}

    def assert_blocked(self, item, **edit):
        before = self.snapshot()
        fields = dict(proposal_id=item["id"], revision=item["revision"])
        card = proposal_state("primary", self.lib, item["id"])
        self.assertTrue(card["stale"])
        self.assertTrue(card["writable"])
        self.assertNotIn("body", card)
        self.assertNotIn("before", card)
        with self.assertRaisesRegex(ValueError, "索引"):
            review_proposal("primary", self.lib, dict(op="approve", **fields, **edit))
        with self.assertRaisesRegex(ValueError, "索引"):
            self.store.approve_l0_proposal(item["id"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.list_l0_proposals(), [item])

    def test_index_only_edit_after_preview_does_not_overwrite_or_consume(self):
        self.store.upsert_entry("L0", "policy", "旧标题", "旧摘要", "原正文")
        item = self.stage()
        edit = dict(title="规则", description="新摘要", body="人工修订")
        fields = dict(proposal_id=item["id"], revision=item["revision"], op="preview", **edit)
        _, digest = review_proposal("primary", self.lib, fields)
        self.index.write_text(self.index.read_text().replace("旧摘要", "单独修改的索引摘要"))
        self.assert_blocked(item, preview_digest=digest, **edit)
        with self.assertRaisesRegex(ValueError, "索引"):
            review_proposal("primary", self.lib, fields)

    def test_create_and_move_cover_destination_source_and_duplicate_rows(self):
        initial = self.index.read_text()
        item = self.stage()
        self.index.write_text(initial.replace("## L0", "## L0\n- [新行](constraints/policy.md)"))
        self.assert_blocked(item)
        self.index.write_text(initial)
        self.store.upsert_entry("L1", "policy", "旧标题", "旧摘要", "原正文")
        item = self.stage()
        staged = self.index.read_text()
        for changed in (staged.replace("旧标题", "改标题"),
                        staged.replace("## L2", "- [重复](methods/policy.md)\n## L2"),
                        staged.replace("## L0", "## L0\n- [目标](constraints/policy.md)"),
                        staged.replace("## L1", "## L3"),
                        staged.replace("## L0", "## 其他")):
            with self.subTest(changed=changed):
                self.index.write_text(changed)
                self.assert_blocked(item)
        self.index.write_text(staged)
        self.store.upsert_entry("L1", "another", "无关", "其他摘要", "其他内容")
        self.store.approve_l0_proposal(item["id"])
        self.assertIn("其他摘要", self.index.read_text())
        self.assertIn("constraints/policy.md", self.index.read_text())
        self.assertNotIn("methods/policy.md", self.index.read_text())

    def test_legacy_pending_proposal_can_be_rejected_or_replaced(self):
        slot = l0_guard.queue_dir(self.root) / (l0_guard.proposal_id_for_name("policy") + ".json")
        for reject in (True, False):
            item = self.stage()
            del item["base_index_digest"]
            item["revision"] = l0_guard.proposal_revision(item)
            slot.write_text(json.dumps(item))
            self.assert_blocked(item)
            if reject:
                self.store.reject_l0_proposal(item["id"], item["revision"])
                self.assertEqual(self.store.list_l0_proposals(), [])
        fresh = self.stage()
        self.assertNotEqual(fresh["id"], item["id"])
        self.store.approve_l0_proposal(fresh["id"])
        self.assertEqual(self.store.list_l0_proposals(), [])
