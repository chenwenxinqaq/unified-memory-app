"""Memory column ordering, search, scope and selection, without application state."""

from datetime import datetime
from html import unescape
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qsl, urlsplit

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))
from tests.native_page import view
from unimem.app.workspace import column_state  # noqa: E402
from unimem.app.signals import ItemSignals  # noqa: E402
from memory_entries import Entry, IndexedTopic, LAYERS  # noqa: E402
from unimem.app.browse import MemoryFilters, MemoryResults  # noqa: E402


def links(html):
    return [dict(parse_qsl(urlsplit(unescape(link)).query)) for link in re.findall(r'href="([^"]+)"', html)]


class MemoryColumnTests(unittest.TestCase):
    def setUp(self):
        self.library = SimpleNamespace(role="personal", is_readonly=False, allowed_layers=set(LAYERS))
        self.project = IndexedTopic("项目", "摘要", "L3", "projects/demo.md")
        self.limit = IndexedTopic("授权", "", "L0", "constraints/limit.md")
        self.note = Entry(name="note", title="便签", layer="L2")
        self.signals = SimpleNamespace(for_item=lambda item: ItemSignals())

    def listing(self, *items, **options):
        filters = MemoryFilters(**options)
        results = MemoryResults(self.library, {}, [], filters)
        results.rows = [(1, "user" if isinstance(item, Entry) else "index", item) for item in items]
        return column_state("primary", self.library, filters, results, self.signals, "desk-a",
                            datetime.now().astimezone())

    def tasks(self, data, title):
        task = dict(id="demo", kind="proposal", title=title, client="Codex")
        return view("library", {**data, "tasks": [task], "total": data["total"] + 1}, part="column")

    def test_groups_preserve_order_within_layer_and_select_exactly_one_result(self):
        items = (self.project, self.note, IndexedTopic("归档", "", "L4", "archive/a.md"),
                 IndexedTopic("方法", "", "L1", "methods/a.md"), self.limit,
                 IndexedTopic("项目二", "", "L3", "projects/b.md"))
        listing = self.listing(*items)
        self.assertEqual(listing["groups"][0]["rows"][0]["target"], {"topic": self.limit.path})
        html = view("library", listing, part="groups")
        self.assertEqual(re.findall(r'<h2 id="group-(L\d)">', html), ["L0", "L3", "L1", "L2", "L4"])
        self.assertLess(html.index("projects%2Fdemo"), html.index("projects%2Fb"))
        for kind, item, key in [("index", self.limit, "topic=constraints%2Flimit.md"), ("user", self.note, "entry=note")]:
            current = {"entry": item.name} if kind == "user" else {"topic": item.path}
            html = view("library", {**listing, "selected": current}, part="groups")
            self.assertEqual(html.count('aria-current="page"'), 1)
            self.assertIn(f'{key}#detail-title" aria-current="page"', html)

    def test_time_and_keyword_search_keep_result_order_and_explicit_layout_round_trips(self):
        for options in ({"layout": "time"}, {"q": "项目"}):
            listing = self.listing(self.project, self.limit, **options)
            self.assertEqual(listing["groups"][0]["rows"][0]["target"], {"topic": self.project.path})
            html = view("library", listing, part="groups")
            self.assertNotIn('class="memory-group"', html)
        grouped = self.listing(self.project, self.limit, q="项目", layout="layer", lens="hits", env="global")
        self.assertEqual(grouped["groups"][0]["rows"][0]["target"], {"topic": self.limit.path})
        html = view("library", grouped, part="column")
        self.assertIn('name="layout" value="layer"', html)
        self.assertIn('name="lens" value="hits"', html)
        self.assertIn('data-cmdk-trigger', html)
        common = dict(library="primary", q="项目", lens="hits", env="global")
        self.assertIn(dict(common, layout="time", sort="updated"), links(html))
        self.assertIn(dict(common, layout="layer", topic=self.project.path), links(html))
        self.assertIn(common, links(html))  # Return to relevance.

    def test_direct_scopes_and_filter_reset_preserve_search_and_lens(self):
        listing = self.listing(self.project, q="ab", layer="L3", env="local", window="7d", lens="attention")
        html = view("library", listing, part="column")
        scopes = re.search(r'<nav class="memory-scopes"[^>]+>(.*?)</nav>', html).group(1)
        self.assertLess(html.index('id="filter-q"'), html.index(scopes))
        self.assertLess(html.index(scopes), html.index("<details"))
        self.assertEqual(html.count('aria-label="适用环境"'), 1)
        self.assertEqual(scopes.count('aria-current="page"'), 1)
        self.assertIn('aria-label="当前可用，移除筛选 仅此环境专属"', scopes)
        base = dict(library="primary", q="ab", lens="attention")
        self.assertEqual(links(scopes), [dict(base, layer="L3", window="7d", **extra)
                                        for extra in ({}, {"env": "local"}, {"env": "global"}, {"env": "other"})])
        self.assertIn(base, links(html))
        self.assertIn("清除筛选", html)
        self.assertIn('aria-label="排序方式"', html)
        self.assertIn('aria-label="来源"', html)

    def test_signals_are_escaped_and_global_rows_stay_quiet(self):
        quiet = view("library", self.listing(self.project), part="groups")
        self.assertNotIn("memory-notes", quiet)
        self.assertNotIn("通用", quiet)
        local = IndexedTopic("方法 <a>", "摘要 <img>", "L1", "methods/a.md", environment_id="desk-a")
        self.signals.for_item = lambda item: ItemSignals(label="Antigravity <test> 命中 9 次")
        html = view("library", self.listing(local), part="groups")
        self.assertIn("仅本机", html)
        self.assertIn("Antigravity &lt;test&gt; 命中 9 次", html)
        self.assertNotIn("<img>", html)
        self.assertNotIn("<a>", html)
        self.signals.for_item = lambda item: ItemSignals(needs_review=True, label="AI 新写入 · 待核实")
        self.assertIn('class="memory-signal attention">AI 新写入 · 待核实', view("library", self.listing(self.project), part="groups"))

    def test_foreign_environment_and_shared_mount_do_not_offer_local_mutation(self):
        remote = IndexedTopic("外部方法", "", "L1", "methods/b.md", environment_id="desk-b")
        page = view("library", self.listing(remote, env="other"), part="column")
        self.assertIn("desk-b · 只读", page)
        self.assertIn(dict(library="primary", env="other", topic=remote.path), links(page))
        self.assertNotIn("view=new", page)
        self.library.role = "shared"
        self.assertNotIn("env=local", view("library", self.listing(self.project), part="column"))

    def test_lens_empty_states_and_leading_actions_never_duplicate_prompts(self):
        for lens, message in (("attention", "暂无待关注"), ("hits", "暂无命中")):
            listing = self.listing(lens=lens)
            self.assertFalse(listing["groups"])
            html = view("library", listing, part="column")
            self.assertIn(message, html)
            self.assertNotIn("view=new", html)
            self.assertIn(dict(library="primary"), links(html))
            only_leading = self.tasks(listing, "有待处理事项")
            self.assertIn("<strong>有待处理事项</strong>", only_leading)
            self.assertNotIn("library-empty", only_leading)
        full = self.tasks(self.listing(self.limit), "待核实")
        self.assertLess(full.index("待核实"), full.index("memory-group"))
