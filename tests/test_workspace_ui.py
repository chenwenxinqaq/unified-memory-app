"""Web and desktop UI contracts and range-aware, local quota charts."""

from datetime import datetime, timezone
from pathlib import Path
from string import Template
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener
import os
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "manager"), str(ROOT / "scripts")]
import agent_quota  # noqa: E402
import manager  # noqa: E402
import memoryctl  # noqa: E402
from ui import assets, quotas  # noqa: E402
import unimem_engine as engine  # noqa: E402
from package_release import CLI_FILES, PUBLIC_FILES  # noqa: E402


class IsolatedWorkspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, HOME=str(self.home), UNIFIED_MEMORY_ENV_ID="ui-demo",
                         UNIFIED_MEMORY_ROOT=str(self.home / "lib"),
                         UNIFIED_MEMORY_CONFIG_DIR=str(self.home / "config"),
                         UNIFIED_MEMORY_STATE_DIR=str(self.home / "state"),
                         UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        env.start()
        self.addCleanup(env.stop)


class QuotaWindowTests(IsolatedWorkspace):
    """A selected range is a different projection of the same scan, never another fetch."""

    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 3, 4, 12, tzinfo=timezone.utc)
        self.service = agent_quota.QuotaService(home=self.home)
        agent_quota.update_config(enabled=True, agy_usage_enabled=False, home=self.home,
                                  providers={"codex": True, "claude": True, "deepseek": False})

        def record(**days):
            return {"daily": {day: {"total_tokens": value} for day, value in days.items()}}

        files = {
            "codex:one": record(**{"2025-12-20": 1, "2026-02-03": 2, "2026-03-04": 4}),
            "codex:two": record(**{"2026-03-04": 8}),
            "claude:one": record(**{"2026-02-02": 16, "2026-02-27": 32}),
            "deepseek:disabled": record(**{"2026-03-04": 64}),
        }
        cache = patch.object(self.service, "_load_cache", return_value={"files": files})
        self.cache = cache.start()
        self.addCleanup(cache.stop)

    def status(self, days, chart=True):
        agent_quota.update_config(home=self.home, lookback_days=days)
        self.cache.reset_mock()
        with patch.object(self.service, "_scan_incremental", side_effect=AssertionError("unexpected scan")):
            result = self.service.status_payload(scan=False, now_dt=self.now, chart_period=chart)
        self.cache.assert_called_once()
        self.assertEqual(len(result["daily_trend"]), 7)
        self.assertEqual(result["mode"], "local_only")
        return result

    def test_seven_day_default_keeps_original_schema(self):
        state = self.status(7)
        self.assertNotIn("period_trend", state)
        self.assertEqual(sum(d["total_tokens"] for d in state["daily_trend"]), 44)
        self.assertEqual(state, self.status(7, chart=False))

    def test_thirty_days_respect_boundary_and_include_empty_dates(self):
        state = self.status(30)
        rows = state["period_trend"]
        self.assertEqual((len(rows), rows[0]["iso_date"], rows[-1]["iso_date"]), (30, "2026-02-03", "2026-03-04"))
        self.assertEqual(rows[1]["total_tokens"], 0)
        self.assertEqual(rows[-1]["by_provider"]["codex"], 12)
        self.assertEqual(state["summary"]["period_tokens"], 46)
        self.assertEqual(sum(d["total_tokens"] for d in rows), 46)
        self.assertNotIn("period_trend", self.status(30, chart=False))

    def test_all_months_sum_to_summary_for_each_enabled_provider(self):
        state = self.status(0)
        rows = state["period_trend"]
        self.assertEqual([d["iso_date"] for d in rows], ["2025-12", "2026-02", "2026-03"])
        self.assertEqual([d["total_tokens"] for d in rows], [1, 50, 12])
        self.assertEqual(sum(d["total_tokens"] for d in rows), state["summary"]["period_tokens"])
        for item in state["providers"]:
            total = sum(d["by_provider"].get(item["provider"], 0) for d in rows)
            self.assertEqual(total, item["period"]["total_tokens"])
        self.assertNotIn("period_trend", self.status(0, chart=False))

    def test_no_history_has_no_invented_months(self):
        self.cache.return_value = {"files": {}}
        self.assertEqual(self.status(0)["period_trend"], [])

    def test_summary_meters_distinguish_zero_from_missing_and_follow_display_metric(self):
        state = self.status(7)
        summary = state["summary"]
        with patch.object(self.service, "status_payload", return_value=state):
            def panel():
                return quotas.render_quotas_panel("", "", service=self.service)

            summary.update(period_cache_hit_rate=None, tightest_quota=None)
            self.assertNotIn("data-percent=", panel())
            summary.update(period_cache_hit_rate=0, tightest_quota=dict(
                display_name="Codex", group="Pro", window="5h", severity="ok",
                used_percent=62.5, remaining_percent=37.5))
            for metric, value in (("used", 62.5), ("remaining", 37.5)):
                state["config"]["display_metric"] = metric
                html = panel()
                self.assertIn('data-percent="0.0"', html)
                self.assertIn(f'data-percent="{value}"', html)
                self.assertEqual(html.count("data-percent="), 2)

    def test_quota_first_paint_matches_javascript_to_fixed(self):
        state = self.status(7)
        state["config"]["display_metric"] = "used"
        window = dict(display_name="Codex", group="Pro", window="5h", label="5h",
                      severity="ok", passed_reset=False, used_percent=70.25)
        state["summary"].update(tightest_quota=window, period_cache_hit_rate=0.7025)
        item = next(p for p in state["providers"] if p["provider"] == "codex")
        item.update(status="ok", quota_status="", quota_hint="", quota=dict(
            source="local_log", tightest=window, groups=[dict(name="Pro", windows=[window])]))
        with patch.object(self.service, "status_payload", return_value=state):
            html = quotas.render_quotas_panel("", "", service=self.service)
        self.assertEqual(html.count('data-percent="70.3"'), 2)
        self.assertIn('已用 70.3%', html)
        self.assertIn('value="70.3"', html)
        self.assertIn('用 70.3%', html)
        self.assertEqual(quotas._format_pct(0.05), "0.1%")
        self.assertEqual(quotas._format_pct(70.15), "70.2%")
        self.assertEqual(quotas._format_pct(99.99), "100%")
        self.assertEqual(quotas.format_tokens(10_250), "10.3K")

    def test_quota_range_uses_visible_label_with_separate_description(self):
        state = self.status(7)
        with patch.object(self.service, "status_payload", return_value=state):
            html = quotas.render_quotas_panel("", "", service=self.service)
        for text, description in (("近 7 天", "统计近 7 天"), ("近 30 天", "统计近 30 天"), ("全部", "全部时间")):
            self.assertIn(f'aria-description="{description}">{text}</button>', html)

    def test_missing_quota_percentage_does_not_become_a_zero_meter(self):
        state = self.status(7)
        state["summary"]["period_cache_hit_rate"] = None
        window = dict(display_name="Codex", group="Pro", window="5h", label="5h",
                      severity="ok", passed_reset=False)
        state["summary"]["tightest_quota"] = window
        item = next(p for p in state["providers"] if p["provider"] == "codex")
        item.update(status="ok", quota_status="", quota_hint="", quota=dict(
            source="local_log", tightest=window, groups=[dict(name="Pro", windows=[window])]))
        with patch.object(self.service, "status_payload", return_value=state):
            for metric in ("used", "remaining"):
                state["config"]["display_metric"] = metric
                for value in (None, float("nan"), float("inf")):
                    with self.subTest(metric=metric, value=value):
                        window[metric + "_percent"] = value
                        html = quotas.render_quotas_panel("", "", service=self.service)
                        self.assertNotIn("data-percent=", html)
                        self.assertNotIn('class="quota-inline-bar', html)
                        self.assertEqual(html.count('<strong>—</strong>'), 2)
                        self.assertIn('Pro · 5h</span><b>—</b>', html)
            state["summary"]["tightest_quota"] = {"display_name": "Balance only"}
            self.assertIn("<small>Balance only</small>", quotas.render_quotas_panel("", "", service=self.service))

    def test_projection_does_not_trigger_second_scan(self):
        agent_quota.update_config(home=self.home, lookback_days=30)
        with patch.object(self.service, "_scan_incremental", return_value=({}, 0, 0)) as scan:
            state = self.service.status_payload(scan=True, now_dt=self.now, chart_period=True)
        scan.assert_called_once()
        self.assertEqual(len(state["period_trend"]), 30)
        self.assertFalse(any(d["total_tokens"] for d in state["period_trend"]))


class WorkspaceTemplates(IsolatedWorkspace):
    def setUp(self):
        super().setUp()
        self.addCleanup(manager.configure_ui, desktop=assets.DESKTOP, template=assets.PAGE_TEMPLATE)
        root = self.home / "lib"
        root.mkdir()
        (root / "MEMORY.md").write_text("# §0\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n")
        for folder in (*engine.LAYER_DIRS.values(), "user-managed"):
            (root / folder).mkdir()
        lib = manager.Library(root, "演示库", role="personal")
        lib.store.upsert_entry("L1", "demo", "工作台测试", "摘要", "## 第一段\n\n测试正文")
        self.libs = {"primary": lib}

    def show(self, **args):
        return manager.render(self.libs, "primary", "test-csrf", agent_home=self.home, **args)

    def test_shared_navigation_and_local_assets_everywhere(self):
        for desktop, template in [(False, "page.html"), (True, "desktop.html")]:
            manager.configure_ui(desktop=desktop, template=Template((ROOT / "manager" / template).read_text()))
            cases = [{}, {"tab": "skills"}, {"topic_path": "methods/demo.md"}]
            cases += [dict(view=v) for v in ("activity", "quotas", "clients", "sync_hub", "conflicts",
                                             "index", "edit_index", "l0_review", "upkeep", "new")]
            for args in cases:
                with self.subTest(desktop=desktop, args=args):
                    page = self.show(**args)
                    for marker in ('id="wb-rail"', 'class="app-bar"', 'class="portable-nav"',
                                   'data-theme-choice="classic"', 'data-theme-choice="bento"',
                                   'id="display-dialog"', 'src="/app.js"', 'src="/appearance.js"'):
                        self.assertEqual(page.count(marker), 1, marker)
                    self.assertLess(page.index('src="/appearance.js"'), page.index('href="/style.css"'))
                    self.assertNotIn('<script src="http', page)
                    self.assertNotIn(" style=", page)

    def test_preview_does_not_repoint_client_launchers(self):
        self.assertNotIn('class="preview-label"', self.show())
        target = memoryctl.stable_bin_dir(self.home)
        target.mkdir(parents=True, exist_ok=True)
        sentinel = target / "umem"
        sentinel.write_text("# original launcher")
        env = dict(os.environ, UNIFIED_MEMORY_UI_PREVIEW="1")
        cmd = [sys.executable, "-B", str(ROOT / "manager" / "manager.py"), "--desktop", "--port", "0"]
        with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            try:
                address = proc.stdout.readline().strip()
                if not address:
                    self.fail(proc.stderr.read())
                self.assertTrue(address.startswith("http://127.0.0.1:"), address)
                with build_opener(ProxyHandler({})).open(address, timeout=5) as response:
                    self.assertIn('class="preview-label"', response.read().decode("utf-8"))
            finally:
                try:
                    proc.communicate("", timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(sentinel.read_text(), "# original launcher")
        self.assertEqual(list(target.iterdir()), [sentinel])

    def test_first_launch_separates_coverage_from_network_opt_in(self):
        html = self.show(view="quotas")
        self.assertIn('data-enabled="0"', html)
        self.assertIn("联网查询 Antigravity 额度", html)
        self.assertNotRegex(html, r'name="agy_usage_enabled"[^>]*checked')
        self.assertNotIn('id="quota-agy-hint"', html)
        self.assertNotIn('id="quota-refresh-all"', html)

    def test_assets_ship_in_source_and_cli(self):
        files = {str(p.relative_to(ROOT)) for kind in ("styles", "js")
                 for p in (ROOT / "manager" / kind).glob("*") if p.suffix in {".css", ".js"}}
        files.add("manager/ui/chrome.py")
        self.assertFalse(files.difference(PUBLIC_FILES))
        self.assertFalse(files.difference(CLI_FILES))
        script = assets.load_script()
        self.assertLess(script.index(b"window.drawQuotaCharts = "), script.index(b"window.drawQuotaCharts(trendWrap"))
        for desktop in (False, True):
            css = assets.load_style(desktop=desktop)
            self.assertTrue(css.startswith(b"@layer app, theme;"))
            self.assertEqual(css.count(b"@view-transition"), 1)
            self.assertIn(b"@view-transition {navigation:auto}", css.split(b"@layer app {", 1)[0])
            self.assertLess(css.index(b"@layer app {"), css.index(b"@layer theme {"))
            self.assertIn(b'[data-theme="bento"]', css)
            self.assertIn(b"prefers-reduced-motion", css)
            self.assertIn(b"[data-calm=yes]", css)
            self.assertIn(b".quota-settings-panel", css)


if __name__ == "__main__":
    unittest.main()
