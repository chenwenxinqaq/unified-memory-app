"""End-to-end tests of configurable session_search settings in Clients."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / x) for x in ("manager", "scripts", "benchmarks")]

import manager
import session_access as access
import session_fixtures as fixture
import session_recall
import session_sources
from tests.native_page import view, rendered, state
from unimem.app import session_service


class SessionWebTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "home"
        self.project = self.home / "proj-a"
        self.other_project = self.home / "proj-b"
        self.project.mkdir(parents=True)
        self.other_project.mkdir(parents=True)
        self.environment = "test-session-ui"
        env = patch.dict(os.environ, {"HOME": str(self.home), "UNIFIED_MEMORY_ENV_ID": self.environment})
        env.start()
        self.addCleanup(env.stop)
        self.server = server = manager.ManagerServer(("127.0.0.1", 0), manager.Handler)
        self.addCleanup(server.server_close)
        server.libraries = {}
        for key, role in [("primary", "personal"), ("other", "shared")]:
            library = root / key
            (library / "user-managed").mkdir(parents=True)
            (library / "MEMORY.md").write_text("# 记忆索引\n", encoding="utf-8")
            server.libraries[key] = manager.Library(library, key, role=role)
        server.token = "csrf-fixture"
        server.agent_home = self.home
        server.environment_id = self.environment
        server.sync_jobs = {}
        server.sync_jobs_lock = threading.RLock()
        server.cli_update_lock = threading.Lock()
        server.cli_installing = False
        server.running_version = "0.0.0"
        server.restart_requested = False
        server.mount_issues = []
        worker = threading.Thread(target=server.serve_forever, args=(.03,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        self.headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": f"http://127.0.0.1:{server.server_port}",
        }

    def request(self, path, status=200, payload=None, headers=None):
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        try:
            client.request("GET" if payload is None else "POST", path,
                           body=payload, headers=self.headers if headers is None else headers)
            response = client.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(status, response.status, body[:200])
            return body, response
        finally:
            client.close()

    def post_agent(self, fields, status=303, headers=None):
        base = {"csrf": self.server.token, "library": "primary", "tab": "", "target": "all"}
        return self.request("/agent", status, urlencode({**base, **fields}), headers)

    def test_sessions_nav_removed_and_legacy_route_redirects_to_clients_card(self):
        with patch.object(session_sources.Scan, "files", side_effect=AssertionError):
            home_html, _ = self.request("/")
            self.assertNotIn("会话查证", home_html)
            self.assertNotIn("view=sessions", home_html)

            _, resp = self.request("/?view=sessions", 303)
            self.assertEqual(resp.getheader("Location"), "/?library=primary&view=clients#session-search-settings")
            self.request("/?library=other&view=sessions", 400)

            clients_html, _ = self.request("/?view=clients")
            self.assertIsNotNone(state(clients_html)["data"]["sessions"])
            clients_html = rendered(clients_html)
            self.assertIn('id="session-search-settings"', clients_html)
            self.assertIn("历史会话回查", clients_html)
            self.assertIn("等待接入", clients_html)
            self.assertFalse(access.config_path(self.home).exists())

            shared_clients, _ = self.request("/?library=other&view=clients")
            self.assertIsNone(state(shared_clients)["data"]["sessions"])
            self.assertNotIn('id="session-search-settings"', rendered(shared_clients))

    def test_mode_switching_sources_exclusions_and_index_refresh(self):
        import memoryctl
        fixture.seed(self.home, self.other_project, "codex", "case", [("assistant", "查证样本在另一个项目")])
        records = self.home / ".local/state/unified-memory/global/restore"
        records.mkdir(parents=True)
        (records / "codex.json").write_text('{"selection":["mcp"]}')
        (self.home / ".codex/config.toml").write_text(memoryctl.desired_toml_block(
            str(memoryctl.shim_path("umem-mcp", self.home)), ["--memory-root", str(self.home / "library")]))

        # Default mode is cross-project enabled.
        hits = session_recall.search(access.ALL, "查证样本", mcp=True, home=self.home)["hits"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["project"], "proj-b")

        # Switch to current-project-only via Clients form.
        rev = access.status(self.home)["revision"]
        self.post_agent({"op": "session-search", "session_mode": "project", "session_revision": rev})
        self.assertEqual(access.status(self.home)["mode"], "project")
        self.assertEqual(access.mcp_mode(str(self.project), self.home), str(self.project))
        with self.assertRaises(access.SessionError):
            session_recall.search(access.ALL, "查证样本", mcp=True, home=self.home)

        # Switch to off.
        rev = access.status(self.home)["revision"]
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev})
        self.assertFalse(access.status(self.home)["enabled"])
        self.assertFalse(access.mcp_enabled(str(self.project), self.home))

        # Switch back to all, exclude proj-b via advanced form, and refresh index.
        self.post_agent({"op": "session-search", "session_mode": "all",
                         "session_revision": access.status(self.home)["revision"]})
        rev = access.status(self.home)["revision"]
        self.post_agent({
            "op": "session-search",
            "session_mode": "all",
            "session_revision": rev,
            "session_advanced": "1",
            "source_codex": "1",
            "session_excluded": str(self.other_project),
        })
        st = access.status(self.home)
        self.assertEqual(st["mode"], "all")
        self.assertEqual(st["sources"], ["codex"])
        self.assertEqual(st["exclusions"], [str(self.other_project)])
        self.assertEqual(session_recall.search(access.ALL, "查证样本", mcp=True, home=self.home)["hits"], [])

        # Index refresh endpoint works in all mode.
        self.post_agent({"op": "session-index"})

    def save_sources(self, mode, **fields):
        return self.post_agent(dict(op="session-search", session_mode=mode, session_advanced="1",
                                    session_revision=access.status(self.home)["revision"], **fields))

    def test_legacy_launchers_belong_to_the_requested_home_even_before_template_sync(self):
        import memoryctl
        records = self.home / ".local/state/unified-memory/global/restore"
        records.mkdir(parents=True)
        for name in access.SOURCES:
            (records / f"{name}.json").write_text('{"connected_at":"2025-01-01"}')
        specs = memoryctl.agent_specs(self.home)
        launcher = str(memoryctl.shim_path("umem-mcp", self.home))
        root_args = ["--memory-root", str(self.home / "library")]
        entry = {"command": launcher, "args": root_args}

        def write(path, text):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        codex = specs["codex"]["mcp_path"]
        conf = memoryctl.desired_toml_block(launcher, root_args, configure_env=False)
        write(codex, conf + '\nenv_vars = ["UNIFIED_MEMORY_ROOT"]\n')
        claude = specs["claude"]["mcp_path"]
        write(claude, json.dumps({"mcpServers": {"unified-memory": entry}}))
        legacy = specs["antigravity"]["plugin_dir"] / "mcp_config.json"
        write(legacy, json.dumps({"mcpServers": {"unified-memory": entry}}))
        with patch("unimem.features.clients.writers.desired_mcp_args", return_value=(launcher, root_args)):
            dsh = memoryctl.dsh_mcp_block("", "\n").replace("DeepSeek Harness", "Legacy")
        write(specs["deepseek"]["mcp_path"], dsh)

        other = self.home.parent / "other-home"
        with patch.dict(os.environ, {"HOME": str(other)}), patch(
                "unimem.features.clients.state.restore_record_paths", side_effect=AssertionError("host restore lookup")):
            # Also catch callers that imported load_restore before this patch.
            with self.assertRaisesRegex(AssertionError, "host restore lookup"):
                memoryctl.load_restore("codex")
            self.assertEqual(set(access.connected_sources(self.home)), set(access.SOURCES))
            with self.subTest(home="absolute string"):
                self.assertEqual(set(access.connected_sources(str(self.home))), set(access.SOURCES))
            with self.subTest(home="user relative"), patch.dict(os.environ, {"HOME": str(self.home.parent)}):
                self.assertEqual(set(access.connected_sources("~/home")), set(access.SOURCES))
                self.assertEqual(memoryctl.stable_bin_dir("~/home"), memoryctl.stable_bin_dir(self.home))
            write(codex, conf + "\nenabled = false\n")
            foreign = json.dumps({"mcpServers": {"unified-memory": {"command": "other", "args": []}}})
            write(claude, foreign)
            write(specs["antigravity"]["mcp_path"], foreign)
            self.assertEqual(access.connected_sources(self.home), ("deepseek",))
            write(specs["deepseek"]["mcp_path"], dsh.replace(launcher, "/not/unimem"))
            self.assertEqual(access.connected_sources(self.home), ())
            direct = {"command": "python3", "args": ["-B", str(memoryctl.MCP_SERVER), *root_args]}
            write(claude, json.dumps({"mcpServers": {"unified-memory": direct}}))
            self.assertEqual(access.connected_sources(self.home), ("claude",))
            direct["args"][1] += ".other"
            write(claude, json.dumps({"mcpServers": {"unified-memory": direct}}))
            self.assertEqual(access.connected_sources(self.home), ())

    def test_removing_last_directory_leaves_an_editable_disabled_policy(self):
        access.change(str(self.project), ["codex"], home=self.home)
        st = access.change(str(self.project), remove=True, home=self.home)
        self.assertEqual(st["mode"], "off")
        self.assertTrue(st["follow_connected"])
        self.save_sources("off", session_sources="manual", source_claude="1",
                          session_excluded=str(self.other_project))
        st = access.status(self.home)
        self.assertEqual(st["sources"], ["claude"])
        self.assertEqual(st["exclusions"], [str(self.other_project)])
        self.assertFalse(st["allow_mcp"] or st["enabled"])

    def test_settings_card_uses_one_snapshot_and_never_refreshes_a_stale_revision(self):
        access.change(str(self.project), ["codex"], home=self.home)
        settings = session_service.settings(self.home)
        self.assertTrue(settings["exact"] and settings["can_edit_filters"])
        self.assertEqual([item["project"] for item in settings["directories"]], [str(self.project)])
        access.change(str(self.other_project), ["claude"], home=self.home)
        latest = access.config_path(self.home).read_bytes()
        with patch.object(access, "status", side_effect=AssertionError("reloaded while rendering")), \
                patch.object(access, "connected_sources", side_effect=AssertionError("probed while rendering")):
            html = view("clients", {"sessions": settings, "library": "primary"}, "csrf", part="sessionCard")
        self.assertIn(settings["revision"], html)
        self.assertNotIn(str(self.other_project), html)
        self.assertFalse(session_service.settings(self.home)["can_edit_filters"])
        with self.assertRaises(access.SessionError):
            session_service.save_filters("project", revision=settings["revision"], sources=["claude"],
                                         excluded=[], follow_connected=False, home=self.home)
        self.assertEqual(access.config_path(self.home).read_bytes(), latest)

    def test_legacy_saving_filters_never_changes_mcp_or_project_scope(self):
        access.change(str(self.project), ["codex"], home=self.home)
        before = access.config_path(self.home).read_bytes()
        self.save_sources("project", source_codex="1")
        self.assertEqual(access.config_path(self.home).read_bytes(), before)
        self.save_sources("project", source_claude="1")
        self.assertEqual(access.authorize(str(self.project), home=self.home).sources, ("claude",))
        for directory in (self.project, self.other_project):
            self.assertFalse(access.mcp_enabled(str(directory), self.home))
        with self.assertRaises(access.SessionError):
            access.authorize(str(self.other_project), home=self.home)
        access.change(str(self.other_project), ["codex"], allow_mcp=True, home=self.home)
        html, _ = self.request("/?view=clients")
        html = rendered(html)
        self.assertIn("指定目录", html)
        self.assertIn(str(self.project), html)
        self.assertIn(str(self.other_project), html)
        self.assertIn("仅 CLI", html)
        access.change_all(["codex"], home=self.home)
        self.save_sources("all", source_codex="1", session_excluded=str(self.project))
        self.assertFalse(access.status(self.home)["allow_mcp"])
        self.assertTrue(access.mcp_enabled(str(self.other_project), self.home))
        self.assertFalse(access.mcp_enabled(str(self.project), self.home))
        self.assertEqual(len(access.status(self.home)["projects"]), 3)

    def test_global_cli_only_and_off_are_not_promoted_by_advanced_form(self):
        access.change_all(["codex"], allow_mcp=False, home=self.home)
        self.save_sources("all", source_claude="1", session_excluded=str(self.other_project))
        self.assertFalse(access.mcp_enabled(str(self.project), self.home))
        self.assertEqual(access.status(self.home)["sources"], ["claude"])
        access.configure("off", home=self.home)
        self.post_agent({"op": "session-search", "session_mode": "all", "session_advanced": "1",
                         "session_revision": access.status(self.home)["revision"], "source_codex": "1"}, 409)
        self.assertFalse(access.status(self.home)["enabled"])

    def test_guards_against_bad_csrf_origin_and_shared_library(self):
        rev = access.status(self.home)["revision"]
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev, "csrf": "bad"}, 403)
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev, "library": "other"}, 409)
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev}, 403,
                        headers={**self.headers, "Origin": "https://example.invalid"})
        self.request("/api/sessions/search", 404, urlencode({"csrf": self.server.token}))


if __name__ == "__main__":
    unittest.main()
