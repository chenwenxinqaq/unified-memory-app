"""Scope and filter continuity on the memory overview and its activity links."""

from html import unescape
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))

from manager import Entry, InvalidEntry, Library  # noqa: E402
sys.path.insert(0, str(CODE / "mcp"))
import server
from ui import activity, clients  # noqa: E402


class ActivityEnvironmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_ENV_ID="A",
                         UNIFIED_MEMORY_STATE_DIR=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        (self.root / "MEMORY.md").write_text("# Memory\n\n## L1\n\n## L3\n", encoding="utf-8")
        for directory in ("methods", "projects"):
            (self.root / directory).mkdir()
        self.library = Library(self.root, "个人库")

    def test_readonly_mount_uses_scoped_titles_and_lint(self):
        for layer, slug, scope in (("L1", "public", "global"), ("L1", "private", "local"), ("L3", "hidden", "global")):
            self.library.save_topic("", "", layer, slug + " 标题", "摘要", "正文", slug=slug, scope=scope)
        team = Library(self.root, "共享库", library_id="team", role="shared", mode="ro",
                       allowed_layers={"L1"}, allow_user_managed=False)
        with patch("unimem.app.control.agent_specs", return_value={}), patch.object(activity.engine, "MemoryStore") as rebuild:
            html = activity.render_overview({}, [], "team", root=self.root, store=team.store, token="token")
            self.assertIn("public 标题", html)
            self.assertNotIn("private 标题", html)
            self.assertNotIn("hidden 标题", html)
            self.assertNotIn("/verify_topic", html)
            self.assertNotIn("去编辑", html)
            report = {"suggestions": [{"kind": "archive_stale", "target_path": "methods/public.md",
                                       "id": "demo", "fingerprint": "a", "title": "整理", "reason": "测试"}]}
            with patch.object(clients.upkeep, "public_morning_note", return_value=report):
                self.assertIn("public 标题", clients.render_upkeep_panel("token", "team", team))
            rebuild.assert_not_called()

    def test_overview_links_keep_filters_and_change_only_selected_facet(self):
        self.library.save_topic("", "", "L1", "主题", "摘要", "正文", slug="demo")
        self.library.save(Entry(name="note", title="手记", body="内容"))
        filters = {"q": "页面 & 文字", "env": "local", "layer": "L1", "window": "expired"}
        with patch("unimem.app.control.agent_specs", return_value={}):
            html = activity.render_overview(
                self.library.read_index()[1], self.library.list()[0], "primary", root=self.root, token="token",
                store=self.library.store, filters=filters, libraries={"primary": self.library},
            )
        links = [parse_qs(urlsplit(unescape(link)).query) for link in re.findall(r'href="([^"]+)"', html)]
        for name, value in (("topic", "methods/demo.md"), ("entry", "note"), ("layer", "L2"),
                            ("window", "7d"), ("view", "edit_topic")):
            matches = [params for params in links if params.get(name) == [value]]
            self.assertTrue(matches, name)
            for params in matches:
                for key, original in filters.items():
                    self.assertEqual(params[key], [value if name == key else original])
        self.assertIn('name="return_env" value="local"', html)
        foreign_link = activity._ref_link("methods/demo.md", "primary", "team", {"methods/demo.md": "个人标题"},
                                          filters=filters)
        self.assertNotIn("个人标题", foreign_link)
        self.assertNotIn("env=", foreign_link)

    def test_upkeep_pending_and_failure_are_not_a_clean_bill_of_health(self):
        for pending in (0, 1):
            report = {"pending_l0_count": pending, "suggestions": []}
            with patch.object(clients.upkeep, "public_morning_note", return_value=report), \
                    patch.object(self.library.store, "list_l0_proposals", return_value=[{}] * pending):
                html = clients.render_upkeep_panel("csrf", "primary", self.library)
            self.assertIn("暂无整理建议", html)
            self.assertEqual("待审批" in html, bool(pending))
            self.assertNotIn("当前库状态整洁", html)
        with patch.object(clients.upkeep, "public_morning_note", side_effect=OSError("unreadable")):
            self.assertIn("检查未完成", clients.render_upkeep_panel("csrf", "primary", self.library))

    def test_recent_activity_links_resolve_titles_only_inside_the_owning_mount(self):
        for layer, slug, scope in (("L1", "demo", "global"), ("L1", "private", "local"), ("L3", "hidden", "global")):
            self.library.save_topic("", "", layer, slug + " 标题", "摘要", "正文", slug=slug, scope=scope)
        team = Library(self.root, "共享库", library_id="team", role="shared", mode="ro",
                       allowed_layers={"L1"}, allow_user_managed=False)
        summary = {
            "now": 100,
            "recent_writes": [{"t": 99, "ref": ref} for ref in (
                "team:methods/demo.md", "team:methods/private.md", "team:projects/hidden.md",
                "unmounted:methods/demo.md", "methods/deleted.md", "methods/demo.md",
            )],
            "recent_queries": [],
            "top_hits": [{"ref": "methods/demo.md", "library": "team", "hits": 2}],
        }
        html = activity._recent_activity(summary, "primary", {"methods/demo.md": "个人标题"}, {"team": team}, {"q": "prior"})
        self.assertEqual(html.count("共享库 · demo 标题"), 2)
        self.assertEqual(html.count("个人标题"), 1)
        for hidden in ("private", "hidden", "unmounted", "deleted", "最近查询"):
            self.assertNotIn(hidden, html)
        links = [parse_qs(urlsplit(unescape(link)).query) for link in re.findall(r'href="([^"]+)"', html)]
        self.assertEqual([p["library"] for p in links], [["team"], ["primary"], ["team"]])
        self.assertEqual([p.get("q") for p in links], [None, ["prior"], None])
        self.assertTrue(all(p["topic"] == ["methods/demo.md"] for p in links))

    def test_recent_activity_collapses_empty_columns_and_never_shows_stale_paths(self):
        summary = {"now": 100, "recent_writes": [{"t": 99, "ref": "unknown:methods/stale.md"}],
                   "recent_queries": [], "top_hits": []}
        empty = activity._recent_activity(summary, "primary", {}, None, None)
        self.assertIn("activity-empty", empty)
        self.assertNotIn("activity-cols", empty)
        self.assertNotIn("stale", empty)
        summary["recent_queries"].append({"t": 99, "query": "查询 <示例>", "hits": 3})
        html = activity._recent_activity(summary, "primary", {}, None, None)
        self.assertIn("查询 &lt;示例&gt;", html)
        self.assertIn("最近查询", html)
        self.assertNotIn("最近写入", html)
        self.assertNotIn("高频命中", html)
        self.assertNotIn("stale", html)

    def test_standalone_stats_include_calls_across_libraries_without_repeating_the_page_title(self):
        for source, owner in (("mcp", "personal"), ("cli", "team")):
            activity.audit_log.record({"source": source, "library": owner, "tool": "memory_upsert",
                                       "ok": True, "ref": "methods/deleted.md"})
        with patch("unimem.app.control.agent_specs", return_value={}):
            html = activity.render_activity_panel("primary", root=self.root, store=self.library.store, return_view="activity")
        stats = re.search(r'<span class="recent-stats"[^>]*>([^<]+)</span>', html)[1]
        self.assertEqual(stats, "本机全部记忆库 · 今日查询 0 次 · 今日写入 2 次")
        self.assertNotIn("<h2>AI 读写动态</h2>", html)
        self.assertNotIn("deleted", html)

    def test_layer_usage_counts_only_currently_visible_mount_refs(self):
        for layer, slug, scope in (("L1", "public", "global"), ("L1", "private", "local"), ("L3", "hidden", "global")):
            self.library.save_topic("", "", layer, slug + " 标题", "摘要", "正文", slug=slug, scope=scope)
        team = Library(self.root, "共享库", library_id="team", role="shared", mode="ro",
                       allowed_layers={"L1"}, allow_user_managed=False)
        hits = [
            {"ref": "methods/public.md", "layer": "L1"},
            {"ref": "team:methods/public.md", "layer": "L1", "promoted": True},
            {"ref": "team:methods/private.md", "layer": "L1"},
            {"ref": "team:projects/hidden.md", "layer": "L3"},
        ]
        activity.audit_log.record(server._audit_event("memory_search", {"library": "*"}, hits, True, 1))
        activity.audit_log.record({"source": "mcp", "tool": "memory_search", "ok": True,
                                   "refs": ["methods/public.md"], "library": "team"})
        activity.audit_log.record({"source": "cli", "tool": "memory_read", "ok": True,
                                   "refs": ["team:methods/public.md", "team:methods/private.md"]})
        with patch("unimem.app.control.agent_specs", return_value={}):
            html = activity.render_activity_panel("team", root=self.root, store=team.store)
        table = html.split('aria-labelledby="layer-usage-heading"')[1].split("</table>")[0]
        self.assertIn("<tr><td>L1 方法</td><td>2</td><td>1/1</td><td>1</td><td>0</td>", table)
        self.assertIn("<tr><td>L3 项目</td><td>0</td><td>—</td><td>0</td><td>0</td>", table)
        self.assertIn("不代表实际采纳", html)

    def test_pre_environment_log_shows_only_historical_counts(self):
        now = activity.time.time()
        old = dict(source="mcp", tool="memory_search", t=now - 30, tokens=300, ok=True,
                   query="private-query", refs=["projects/private-ref.md"], client="private-client")
        events = [
            old, dict(old, source="cli", tool="memory_upsert", tokens=50),
            dict(old, ok=False), dict(old, environment_id=""), dict(old, environment_id=None),
            dict(old, tool="memory_upsert", action="pending_approval"),
            dict(t=now-1, source="mcp", ok=True, tool="memory_upsert", action="pending_approval", environment_id="A"),
            dict(t=now-1, source="mcp", ok=False, tool="memory_search", environment_id="A", query="failed"),
            dict(old, environment_id="Linux-Lab"), dict(old, environment_id="invalid/id"),
            dict(old, source="hook"), dict(old, t=now + 100), dict(old, t=now - 8 * 86400),
            dict(old, tool="memory_libraries"), dict(old, tool=["bad"]),
        ]
        with patch.object(activity.audit_log, "read_events", return_value=events), \
                patch("unimem.app.control.agent_specs", return_value={}):
            self.assertNotIn("legacy", activity.audit_log.summarize(environment_id="A"))
            summary = activity.audit_log.summarize(environment_id="A", include_legacy=True)
            self.assertEqual(summary["total_events"], 2)
            self.assertEqual(summary["writes_today"], 0)
            self.assertFalse(summary["recent_queries"])
            self.assertFalse(summary["recent_writes"])
            self.assertEqual(summary["usage_7d"]["tokens_total"], 0)
            self.assertEqual(summary["legacy"]["tokens"], 350)
            self.assertEqual(summary["legacy"]["measured"], 2)
            self.assertNotIn("private-", str(summary))
            html = activity.render_activity_panel("primary", store=self.library.store, return_view="activity")
        self.assertIn("旧版记录 · 未标环境", html)
        self.assertIn("共查 1 次 · 共写 1 次", html)
        self.assertIn("重连 MCP", html)
        self.assertIn("约 350 token", html)
        self.assertNotIn("private-", html)
        self.assertNotIn("linux-lab", html.lower())
        self.assertNotIn('id="usage-heading"', html)
        self.assertEqual(html.count('class="daily-trend"'), 1)

    def test_current_and_legacy_log_trends_never_mix(self):
        now = activity.time.time()
        event = dict(source="mcp", tool="memory_search", t=now - 1, ok=True)
        events = [dict(event, query="旧版的提问"), dict(event, environment_id="A", query="新的提问"),
                  dict(event, environment_id="B", query="他机提问"), dict(event, tool="memory_upsert")]
        with patch.object(activity.audit_log, "read_events", return_value=events), \
                patch("unimem.app.control.agent_specs", return_value={}):
            html = activity.render_activity_panel("primary", store=self.library.store, return_view="activity")
        self.assertIn('id="trend-heading"', html)
        self.assertEqual(html.count('class="daily-trend"'), 2)
        self.assertIn('<details class="activity-legacy">', html)
        self.assertIn("共查 1 次 · 共写 0 次", html)
        self.assertIn("共查 1 次 · 共写 1 次", html)
        self.assertIn("新的提问", html)
        for unexpected in ("旧版的提问", "他机提问"):
            self.assertNotIn(unexpected, html)

    def test_activity_reports_read_failure_instead_of_empty_chart(self):
        log = activity.audit_log.audit_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        log.mkdir()
        html = activity.render_activity_panel("primary", store=self.library.store)
        self.assertIn("暂时无法统计", html)
        self.assertNotIn("暂无成功读写", html)

    def test_empty_activity_avoids_false_zero_charts(self):
        with patch.object(activity.audit_log, "read_events", return_value=[]), \
                patch("unimem.app.control.agent_specs", return_value={}):
            html = activity.render_activity_panel("primary", store=self.library.store, return_view="activity")
        self.assertIn("刷新动态", html)
        self.assertNotIn("旧版记录", html)
        self.assertNotIn('class="daily-trend"', html)
        self.assertNotIn('id="usage-heading"', html)

    def test_invalid_note_binding_does_not_become_global_or_local(self):
        self.library.save(Entry(name="note", title="手记", body="内容"))
        source = self.library.read("note").markdown()
        for owner in ("", "   ", " A", "A ", "A/B"):
            with self.subTest(owner=owner), self.assertRaises(InvalidEntry):
                Entry.from_file("note", source.replace('environment_id: "A"', f'environment_id: "{owner}"').encode())
