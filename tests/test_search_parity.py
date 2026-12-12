"""The Web manager search box and MCP memory_search must agree on matches and scores."""

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "tests"))

import server as mcp_server  # noqa: E402
import unimem_engine as engine  # noqa: E402
from manager import Library, filter_and_score, top_hit_citations  # noqa: E402
from test_search_resilience import _store  # noqa: E402


class SearchParityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(Path(tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(Path(tmp.name), "personal")
        write = self.store.upsert_entry
        write("L1", "recipe", "打包步骤", "生成包", "记录构建过程。")
        write("L3", "handbook", "版本手册", "使用方式", "见 methods/recipe.md。")
        write("L3", "deploy-notes", "部署记录", "上线情况", "本周完成 docker 镜像构建。")
        write("L2", "tone", "回复风格", "简洁", "先给结论。")
        self.library = Library(self.store.root, "demo")

    def manager_rows(self, q):
        _, topics = self.library.read_index()
        return topics, filter_and_score(self.library, topics, [], q, "", "active", "")

    def manager_hits(self, q):
        return sorted((item.path, score) for score, _, item in self.manager_rows(q)[1])

    def mcp_hits(self, q):
        return sorted((hit["path"], hit["score"]) for hit in self.store.search(q, limit=50, ranker="legacy"))

    def test_same_matches_and_scores_as_mcp_search(self):
        for q in ("版本手册", "打包流程", "docker", "构建", "最近 构建", "recipe", "不存在的词组", "a and the"):
            with self.subTest(q=q):
                self.assertEqual(self.manager_hits(q), self.mcp_hits(q))

    def set_updated(self, path, instant):
        # Store UTC timestamps so that the local day can differ from the ISO date.
        file = self.store.root / path
        stamp = instant.astimezone(timezone.utc).isoformat()
        text = re.sub(r"(?m)^updated_at: .*$", f'updated_at: "{stamp}"', file.read_text(encoding="utf-8"))
        file.write_text(text, encoding="utf-8")

    def assert_temporal_results(self, query, paths):
        _, hits = mcp_server._handle_tool_call(self.store, "memory_search", {"query": query})
        self.assertEqual([hit["path"] for hit in hits], paths, query)
        _, rows = self.manager_rows(query)
        self.assertEqual([(item.path, score) for score, _, item in rows],
                         [(hit["path"], hit["score"]) for hit in hits], query)

    def test_local_day_filters_updates_before_scoring_and_citations(self):
        midnight = datetime.combine(date.today(), datetime.min.time())
        self.set_updated("methods/recipe.md", midnight - timedelta(microseconds=1))
        self.set_updated("projects/handbook.md", midnight)
        self.set_updated("projects/deploy-notes.md", midnight - timedelta(days=1))
        self.set_updated("preferences/tone.md", midnight + timedelta(days=1))
        for q in ("今天", "今日工作？", "TODAY!", "今天的版本手册。"):
            self.assert_temporal_results(q, ["projects/handbook.md"])
        self.assert_temporal_results("昨天", ["methods/recipe.md", "projects/deploy-notes.md"])
        self.assert_temporal_results("昨天 docker", ["projects/deploy-notes.md"])
        self.assert_temporal_results("今天 docker", [])
        self.assert_temporal_results("昨天 版本手册", [])
        q = "今天 版本手册"
        topics, rows = self.manager_rows(q)
        self.assertFalse(top_hit_citations(self.library, topics, rows, q))
        self.assertNotIn("see_also", self.store.search(q)[0])

    def test_calendar_week_starts_monday_and_is_not_a_rolling_seven_days(self):
        today = date.today()
        monday = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
        self.set_updated("methods/recipe.md", monday - timedelta(microseconds=1))
        self.set_updated("projects/handbook.md", monday)
        self.set_updated("projects/deploy-notes.md", monday + timedelta(days=7, microseconds=-1))
        self.set_updated("preferences/tone.md", monday + timedelta(days=7))
        for q in ("本周", "这周做了什么？"):
            self.assert_temporal_results(q, ["projects/deploy-notes.md", "projects/handbook.md"])
        self.assert_temporal_results("本周 构建", ["projects/deploy-notes.md"])

    def test_recent_queries_keep_recency_order_and_compound_words_are_literal(self):
        self.set_updated("methods/recipe.md", datetime(2000, 1, 1))
        paths = [hit["path"] for hit in self.store.search("最近")]
        self.assertEqual(paths[-1], "methods/recipe.md")
        for q in ("最近进展？", "最新。", "recent work?", "latest!"):
            self.assert_temporal_results(q, paths)
        for q in ("TodaySync", "today_impl", "build-today", "today.md", "recently", "2026-12-04",
                  "今天 昨天", "今天和本周的构建"):
            plan = engine.plan_query(q)
            self.assertFalse(plan.temporal, q)
            self.assertEqual(plan.text, q)
        self.assertEqual(engine.plan_query("today framework").text, "framework")
        self.assertEqual(engine.plan_query("今天 记忆库").text, "记忆库")

    def test_experimental_rankers_agree_for_the_same_corpus(self):
        for ranker in ("bm25f", "hybrid"):
            with self.subTest(ranker=ranker), mock.patch.dict(os.environ, UNIFIED_MEMORY_SEARCH_RANKER=ranker):
                for query in ("docker", "最近 构建", "打包流程", "不存在"):
                    self.assertEqual(self.manager_hits(query),
                                     sorted((hit["path"], hit["score"]) for hit in self.store.search(query)))

    def test_related_procedure_title_is_found(self):
        self.assertEqual([path for path, _ in self.manager_hits("打包流程")], ["methods/recipe.md"])

    def test_question_suggestions_are_weak_and_environment_scoped(self):
        q = "下次参加活动后怎么领取花盆及种子呢"
        self.store.upsert_entry("L1", "garden", "园艺讲座", "花盆和种子请到门口取。", "见 methods/recipe.md。")
        self.store.upsert_entry("L3", "noise", "社团简讯", "另有安排", "花盆和种子请到门口取。")
        for ranker in engine.SEARCH_RANKERS:
            with self.subTest(ranker=ranker):
                hits = self.store.search(q, ranker=ranker)
                self.assertEqual([hit["path"] for hit in hits], ["methods/garden.md"])
                compact = engine.compact_search_hit(hits[0])
                self.assertEqual(compact["match"], "fuzzy")
                self.assertTrue(compact["suggestion"])
                self.assertNotIn("promoted", compact)
                self.assertNotIn("see_also", compact)
        self.assertEqual(self.manager_hits(q), self.mcp_hits(q))
        with mock.patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="different-environment"):
            self.assertEqual(self.store.search(q), [])

    def test_a_normal_hit_in_another_library_suppresses_suggestions(self):
        q = "下次参加活动后怎么领取花盆及种子呢"
        self.store.upsert_entry("L1", "garden", "园艺讲座", "花盆和种子请到门口取。", "讲座。")
        self.assertTrue(self.store.search(q)[0]["suggestion"])
        team = _store(self.store.root.parent, "other")
        team.upsert_entry("L1", "instructions", q, "领取流程", "到门口。", scope="global")
        hits = engine.WorkspaceStore.search_stores([self.store, team], q)
        self.assertEqual([hit["path"] for hit in hits], ["methods/instructions.md"])

    def test_search_considers_only_visible_rows_when_deciding_fallback(self):
        q = "我明天搭乘远方列车是否还有固定座位？"
        self.store.upsert_entry("L1", "train", "上车指引", "远方列车的运营时刻", "见 methods/recipe.md。")
        self.store.upsert_entry("L3", "exact", q, "行程", "参考记录。")
        self.assertEqual([path for path, _ in self.manager_hits(q)], ["projects/exact.md"])
        _, topics = self.library.read_index()
        rows = filter_and_score(self.library, topics, [], q, "L1", "active", "all")
        self.assertEqual([item.path for _, _, item in rows], ["methods/train.md"])
        self.assertEqual(rows[0][0], self.store.search(q, layer="L1")[0]["score"])

    def test_missing_named_target_not_inferred_from_protocol_or_day_number(self):
        self.store.upsert_entry("L1", "relay", "Quartz SSH 入口", "API", "2025-04-17 迁移")
        for query in ("Marble SSH", "Marble API", "Marble 17", "17 Marble"):
            self.assertEqual(self.manager_hits(query), [], query)
            self.assertEqual(self.mcp_hits(query), [], query)
        for query in ("Quartz SSH", "SSH", "17", "SSH API", "Quartz 17"):
            self.assertTrue(self.mcp_hits(query), query)
            self.assertEqual(self.manager_hits(query), self.mcp_hits(query))

    def test_unrelated_app_update_cannot_stand_in_for_a_missing_app(self):
        self.store.upsert_entry("L1", "update", "Quartz 桌面更新", "安装说明", "本机客户端更新")
        for query in ("Marble 更新", "Marble 桌面更新", "Marble 安装"):
            self.assertEqual(self.mcp_hits(query), [], query)
            self.assertEqual(self.manager_hits(query), [], query)
        self.assertTrue(self.mcp_hits("Quartz 更新"))

    def test_partial_discount_does_not_hide_write_side_duplicates(self):
        self.store.upsert_entry("L1", "guide", "Guide K7", "K7", "流程")
        self.assertIn("methods/guide.md", [h["path"] for h in self.store.similar_entries("K7 notes")])

    def test_partial_title_is_weaker_than_a_complete_body_match(self):
        self.store.upsert_entry("L3", "category", "K7 分类", "项目管理", "默认规则")
        self.store.upsert_entry("L1", "buffers", "缓冲区", "容量", "K7 pool 默认容量")
        for query in ("K7 pool 默认", "K7 pool"):
            hits = self.store.search(query, ranker="legacy")
            self.assertEqual([h["ref"] for h in hits], ["methods/buffers.md", "projects/category.md"])
            self.assertEqual([h["match"] for h in hits], ["full", "partial"])
            self.assertEqual(self.manager_hits(query), self.mcp_hits(query))

    def test_frontmatter_keys_are_not_searched_as_body(self):
        self.assertEqual(self.manager_hits("active"), [])
        self.assertEqual(self.mcp_hits("active"), [])

    def test_top_hit_citations_match_see_also(self):
        topics, rows = self.manager_rows("版本手册")
        cited = [topic.path for topic in top_hit_citations(self.library, topics, rows, "版本手册")]
        see_also = self.store.search("版本手册", ranker="legacy")[0]["see_also"]
        self.assertEqual(cited, ["methods/recipe.md"])
        self.assertEqual([ref["ref"] for ref in see_also], cited)


if __name__ == "__main__":
    unittest.main()
