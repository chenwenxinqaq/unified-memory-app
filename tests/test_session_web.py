"""End-to-end tests of configurable session_search settings in Clients."""
from http.client import HTTPConnection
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
            self.assertIn('id="session-search-settings"', clients_html)
            self.assertIn("历史会话回查", clients_html)
            self.assertIn("默认生效", clients_html)
            self.assertFalse(access.config_path(self.home).exists())

            shared_clients, _ = self.request("/?library=other&view=clients")
            self.assertNotIn('id="session-search-settings"', shared_clients)

    def test_mode_switching_sources_exclusions_and_index_refresh(self):
        fixture.seed(self.home, self.other_project, "codex", "case", [("assistant", "查证样本在另一个项目")])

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

    def test_guards_against_bad_csrf_origin_and_shared_library(self):
        rev = access.status(self.home)["revision"]
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev, "csrf": "bad"}, 403)
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev, "library": "other"}, 409)
        self.post_agent({"op": "session-search", "session_mode": "off", "session_revision": rev}, 403,
                        headers={**self.headers, "Origin": "https://example.invalid"})
        self.request("/api/sessions/search", 404, urlencode({"csrf": self.server.token}))


if __name__ == "__main__":
    unittest.main()
