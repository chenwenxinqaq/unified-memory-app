"""Black-box checks of the CLI and a long-lived stdio MCP connection."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
import session_fixtures as fixtures


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.work = self.home / "work"
        self.work.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), UNIFIED_MEMORY_ENV_ID="isolated-sessions",
                        UNIFIED_MEMORY_ROOT=str(self.home / "library"), UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1",
                        UNIFIED_MEMORY_CONFIG_DIR=str(self.home / "config"), UNIFIED_MEMORY_STATE_DIR=str(self.home / "state"),
                        UNIFIED_MEMORY_ORIGIN="client")
        fixtures.seed(self.home, self.work, "codex", "demo", [("user", "薄暮客车订四张"),
                       ("assistant", "稍后处理"), ("user", "更正为五张")])

    def cli(self, *args, ok=True, cwd=None):
        cmd = [sys.executable, "-B", str(ROOT / "bin/umem"), "session", *map(str, args)]
        proc = subprocess.run(cmd, env=self.env, cwd=cwd or self.work, capture_output=True, text=True, timeout=20)
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0)
        return proc.stderr

    @contextmanager
    def mcp(self, cwd=None, extra=None):
        library = self.home / "library"
        library.mkdir(exist_ok=True)
        (library / "MEMORY.md").write_text("# Memory\n")
        proc = subprocess.Popen([sys.executable, "-B", str(ROOT / "mcp/server.py")],
                                env={**self.env, **(extra or {})}, cwd=cwd or self.work, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        def request(method, name="", **args):
            obj = {"id": 1, "jsonrpc": "2.0", "method": method,
                   "params": {"name": name, "arguments": args} if name else {}}
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())["result"]
        try:
            request("initialize")
            yield request
        finally:
            proc.stdin.close()
            proc.wait(timeout=12)
            err = proc.stderr.read()
            proc.stderr.close()
            proc.stdout.close()
            self.assertEqual(proc.returncode, 0, err)

    @staticmethod
    def names(request):
        return [t["name"] for t in request("tools/list")["tools"] if t["name"].startswith("session_")]

    def test_cli_uses_exact_project_and_limited_context(self):
        st = self.cli("status")
        self.assertTrue(st["enabled"])
        self.assertEqual(st["mode"], "all")
        self.assertTrue(self.cli("search", "薄暮")["hits"])
        self.cli("mode", "off")
        self.assertFalse(self.cli("status")["enabled"])
        self.cli("search", "薄暮", ok=False)
        self.cli("enable", "--project", self.work, "--source", "codex", "--source", "claude")
        hits = self.cli("search", "薄暮", "--role", "user", "--limit", "1")["hits"]
        self.assertEqual([h["snippet"] for h in hits], ["薄暮客车订四张"])
        ref = hits[0]["ref"]
        context = self.cli("read", ref, "--before", "0", "--after", "0", "--follow-up")
        self.assertEqual([m["text"] for m in context["messages"]], ["薄暮客车订四张", "更正为五张"])
        child = self.work / "subdir"
        child.mkdir()
        self.cli("search", "薄暮", ok=False, cwd=child)
        self.assertTrue(self.cli("search", "薄暮", "--project", self.work, cwd=child)["hits"])
        self.cli("disable", "--project", self.work)
        self.cli("read", ref, ok=False)
        self.assertFalse((self.home / "library").exists())

    def test_stdio_no_schema_or_implicit_access_and_immediate_revocation(self):
        with self.mcp() as request:
            self.assertEqual(self.names(request), ["session_search", "session_read"])
            ok = request("tools/call", "session_search", query="薄暮")
            ref = json.loads(ok["content"][0]["text"])["hits"][0]["ref"]
            self.assertIn("五张", str(request("tools/call", "session_read", ref=ref)))
            self.cli("mode", "off")
            self.assertEqual(self.names(request), [])
            self.assertTrue(request("tools/call", "session_search", query="薄暮")["isError"])
            self.cli("mode", "project")
            self.assertEqual(self.names(request), ["session_search", "session_read"])
            self.cli("enable", "--project", self.work, "--source", "codex")
            self.assertEqual(self.names(request), [])
            self.cli("enable", "--project", self.work, "--source", "codex", "--allow-mcp")
            self.assertEqual(self.names(request), ["session_search", "session_read"])
            ok = request("tools/call", "session_search", query="薄暮")
            ref = json.loads(ok["content"][0]["text"])["hits"][0]["ref"]
            data = request("tools/call", "session_read", ref=ref)
            self.assertIn("五张", str(data))
            self.assertNotIn("薄暮", str(request("tools/call", "memory_search", query="客车")))
            for key in ("project", "home", "library", "layer", "sql"):
                res = request("tools/call", "session_search", query="薄暮", **{key: "禁止记录"})
                self.assertTrue(res["isError"])
            self.cli("disable", "--project", self.work)
            self.assertTrue(request("tools/call", "session_read", ref=ref)["isError"])
            self.assertEqual(self.names(request), [])
        logs = "\n".join(p.read_text() for p in (self.home / "state").rglob("*.jsonl"))
        self.assertIn("session_search", logs)
        self.assertIn("session_read", logs)
        for marker in ("薄暮", "禁止记录", "五张", "四张", str(self.work), ref):
            self.assertNotIn(marker, logs)

    def test_disallowed_origin_or_working_directory_suppresses_every_session_tool(self):
        self.cli("enable", "--project", self.work, "--source", "codex", "--allow-mcp")
        for folder, extra in ((self.home, {}), (self.work, {"UNIFIED_MEMORY_ORIGIN": "hook"})):
            with self.mcp(folder, extra) as request:
                self.assertEqual(self.names(request), [])
                self.assertTrue(request("tools/call", "session_search", query="薄暮")["isError"])

    def test_cross_project_stdio_from_unknown_cwd_is_opt_in_and_revocable(self):
        other, third = self.home / "design", self.home / "another"
        third.mkdir()
        fixtures.seed(self.home, other, "claude", "different", [
            ("user", "薄暮客车有几张"), ("assistant", "薄暮客车现在有六张"), ("user", "改成八张")])
        args = ("enable", "--all-projects", "--source", "codex", "--source", "claude")
        self.cli(*args)
        folders = self.home / "state" / "session-search"
        self.assertFalse(folders.exists())
        with self.mcp(third) as request:
            self.assertEqual(self.names(request), [])
            self.cli(*args, "--allow-mcp")
            tools = request("tools/list")["tools"]
            fields = next(t for t in tools if t["name"] == "session_search")["inputSchema"]["properties"]
            self.assertEqual(fields["role"]["default"], "all")
            self.assertIn("project_id", fields)
            self.assertFalse(folders.exists())

            def call(name, **values):
                result = request("tools/call", name, **values)
                self.assertFalse(result.get("isError"), result)
                return json.loads(result["content"][0]["text"])

            data = call("session_search", query="薄暮")
            self.assertEqual([h["project"] for h in data["hits"]], ["design", "work"])
            hit = data["hits"][0]
            self.assertEqual(hit["role"], "assistant")
            self.assertIn("八张", str(call("session_read", ref=hit["ref"])))
            self.assertNotIn(str(self.home), str(data))
            narrowed = call("session_search", query="薄暮", role="user", project_id=hit["project_id"])
            self.assertEqual([h["project"] for h in narrowed["hits"]], ["design"])
            for key in ("path", "project", "sources", "allow_mcp", "all_projects", "home", "scope"):
                self.assertTrue(request("tools/call", "session_search", query="薄暮", **{key: "no"})["isError"])
            cli_result = self.cli("search", "薄暮", "--all-projects", "--source", "claude")
            self.assertTrue(request("tools/call", "session_read", ref=cli_result["hits"][0]["ref"])["isError"])
            self.cli("read", hit["ref"], "--all-projects", ok=False)
            self.cli(*args, "--allow-mcp", "--exclude", other)
            self.assertEqual([h["project"] for h in call("session_search", query="薄暮")["hits"]], ["work"])
            self.assertTrue(request("tools/call", "session_read", ref=hit["ref"])["isError"])
            self.cli("disable", "--all-projects")
            self.assertEqual(self.names(request), [])
            self.assertFalse(list(folders.glob("*.sqlite3*")))
            self.assertTrue(request("tools/call", "session_search", query="薄暮")["isError"])
        logs = "".join(p.read_text() for p in (self.home / "state").rglob("*.jsonl"))
        for marker in ("薄暮", "改成八张", hit["ref"], hit["project_id"], str(self.home)):
            self.assertNotIn(marker, logs)

    def test_cross_cli_from_any_directory_and_hook_denial(self):
        self.cli("enable", "--all-projects", "--source", "codex", "--allow-mcp")
        progress = self.cli("index")["coverage"]
        self.assertEqual(progress["updated"], 1)
        hit = self.cli("search", "处理", "--all-projects", cwd=self.home)["hits"][0]
        self.assertEqual(hit["role"], "assistant")
        text = self.cli("read", hit["ref"], "--all-projects", "--follow-up", cwd=self.home)
        self.assertEqual(text["messages"][-1]["text"], "更正为五张")
        self.cli("enable", "--project", "*", "--source", "codex", ok=False)
        self.cli("enable", "--project", self.work, "--source", "codex", "--exclude", self.work, ok=False)
        with self.mcp(extra={"UNIFIED_MEMORY_ORIGIN": "hook"}) as request:
            self.assertEqual(self.names(request), [])
            self.assertTrue(request("tools/call", "session_search", query="薄暮")["isError"])

    def test_manual_activation_prefix_applies_to_optional_tools(self):
        self.cli("enable", "--project", self.work, "--source", "codex", "--allow-mcp")
        (self.home / "config/activation.json").write_text('{"mode":"skill-only"}')
        with self.mcp() as request:
            result = request("tools/list")["tools"]
            self.assertEqual(len(self.names(request)), 2)
            for tool in result:
                self.assertIn("skill-only mode", tool["description"])
                if tool["name"].startswith("session_"):
                    self.assertTrue(tool["annotations"]["readOnlyHint"])
                    self.assertFalse(tool["inputSchema"]["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
