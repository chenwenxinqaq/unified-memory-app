"""Supplemental retrieval is deliberately weaker than ordinary lexical evidence."""
from datetime import date, timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
for part in ("manager", "mcp", "scripts", "tests"):
    sys.path.insert(0, str(CODE / part))

from unimem.app.browse import MemoryFilters, MemoryResults
import entry_fields
from memory_library import Library
from test_search_resilience import _store
import unimem_engine as engine


class RecallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_ENV_ID="Mac-Work",
                         UNIFIED_MEMORY_STATE_DIR=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(self.root, "personal")
        entry_fields.configure(self.store.root, terms=True)
        self.query = "青禾什么时候上线"
        self.lib = Library(self.store.root, "demo")

    def web(self, query, **params):
        f = MemoryFilters(q=query, **params)
        topics = {p: t for p, t in self.lib.read_index()[1].items() if f.accepts(t, self.lib, "Mac-Work")}
        return MemoryResults(self.lib, topics, [], f)

    def test_exact_alias_survives_many_weak_hits_without_granting_authority(self):
        self.store.upsert_entry("L0", "release", "发送条件", "核对负责人", "等待审批。见 methods/guide.md。",
                                aliases=[self.query])
        for i in range(12):
            self.store.upsert_entry("L1", f"weak-{i}", f"青禾相关事项 {i}", "上线前准备", "仅供参考")
        before = self.store.search(self.query, limit=5)
        self.assertEqual(len(before), 5)
        self.assertTrue(all(h["match"] != "full" and h["layer"] == "L1" for h in before))
        entry_fields.configure(self.store.root, recall=True)
        after = self.store.search(self.query, limit=5)
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[2:], before[1:4])
        hit = after[1]
        self.assertEqual((hit["layer"], hit["match"], hit["matched_via"]), ("L0", "fuzzy", "alias"))
        self.assertTrue(hit["suggestion"])
        self.assertFalse({"see_also", "promoted"} & set(hit))
        self.assertEqual(engine.compact_search_hit(hit)["matched_via"], "alias")
        self.assertEqual([h for h in hit if h.startswith("_")], [])
        self.assertEqual(self.store.search(self.query, limit=1), before[:1])
        narrow = self.store.search(self.query, layer="L0")
        self.assertEqual(narrow[0]["matched_via"], "alias")
        self.assertEqual(len(narrow), 1)
        web = self.web(self.query)
        self.assertEqual(web.rows[1][2].path, hit["path"])
        self.assertEqual(web.matched_via[id(web.rows[1][2])], "alias")
        self.assertEqual(len(web.rows), web.layers[""])
        self.assertEqual(self.store._similar_entries(self.query, "other"), [])
        entry_fields.configure(self.store.root, recall=False)
        self.assertEqual(self.store.search(self.query, limit=5), before)

    def test_full_match_in_another_mount_vetoes_all_supplemental_paths(self):
        entry_fields.configure(self.store.root, recall=True)
        self.store.upsert_entry("L2", "plain", "普通条目", "笔记", "摘要", aliases=["short orbit"])
        other = _store(self.root, "other")
        other.upsert_entry("L1", "orbit", "short orbit", "文档", "手册")
        self.assertEqual(self.store.search("ＳＨＯＲＴ  Orbit?")[0]["matched_via"], "alias")
        hits = engine.WorkspaceStore.search_stores([self.store, other], "short orbit")
        self.assertEqual([(h["library"], h["match"]) for h in hits], [("other", "full")])
        self.store.upsert_entry("L1", "orbit", "short orbit", "文档", "手册")
        web = self.web("short orbit")
        self.assertFalse(web.matched_via)
        self.assertEqual(len(web.rows), web.layers[""])
        self.assertEqual(web.layers["L2"], 0)
        self.assertEqual(self.store.search("short orbit")[0]["match"], "full")

    def test_expiry_temporal_history_and_other_environment_never_supply_terms(self):
        entry_fields.configure(self.store.root, recall=True)
        self.store.upsert_entry("L3", "past", "快照", "摘要", "正文", aliases=["never expired"],
                                valid_until=str(date.today() - timedelta(days=1)))
        self.store.upsert_entry("L4", "old", "历史", "摘要", "正文", aliases=["never archived"])
        self.store.upsert_entry("L2", "local", "偏好", "摘要", "正文", aliases=["never portable"])
        for q in ["never expired", "never archived", "最近 never portable"]:
            self.assertFalse(self.store.search(q, include_archived=True, include_expired=True))
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="Linux-Lab"):
            self.assertFalse(self.store.search("never portable"))
            self.assertFalse(self.web("never portable", env="other").rows)

    def test_keyword_anchors_and_generic_questions(self):
        terms = engine.RetrievalTerms(self.store.root, engine.plan_query("青禾发布窗口"))
        entry_fields.configure(self.store.root, recall=True)
        self.assertEqual(terms.match([], ["青禾", "发布窗口"], "青禾排期", ""), "keywords")
        self.assertFalse(terms.match([], ["青禾发", "发布窗口"], "青禾发布", ""))
        self.assertFalse(terms.match([], ["青禾", "发布窗口"], "无关", ""))
        q = "什么时候上线"
        self.assertFalse(engine.RetrievalTerms(self.store.root, engine.plan_query(q)).match([q], [], "青禾", ""))
        self.store.upsert_entry("L1", "answer", "服务文档", "参考", "手册",
                                aliases=["short orbit"], keywords=["服务文档", "排期"])
        entry_fields.configure(self.store.root, recall=True)
        self.assertFalse(self.store.search("short orbit additional"))
        self.assertFalse(self.store.search("short"))
