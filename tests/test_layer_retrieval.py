"""Layer-aware task retrieval must not change the corpus, scores or trust boundary."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_search_resilience import _store, mcp_server as server
import unimem_engine as engine


class LayerRetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        env = patch.dict(os.environ, HOME=temp.name, UNIFIED_MEMORY_ENV_ID="A",
                         UNIFIED_MEMORY_ROOT=str(base / "personal"), UNIFIED_MEMORY_CONFIG_DIR=str(base / "config"),
                         UNIFIED_MEMORY_STATE_DIR=str(base / "state"), UNIFIED_MEMORY_SEARCH_RANKER="legacy")
        env.start()
        self.addCleanup(env.stop)
        self.personal = _store(base, "personal")
        self.team = _store(base, "team")
        self.team.role = "shared"
        self.ws = server.WorkspaceStore(self.personal.root, home=base)
        self.addCleanup(self.ws.shutdown)
        self.ws._stores["team"] = self.team
        self.topic = "星海 发布"

    def add(self, layer, slug, title=None, summary="其他", body="其他", team=False, **kw):
        st = self.team if team else self.personal
        return st.upsert_entry(layer, slug, title or self.topic, summary, body, scope="global", **kw)

    def projects(self, n=7):
        for i in range(n):
            self.add("L3", f"snapshot-{i}", summary=self.topic, body=self.topic)

    def test_default_prefix_and_unchanged_scores_across_limits(self):
        self.add("L0", "constraint")
        self.add("L1", "procedure")
        self.add("L2", "preference")
        self.projects()
        for st in (self.personal, self.ws):
            hits = st.search(self.topic)
            self.assertEqual([r["layer"] for r in hits[:4]], ["L3", "L0", "L1", "L2"])
            # The Markdown heading is also part of the searchable body.
            self.assertEqual([r["score"] for r in hits[:4]], [30, 20, 20, 20])
            self.assertEqual([r["layer"] for r in hits if r.get("promoted")], ["L0", "L1", "L2"])
            self.assertFalse(any(k.startswith("_") for r in hits for k in r))
            for limit in (1, 2, 3, 5, 10):
                self.assertEqual(st.search(self.topic, limit=limit), hits[:limit])
        self.assertTrue(all(r["layer"] == "L3" for r in self.personal.similar_entries(self.topic)))

    def test_only_ordinary_task_queries_promote(self):
        self.add("L0", "rules")
        self.projects()
        for st in (self.personal, self.ws):
            for args in ({"query": ""}, {"query": "最近"}, {"query": "最近 " + self.topic},
                         {"query": self.topic, "layer": "L0"}, {"query": self.topic, "include_archived": True},
                         {"query": self.topic, "include_expired": True}):
                hits = st.search(**args)
                self.assertTrue(hits)
                self.assertFalse(any("promoted" in r for r in hits))
            self.assertEqual(st.search(self.topic, layer="L0")[0]["ref"], "constraints/rules.md")

    def test_weak_or_incidental_hits_cannot_displace_projects(self):
        self.topic = "git 缓存"
        self.add("L0", "unrelated", title="digital 缓存", summary="digital 缓存")
        self.add("L1", "body", title="其他项目", body=self.topic)
        self.add("L2", "partial", title="缓存设置", summary="缓存设置")
        self.add("L1", "too-weak", title="会话规则", summary=self.topic)
        self.projects()
        for query in (self.topic, "缓存", "git"):
            hits = self.ws.search(query, limit=5)
            self.assertEqual([r["layer"] for r in hits], ["L3"] * 5)
            self.assertFalse(any(r.get("promoted") for r in hits))
        self.add("L1", "workflow", title="git-cache 缓存")
        self.assertEqual(self.ws.search(self.topic, limit=2)[1]["ref"], "methods/workflow.md")

    def test_shared_top_hit_does_not_replace_a_personal_check(self):
        for layer in ("L0", "L2"):
            self.topic = "海星 发布" + layer
            self.add(layer, "shared-" + layer, summary=self.topic, body=self.topic, team=True)
            self.add(layer, "mine-" + layer)
            for i in range(6):
                self.add("L3", f"{layer}-project-{i}", body=self.topic)
            top = self.ws.search(self.topic, limit=2)
            self.assertEqual([h["trust"] for h in top], ["shared", "personal"])
            self.assertEqual([h["layer"] for h in top], [layer, layer])
            self.assertTrue(top[1]["promoted"])

    def test_cross_library_citations_use_the_final_selection_and_qualified_refs(self):
        self.add("L1", "recipe", title="其他指南")
        self.add("L1", "recipe", team=True)
        self.add("L3", "leader", summary=self.topic, body=self.topic + " methods/recipe.md projects/detail.md")
        self.add("L3", "detail")
        top = self.ws.search(self.topic, limit=2)
        self.assertEqual([r["ref"] for r in top], ["projects/leader.md", "team:methods/recipe.md"])
        self.assertEqual([r["ref"] for r in top[0]["see_also"]], ["methods/recipe.md", "projects/detail.md"])
        self.assertNotIn("see_also", top[1])
        top = self.ws.search(self.topic, limit=3)
        self.assertEqual([r["ref"] for r in top[0]["see_also"]], ["methods/recipe.md"])

    def test_empty_mount_does_not_change_ties_for_substring_only_bm25(self):
        self.add("L1", "exact", title="docker", summary="docker", body="docker")
        self.add("L1", "weaker", title="docker")
        single = self.personal.search("dock", ranker="bm25f", limit=1)
        self.assertEqual(single[0]["ref"], "methods/exact.md")
        self.assertEqual(self.ws.search("dock", ranker="bm25f", limit=1), single)

    def test_a_natural_second_place_is_not_counted_as_a_promotion(self):
        self.add("L0", "rules")
        self.projects(1)
        hits = self.ws.search(self.topic)
        self.assertEqual([r["layer"] for r in hits], ["L3", "L0"])
        self.assertNotIn("promoted", hits[1])

    def test_preference_query_keeps_personal_preference_in_three_hit_budget(self):
        self.topic = "周报 偏好"
        self.add("L0", "redaction")
        self.add("L1", "guide")
        self.add("L2", "format")
        self.projects()
        _, hits = server._handle_tool_call(self.ws, "memory_search", {
            "query": self.topic, "compact": True, "limit": 3,
        })
        self.assertEqual([h["layer"] for h in hits], ["L3", "L0", "L2"])
        self.assertTrue(hits[2]["promoted"])

    def test_stale_project_never_gets_a_reserved_place(self):
        with patch.object(engine, "now_iso", return_value="2001-01-01T10:00:00+00:00"):
            self.add("L3", "stale", verified_at="2001-01-01")
        self.assertTrue(self.personal.read_entry("projects/stale.md")["stale"])
        for i in range(6):
            self.add("L1", f"guide-{i}", summary=self.topic)
        self.assertEqual([r["layer"] for r in self.ws.search(self.topic, limit=5)], ["L1"] * 5)
        self.add("L3", "current")
        self.assertEqual(self.ws.search(self.topic)[1]["ref"], "projects/current.md")

    def test_old_and_new_read_forms_identify_only_entry_layers(self):
        self.add("L1", "guide", body="## 复核\n\n说明")
        self.assertEqual(self.personal.read_entry("methods/guide.md", section="复核")["layer"], "L1")
        (self.personal.root / "user-managed" / "old.md").write_text("# 手记\n", encoding="utf-8")
        self.assertEqual(self.personal.read_entry("user-managed/old.md", outline=True)["layer"], "L2")
        self.assertNotIn("layer", self.personal.read_entry("MEMORY.md"))
        for rel in ["methods/README.md", "methods/doc/tutorial.md"]:
            path = self.personal.root / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text("# Example", encoding="utf-8")
            self.assertNotIn("layer", self.personal.read_entry(rel))


if __name__ == "__main__":
    unittest.main()
