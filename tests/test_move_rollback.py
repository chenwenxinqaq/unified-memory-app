"""Fail the final file removal after a move has written both destination and index."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "tests")]

from memory_library import Library
from test_search_resilience import _store


class MoveRollbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = (base / "personal").resolve()
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_ENV_ID="env-a",
                         UNIFIED_MEMORY_ROOT=str(self.root), UNIFIED_MEMORY_CONFIG_DIR=str(base / "config"),
                         UNIFIED_MEMORY_STATE_DIR=str(base / "state"))
        env.start()
        self.addCleanup(env.stop)
        _store(base, "personal")
        self.library = Library(self.root, "个人库")
        self.store = self.library.store
        self.source = self.store.upsert_entry("L1", "source", "来源", "原摘要", "原正文")
        self.keep = self.store.upsert_entry("L1", "keep", "保留", "保留摘要", "保留正文")
        for path in self.root.rglob("*.md"):
            path.write_bytes(path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))

    def snapshot(self):
        return {path: path.read_bytes() for path in self.root.rglob("*.md")}

    @contextmanager
    def denied_removal(self, destination):
        before = self.snapshot()
        unlink = Path.unlink

        def deny_source(path, *args, **kwargs):
            if path == self.root / self.source["path"]:
                self.assertTrue((self.root / destination).is_file())
                self.assertIn(destination, self.store.parse_index())
                self.assertNotIn(self.source["path"], self.store.parse_index())
                raise PermissionError("cannot remove source")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", deny_source), patch.object(self.store, "_maybe_auto_commit") as commit, \
                patch.object(self.store, "_enqueue_async_sync") as sync, \
                self.assertRaisesRegex(PermissionError, "cannot remove source"):
            yield
        commit.assert_not_called()
        sync.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_l0_promotion_keeps_proposal_and_original_index_on_failure(self):
        self.store.upsert_entry("L0", "source", body="约束", require_l0_approval=True)
        proposal, = self.store.list_l0_proposals()
        with self.denied_removal("constraints/source.md"):
            self.store.approve_l0_proposal(proposal["id"], proposal["revision"])
        self.assertEqual(self.store.list_l0_proposals(), [proposal])
        self.store.approve_l0_proposal(proposal["id"], proposal["revision"])
        self.assertNotIn(self.source["path"], self.store.parse_index())
        self.assertIn("constraints/source.md", self.store.parse_index())
        self.assertFalse((self.root / self.source["path"]).exists())
        self.assertEqual(self.store.list_l0_proposals(), [])

    def test_editor_and_direct_move_roll_back(self):
        item = self.library.read_topic(self.source["path"])
        with self.denied_removal("projects/source.md"):
            self.library.save_topic(item.path, item.revision, "L3", item.title, item.description, item.body)
        with self.denied_removal("projects/source.md"):
            self.store.upsert_entry("L3", "source", body="新正文")

    def test_archive_and_merge_preserve_original_bytes(self):
        with self.denied_removal("archive/source.md"):
            self.store.archive_entry("source")
        with self.denied_removal("archive/source.md"):
            self.store.merge_and_archive(self.keep["path"], self.source["path"], "L1", "合并正文",
                                         keep_version=self.keep["updated_at"], source_version=self.source["updated_at"])
