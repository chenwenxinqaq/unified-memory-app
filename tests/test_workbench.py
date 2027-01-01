"""Navigation totals and requests must describe the selected mount and visible scope."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))
from tests.native_page import view
from unimem.app.shell import shell_state
from unimem.app import workspace
from unimem.app.signals import ItemSignals
from unimem.app.browse import MemoryFilters
from memory_entries import Entry, IndexedTopic, InvalidEntry


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.library = SimpleNamespace(role="personal", allowed_layers={"L0", "L1", "L3"}, label="本地库")
        self.library.is_readonly = False
        self.library.store = SimpleNamespace(list_l0_proposals=lambda: ())
        self.topic = IndexedTopic("方法", "", "L1", "methods/method.md")
        self.project = IndexedTopic("项目", "", "L3", "projects/status.md")
        self.note = Entry(name="old", title="旧手记", status="archived")
        self.signals = SimpleNamespace(active_clients=2, for_item=lambda item:
            ItemSignals(hits=2, needs_review=True, expiration="已过期") if item is self.topic else ItemSignals())

    def overview(self, proposals=(), conflicts=0, issue=""):
        with patch.object(workspace.sync_status, "library_health", return_value=dict(conflicts=conflicts, sync_issue=issue)), \
                patch.object(workspace.attention.upkeep, "suggestion_summaries", return_value=[]):
            self.library.store.list_l0_proposals = lambda: proposals
            self.library.root = CODE
            return workspace.Overview("primary", self.library, [self.topic, self.project, self.note], self.signals, False)

    def test_navigation_round_trip_and_invalid_values(self):
        for layout in ("", "time", "layer"):
            for lens in ("", "attention", "hits"):
                f = MemoryFilters.parse(dict(layout=layout, lens=lens, q="方法", env="local"))
                self.assertEqual(MemoryFilters.parse(f.params()), f)
                self.assertEqual(MemoryFilters(**f.page_args()), f)
                self.assertEqual(f.order, "updated" if layout == "time" else "relevance")
        for fields in (dict(layout="hits"), dict(lens="global")):
            with self.assertRaises(InvalidEntry):
                MemoryFilters.parse(fields)

    def test_overlapping_attention_reasons_are_counted_once(self):
        overview = self.overview([dict(id="l0-123", title="<条件>", client="Codex")], 2, "已有冲突")
        self.assertEqual((overview.hits, overview.attention, overview.expired), (1, 3, 1))
        self.assertEqual(dict(overview.layers), {"L1": 1, "L3": 1})
        self.assertEqual(len(overview.tasks("primary", MemoryFilters(lens="attention"))), 2)
        self.assertEqual(len(overview.tasks("primary", MemoryFilters(lens="attention", q="codex"))), 1)
        for filters in (MemoryFilters(), MemoryFilters(lens="hits"), MemoryFilters(lens="attention", env="other")):
            self.assertEqual(overview.tasks("primary", filters), [])

    def test_lenses_only_narrow_the_already_visible_input(self):
        topics = {x.path: x for x in [self.topic, self.project]}
        for lens in ("hits", "attention"):
            filtered, notes = workspace.through_lens(MemoryFilters(lens=lens), self.signals, topics, [self.note])
            self.assertEqual(filtered, {self.topic.path: self.topic})
            self.assertFalse(notes)
        self.assertEqual(len(topics), 2)

    def test_shell_localizes_builtin_labels_without_translating_mount_names(self):
        self.library.label = "统一本地记忆"
        with patch("unimem.app.shell.agent_quota.sidebar_alert_badge", return_value=None), \
                patch("unimem.app.shell.vault_service.enabled", return_value=False), \
                patch("unimem.app.shell.environment_scope.current_environment_id", return_value="my-lab"):
            state = shell_state({"primary": self.library}, "primary", "library", desktop=True)
        state.update(skip="filter-q", filters={})
        self.assertIn("全部可用", view("shell", state))
        local = view("shell", state, lang="en")
        self.assertRegex(local, r'class="trail-library"[^>]*>Local library</a>')
        self.assertIn('class="wb-only-library" title="Local library">Local library', local)
        self.assertIn('data-label="Available"', local)
        state["libraries"].append(dict(key="team", label=self.library.label, access="readonly"))
        team = view("shell", dict(state, library="team"), lang="en")
        self.assertRegex(team, r'class="trail-library"[^>]*>统一本地记忆</a>')
        self.assertIn('title="统一本地记忆">统一本地记忆</span>', team)
        self.assertIn('title="Local library">Local library</span>', team)
        custom = view("shell", dict(state, label="自选库"), lang="en")
        self.assertRegex(custom, r'class="trail-library"[^>]*>自选库</a>')

    def test_no_empty_alert_badge_or_inaccessible_layers(self):
        self.signals.for_item = lambda item: ItemSignals()
        self.assertEqual(self.overview().attention, 0)
        with patch("unimem.app.shell.agent_quota.sidebar_alert_badge", return_value=None), \
                patch("unimem.app.shell.vault_service.enabled", return_value=False), \
                patch("unimem.app.shell.environment_scope.current_environment_id", return_value="my-lab"):
            state = shell_state({"primary": self.library}, "primary", "library", desktop=True)
        rail = view("shell", dict(state, skip="filter-q", filters={})).split("</aside>")[0]
        self.assertIn('data-count="attention"></small>', rail)
        self.assertNotIn('data-count="L2"', rail)
        self.assertEqual(rail.count('aria-current="page"'), 1)
