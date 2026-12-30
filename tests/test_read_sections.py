"""memory_read must support outline and single-section reads (progressive disclosure)."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "tests"))

import server as mcp_server  # noqa: E402
from test_search_resilience import _store  # noqa: E402

LONG = "细节说明。" * 300


class ReadSectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.store = _store(self.base, "personal")
        self.store.upsert_entry(
            layer="L1",
            name="guide",
            title="部署手册",
            description="部署步骤",
            body=f"开头说明。\n\n## 前置条件\n\n需要 Node 22。\n\n## 步骤\n\n{LONG}\n\n## 验证\n\n跑测试。",
        )

    def test_automatic_overview_boundary_and_explicit_reads(self):
        path = "methods/long.md"
        cap = mcp_server.DEFAULT_READ_MAX_CHARS
        target = self.store.root / path
        short = "中" * cap
        target.write_text(short, encoding="utf-8")
        self.assertEqual(self.store.read_entry(path)["content"], short)
        target.write_text(short + "尾", encoding="utf-8")
        overview = self.store.read_entry(path)
        self.assertTrue(overview["partial"])
        self.assertEqual(overview["total_lines"], 1)
        self.assertEqual(overview["content"], short[:mcp_server.OUTLINE_PREVIEW_CHARS])
        self.assertNotIn("尾", str(overview))
        self.assertEqual(self.store.read_entry(path, full=True)["content"], short + "尾")

    def test_long_entry_uses_description_and_keeps_write_guard(self):
        self.store.upsert_entry("L1", "long", "部署手册", "部署摘要", "## 安装\n" + LONG * 5 + "\n## 验证\n尾部证据")
        path = "methods/long.md"
        auto = self.store.read_entry(path)
        full = self.store.read_entry(path, full=True)
        self.assertTrue(auto["partial"])
        self.assertFalse(full["partial"])
        self.assertEqual(auto["summary"], "部署摘要")
        self.assertEqual(auto["updated_at"], full["updated_at"])
        self.assertEqual(auto["total_lines"], len(full["content"].splitlines()))
        self.assertIn("验证", [row["section"] for row in auto["sections"]])
        self.assertNotIn("尾部证据", str(auto))
        self.assertIn("尾部证据", full["content"])
        self.assertIn("尾部证据", self.store.read_entry(path, section="验证")["content"])

    def test_line_window_includes_frontmatter_empty_lines_and_clips_at_eof(self):
        path = "methods/range.md"
        doc = "---\ntitle: 资料\n---\n\n# 文档\n## 第一节\n证据"
        (self.store.root / path).write_bytes(doc.replace("\n", "\r\n").encode())
        part = self.store.read_entry(path, start_line=2, end_line=4)
        self.assertEqual(part["content"], "title: 资料\n---\n\n")
        self.assertTrue(part["partial"])
        self.assertEqual(part["total_lines"], 7)
        tail = self.store.read_entry(path, start_line=7, end_line=10)
        self.assertEqual((tail["content"], tail["start_line"], tail["end_line"]), ("证据", 7, 7))
        self.assertFalse(self.store.read_entry(path, start_line=1, end_line=7)["partial"])

    def test_reject_invalid_and_conflicting_modes(self):
        lines = dict(start_line=1, end_line=2)
        for opts in (dict(full="false"), dict(outline=1), dict(start_line=1), dict(end_line=1),
                     dict(start_line=0, end_line=2), dict(start_line=4, end_line=2),
                     dict(start_line=1.2, end_line=3), dict(start_line=True, end_line=2),
                     dict(start_line=999, end_line=999), dict(full=True, outline=True),
                     dict(section="步骤", full=True), dict(**lines, section="步骤"),
                     dict(**lines, outline=True), dict(**lines, full=True)):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                mcp_server._handle_tool_call(self.store, "memory_read", dict(path="methods/guide.md", **opts))

    def test_full_read_includes_section_outline_for_long_entries(self):
        res = self.store.read_entry("methods/guide.md")
        self.assertFalse(res["partial"])
        titles = [sec["section"] for sec in res["sections"]]
        self.assertEqual(titles, ["部署手册", "前置条件", "步骤", "验证"])
        self.assertTrue(all(sec["tokens"] > 0 for sec in res["sections"]))
        self.assertIn("## 步骤", res["content"])

    def test_outline_is_much_smaller_than_the_entry(self):
        full = self.store.read_entry("methods/guide.md")
        outline = self.store.read_entry("methods/guide.md", outline=True)
        self.assertTrue(outline["partial"])
        self.assertNotIn("细节说明", outline["content"])
        self.assertLess(len(outline["content"]), len(full["content"]) / 4)
        self.assertEqual(outline["chars"], full["chars"])
        self.assertIn("section=", outline["notice"])
        self.assertFalse(outline["outline_truncated"])
        self.assertEqual(outline["section_count"], len(full["sections"]))
        self.assertEqual(outline["sections"], full["sections"])

    def test_long_unsectioned_outline_returns_only_a_body_preview(self):
        self.store.upsert_entry("L1", "plain", "无分节长文", "只存在于文件头的描述",
                                f"引言。\n```md\n## 示例\n```\n{LONG}\n末尾证据。")
        path = "methods/plain.md"
        full = self.store.read_entry(path, full=True)
        outline = self.store.read_entry(path, outline=True)
        self.assertTrue(outline["partial"])
        self.assertTrue(outline["outline_truncated"])
        self.assertEqual(outline["sections"], [])
        self.assertEqual(outline["section_count"], 0)
        self.assertLessEqual(len(outline["content"]), mcp_server.OUTLINE_PREVIEW_CHARS)
        self.assertIn("无分节长文", outline["content"])
        self.assertIn("引言", outline["content"])
        self.assertNotIn("只存在于文件头", outline["content"])
        self.assertNotIn("末尾证据", outline["content"])
        self.assertIn("末尾证据", full["content"])
        self.assertIn("full=true", outline["notice"])
        for key in ("ref", "layer", "chars", "updated_at", "trust", "read_only"):
            self.assertEqual(outline[key], full[key])
        with self.assertRaisesRegex(ValueError, "has no"):
            self.store.read_entry(path, section="示例", outline=True)

    def test_large_outline_omits_whole_headings_only_and_preserves_section_reads(self):
        path = "methods/many.md"
        count = mcp_server.OUTLINE_MAX_SECTIONS + 100
        body = "# 清单\n" + "".join(f"## 标题{i}\n内容{i}。\n" for i in range(count))
        (self.store.root / path).write_text(body, encoding="utf-8")
        outline = self.store.read_entry(path, outline=True)
        self.assertTrue(outline["partial"])
        self.assertTrue(outline["outline_truncated"])
        self.assertEqual(outline["section_count"], count)
        self.assertEqual(len(outline["sections"]), mcp_server.OUTLINE_MAX_SECTIONS)
        self.assertIn("full=true", outline["notice"])
        full = self.store.read_entry(path, full=True)
        self.assertEqual(full["content"], body)
        self.assertEqual(len(full["sections"]), count)
        self.assertEqual(outline["sections"], full["sections"][:mcp_server.OUTLINE_MAX_SECTIONS])
        last_title = full["sections"][-1]["section"]
        last = self.store.read_entry(path, section=last_title, outline=True)
        self.assertEqual(last["section"], last_title)
        self.assertIn(f"内容{count - 1}。", last["content"])

    def test_oversized_first_heading_reports_omission_without_skipping_ahead(self):
        path = "methods/wide.md"
        body = f"# {LONG}\n## {LONG}\n正文。\n## 验证\n可读。\n"
        (self.store.root / path).write_text(body, encoding="utf-8")
        outline = self.store.read_entry(path, outline=True)
        self.assertTrue(outline["outline_truncated"])
        self.assertLessEqual(len(outline["content"]), mcp_server.OUTLINE_PREVIEW_CHARS)
        self.assertEqual(outline["section_count"], 2)
        self.assertEqual(outline["sections"], [])
        self.assertIn("All 2 sections are omitted", outline["notice"])
        self.assertEqual(self.store.read_entry(path)["content"], body)
        self.assertIn("可读", self.store.read_entry(path, section="验证")["content"])

    def test_outline_stops_at_first_title_that_does_not_fit(self):
        path = "methods/prefix.md"
        title = "文" * (mcp_server.OUTLINE_TITLE_CHARS - 2)
        body = f"# 清单\n## {title}\n内容\n## 放不下\n细节\n## 短\n仍可读\n"
        (self.store.root / path).write_text(body, encoding="utf-8")
        outline = self.store.read_entry(path, outline=True)
        self.assertEqual(outline["section_count"], 3)
        self.assertTrue(outline["outline_truncated"])
        self.assertEqual([s["section"] for s in outline["sections"]], [title])
        self.assertIn("first 1 of 3", outline["notice"])
        self.assertIn("仍可读", self.store.read_entry(path, section="短")["content"])

    def test_exact_title_budget_includes_the_last_section(self):
        path = "methods/budget.md"
        title = "文" * (mcp_server.OUTLINE_TITLE_CHARS - 2)
        (self.store.root / path).write_text(f"# 清单\n## {title}\n内容\n## 验证\n细节\n", encoding="utf-8")
        outline = self.store.read_entry(path, outline=True)
        self.assertFalse(outline["outline_truncated"])
        self.assertEqual([s["section"] for s in outline["sections"]], [title, "验证"])

    def test_section_read_returns_only_that_section(self):
        res = self.store.read_entry("methods/guide.md", section="验证")
        self.assertTrue(res["partial"])
        self.assertEqual(res["section"], "验证")
        self.assertNotIn("sections", res)  # Do not resend the outline with every section.
        self.assertIn("updated_at", res)  # A selective read still carries its write guard.
        self.assertIn("跑测试", res["content"])
        self.assertNotIn("细节说明", res["content"])
        self.assertIn("# 部署手册", res["content"])

    def test_section_read_accepts_a_substring_and_reports_choices(self):
        res = self.store.read_entry("methods/guide.md", section="前置")
        self.assertEqual(res["section"], "前置条件")
        with self.assertRaises(ValueError) as caught:
            self.store.read_entry("methods/guide.md", section="没有这节")
        self.assertIn("前置条件", str(caught.exception))

    def test_intro_before_the_first_heading_is_a_readable_section(self):
        res = self.store.read_entry("methods/guide.md", section="部署手册")
        self.assertIn("开头说明", res["content"])
        self.assertNotIn("## 前置条件", res["content"])

    def test_short_entries_stay_plain(self):
        self.store.upsert_entry(
            layer="L2",
            name="style",
            title="回复风格",
            description="简短",
            body="回复要短。",
        )
        res = self.store.read_entry("preferences/style.md")
        self.assertNotIn("sections", res)
        self.assertFalse(res["partial"])
        outline = self.store.read_entry("preferences/style.md", outline=True)
        self.assertIn("回复要短", outline["content"])
        self.assertEqual(outline["content"], res["content"])
        self.assertFalse(outline["partial"])
        self.assertFalse(outline["outline_truncated"])
        self.assertEqual(outline["sections"], [])


if __name__ == "__main__":
    unittest.main()


class EntryLinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = _store(Path(tmp.name), "personal")
        self.store.upsert_entry("L1", "docker-cache", "Docker 构建缓存排查",
                                "缓存失效的根因", "2026-11-20 验证：改挂载顺序后缓存命中。")
        self.store.upsert_entry("L3", "demo-status", "demo 项目进展",
                                "构建已通过",
                                "构建问题的根因见 methods/docker-cache.md，以及 methods/missing.md。")

    def test_read_shows_cited_entries_and_citing_entries(self):
        cited = self.store.read_entry("methods/docker-cache.md")
        self.assertNotIn("links", cited)
        self.assertEqual(cited["backlinks"], [{"ref": "projects/demo-status.md", "title": "demo 项目进展"}])

        citing = self.store.read_entry("projects/demo-status.md")
        self.assertEqual(citing["links"], [{"ref": "methods/docker-cache.md", "title": "Docker 构建缓存排查"}])
        self.assertNotIn("backlinks", citing)

    def test_index_links_are_skipped(self):
        res = self.store.read_entry("MEMORY.md")
        self.assertNotIn("links", res)
        self.assertNotIn("backlinks", res)

    def test_search_expands_the_top_hit_with_what_it_cites(self):
        hits = self.store.search("demo 进展")
        self.assertEqual(hits[0]["path"], "projects/demo-status.md")
        # One hop from the best hit: a cited entry the query itself never matched.
        self.assertEqual(
            hits[0]["see_also"],
            [{"ref": "methods/docker-cache.md", "title": "Docker 构建缓存排查"}],
        )
        self.assertTrue(all("see_also" not in h for h in hits[1:]))

    def test_no_expansion_for_weak_matches_or_already_shown_entries(self):
        both = self.store.search("构建")
        self.assertEqual({h["path"] for h in both},
                         {"methods/docker-cache.md", "projects/demo-status.md"})
        self.assertTrue(all("see_also" not in h for h in both))

        fuzzy = self.store.search("项目进展情况")
        self.assertTrue(fuzzy)
        self.assertEqual(fuzzy[0]["match"], "fuzzy")
        self.assertNotIn("see_also", fuzzy[0])

    def test_expansion_is_capped(self):
        body = " ".join(f"methods/note-{i}.md" for i in range(6))
        for i in range(6):
            self.store.upsert_entry("L1", f"note-{i}", f"笔记 {i}", "备注", "内容。")
        self.store.upsert_entry("L3", "hub", "索引条目", "引用很多条目", body)
        hits = self.store.search("索引 条目")
        self.assertEqual(hits[0]["path"], "projects/hub.md")
        self.assertEqual(len(hits[0]["see_also"]), mcp_server.SEE_ALSO_LIMIT)


class BatchReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.store = _store(self.base, "personal")
        self.store.upsert_entry("L1", "one", "条目一", "摘要一", "第一条正文。")
        self.store.upsert_entry("L2", "two", "条目二", "摘要二", "第二条正文。")

    def test_batch_read_dedupes_and_returns_partial_errors(self):
        res = self.store.read_entries(["methods/one.md", "preferences/two.md", "methods/one.md", "methods/missing.md"])
        self.assertEqual(res["count"], 2)
        self.assertEqual([e["path"] for e in res["entries"]], ["methods/one.md", "preferences/two.md"])
        self.assertEqual(len(res["errors"]), 1)
        self.assertEqual(res["errors"][0]["path"], "methods/missing.md")

    def test_batch_outline_uses_the_same_per_entry_limits_as_single_reads(self):
        paths = [f"methods/doc{i}.md" for i in range(mcp_server.MAX_BATCH_READ)]
        for index, path in enumerate(paths):
            body = LONG * 5 if index % 2 else "".join(f"## {i} {'节' * 95}\n内容。\n" for i in range(100))
            (self.store.root / path).write_text(body, encoding="utf-8")
        _, batch = mcp_server._handle_tool_call(self.store, "memory_read", {"paths": paths, "outline": True})
        self.assertEqual(batch["count"], len(paths))
        for path, entry in zip(paths, batch["entries"]):
            self.assertEqual(entry, self.store.read_entry(path, outline=True))
            self.assertTrue(entry["partial"])
            self.assertTrue(entry["outline_truncated"])
            self.assertLessEqual(len(entry["content"]), mcp_server.OUTLINE_PREVIEW_CHARS)
            self.assertLessEqual(len(entry["sections"]), mcp_server.OUTLINE_MAX_SECTIONS)
            self.assertLessEqual(sum(len(s["section"]) for s in entry["sections"]), mcp_server.OUTLINE_TITLE_CHARS)

    def test_batch_defaults_and_ranges_apply_independently_across_libraries(self):
        shared = _store(self.base, "team")
        (shared.root / "methods/long.md").write_text("# 记录\n## 过程\n" + LONG * 6 + "\n结尾", encoding="utf-8")
        ws = mcp_server.WorkspaceStore(self.store.root)
        ws._stores = {"personal": self.store, "team": shared}
        ws._load_stores = lambda: None
        paths = ["methods/one.md", "team:methods/long.md"]
        _, auto = mcp_server._handle_tool_call(ws, "memory_read", {"paths": paths})
        self.assertEqual([e["partial"] for e in auto["entries"]], [False, True])
        self.assertNotIn("结尾", str(auto))
        self.assertIn("结尾", ws.read_entries(paths, full=True)["entries"][1]["content"])
        result = ws.read_entries(paths, start_line=1, end_line=2)
        self.assertEqual(result["entries"][1]["content"], "# 记录\n## 过程\n")
        self.assertEqual(result["entries"][1]["ref"], paths[1])

    def test_batch_read_tool_dispatch_and_validation(self):
        out, data = mcp_server._handle_tool_call(
            self.store,
            "memory_read",
            {"paths": ["methods/one.md", "preferences/two.md"]},
        )
        self.assertEqual(data["count"], 2)
        self.assertIn("第一条正文", out["content"][0]["text"])
        self.assertIn("第二条正文", out["content"][0]["text"])

        with self.assertRaisesRegex(ValueError, "not both"):
            mcp_server._handle_tool_call(
                self.store,
                "memory_read",
                {"path": "methods/one.md", "paths": ["preferences/two.md"]},
            )
        with self.assertRaisesRegex(ValueError, "requires 'path' or"):
            mcp_server._handle_tool_call(self.store, "memory_read", {})
        with self.assertRaisesRegex(ValueError, f"At most {mcp_server.MAX_BATCH_READ}"):
            self.store.read_entries([f"methods/n{i}.md" for i in range(mcp_server.MAX_BATCH_READ + 1)])
        with self.assertRaisesRegex(ValueError, "Not a readable markdown file"):
            self.store.read_entries(["methods/missing-a.md", "methods/missing-b.md"])

    def test_batch_read_supports_cross_library_workspace_refs(self):
        shared = _store(self.base, "team")
        shared.upsert_entry("L1", "guide", "团队指南", "共享指南", "团队规范内容。")
        ws = mcp_server.WorkspaceStore(self.store.root)
        ws._stores = {"personal": self.store, "team": shared}
        ws._load_stores = lambda: None
        res = ws.read_entries(["methods/one.md", "team:methods/guide.md"])
        self.assertEqual(res["count"], 2)
        self.assertEqual([e["ref"] for e in res["entries"]], ["methods/one.md", "team:methods/guide.md"])

    def test_memory_list_supports_limit_and_compact_projection(self):
        self.store.upsert_entry("L3", "three", "条目三", "摘要三", "第三条正文。")
        _, full = mcp_server._handle_tool_call(self.store, "memory_list", {})
        _, capped = mcp_server._handle_tool_call(
            self.store, "memory_list", {"limit": 2, "compact": True}
        )
        self.assertEqual(len(full), 3)
        self.assertEqual(len(capped), 2)
        for item in capped:
            self.assertIn("ref", item)
            self.assertIn("title", item)
            self.assertIn("description", item)
            self.assertNotIn("library", item)
            self.assertNotIn("trust", item)
            self.assertNotIn("created_at", item)
        self.assertLess(
            len(json.dumps(capped, ensure_ascii=False)),
            len(json.dumps(full, ensure_ascii=False)),
        )
