"""Search ranking: BM25F tokens/scores, ranker selection, and the audit-log eval."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "tests"))

import memory_query  # noqa: E402
import search_eval  # noqa: E402
import server as mcp_server  # noqa: E402
from test_search_resilience import _store  # noqa: E402


def _write(store, layer, name, title, description, body):
    store.upsert_entry(layer, name, title, description, body)


class SearchTokensTests(unittest.TestCase):
    def test_position_skips_embedded_occurrences_and_handles_spaced_card_labels(self):
        self.assertEqual(memory_query.literal_query_position("elm", "helmsman/elm"), 9)
        self.assertEqual(memory_query.literal_query_position("42", "1423,42ms"), 5)
        self.assertEqual(memory_query.literal_query_position("b卡", "ab卡 b 卡"), 4)
        self.assertEqual(memory_query.literal_query_position("elm", "helmsman"), -1)
        self.assertEqual(memory_query.literal_query_position("elm", "elm/helm/elm", 5), 9)
        self.assertEqual(memory_query.literal_query_position("b卡", "b卡 ab卡 b 卡", 4), 7)

    def test_compound_parts_and_cjk_bigrams(self):
        self.assertEqual(
            mcp_server.search_tokens("docker-build-cache-fix 构建缓存"),
            ["docker-build-cache-fix", "docker", "build", "cache", "fix", "构建", "建缓", "缓存"],
        )

    def test_single_letter_parts_dropped(self):
        self.assertEqual(mcp_server.search_tokens("a b-c lb"), ["b-c", "lb"])

    def test_particles_split_cjk_runs(self):
        # 的 is a grammatical particle: 版的/的打 would match unrelated entries.
        self.assertEqual(
            mcp_server.cjk_chunks("桌面版的打包方法"), ["桌面版", "打包方法"]
        )
        self.assertNotIn("版的", mcp_server.search_tokens("桌面版的打包"))
        self.assertEqual(
            mcp_server.build_query_features("桌面版的打包方法")[1],
            ["桌面", "面版", "打包", "包方", "方法"],
        )

    def test_particles_inside_real_terms_are_kept(self):
        # 地址/了解 are real terms here, so 地 and 了 are not separators.
        for term in ("地址编码", "了解打包"):
            self.assertIn(term[:2], mcp_server.build_query_features(term)[1])


class EvidenceTests(unittest.TestCase):
    def test_request_needs_specific_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _store(Path(tmp), "personal")
            _write(s, "L1", "retention", "银河数据库备份", "每日执行", "周一生成完整备份。")
            self.assertFalse(s.search("银河数据库备份需要保留多少天？"))
            _write(s, "L1", "policy", "银河数据库备份", "备份保留 14 天", "按期清理。")
            self.assertEqual([r["path"] for r in s.search("银河数据库备份需要保留多少天？")],
                             ["methods/policy.md"])

    def test_two_clue_rewrite_is_a_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _store(Path(tmp), "personal")
            _write(s, "L1", "rollback", "星河系统撤回发布", "先停止变更", "检查状态。")
            self.assertFalse(s.search("刚才那个怎么撤销呀？"))
            hit = s.search("星河的上线过程要如何回滚呀？")[0]
            self.assertTrue(hit["suggestion"])
            self.assertEqual(hit["match"], "fuzzy")


class Bm25fScoresTests(unittest.TestCase):
    def test_title_match_beats_body_match(self):
        docs = [
            {"name": "other", "title": "other", "description": "", "body": "docker appears in body text"},
            {"name": "docker-notes", "title": "docker notes", "description": "", "body": "notes"},
        ]
        scores = mcp_server.bm25f_scores(docs, ["docker"])
        self.assertGreater(scores[1], scores[0])

    def test_rare_term_weighs_more(self):
        docs = [
            {"name": "a", "title": "common rare", "description": "", "body": ""},
            {"name": "b", "title": "common", "description": "", "body": ""},
            {"name": "c", "title": "common", "description": "", "body": ""},
        ]
        scores = mcp_server.bm25f_scores(docs, ["common", "rare"])
        self.assertEqual(max(range(3), key=scores.__getitem__), 0)

    def test_empty_inputs(self):
        self.assertEqual(mcp_server.bm25f_scores([], ["x"]), [])
        self.assertEqual(mcp_server.bm25f_scores([{"name": "a"}], []), [0.0])


class RankerSelectionTests(unittest.TestCase):
    def test_default_env_and_unknown(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("UNIFIED_MEMORY_SEARCH_RANKER", None)
            self.assertEqual(mcp_server.search_ranker(), "legacy")
            self.assertEqual(mcp_server.search_ranker("HYBRID"), "hybrid")
            self.assertEqual(mcp_server.search_ranker("nope"), "legacy")
        with mock.patch.dict(os.environ, {"UNIFIED_MEMORY_SEARCH_RANKER": "bm25f"}):
            self.assertEqual(mcp_server.search_ranker(), "bm25f")


class StoreRankingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = _store(Path(self.tmp.name), "personal")
        _write(self.store, "L1", "docker-build-cache-fix", "Docker 构建缓存失效排查", "COPY 顺序导致缓存失效", "调整 COPY 顺序。")
        _write(self.store, "L1", "python-release", "Python 发布清单", "发布前检查", "偶尔提到 docker 镜像。")
        _write(self.store, "L3", "unrelated", "无关条目", "别的事情", "完全不相关。")

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_rankers_keep_match_filter_and_order(self):
        for ranker in mcp_server.SEARCH_RANKERS:
            hits = self.store.search("docker 缓存", ranker=ranker)
            names = [h["path"].rsplit("/", 1)[-1] for h in hits]
            self.assertEqual(names[0], "docker-build-cache-fix.md", ranker)
            self.assertNotIn("unrelated.md", names, ranker)
            self.assertTrue(all(h["score"] > 0 for h in hits), ranker)

    def test_eval_builds_cases_from_shown_reads(self):
        events = [
            {"t": 100.0, "source": "mcp", "client": "codex", "tool": "memory_search", "ok": True, "query": "docker 缓存",
             "library": "personal", "refs": ["methods/python-release.md", "methods/docker-build-cache-fix.md"]},
            {"t": 110.0, "source": "mcp", "client": "codex", "tool": "memory_read", "ok": True, "ref": "MEMORY.md"},
            {"t": 120.0, "source": "mcp", "client": "codex", "tool": "memory_read", "ok": True, "ref": "methods/docker-build-cache-fix.md"},
        ]
        cases = search_eval.build_cases(events)
        self.assertEqual(cases, [{"query": "docker 缓存", "library": "personal",
                                  "relevant": ["methods/docker-build-cache-fix.md"], "axis": "extraction"}])

        class _Wrap:
            def __init__(self, store):
                self.store = store

            def search(self, query, limit=10, library="personal", ranker=None):
                return self.store.search(query, limit=limit, ranker=ranker)

        report = search_eval.evaluate(_Wrap(self.store), cases)
        self.assertEqual(report["evaluated"], 1)
        for ranker in search_eval.RANKERS:
            self.assertEqual(report["rankers"][ranker]["hit@1"], 1.0, ranker)



class MatchStrengthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = _store(Path(self.tmp.name), "personal")
        _write(self.store, "L1", "docker-build-cache-fix", "Docker 构建缓存失效排查", "COPY 顺序导致缓存失效", "调整 COPY 顺序。")
        _write(self.store, "L1", "python-release", "Python 发布清单", "发布前检查", "偶尔提到 docker 镜像。")

    def tearDown(self):
        self.tmp.cleanup()

    def test_helper_levels(self):
        self.assertEqual(mcp_server.match_strength(["a", "b"], ["a", "b"]), "full")
        self.assertEqual(mcp_server.match_strength(["a", "b"], ["a"]), "partial")
        self.assertEqual(mcp_server.match_strength(["构建方法"], ["构建", "方法"]), "fuzzy")

    def test_search_reports_match_level(self):
        hits = {h["path"]: h["match"] for h in self.store.search("docker 缓存")}
        self.assertEqual(hits["methods/docker-build-cache-fix.md"], "full")
        self.assertEqual(hits["methods/python-release.md"], "partial")
        fuzzy = self.store.search("构建缓存问题")
        self.assertTrue(fuzzy)
        self.assertTrue(all(h["match"] == "fuzzy" for h in fuzzy))
        self.assertEqual(self.store.search("最近")[0]["match"], "recent")

    def test_incidental_words_do_not_make_a_longer_query_relevant(self):
        _write(self.store, "L1", "image-build", "镜像制作", "Build an image", "配置图表。")
        _write(self.store, "L1", "hipporag", "HippoRAG 记忆检索", "Embedding 搜索", "研究笔记。")
        for ranker in mcp_server.SEARCH_RANKERS:
            for query in ("draw a hippo riding a bicycle", "画 河马 骑 自行车", "image generation hippo bicycle",
                          "a and the"):
                with self.subTest(query=query, ranker=ranker):
                    self.assertEqual(self.store.search(query, ranker=ranker), [])
        self.assertEqual(self.store.search("docker 缓存 失效")[0]["match"], "full")
        hits = self.store.search("docker 缓存 过期")
        self.assertEqual([(hit["ref"], hit["match"]) for hit in hits],
                         [("methods/docker-build-cache-fix.md", "partial")])

    def test_topics_and_identifiers_can_support_partial_matches(self):
        _write(self.store, "L3", "review", "项目审查", "P2 待确认", "完成审查。")
        _write(self.store, "L3", "calculation", "Token 成本", "测算记录", "记录一次开销。")
        _write(self.store, "L3", "counter", "Token 计数", "Token 字段", "Token 样本。")
        self.assertEqual([hit["ref"] for hit in self.store.search("P2 问题 没修")], ["projects/review.md"])
        self.assertEqual(self.store.search("token 开销测量")[0]["ref"], "projects/calculation.md")

    def test_embedded_identifiers_do_not_reappear_via_subtoken_fallback(self):
        _write(self.store, "L1", "telescope", "GridPlane 导航", "GitHub 缓存",
               "批次 20310527、M721、v8.120。")
        for ranker in mcp_server.SEARCH_RANKERS:
            for query in ("scope", "idPl", "Git", "3105", "M72", "8.12", "Git缓存"):
                with self.subTest(query=query, ranker=ranker):
                    self.assertEqual(self.store.search(query, ranker=ranker), [])

    def test_compounds_prefixes_versions_and_mixed_text_keep_matching(self):
        _write(self.store, "L1", "grid-plane", "测量Cloudlet时延", "缓存_FUSE.Mode",
               "预算 64ms，升级至v8.12.3。GitHub 地址与 Git 仓库分开。")
        for query in ("plane", "Cloud", "Cloudlet时延", "FUSE", "FUSE.Mode", "64",
                      "v8.12", "8.12", "Git"):
            with self.subTest(query=query):
                self.assertEqual([(h["ref"], h["match"]) for h in self.store.search(query)],
                                 [("methods/grid-plane.md", "full")])

    def test_decimal_prefix_is_distinct_from_a_version_component(self):
        _write(self.store, "L3", "samples", "样品测量", "测量日志", "长43.286mm，宽17.924mm。")
        _write(self.store, "L3", "packages", "软件版本", "依赖记录", "v43.286 和 17.924.1。")
        for ranker in mcp_server.SEARCH_RANKERS:
            hits = self.store.search("43.28 17.9", ranker=ranker)
            self.assertEqual([(h["ref"], h["match"]) for h in hits], [("projects/samples.md", "full")])
            self.assertEqual(self.store.search("v43.28", ranker=ranker), [])

    def test_unsegmented_questions_need_independent_evidence_in_summary_and_title(self):
        _write(self.store, "L1", "restore", "快照管理", "保留最近三次，恢复前检查版本", "示例")
        _write(self.store, "L1", "filler", "会议记录", "讨论清单", "快照 恢复")
        for ranker in mcp_server.SEARCH_RANKERS:
            hits = self.store.search("机器换了以后怎么恢复上次的快照？", ranker=ranker)
            self.assertEqual([(h["path"], h["match"]) for h in hits], [("methods/restore.md", "fuzzy")])
            self.assertEqual(self.store.search("机器换了以后，怎么恢复上次的快照？", ranker=ranker), hits)
            self.assertEqual(self.store.search("怎样将快照分享给朋友？", ranker=ranker), [])

    def test_card_labels_preserve_the_whole_search_term(self):
        _write(self.store, "L1", "alpha-card", "A 卡配置", "第一类卡", "A卡的说明。")
        _write(self.store, "L1", "beta-card", "B卡配置", "第二类卡", "B 卡的说明。")
        _write(self.store, "L1", "cuda", "CUDA卡", "beta 库", "CUDA卡的数据。")
        for query, ref in (("A 卡", "alpha-card"), ("B 卡", "beta-card"), ("B卡", "beta-card")):
            with self.subTest(query=query):
                self.assertEqual([(hit["ref"], hit["match"]) for hit in self.store.search(query)],
                                 [(f"methods/{ref}.md", "full")])

    def test_eval_axes_and_abstention(self):
        class _Wrap:
            def __init__(self, store):
                self.store = store

            def search(self, query, limit=10, library="personal", ranker=None):
                return self.store.search(query, limit=limit, ranker=ranker)

        cases = search_eval.load_cases_from_rows([
            ["docker 缓存", ["methods/docker-build-cache-fix.md"]],
            {"query": "python 发布", "relevant": ["methods/python-release.md"], "axis": "update"},
            {"query": "python 报销", "relevant": []},
            {"query": "docker 缓存", "relevant": [], "axis": "abstention"},
        ])
        self.assertEqual([c["axis"] for c in cases], ["extraction", "update", "abstention", "abstention"])
        report = search_eval.evaluate(_Wrap(self.store), cases, rankers=("legacy",))
        self.assertEqual(report["evaluated"], 4)
        self.assertEqual(report["rankers"]["legacy"]["abstention"], 0.5)
        self.assertEqual(report["axes"]["update"]["legacy"]["hit@1"], 1.0)
        self.assertEqual(report["axes"]["abstention"]["legacy"], {"pass": 0.5, "cases": 2})

    def test_one_hop_credits_only_new_distinct_required_sources(self):
        class Results:
            def search(self, query, **kwargs):
                if query == "empty":
                    return []
                return [{"ref": "a", "see_also": [{"ref": r} for r in ("a", "b", "b", "unused")]},
                        {"ref": "other:b"}]

        cases = search_eval.load_cases_from_rows([
            {"query": "pair", "axis": "evidence", "relevant": ["a", "b"]},
            {"query": "empty", "axis": "evidence", "relevant": ["a", "other:b"]},
            ["alternatives", ["a", "b"]],
        ])
        report = search_eval.evaluate(Results(), cases, rankers=("legacy",))
        summary = report["one_hop"]["legacy"]
        self.assertEqual(summary["evidence"], {"cases": 2, "required": 4, "direct": 1, "gained": 1,
                                               "complete_direct": 0, "complete_with_links": 1})
        self.assertEqual(summary["extra_refs"], 4)
        self.assertEqual(summary["cases_with_links"], 2)
        self.assertGreater(summary["extra_tokens_est"], 0)
        self.assertEqual(report["details"][1]["one_hop"]["legacy"]["extra_tokens_est"], 0)
        self.assertNotIn("required", report["details"][2]["one_hop"]["legacy"])
        # see_also pointers are not themselves ranked hits.
        self.assertEqual(report["details"][0]["ranks"]["legacy"], 1)

    def test_evidence_axis_validates_required_sources(self):
        for refs in ([], ["a"], ["a", "a"], "ab", ["a", 3]):
            with self.subTest(refs=refs), self.assertRaisesRegex(ValueError, "distinct required refs"):
                search_eval.load_cases_from_rows([{"query": "q", "axis": "evidence", "relevant": refs}])

    def test_update_cases_report_current_over_stale_rank(self):
        cases = search_eval.load_cases_from_rows([{
            "query": "docker 缓存",
            "relevant": ["methods/docker-build-cache-fix.md"],
            "stale": ["methods/python-release.md"],
            "axis": "update",
        }])

        class _Wrap:
            def search(self, query, limit=10, library="personal", ranker=None):
                return [{"ref": ref} for ref in self.refs[:limit]]

        current, stale = cases[0]["relevant"][0], cases[0]["stale"][0]
        for refs, expected in (
            ([current, stale], 1.0),
            ([stale, current], 0.0),
            ([current], 1.0),
            ([stale], 0.0),
            ([], 0.0),
        ):
            with self.subTest(refs=refs):
                wrapper = _Wrap()
                wrapper.refs = refs
                report = search_eval.evaluate(wrapper, cases, rankers=("legacy",))
                self.assertEqual(report["details"][0]["stale_ranks"]["legacy"],
                                 refs.index(stale) + 1 if stale in refs else None)
                self.assertEqual(report["axes"]["update"]["legacy"]["freshness"], expected)
                self.assertEqual(report["axes"]["update"]["legacy"]["freshness_cases"], 1)

    def test_update_cases_reject_overlapping_and_malformed_stale_refs(self):
        for stale in ("methods/current.md", ["methods/current.md"]):
            with self.subTest(stale=stale), self.assertRaises(ValueError):
                search_eval.load_cases_from_rows([{
                    "query": "release version",
                    "relevant": ["methods/current.md"],
                    "stale": stale,
                    "axis": "update",
                }])
        cases = search_eval.load_cases_from_rows([{
            "query": "release version",
            "relevant": ["methods/current.md"],
            "stale": None,
            "axis": "update",
        }])
        self.assertEqual(len(cases), 1)
        self.assertNotIn("stale", cases[0])


class CompactSearchTests(unittest.TestCase):
    def test_search_projection_preserves_evidence_and_qualified_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(Path(tmp), "team")
            store.upsert_entry("L1", "recipe", "打包步骤", "生成包", "记录构建过程。", scope="global")
            store.upsert_entry("L3", "handbook", "版本手册", "使用方式", "见 methods/recipe.md。", scope="global")
            store.role, store.mode = "shared", "ro"
            for query, optional in (("版本手册", "see_also"), ("打包流程", "matched_phrase"),
                                    ("最近进展", None)):
                with self.subTest(query=query):
                    def call(**kwargs):
                        return mcp_server._handle_tool_call(store, "memory_search", {"query": query, **kwargs})[1]
                    full, compact = call(), call(compact=True)
                    self.assertEqual(full, call(compact=False))
                    self.assertEqual([h["ref"] for h in full], [h["ref"] for h in compact])
                    self.assertTrue(compact)
                    for hit, small in zip(full, compact):
                        self.assertTrue(small["ref"].startswith("team:"))
                        self.assertEqual(small["trust"], "shared")
                        self.assertTrue(small["read_only"])
                        for key in ("title", "match", "snippet", "description", "updated_at", "layer", "status"):
                            self.assertEqual(hit[key], small[key])
                        self.assertNotIn("path", small)
                    if optional:
                        self.assertEqual(compact[0][optional], full[0][optional])


class ProcedurePhraseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = _store(Path(tmp.name), "personal")
        _write(self.store, "L1", "packaging", "桌面版打包步骤", "生成安装包", "先构建应用。")

    def test_title_variant_recovers_missing_phrase_without_claiming_exact_match(self):
        _write(self.store, "L3", "questions", "会议记录", "未验证的想法", "有人问打包方法。")
        for query in ("打包方法", "打包流程"):
            with self.subTest(query=query):
                hit = self.store.search(query, ranker="legacy")[0]
                self.assertEqual(hit["ref"], "methods/packaging.md")
                self.assertEqual(hit["match"], "fuzzy")
                self.assertEqual(hit["matched_phrase"], "打包步骤")
                self.assertNotIn("see_also", hit)
        literal = self.store.search("打包步骤", ranker="legacy")[0]
        self.assertEqual(literal["match"], "full")
        self.assertNotIn("matched_phrase", literal)

    def test_literal_title_beats_variant(self):
        _write(self.store, "L1", "packaging-flow", "打包流程", "新版规范", "后台签名。")
        hits = self.store.search("打包流程", ranker="legacy")
        self.assertEqual([h["ref"] for h in hits], ["methods/packaging-flow.md", "methods/packaging.md"])

    def test_variants_require_the_same_topic_in_the_title(self):
        _write(self.store, "L3", "notes", "工作记录", "没有结论", "提到备份步骤。")
        for query in ("备份流程", "打包部署流程", "方法"):
            with self.subTest(query=query):
                self.assertFalse(any("matched_phrase" in h for h in self.store.search(query)))


if __name__ == "__main__":
    unittest.main()
