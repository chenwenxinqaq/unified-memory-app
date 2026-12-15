"""End-to-end tests of transcript access over a loopback-only manager."""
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
import session_sources


class SessionWebTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "home"
        self.project = self.home / "项目 & <abc> \"2\""
        self.project.mkdir(parents=True)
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
        self.headers = {"Accept": "application/json",
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Origin": f"http://127.0.0.1:{server.server_port}"}
        self.defaults = {"library": "primary", "csrf": server.token, "environment": self.environment,
                         "revision": "disabled", "project": str(self.project)}
        self.options = {"operation": "add", "sources": "codex", "allow_mcp": "0", "confirm": "1"}

    def request(self, path, status=200, payload=None, headers=None):
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        try:
            client.request("GET" if payload is None else "POST", path,
                           body=payload, headers=self.headers if headers is None else headers)
            response = client.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(status, response.status, body[:160])
            self.assertEqual("no-store", response.getheader("Cache-Control"))
            return body
        finally:
            client.close()

    def post(self, name, status=200, headers=None, **options):
        body = self.request("/api/sessions/" + name, status,
                            urlencode({**self.defaults, **options}), headers)
        if status != 200:
            self.assertNotIn("查证样本", body)
            return body
        return json.loads(body)

    def enable(self):
        state = self.post("change", **self.options)
        self.assertTrue(state["enabled"])
        self.assertNotIn("key", state["projects"][0])
        self.assertFalse(state["projects"][0]["allow_mcp"])
        self.defaults["revision"] = state["revision"]

    def test_wide_grant_requires_separate_consent_and_supports_refresh_and_revocation(self):
        other = self.home / "Other"
        fixture.seed(self.home, other, "codex", "case", [("assistant", "查证样本在另一个项目")])
        self.defaults["project"] = "*"
        wide = {**self.options, "operation": "enable-all", "exclusions": ""}
        self.post("change", 400, **wide)
        self.post("change", 400, **self.options)
        self.post("index", 400)
        self.assertFalse(access.config_path(self.home).exists())
        with patch.object(session_sources.Scan, "files", side_effect=AssertionError):
            data = self.post("change", **wide, include_future="1")
            self.assertFalse(data["projects"][0]["allow_mcp"])
            self.post("index", 409)
            self.defaults["revision"] = data["revision"]
            self.post("index", 403, library="other")
            self.post("index", 400, path="/")
            self.assertIn("会话查证", self.request("/?view=sessions"))
        indexed = self.post("index")
        self.assertEqual(indexed["coverage"]["projects"], 1)
        with patch.object(session_sources.Scan, "files", side_effect=AssertionError):
            self.assertEqual(access.status(self.home)["projects"][0]["index"],
                             {"messages": 1, "projects": 1, "files": 1})
        data = self.post("search", query="查证样本")
        hit = data["hits"][0]
        self.assertEqual(hit["project"], "Other")
        self.assertNotIn(str(other), str(data))
        self.assertTrue(self.post("read", ref=hit["ref"])["messages"])
        self.post("change", 400, confirm="1", operation="remove")
        wide["exclusions"] = str(other)
        self.defaults["revision"] = self.post("change", **wide, include_future="1")["revision"]
        self.post("read", 400, ref=hit["ref"])
        self.assertFalse(self.post("search", query="查证样本")["hits"])
        self.assertFalse(self.post("change", confirm="1", operation="remove-all")["enabled"])

    def test_no_discovery_on_render_or_change_personal_only(self):
        with patch.object(session_sources.Scan, "files", side_effect=AssertionError):
            page = self.request("/?view=sessions")
            self.assertIn('id="session-evidence"', page)
            self.assertIn("默认关闭", page)
            self.assertIn("会话查证", self.request("/"))
            self.assertNotIn("会话查证", self.request("/?library=other"))
            for path in ("library=other", "tab=skills", "entry=sample", "raw=1"):
                self.request("/?view=sessions&" + path, 400)
            self.request("/api/sessions/search?query=ignored", 404)
            self.post("search", 400, query="查证样本")
            self.assertFalse(access.config_path(self.home).exists())
            self.enable()
            page = self.request("/?view=sessions")
            self.assertNotIn(str(self.project), page)
            self.assertIn("&lt;abc&gt;", page)
            self.assertEqual(self.post("status"), {"revision": self.defaults["revision"]})
            self.post("search", 403, library="other", query="查证样本")
            self.post("search", 400, source="claude", query="查证样本")
            self.post("search", 400, path="/tmp/other", query="查证样本")
            self.post("search", 400, limit="1.2", query="查证样本")

    def test_requires_origin_csrf_environment_and_explicit_consent(self):
        for values in ({"csrf": "wrong"}, {"environment": "different"}, {"library": "other"}):
            self.post("change", 403, **self.options, **values)
        for key, value in (("Origin", "https://example.invalid"), ("Origin", ""), ("Accept", "text/html")):
            self.post("change", 403, headers={**self.headers, key: value}, **self.options)
        self.post("change", 403, headers={k:v for k,v in self.headers.items() if k != "Origin"}, **self.options)
        self.post("change", 400, **{**self.options, "confirm": "0"})
        self.post("change", 400, **{**self.options, "sources": ""})
        self.post("change", 400, **{**self.options, "allow_mcp": "maybe"})
        self.post("change", 409, **{**self.options, "operation": "save"})
        self.assertFalse(access.config_path(self.home).exists())

    def test_scope_window_references_and_concurrent_revocation(self):
        turns = [("user", "查证样本，原始要求"), ("assistant", "查证样本，已接收"),
                 ("user", "已更正"), ("user", "后一天", "2026-06-16")]
        fixture.seed(self.home, self.project, "codex", "seed", turns)
        fixture.seed(self.home, self.home, "codex", "different", turns)
        self.enable()
        result = self.post("search", query="查证样本", limit="8", role="user", source="codex",
                           since="2026-06-15", until="2026-06-15")
        self.assertEqual(len(result["hits"]), 1)
        ref = result["hits"][0]["ref"]
        data = self.post("read", ref=ref, before="1", after="1", follow_up="1")
        self.assertEqual([m["text"] for m in data["messages"]], [t[1] for t in turns[:3]])
        self.assertNotIn(str(self.project), json.dumps(data, ensure_ascii=False))
        self.post("read", 400, ref=ref, follow_up="yes")
        self.post("read", 400, ref=ref, project=str(self.home))
        self.post("read", 400, ref=ref, after="5")
        self.post("read", 400, ref=ref, home=str(self.home))
        self.post("read", 400, ref=ref, library_root=str(self.home))
        revoked = self.post("change", operation="remove", confirm="1")
        self.assertFalse(revoked["enabled"])
        self.post("read", 409, ref=ref)
        self.post("change", 409, **self.options)
        self.defaults["revision"] = revoked["revision"]
        self.enable()
        self.post("read", 400, ref=ref)

    def test_alias_cannot_overwrite_existing_grant(self):
        self.enable()
        alias = self.home / "shortcut"
        alias.symlink_to(self.project, target_is_directory=True)
        self.post("change", 400, **{**self.options, "project": str(alias), "allow_mcp": "1"})
        self.post("change", 409, **{**self.options, "project": str(alias), "operation": "save"})
        self.assertFalse(access.mcp_enabled(str(self.project), self.home))
        data = self.post("change", **{**self.options, "allow_mcp": "1", "operation": "save"})
        self.assertTrue(data["projects"][0]["allow_mcp"])
        self.assertTrue(access.mcp_enabled(str(self.project), self.home))
        self.post("search", 409, query="查证样本")


if __name__ == "__main__":
    unittest.main()
