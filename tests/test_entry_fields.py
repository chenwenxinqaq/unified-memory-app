"""Mixed-client fixtures. No real installation or memory library is consulted."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "manager", "mcp", "tests")]

import entry_fields
from memory_library import Library
from memory_entries import Entry
from entry_metadata import parse_frontmatter
from test_search_resilience import _store


class FieldCompatibilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        env = patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="env-a", UNIFIED_MEMORY_STATE_DIR=str(base / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(base, "personal")
        self.lib = Library(self.store.root, "personal")

    def inject(self, header, *, note=False):
        result = self.store.upsert_entry("L1", "demo", "标题", "摘要", "正文", user_managed=note)
        path = self.store.root / result["path"]
        path.write_text(path.read_text().replace("---\n", "---\n" + header + "\n", 1))
        return path

    def test_read_append_verify_move_archive(self):
        path = self.inject('aliases: ["青禾何时上线"]\nkeywords: ["青禾", "发布窗口"]\nupdated_by: "codex"')
        before = entry_fields.preserved(parse_frontmatter(path.read_text())[0])
        self.assertEqual(self.lib.read_index()[1]["methods/demo.md"].aliases, ("青禾何时上线",))
        self.assertEqual(self.lib.read_topic("methods/demo.md").keywords, ("青禾", "发布窗口"))
        self.lib.verify_topic("methods/demo.md")
        self.store.upsert_entry("L1", "demo", body="追加", mode="append")
        self.store.upsert_entry("L3", "demo", body="补充", section="状态")
        archived = self.store.archive_entry("demo")
        self.assertEqual(entry_fields.preserved(parse_frontmatter(
            (self.store.root / archived["to"]).read_text())[0]), before)

    def test_user_note_preserves_arrays(self):
        path = self.inject('aliases: ["青禾何时上线"]\nupdated_by: "user"', note=True)
        entry = Entry.from_file("demo", path.read_bytes())
        self.assertEqual(entry.aliases, ("青禾何时上线",))
        self.assertEqual(parse_frontmatter(entry.markdown())[0]["updated_by"], "user")
        self.store.upsert_entry("L1", "demo", body="追加", mode="append", user_managed=True)
        self.assertEqual(Entry.from_file("demo", path.read_bytes()).aliases, entry.aliases)

    def test_bad_metadata_does_not_change_scope_or_get_rewritten(self):
        path = self.inject('aliases: ["青禾"]\naliases: ["青禾何时上线"]')
        original = path.read_bytes()
        meta, _ = parse_frontmatter(original.decode())
        self.assertEqual(meta["environment_id"], "env-a")
        self.assertNotIn("aliases", meta)
        with self.assertRaises(ValueError):
            self.store.upsert_entry("L1", "demo", body="追加", mode="append")
        self.assertEqual(original, path.read_bytes())
        for bad in ('"not an array"', '[""]', '["项目"]', '[3]', '["a\\nb"]', '["x"', '["' + "x"*49 + '"]'):
            with self.subTest(bad=bad):
                meta, _ = parse_frontmatter("---\naliases: " + bad + "\nenvironment_id: \"env-b\"\n---\n")
                self.assertTrue(meta["_invalid_fields"])
                self.assertEqual(meta["environment_id"], "env-b")
