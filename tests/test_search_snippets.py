"""Search snippets should show matching evidence without expanding a result's scope."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "tests"))
sys.path.insert(0, str(CODE / "scripts"))

from test_search_resilience import _store  # noqa: E402
import unimem_engine as engine  # noqa: E402


class SearchSnippetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.store = _store(self.base, "personal")

    def add(self, body, title="笔记", description="工作备忘", name="notes"):
        self.store.upsert_entry("L1", name, title, description, body, scope="global")

    def test_body_with_more_distinct_terms_beats_title_heading_and_repetition(self):
        expected = "Cedar 的构建缓存保留三天。"
        self.add("## Cedar 缓存策略\nCedar Cedar Cedar\n" + expected, title="Cedar 缓存")
        for ranker in engine.SEARCH_RANKERS:
            hit = self.store.search("cedar 缓存", ranker=ranker)[0]
            self.assertEqual(hit["snippet"], expected)
            self.assertEqual(engine.compact_search_hit(hit)["snippet"], expected)
            self.assertFalse(any(key.startswith("_") for key in hit))

    def test_long_line_keeps_the_matching_cluster_after_a_distant_first_match(self):
        evidence = "Cedar 测得 83.25 ms，建议开启缓存。"
        self.add("Cedar 缓存\nCedar " + "填充" * 250 + evidence + "附注" * 200)
        snippet = self.store.search("cedar 83.25 缓存")[0]["snippet"]
        self.assertLessEqual(len(snippet), 240)
        self.assertIn(evidence, snippet)
        self.assertTrue(snippet.startswith("…") and snippet.endswith("…"))

    def test_middle_match_after_unicode_casefold_expansion(self):
        self.add("ß" * 500 + " 参考值 83.25 ms " + "结尾" * 300)
        snippet = self.store.search("83.25")[0]["snippet"]
        self.assertIn("参考值 83.25 ms", snippet)
        self.assertLessEqual(len(snippet), 240)

    def test_tail_match_uses_the_same_boundaries_as_ranking(self):
        self.add("误差 183.25 ms。" + "填充" * 200 + "参考值 83.25 ms")
        snippet = self.store.search("83.25")[0]["snippet"]
        self.assertTrue(snippet.endswith("参考值 83.25 ms"))
        self.assertLessEqual(len(snippet), 240)

    def test_repeated_heading_or_metadata_only_does_not_expose_unrelated_paragraphs(self):
        self.add("无关记录。", title="Cedar", description="缓存策略")
        for query in ("Cedar", "缓存", "notes"):
            with self.subTest(query=query):
                hit = self.store.search(query)[0]
                self.assertEqual(hit["snippet"], "")
                self.assertEqual(engine.compact_search_hit(hit)["snippet"], "")
        self.assertEqual(self.store.search("最近进展")[0]["snippet"], "无关记录。")

    def test_description_is_not_repeated_in_snippet(self):
        self.add("Cedar 迁移步骤", description="Cedar 迁移步骤")
        self.assertEqual(self.store.search("Cedar")[0]["snippet"], "")

    def test_locates_spaced_card_label_and_preserves_short_body(self):
        self.add("C 卡已完成校验。")
        self.assertEqual(self.store.search("C卡")[0]["snippet"], "C 卡已完成校验。")

    def test_long_description_is_bounded_only_on_compact_results(self):
        self.add("普通正文", description="Cedar " + "说明" * 300)
        full = self.store.search("Cedar")[0]
        small = engine.compact_search_hit(full)
        self.assertTrue(small["description_truncated"])
        self.assertEqual(len(small["description"]), 480)
        self.assertEqual(small["ref"], full["ref"])
        self.assertEqual(small["trust"], full["trust"])
        self.assertEqual(len(full["description"]), 606)
        self.assertNotIn("description_truncated", full)

    def test_unsafe_legacy_line_does_not_enter_snippet(self):
        item = {"title": "笔记", "body": "Cedar ghp_" + "aQ9Z" * 9 + "\nCedar 只读。"}
        self.assertEqual(engine._search_snippet(item, ["cedar"]), "Cedar 只读。")

    def test_render_only_final_hits_from_their_own_library_snapshot(self):
        self.add("Cedar 个人版。")
        team = _store(self.base, "team")
        team.upsert_entry("L1", "notes", "笔记", "资料", "Cedar 团队版。", scope="global")
        with mock.patch.object(engine, "_search_snippet", wraps=engine._search_snippet) as render:
            engine.WorkspaceStore.search_stores([team, self.store], "cedar", limit=1)
            self.assertEqual(render.call_count, 1)
        hits = engine.WorkspaceStore.search_stores([team, self.store], "cedar")
        self.assertEqual({h["library"]: h["snippet"] for h in hits},
                         {"personal": "Cedar 个人版。", "team": "Cedar 团队版。"})
        self.assertTrue(all("_snippet_source" not in h for h in hits))


if __name__ == "__main__":
    unittest.main()
