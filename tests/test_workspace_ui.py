"""Web and desktop UI contracts and range-aware, local quota charts."""

from datetime import datetime, timezone
from pathlib import Path
from string import Template
from unittest.mock import patch
from urllib.parse import urljoin
from urllib.request import ProxyHandler, build_opener
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.client import HTTPConnection
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "manager"), str(ROOT / "scripts")]
import agent_quota  # noqa: E402
import manager  # noqa: E402
import memoryctl  # noqa: E402
from tests.native_page import framed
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

    def test_web_snapshot_is_additive_and_uses_the_selected_period(self):
        for days in (7, 30, 0):
            with self.subTest(days=days):
                legacy = self.status(days, chart=False)
                with patch("agent_quota.datetime") as clock:
                    clock.now.return_value.astimezone.return_value = self.now
                    data = self.service.web_payload(scan=False)
                self.assertEqual(data["options"], {
                    "lookback_days": [7, 30, 0], "poll_intervals": [0, 30, 60, 300],
                    "provider_order": list(agent_quota.PROVIDER_ORDER),
                })
                self.assertNotIn("options", legacy)
                self.assertEqual(data["daily_trend"], legacy["daily_trend"])
                self.assertEqual(data["summary"], legacy["summary"])
                rows = data.get("period_trend", data["daily_trend"])
                self.assertEqual(len(rows), {7: 7, 30: 30, 0: 3}[days])
                self.assertEqual(sum(d["total_tokens"] for d in rows), data["summary"]["period_tokens"])
                for old, new in zip(legacy["providers"], data["providers"]):
                    self.assertEqual(set(new["notice"]), {"status", "hint", "file"})
                    self.assertEqual(old, {k: v for k, v in new.items() if k != "notice"})
                self.assertNotIn("codex:one", json.dumps(data, allow_nan=False))

    def test_web_notice_codes_preserve_snapshot_labels_and_hide_session_content(self):
        path = agent_quota.snapshot_path("claude", self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"private": "not for the browser"}')
        state = self.service.web_payload(scan=False)
        items = {p["provider"]: p for p in state["providers"]}
        self.assertEqual(items["codex"]["notice"], {"status": "not_recorded", "hint": "codex", "file": ""})
        self.assertEqual(items["claude"]["notice"]["status"], "invalid")
        self.assertEqual(items["claude"]["notice"]["hint"], "invalid")
        self.assertIn(items["claude"]["notice"]["file"], items["claude"]["quota_hint"])
        self.assertNotIn("not for the browser", json.dumps(state))

    def test_mount_only_escapes_context_and_does_not_read_quota_state(self):
        with patch.object(agent_quota.QuotaService, "status_payload", side_effect=AssertionError("unexpected scan")):
            html = quotas.render_quotas_panel('a&"<agent>', 'tok"<en>')
        self.assertIn('data-library="a&amp;&quot;&lt;agent&gt;"', html)
        self.assertIn('data-csrf="tok&quot;&lt;en&gt;"', html)
        self.assertIn('translate="no"', html)
        self.assertIn(f'type="module" src="{assets.asset_prefix()}/js/quotas/main.js"', html)
        self.assertNotIn("data-chart", html)
        self.assertNotIn("quota-kpi", html)

    def test_native_usage_formatting(self):
        # Node is optional for the Python runtime. The CI and desktop toolchains
        # provide a version that detects native ES modules in .js files.
        node = shutil.which("node")
        if not node or subprocess.call([node, "-e", """
            const [major, minor] = process.versions.node.split('.').map(Number);
            process.exit(major > 22 || (major === 22 && minor >= 7) ? 0 : 1);
        """]):
            self.skipTest("requires Node 22.7+ for ES module syntax detection")
        check = subprocess.run([node, "--test", "tests/quotas.test.mjs", "tests/pages.test.mjs"], cwd=ROOT, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(check.returncode, 0, check.stdout)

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
                    page = framed(self.show(**args))
                    prefix = assets.asset_prefix()
                    for marker in ('id="wb-rail"', 'class="app-bar"', 'class="portable-nav"',
                                   'data-theme-choice="classic"', 'data-theme-choice="bento"',
                                   'id="display-dialog"',
                                   f'src="{prefix}/js/shell/main.js"', f'src="{prefix}/appearance.js"'):
                        self.assertEqual(page.count(marker), 1, marker)
                    self.assertLess(page.index(f'src="{prefix}/appearance.js"'),
                                    page.index(f'href="{prefix}/style.css"'))
                    self.assertEqual(page.count('/js/updates/'), 1)
                    self.assertIn('/js/updates/desktop.js' if desktop else '/js/updates/cli.js', page)
                    self.assertNotIn('<script src="http', page)
                    self.assertNotIn(" style=", page)
                    self.assertEqual(page.count('/js/quotas/main.js'), int(args.get("view") == "quotas"))

    def test_view_and_updater_follow_direct_asset_configuration(self):
        import views
        from tests.native_page import shell_state, state
        for desktop in (True, False):
            assets.configure_ui(desktop=desktop)
            updater = "/js/updates/desktop.js" if desktop else "/js/updates/cli.js"
            self.assertIs(views.DESKTOP, desktop)
            self.assertIs(views.PAGE_TEMPLATE, assets.PAGE_TEMPLATE)
            self.assertIs(manager.PAGE_TEMPLATE, assets.PAGE_TEMPLATE)
            for args in ({}, {"view": "new"}, {"view": "index"}):
                page = self.show(**args)
                self.assertEqual(page.count("/js/updates/"), 1)
                self.assertIn(updater, page)
                self.assertIs(shell_state(page)["desktop"], desktop)
                if args:
                    self.assertIs(state(page)["data"]["desktop"], desktop)

    def test_every_redirect_receipt_has_two_explicit_translations(self):
        from tests.native_page import node_command
        script = '''
import { receipt } from './manager/js/shared/receipts.js';
const keys = JSON.parse(process.argv[1]);
for (const key of keys) {
  const text = receipt(key);
  if (!text || !text('zh-CN') || !text('en') || text('zh-CN') === text('en')) throw Error(key);
}
'''
        subprocess.run([*node_command(), '--input-type=module', '-e', script, json.dumps(sorted(manager.NOTICE_IDS))],
                       cwd=ROOT, text=True, capture_output=True, check=True)

    def test_native_snapshot_is_inert_and_mirrors_the_json_projection(self):
        from tests.native_page import state
        marker = "</template><script>alert(1)</script> &amp; 😀"
        html = self.show(view="activity", q=marker)
        self.assertNotIn(marker, html)
        page = state(html)
        self.assertEqual(page["page"], "activity")
        self.assertEqual(page["data"]["filters"]["q"], marker)
        api = self.show(view="activity", q=marker, data_only=True)
        self.assertNotIn("test-csrf", json.dumps(api))
        self.assertEqual(page["data"].keys(), api["data"].keys())
        self.assertEqual(page["data"]["health"], api["data"]["health"])
        self.assertEqual(page["data"]["filters"], api["data"]["filters"])

    def test_rules_and_raw_index_share_the_same_visibility(self):
        from tests.native_page import rendered, state
        lib = self.libs["primary"]
        for raw in (False, True):
            args = dict(view="index", raw_mode=raw, q="demo")
            html = self.show(**args)
            self.assertEqual(state(html), self.show(**args, data_only=True))
            self.assertIn("全库原始索引", rendered(html))
            self.assertIn("view=edit_index", rendered(html))
            self.assertIn("Original library index", rendered(html, lang="en"))
            with patch.object(lib, "allowed_layers", frozenset({"L2"})), \
                    patch.object(lib.store, "read_entry", return_value={"content": "Scoped rules"}):
                data = state(self.show(**args))["data"]
                self.assertTrue(data["limited"])
                self.assertFalse(data["can_edit"])
                self.assertIn("Scoped rules", json.dumps(data))
                self.assertNotIn("methods/demo.md", json.dumps(data))

    def test_rules_report_an_unreadable_index_once(self):
        from tests.native_page import rendered
        with patch.object(self.libs["primary"], "read_index", side_effect=OSError("unreadable")):
            for desktop, template in [(False, "page.html"), (True, "desktop.html")]:
                manager.configure_ui(desktop=desktop, template=Template((ROOT / "manager" / template).read_text()))
                for raw in (False, True):
                    html = self.show(view="index", raw_mode=raw)
                    self.assertNotIn("无法读取这些文件", html)
                    self.assertEqual(rendered(html, lang="en").count("Cannot read this library"), 1)

    def test_native_json_stays_on_the_same_origin_and_live_mount(self):
        server = manager.ManagerServer(("127.0.0.1", 0), manager.Handler)
        server.libraries, server.agent_home, server.token = self.libs, self.home, "private-test-token"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        self.addCleanup(conn.close)
        route = "/api/page?view=activity"
        for path, headers, status in (
            (route, {}, 200), (route, {"Sec-Fetch-Site": "cross-site"}, 403),
            (route, {"Origin": "null"}, 403), (route + "&library=gone", {}, 400),
            (route.replace("activity", "unknown"), {}, 400),
            (route.replace("activity", "sessions"), {}, 404),
            (route + "&entry=unread", {}, 400), (route + "&topic=hidden", {}, 400),
            (route + "&view=activity", {}, 400), (route + "&tab=skills", {}, 400),
        ):
            with self.subTest(path=path, headers=headers):
                with patch.object(self.libs["primary"], "read", side_effect=AssertionError("entry read")):
                    conn.request("GET", path, headers=headers)
                    response = conn.getresponse()
                payload = response.read()
                self.assertEqual(response.status, status)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertIn("application/json", response.getheader("Content-Type"))
                self.assertNotIn(b"private-test-token", payload)
                if status == 200:
                    self.assertEqual(json.loads(payload)["page"], "activity")
                else:
                    self.assertNotIn(b"data", payload)

    def test_clients_page_omits_private_git_and_client_data(self):
        from tests.native_page import state, rendered
        private = "hidden-private-url"
        with patch("sync_git.git_status", return_value={"is_repo":True, "remote_url":private}):
            html = self.show(view="clients")
        data = state(html)["data"]
        self.assertNotIn(private, json.dumps(data))
        self.assertTrue(data["sync"]["remote"])
        self.assertTrue(data["agents"])
        self.assertNotIn("projects", data["sessions"])
        self.assertNotIn("data-setup=", rendered(html))
        self.assertIn("Global defaults", rendered(html, lang="en"))

    def test_vault_settings_separate_display_from_validated_prefill(self):
        from unimem.app import vault_service

        def remote(url, enabled):
            with patch("vault.Vault.config", return_value={"remote_url":url, "enabled":enabled}):
                return vault_service.settings()["remote"]

        for url in ("ssh://git@host/repo.git", "https://user@gitee.com/repo.git"):
            self.assertEqual(remote(url, True), url.split("://")[0] + "://***@" + url.split("@")[1])
            self.assertEqual(remote(url, False), url)
        for url in ("https://user:fixture-secret@host/repo", "https://ghp_fixture-secret@host/repo",
                    "https://host/repo?key=fixture-secret", "https://host/repo#fixture-secret",
                    "ssh://***@host/repo"):
            self.assertNotIn("fixture-secret", remote(url, True))
            self.assertEqual(remote(url, False), "")

    def test_sync_hub_never_exposes_raw_git_or_vault_configuration(self):
        from tests.native_page import state, rendered
        from unimem.app import sync_service
        secret = "fixture-private"
        remote = "https://user:" + secret + "@example.org/lib.git?token=" + secret
        item = dict(id="personal", label="Private <script>", mode="rw", layers=["L0","L1"], path="home",
                    git=dict(is_repo=True, remote_url=remote, conflicts=[secret], message=secret),
                    sync=dict(branch="main", remote_url=remote, unknown=secret))
        with patch.object(sync_service.mounts, "mount_list", return_value=[item]), \
                patch("sync_git.auth_method", return_value="ssh"), \
                patch("vault.Vault.config", return_value={"remote_url":remote, "password":secret}):
            html = self.show(view="sync_hub")
        snapshot = state(html)
        self.assertNotIn(secret, json.dumps(snapshot))
        card, = snapshot["data"]["cards"]
        self.assertEqual(card["git"]["conflicts"], 1)
        self.assertTrue(card["can_edit"])
        self.assertTrue(card["can_sync"])
        self.assertIn("https://***@example.org/lib.git", card["remote"])
        english = rendered(html, lang="en")
        self.assertIn("Private &lt;script&gt;", english)
        self.assertIn("Resolve conflicts", english)
        self.assertIn('name="mount_revision"', english)

    def test_shared_client_panel_does_not_scan_personal_inbox(self):
        from unimem.app import client_service
        with patch.object(client_service, "scan_stray_agent_memories") as scan:
            self.assertEqual(client_service.panel_state(self.home)["stray"], [])
            scan.assert_not_called()
        failure = {"error": ValueError("invalid settings"), "directories": ["private"]}
        self.assertEqual(client_service._session_view(failure), {"error": "invalid settings"})

    def test_preview_does_not_repoint_client_launchers(self):
        self.assertNotIn('class="preview-label"', framed(self.show()))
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
                    self.assertIn('class="preview-label"', framed(response.read().decode("utf-8")))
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
        with patch.object(agent_quota.QuotaService, "_scan_incremental", side_effect=AssertionError("scan")), \
                patch("agent_quota._query_agy", side_effect=AssertionError("network")):
            html = self.show(view="quotas")
            state = agent_quota.QuotaService(home=self.home).web_payload(scan=True)
        self.assertIn('id="quotas-root"', html)
        self.assertNotIn("data-enabled=", html)
        self.assertFalse(state["config"]["enabled"])
        self.assertFalse(state["config"]["agy_usage_enabled"])
        self.assertEqual(state["mode"], "local_only")

    def test_personal_panels_reject_direct_requests_under_a_shared_key_or_role(self):
        from tests.native_page import state
        lib = self.libs["primary"]
        for key, role in (("team", "personal"), ("primary", "shared"), ("team", "shared")):
            with patch.object(lib, "role", role), patch("views.proposals_state") as proposals, \
                    patch("views.inbox_state") as inbox, patch("views.reader_state") as reader:
                for route in (dict(view="l0_review"), dict(view="l0_review", review_preview={"id": "private-preview"}),
                              dict(review=("proposal", "private-preview")), dict(view="memory_import")):
                    args = ({key: lib}, key, "test-csrf")
                    self.assertIsNone(manager.render(*args, **route, data_only=True, agent_home=self.home))
                    html = manager.render(*args, **route, agent_home=self.home)
                    self.assertEqual(state(html)["page"], "library")
                    self.assertEqual(state(html)["data"]["error"], "请在个人库打开此页面。")
                    self.assertNotIn("private-preview", html)
                proposals.assert_not_called()
                reader.assert_not_called()
                inbox.assert_not_called()

    def test_compatibility_imports_can_start_a_fresh_python_process(self):
        for statement in ("import browse",
                          "from ui import attention, inspector, listing, review_actions, signals, sync_views, workbench"):
            with self.subTest(statement=statement):
                subprocess.run([sys.executable, "-E", "-s", "-B", "-c", statement], cwd=ROOT / "manager", check=True)

    def test_published_imports_forward_without_loading_legacy_html_during_navigation(self):
        command = """
import sys
import manager
import browse
from ui import attention, inspector, listing, review_actions, signals, sync_views, workbench
from unimem.app import attention as current, reader, review_service, workspace
assert "markdown_render" not in sys.modules
assert browse.MemoryFilters is manager.MemoryFilters
assert attention.collect is current.collect and signals.WorkspaceSignals is workspace.WorkspaceSignals
assert inspector.scope_target is reader.scope_target
assert listing.Starter is workspace.Starter and workbench.Overview is workspace.Overview
assert review_actions.review_proposal is review_service.review_proposal
assert sync_views.display_remote_url is manager.display_remote_url
from manager import render_markdown_html
assert "markdown_render" in sys.modules and callable(render_markdown_html)
"""
        subprocess.run([sys.executable, '-B', '-c', command], cwd=ROOT / "manager", check=True)

    def test_asset_prefix_covers_imported_bytes_and_layout(self):
        prefix = assets.asset_prefix()
        module = "/js/shared/dom.js"
        original = assets.static_asset(prefix + module)
        self.assertEqual(original[0], assets.MODULES[module].read_bytes())
        self.assertIsNone(assets.static_asset(prefix + "/api/page"))
        self.assertIsNone(assets.static_asset(prefix + "/js/shared/../shared/dom.js"))
        self.assertIsNone(assets.static_asset("/static/older" + module))
        self.assertNotEqual(assets._snapshot(False)[0], assets._snapshot(True)[0])

        changed = self.home / "updated.js"
        changed.write_bytes(original[0] + b"\\n")
        # A second process sees a complete new graph. The running one still
        # serves its own bytes even if the installer has replaced the files.
        with patch.dict(assets.MODULES, {module: changed}):
            self.assertEqual(assets.static_asset(prefix + module), original)
            new, files = assets._snapshot.__wrapped__(assets.DESKTOP)
            self.assertNotEqual(new, prefix)
            self.assertEqual(files[new + module][0], changed.read_bytes())

    def test_assets_ship_in_source_and_cli(self):
        files = {str(p.relative_to(ROOT)) for kind in ("styles", "js")
                 for p in (ROOT / "manager" / kind).rglob("*") if p.suffix in {".css", ".js"}}
        files.update(str(p.relative_to(ROOT)) for p in (ROOT / "manager/ui").glob("*.py"))
        files.update(str(p.relative_to(ROOT)) for p in (ROOT / "manager").iterdir()
                     if p.suffix in {".py", ".html"})
        self.assertFalse(files.difference(PUBLIC_FILES))
        self.assertFalse(files.difference(CLI_FILES))
        script = assets.MODULES["/js/shell/main.js"].read_bytes()
        self.assertNotIn(b"/api/quotas", script)
        self.assertNotIn(b"window.drawQuotaCharts", script)
        modules = {p.resolve() for p in (ROOT / "manager/js").glob("*/*.js")}
        self.assertEqual(modules, set(assets.MODULES.values()))
        for url, module in assets.MODULES.items():
            self.assertEqual(url, "/" + module.relative_to(ROOT / "manager").as_posix())
            for name in re.findall(r"""(?:from|import) ['"](\.\.?/[^'"]+)['"]""", module.read_text()):
                self.assertIn(urljoin(url, name), assets.MODULES)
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
