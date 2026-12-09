"""Activation mode transitions in isolated homes; no model or real client access."""

import json
import os
import re
from pathlib import Path
import subprocess
import sys
import unittest
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_gemini_integration as gemini_tests

CODE = Path(__file__).resolve().parents[1]


class ActivationModeTests(unittest.TestCase):
    setUp = gemini_tests.GeminiIntegrationTests.setUp
    environment = gemini_tests.GeminiIntegrationTests.environment
    run_cli = gemini_tests.GeminiIntegrationTests.run_cli
    cli = gemini_tests.GeminiIntegrationTests.cli
    agent = gemini_tests.GeminiIntegrationTests.agent

    def python(self, code, stdin=""):
        env = self.environment()
        env["PYTHONPATH"] = os.pathsep.join((str(CODE / "scripts"), str(CODE / "mcp"), str(CODE / "manager")))
        p = subprocess.run([sys.executable, "-c", code], input=stdin, text=True,
                           capture_output=True, env=env, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_default_and_invalid_policy(self):
        self.assertEqual(self.cli("activation"), {"mode": "automatic"})
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "activation.json").write_text("broken")
        self.assertEqual(self.cli("activation"), {"mode": "skill-only"})
        self.assertNotEqual(self.run_cli("activation", "invalid").returncode, 0)

    def test_no_new_clients_and_persistent_policy(self):
        result = self.cli("activation", "skill-only")
        self.assertEqual(result["results"], [])
        self.assertEqual(result["errors"], [])
        self.assertFalse(self.settings.exists())
        self.cli("connect", "gemini")
        self.assertEqual(self.agent()["state"], "managed")
        text = self.instructions.read_text()
        self.assertIn("仅 skill 模式", text)
        self.assertNotIn("事实一经核实就写", text)
        self.assertFalse(json.loads(self.settings.read_text()).get("hooks"))

    def test_repeated_switch_does_not_enroll_or_replace_unmanaged_clients(self):
        self.gemini_dir.mkdir()
        unrelated = {"mcpServers": {"unified-memory": {"command": "user-owned-server"}}}
        original = json.dumps(unrelated) + "\n"
        self.settings.write_text(original)
        for mode in ("skill-only", "skill-only", "automatic"):
            result = self.cli("activation", mode)
            self.assertEqual(result["results"], [])
            self.assertEqual(result["errors"], [])
            self.assertEqual(self.settings.read_text(), original)
            self.assertFalse(self.instructions.exists())
            for client in ("claude", "codex", "cursor"):
                self.assertEqual(self.agent(client)["state"], "unmanaged")
        self.assertFalse((self.home / ".claude/CLAUDE.md").exists())
        self.assertFalse((self.home / ".codex/AGENTS.md").exists())

    def test_roundtrip_preserves_user_settings_hooks_and_disconnect(self):
        self.gemini_dir.mkdir()
        settings = {"hooks": {"BeforeAgent": [{"hooks": [{"type": "command", "command": "echo user"}]}]},
                    "skills": {"enabled": False}, "custom": "retain"}
        original_settings = json.dumps(settings) + "\n"
        original_md = "# User instructions\n"
        self.settings.write_text(original_settings)
        self.instructions.write_text(original_md)
        self.cli("connect", "gemini")
        result = self.cli("activation", "skill-only")
        self.assertFalse(result["errors"])
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["hooks"], settings["hooks"])
        self.assertEqual(data["skills"], settings["skills"])
        self.assertTrue((self.skills / "unified-memory").is_symlink())
        self.cli("activation", "automatic")
        self.assertIn("事实一经核实就写", self.instructions.read_text())
        self.assertGreater(len(json.loads(self.settings.read_text())["hooks"]["BeforeAgent"]), 1)
        self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_text(), original_settings)
        self.assertEqual(self.instructions.read_text(), original_md)

    def test_all_hook_clients_are_silent_without_state_or_audit(self):
        self.cli("activation", "skill-only")
        result = self.python('''import json, cursor_hook
clients = {"cursor": ["sessionStart", "beforeSubmitPrompt", "stop"],
           "claude": ["SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"],
           "codex": ["SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"],
           "gemini": ["SessionStart", "BeforeAgent", "AfterTool", "AfterAgent"]}
print(json.dumps([cursor_hook.handle(event, {"session_id":"test", "prompt":"普通任务"}, "missing", client)
                  for client, events in clients.items() for event in events]))''')
        self.assertTrue(all(item == {} for item in result))
        self.assertFalse((self.state / "global/hook-state").exists())

    def test_mcp_reloads_policy_and_manual_tools_still_work(self):
        result = self.python('''import json, server, activation_policy
store = server.MemoryStore(server.data_root())
def req(method, params=None):
    return server.process_one_message(store, {"jsonrpc":"2.0", "id":1, "method":method, "params":params or {}})["result"]
automatic = req("initialize")["instructions"]
activation_policy.save_activation_mode("skill-only")
manual = req("initialize")["instructions"]
tools = req("tools/list")["tools"]
written = req("tools/call", {"name":"memory_upsert", "arguments":{"layer":"L1", "name":"manual-entry", "title":"Manual entry", "description":"Explicit request", "body":"Synthetic verified note."}})
read = req("tools/call", {"name":"memory_read", "arguments":{"path":"methods/manual-entry.md"}})
activation_policy.save_activation_mode("automatic")
print(json.dumps({"automatic":automatic, "manual":manual, "tools":tools,
                  "written":written, "read":read, "restored":req("initialize")["instructions"]}))''')
        self.assertIn("use memory_search(compact=true)", result["automatic"])
        self.assertNotIn("Capture verified", result["manual"])
        self.assertIn("skill-only", result["manual"])
        self.assertTrue(all("only when the user" in t["description"] for t in result["tools"]))
        self.assertNotIn("isError", result["written"])
        self.assertIn("Synthetic verified note", str(result["read"]))
        self.assertEqual(result["automatic"], result["restored"])

    def test_claude_codex_cursor_transitions(self):
        for client in ("claude", "codex", "cursor"):
            self.cli("connect", client)
        self.assertFalse(self.cli("activation", "skill-only")["errors"])
        for client in ("claude", "codex", "cursor"):
            info = self.agent(client)
            self.assertEqual(info["state"], "managed", info)
            self.assertEqual(info["components"]["hooks"]["state"], "managed")
        self.assertFalse(self.cli("activation", "automatic")["errors"])
        for client in ("claude", "codex", "cursor"):
            self.assertEqual(self.agent(client)["state"], "managed")

    def test_antigravity_rule_no_automatic_contract(self):
        self.cli("connect", "antigravity")
        self.assertFalse(self.cli("activation", "skill-only")["errors"])
        rule = self.home / ".gemini/config/plugins/unified-memory/rules/unified-memory.md"
        self.assertIn("仅 skill 模式", rule.read_text())
        self.assertNotIn("事实一经核实就写", rule.read_text())
        self.assertEqual(self.agent("antigravity")["state"], "managed")

    def test_app_switch_updates_connected_client(self):
        self.cli("connect", "gemini")
        with subprocess.Popen([sys.executable, str(CODE / "manager/manager.py"), "--port", "0"],
                              env=self.environment(), cwd=self.home,
                              stdout=subprocess.PIPE, text=True) as process:
            try:
                base = process.stdout.readline().strip().rstrip("/")
                with urlopen(base + "/?view=clients", timeout=5) as response:
                    page = response.read().decode()
                self.assertIn("仅 skill 模式", page)
                token = re.search(r'name="csrf" value="([^"]+)"', page)[1]
                body = urlencode({"csrf": token, "target": "all", "op": "activation",
                                  "activation_mode": "skill-only"}).encode()
                with urlopen(Request(base + "/agent", data=body, headers={"Origin": base}), timeout=10) as response:
                    updated = response.read().decode()
                self.assertIn("自动记忆 Hooks 已关闭", updated)
                self.assertNotIn("自动读写 Hooks", updated)
                self.assertIn('value="skill-only" selected', updated)
                self.assertIn("请重启客户端或打开新会话", updated)
                self.assertEqual(self.cli("activation")["mode"], "skill-only")
                self.assertIn("仅 skill 模式", self.instructions.read_text())
                self.assertFalse(json.loads(self.settings.read_text()).get("hooks"))
            finally:
                process.terminate()

    def test_partial_failure_retains_requested_policy_and_is_retryable(self):
        self.cli("connect", "gemini")
        original = self.settings.read_text()
        self.settings.write_text("invalid JSON")
        failed = self.run_cli("activation", "skill-only")
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["errors"][0]["id"], "gemini")
        self.assertEqual(self.cli("activation")["mode"], "skill-only")
        self.settings.write_text(original)
        self.assertFalse(self.cli("activation", "skill-only")["errors"])
        self.cli("disconnect", "gemini")
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.instructions.exists())

    def test_skill_description_requires_explicit_invocation(self):
        text = (self.library / "skills/unified-memory/SKILL.md").read_text()
        self.assertIn("仅在用户手动调用本技能", text)
        self.assertIn("其他技能调用", text)

    def test_antigravity_hooks_roundtrip_and_standalone_guard(self):
        self.cli("connect", "antigravity")
        plugin = self.home / ".gemini/config/plugins/unified-memory"
        manifest = plugin / "hooks.json"
        hooks = json.loads(manifest.read_text())
        managed_names = list(hooks)
        self.assertEqual(len(managed_names), 2)
        hooks[managed_names[0]]["enabled"] = False
        hooks["user-hook"] = {"Stop": [{"type": "command", "command": "echo user"}]}
        manifest.write_text(json.dumps(hooks))
        self.assertFalse(self.cli("activation", "skill-only")["errors"])
        self.assertEqual(json.loads(manifest.read_text()), {"user-hook": hooks["user-hook"]})
        self.assertEqual(self.agent("antigravity")["state"], "managed")
        script = plugin / "scripts/antigravity_hook.py"
        for event in ("PreInvocation", "Stop", "PreToolUse"):
            payload = {"hookEventName": event, "lastUserInput": "之前的项目约定是什么？请记住本轮结论。"}
            result = subprocess.run([sys.executable, str(script), "/missing/launcher", str(self.library)],
                                    input=json.dumps(payload), text=True, capture_output=True,
                                    env=self.environment(), cwd=self.home, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {} if event == "PreInvocation" else {"decision": "allow"})
        self.assertFalse(self.cli("activation", "automatic")["errors"])
        restored = json.loads(manifest.read_text())
        self.assertFalse(restored[managed_names[0]]["enabled"])
        self.assertEqual(restored["user-hook"], hooks["user-hook"])


if __name__ == "__main__":
    unittest.main()
