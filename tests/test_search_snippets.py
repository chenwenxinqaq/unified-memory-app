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
        item = {"title": "笔记", "body_offset": 0, "body": "Cedar ghp_" + "aQ9Z" * 9 + "\nCedar 只读。"}
        self.assertEqual(engine._search_snippet(item, ["cedar"])["snippet"], "Cedar 只读。")

    def test_heading_hit_reads_the_answer_across_a_blank_line_but_stops_at_next_heading(self):
        self.add("## 记录\n" + "过程。\n" * 2000 + "云杉已经完成验收。\n## 配色方案\n\n最终选用雾蓝。\n## 发布\n未上线。", title="云杉")
        for ranker in engine.SEARCH_RANKERS:
            hit = self.store.search("云杉 配色方案", ranker=ranker)[0]
            compact = engine.compact_search_hit(hit)
            self.assertEqual(compact["section"], "配色方案")
            self.assertEqual(compact["snippet"], "## 配色方案\n\n最终选用雾蓝。")
            part = self.store.read_entry(compact["ref"], start_line=compact["start_line"],
                                         end_line=compact["end_line"])
            self.assertEqual(part["content"].strip(), compact["snippet"])
            self.assertNotIn("未上线", str(compact))
            self.assertNotIn("body_offset", hit)

    def test_crlf_bom_frontmatter_and_cached_offsets(self):
        path = self.store.root / "methods" / "imported.md"
        for header in ("\ufeff", "\ufeff---\r\ntitle: 资料\r\n---\r\n\r\n\r\n"):
            path.write_bytes((header + "# 记录\r\n## 部署\r\n方式 Cedar\r\n周末验证。").encode())
            with mock.patch.object(engine, "ENTRY_CACHE_SETTLE_NS", -10**10):
                for _ in range(2):
                    hit = self.store.search("Cedar")[0]
                    self.assertEqual(hit["section"], "部署")
                    self.assertEqual(hit["start_line"], 3 + header.count("\n"))
                    text = self.store.read_entry(hit["ref"], start_line=hit["start_line"],
                                                 end_line=hit["end_line"])["content"]
                    self.assertEqual(text, "方式 Cedar\n周末验证。")

    def test_fenced_heading_is_not_a_section_and_passages_stay_inside_boundaries(self):
        self.add("## 真实\n```md\n## 假章节\n```\nCedar\n\n下个段落。")
        hit = self.store.search("Cedar")[0]
        self.assertEqual(hit["section"], "真实")
        self.assertEqual(hit["snippet"], "Cedar")
        self.assertEqual(hit["start_line"], hit["end_line"])
        self.assertEqual(self.store.search("假章节")[0]["section"], "真实")

    def test_no_unrelated_passage_for_metadata_and_no_credential_in_following_line(self):
        self.add("无关内容。", title="Cedar")
        self.assertTrue({"section", "start_line", "end_line"}.isdisjoint(self.store.search("Cedar")[0]))
        unsafe = "ghp_" + "aQ9Z" * 9
        path = self.store.root / "methods" / "legacy.md"
        path.write_text("## Pine\n" + unsafe + "\n不能跳过敏感行。\n## " + unsafe + "\nMaple。")
        hit = self.store.search("Pine")[0]
        self.assertEqual(hit["snippet"], "## Pine")
        self.assertEqual(hit["end_line"], 1)
        maple = self.store.search("Maple")[0]
        self.assertNotIn("section", maple)
        self.assertNotIn(unsafe, str(maple))

    def test_long_context_bounded_and_shared_ref_round_trip(self):
        team = _store(self.base, "team")
        team.upsert_entry("L1", "notes", "笔记", "资料", "## Glacier\n" + "长正文。" * 200, scope="global")
        ws = engine.WorkspaceStore(self.store.root)
        ws._stores = {"personal": self.store, "team": team}
        ws._load_stores = lambda: None
        hit = engine.compact_search_hit(engine.WorkspaceStore.search_stores([team, self.store], "Glacier")[0])
        self.assertEqual(hit["ref"], "team:methods/notes.md")
        self.assertLessEqual(len(hit["snippet"]), 240)
        self.assertTrue(hit["snippet"].endswith("…"))
        part = ws.read_entry(hit["ref"], start_line=hit["start_line"], end_line=hit["end_line"])
        self.assertIn("长正文。" * 200, part["content"])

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
