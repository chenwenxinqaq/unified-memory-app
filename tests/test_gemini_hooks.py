"""Gemini CLI hook protocol checks in subprocesses with synthetic local data."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


CODE = Path(__file__).resolve().parent.parent
HOOK = CODE / "scripts" / "cursor_hook.py"
NUDGE_MARKER = "【记忆沉淀检查】"
PRIVATE_BODY = "PRIVATE-ENTRY-BODY-NOT-FOR-HOOK-LOGS"


class GeminiHookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="unified-memory-gemini-hooks-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.home = self.directory / "home"
        self.home.mkdir()
        self.library = self.directory / "private library"
        self.library.mkdir()
        (self.library / "methods").mkdir()
        (self.library / "methods" / "synthetic.md").write_text(
            "---\ntitle: Synthetic method\ndescription: A safe index summary.\n---\n" + PRIVATE_BODY,
            encoding="utf-8",
        )
        (self.library / "MEMORY.md").write_text(
            "# §0\nKeep synthetic test data local.\n\n"
            "## L0 操作约束\n- Preserve existing data.\n\n"
            "## L1 可复用方法\n- [Synthetic method](methods/synthetic.md) — stale summary\n",
            encoding="utf-8",
        )
        self.before = self.library_snapshot()
        self.audit_path = self.home / ".local" / "state" / "unified-memory" / "global" / "audit.jsonl"
        self.state_path = self.audit_path.parent / "hook-state" / "gemini_session.json"

    def tearDown(self):
        # Hooks may update only machine-local counters/audit, never library data.
        self.assertEqual(self.library_snapshot(), self.before)

    def library_snapshot(self):
        return {
            str(path.relative_to(self.library)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.library.rglob("*")
            if path.is_file()
        }

    def environment(self, **extra):
        # Do not inherit real mount/state/config overrides from the agent host.
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("UNIFIED_MEMORY_", "XDG_"))
            and key not in {
                "CLAUDE_DESKTOP_CONFIG", "DSH_HOME", "GEMINI_CLI_HOME",
                "GEMINI_CLI_TRUSTED_FOLDERS_PATH", "PYTHONHOME", "PYTHONPATH",
            }
        }
        env.update({
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.library),
            "PYTHONDONTWRITEBYTECODE": "1",
            "UNIFIED_MEMORY_NUDGE_MIN_SECONDS": "86400",
            "UNIFIED_MEMORY_NUDGE_MIN_TOOLS": "4",
            "UNIFIED_MEMORY_NUDGE_COOLDOWN": "300",
            "UNIFIED_MEMORY_CHECKPOINT_TOOLS": "12",
            "UNIFIED_MEMORY_CHECKPOINT_COOLDOWN": "300",
            "UNIFIED_MEMORY_POST_WRITE_MIN_TOOLS": "10",
            "UNIFIED_MEMORY_POST_WRITE_MIN_SECONDS": "600",
        })
        env.update(extra)
        return env

    def hook(self, event, payload=None, client="gemini", raw=None, forbid_network=False, **extra):
        command = [sys.executable, str(HOOK), event, "--memory-root", str(self.library)]
        if client is not None:
            command.extend(["--client", client])
        if forbid_network:
            guard = (
                "import runpy, socket, sys\n"
                "def forbidden(*args, **kwargs):\n"
                "    raise AssertionError('Hook attempted network access')\n"
                "socket.socket = forbidden\n"
                "socket.create_connection = forbidden\n"
                f"sys.argv = {command[1:]!r}\n"
                f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n"
            )
            command = [sys.executable, "-c", guard]
        result = subprocess.run(
            command,
            input=raw if raw is not None else json.dumps(payload if payload is not None else {}),
            env=self.environment(**extra),
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def start_turn(self, session="session", client="gemini", **extra):
        return self.hook(
            "BeforeAgent", {"session_id": session, "prompt": "Investigate a synthetic issue"},
            client=client, **extra,
        )

    def tool(self, session="session", client="gemini", **extra):
        return self.hook(
            "AfterTool",
            {
                "session_id": session,
                "tool_name": "run_shell_command",
                "tool_input": {"command": "synthetic"},
                "tool_response": {"llmContent": PRIVATE_BODY},
            },
            client=client, **extra,
        )

    def substantial_turn(self, session="session", client="gemini", **extra):
        self.start_turn(session=session, client=client, **extra)
        for _ in range(4):
            self.tool(session=session, client=client, **extra)

    def record_write(self, client="Gemini CLI", ok=True):
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "t": time.time(), "source": "mcp", "client": client,
                "tool": "memory_upsert", "ok": ok,
            }) + "\n")

    def test_session_start_uses_gemini_context_protocol_and_server_name(self):
        result = self.hook("SessionStart", {"session_id": "session"}, forbid_network=True)
        output = result["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        self.assertIn("MCP 服务 `unified-memory`", output["additionalContext"])
        self.assertIn("A safe index summary", output["additionalContext"])
        self.assertNotIn("stale summary", output["additionalContext"])
        self.assertNotIn("MCP 服务 `unified_memory`", output["additionalContext"])
        self.assertNotIn(PRIVATE_BODY, output["additionalContext"])
        event = json.loads(self.audit_path.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((event["client"], event["event"]), ("Gemini CLI", "sessionStart"))
        self.assertNotIn(PRIVATE_BODY, self.audit_path.read_text(encoding="utf-8"))

    def test_client_aliases_share_one_session_state(self):
        self.start_turn(client="Gemini CLI")
        for _ in range(4):
            self.tool(client="gemini-cli")
        result = self.hook("AfterAgent", {"session_id": "session", "prompt_response": "Done."})
        self.assertEqual(result["decision"], "deny")
        self.assertTrue(self.state_path.is_file())
        self.assertEqual(list(self.state_path.parent.glob("*.json")), [self.state_path])

    def test_new_events_infer_gemini_when_client_is_not_explicit(self):
        self.start_turn(client=None)
        for _ in range(4):
            self.tool(client=None)
        result = self.hook(
            "AfterAgent", {"session_id": "session", "prompt_response": "Done."}, client=None,
        )
        self.assertEqual(result["decision"], "deny")

    def test_before_agent_resets_per_turn_counters(self):
        self.substantial_turn()
        before = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual((before["tool_calls"], before["tools_since_write"]), (4, 4))
        self.start_turn()
        after = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual((after["tool_calls"], after["tools_since_write"]), (0, 0))
        self.assertGreaterEqual(after["prompt_t"], before["prompt_t"])

    def test_after_tool_checkpoint_uses_after_tool_event_and_obeys_cooldown(self):
        self.start_turn()
        self.assertEqual(self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2"), {})
        result = self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2")
        self.assertEqual(result["hookSpecificOutput"]["hookEventName"], "AfterTool")
        self.assertIn("【阶段记忆提醒】", result["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("decision", result)
        self.assertEqual(self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2"), {})
        self.assertEqual(self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2"), {})
        audit = self.audit_path.read_text(encoding="utf-8")
        self.assertNotIn(PRIVATE_BODY, audit)
        checkpoints = [json.loads(line) for line in audit.splitlines()]
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual(checkpoints[0]["client"], "Gemini CLI")

    def test_memory_write_tool_resets_checkpoint_counter(self):
        self.start_turn()
        self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2")
        result = self.hook(
            "AfterTool", {"session_id": "session", "tool_name": "mcp_unified-memory_memory_upsert"},
            UNIFIED_MEMORY_CHECKPOINT_TOOLS="2",
        )
        self.assertEqual(result, {})
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["tools_since_write"], 0)
        self.assertIn("last_write_t", state)
        self.assertEqual(self.tool(UNIFIED_MEMORY_CHECKPOINT_TOOLS="2"), {})

    def test_after_agent_requests_a_single_retry_with_deny_not_block(self):
        self.substantial_turn()
        result = self.hook("AfterAgent", {"session_id": "session", "prompt_response": "Done."})
        self.assertEqual(result["decision"], "deny")
        self.assertIn(NUDGE_MARKER, result["reason"])
        self.assertIn("unified-memory 的 MEMORY.md", result["reason"])
        self.assertNotIn("unified_memory", result["reason"])
        self.assertEqual(self.hook("AfterAgent", {"session_id": "session"}), {})
        # A new turn must not reset the session's reminder cooldown.
        self.substantial_turn()
        self.assertEqual(self.hook("AfterAgent", {"session_id": "session"}), {})

    def test_after_agent_uses_prompt_response_not_claude_last_message(self):
        self.substantial_turn()
        result = self.hook("AfterAgent", {
            "session_id": "session",
            "prompt_response": "Done.",
            "last_assistant_message": NUDGE_MARKER,
        })
        self.assertEqual(result["decision"], "deny")

    def test_after_agent_loop_and_marker_guards_do_not_mutate_state(self):
        self.substantial_turn()
        original = self.state_path.read_bytes()
        for fields in (
            {"stop_hook_active": True},
            {"agent_id": "sub-agent"},
            {"prompt_response": f"Prefix {NUDGE_MARKER} already handled"},
            {"prompt_response": "本轮无需沉淀"},
            {"prompt": f"Previous output\n{NUDGE_MARKER}check again"},
        ):
            with self.subTest(fields=fields):
                self.assertEqual(self.hook("AfterAgent", {"session_id": "session", **fields}), {})
                self.assertEqual(self.state_path.read_bytes(), original)

    def test_retry_before_agent_does_not_reset_counters(self):
        self.substantial_turn()
        original = self.state_path.read_bytes()
        result = self.hook("BeforeAgent", {
            "session_id": "session", "prompt": f"Retry requested:\n{NUDGE_MARKER}review memory",
        })
        self.assertEqual(result, {})
        self.assertEqual(self.state_path.read_bytes(), original)

    def test_after_agent_does_not_parse_transcript(self):
        transcript = self.directory / "secret-transcript.jsonl"
        transcript.write_text(f"Not valid JSON\n{NUDGE_MARKER}\n{PRIVATE_BODY}\n", encoding="utf-8")
        original = transcript.read_bytes()
        self.substantial_turn()
        result = self.hook("AfterAgent", {
            "session_id": "session",
            "prompt_response": "A normal final response.",
            "transcript_path": str(transcript),
        }, forbid_network=True)
        self.assertEqual(result["decision"], "deny")
        self.assertEqual(transcript.read_bytes(), original)
        self.assertNotIn(PRIVATE_BODY, self.audit_path.read_text(encoding="utf-8"))

    def test_successful_own_write_suppresses_immediate_nudge(self):
        self.substantial_turn()
        self.record_write()
        self.assertEqual(self.hook("AfterAgent", {"session_id": "session"}), {})

    def test_another_client_write_and_failed_own_write_do_not_suppress_nudge(self):
        for session, client, ok in (
            ("other-client", "Antigravity", True),
            ("failed-write", "Gemini CLI", False),
        ):
            with self.subTest(session=session):
                self.substantial_turn(session=session)
                self.record_write(client=client, ok=ok)
                result = self.hook("AfterAgent", {"session_id": session})
                self.assertEqual(result["decision"], "deny")

    def test_sustained_post_write_work_reenables_nudge(self):
        self.substantial_turn()
        self.hook("AfterTool", {
            "session_id": "session", "tool_name": "mcp_unified-memory_memory_upsert",
        })
        self.record_write()
        self.assertEqual(self.hook("AfterAgent", {"session_id": "session"}), {})
        for _ in range(2):
            self.tool()
        result = self.hook(
            "AfterAgent", {"session_id": "session"}, UNIFIED_MEMORY_POST_WRITE_MIN_TOOLS="2",
        )
        self.assertEqual(result["decision"], "deny")

    def test_trigger_keyword_suppressed_by_project_install(self):
        source = self.library / "skills/photos"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\ntrigger_keywords: [bcecmd, 云存储]\n---\n")
        self.before = self.library_snapshot()
        payload = {"session_id": "before", "prompt": "使用 bcecmd 上传", "cwd": str(self.home)}
        self.assertIn("photos", str(self.hook("BeforeAgent", payload)))
        dest = self.home / ".agents/skills/photos"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(source)
        self.assertEqual(self.hook("BeforeAgent", dict(payload, session_id="after")), {})

    def test_short_turn_disabled_nudges_and_subagents_stay_quiet(self):
        self.start_turn()
        self.assertEqual(self.hook("AfterAgent", {"session_id": "session"}), {})
        self.substantial_turn()
        self.assertEqual(
            self.hook("AfterAgent", {"session_id": "session"}, UNIFIED_MEMORY_NUDGE="0"), {},
        )
        self.assertEqual(self.tool(UNIFIED_MEMORY_NUDGE="0", UNIFIED_MEMORY_CHECKPOINT_TOOLS="1"), {})
        for event in ("SessionStart", "BeforeAgent", "AfterTool", "AfterAgent"):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event, {"session_id": "sub", "agent_id": "sub-agent"}), {})
        self.assertFalse((self.state_path.parent / "gemini_sub.json").exists())

    def test_malformed_payload_and_unavailable_state_fail_open_with_valid_json(self):
        self.assertEqual(self.hook("AfterAgent", raw="{malformed"), {})
        self.assertEqual(self.hook("AfterAgent", payload=["not", "an", "object"]), {})
        self.assertEqual(self.hook("UnknownEvent", {"session_id": "session"}), {})
        blocked_state = self.directory / "state-is-a-file"
        blocked_state.write_text("preserve", encoding="utf-8")
        self.assertEqual(
            self.hook("BeforeAgent", {"session_id": "session"},
                      UNIFIED_MEMORY_STATE_DIR=str(blocked_state)),
            {},
        )
        self.assertEqual(blocked_state.read_text(encoding="utf-8"), "preserve")

    def test_codex_first_stop_keeps_the_original_task_in_scope(self):
        session = {"session_id": "demo", "last_assistant_message": "处理中，仍需验证结果。"}
        path = self.state_path.parent / "codex_demo.json"
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps({"prompt_t": time.time() - 120, "tool_calls": 14}))
        result = self.hook("Stop", session, client="codex")
        self.assertEqual(result["decision"], "block")
        reason = result["reason"]
        self.assertTrue(reason.startswith(NUDGE_MARKER))
        for expected in ("memory_upsert", "已保存、跳过还是无法访问记忆", "用户最新要求",
                         "继续已获授权的剩余工作", "保留原任务的交付内容"):
            self.assertIn(expected, reason)
        for forbidden in ("本轮无需沉淀", "只回复一句", "不要做其他操作"):
            self.assertNotIn(forbidden, reason)
        self.assertEqual(self.hook("Stop", session, client="codex"), {})

    def test_codex_wrapped_review_does_not_start_a_turn(self):
        prompt = f'<hook_prompt hook_run_id="stop:4:test">{NUDGE_MARKER}review</hook_prompt>'
        self.hook("UserPromptSubmit", {"session_id": "review", "prompt": prompt}, client="codex")
        self.assertEqual(self.hook("Stop", {"session_id": "review"}, client="codex",
                                   UNIFIED_MEMORY_NUDGE_MIN_SECONDS="0"), {})

    def test_codex_quiet_mode_preserves_context_and_can_be_toggled_mid_turn(self):
        session = {"session_id": "quiet"}
        self.hook("UserPromptSubmit", dict(session, prompt="Synthetic"), client="codex")
        flag = self.home / ".config" / "unified-memory" / "codex-no-nudge"
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        start = self.hook("SessionStart", session, client="codex")
        self.assertIn("additionalContext", start["hookSpecificOutput"])
        self.assertEqual(self.hook("PostToolUse", dict(session, tool_name="Bash"), client="codex",
                                   UNIFIED_MEMORY_CHECKPOINT_TOOLS="1"), {})
        self.assertEqual(self.hook("Stop", session, client="codex", UNIFIED_MEMORY_NUDGE_MIN_SECONDS="0"), {})
        flag.unlink()
        result = self.hook("Stop", session, client="codex", UNIFIED_MEMORY_NUDGE_MIN_SECONDS="0")
        self.assertEqual(result["decision"], "block")

    def test_existing_cursor_claude_and_codex_protocols_are_unchanged(self):
        for client, start_event, prompt_event, stop_event, stop_fields in (
            ("cursor", "sessionStart", "beforeSubmitPrompt", "stop",
             {"status": "completed", "loop_count": 0}),
            ("claude", "SessionStart", "UserPromptSubmit", "Stop", {}),
            ("codex", "SessionStart", "UserPromptSubmit", "Stop", {}),
        ):
            with self.subTest(client=client):
                result = self.hook(start_event, {"session_id": client}, client=client)
                context = (
                    result["additional_context"] if client == "cursor"
                    else result["hookSpecificOutput"]["additionalContext"]
                )
                self.assertIn("MCP 服务 `unified_memory`", context)
                self.hook(prompt_event, {"session_id": client, "prompt": "Synthetic"},
                          client=client)
                stopped = self.hook(stop_event, {"session_id": client, **stop_fields},
                                    client=client, UNIFIED_MEMORY_NUDGE_MIN_SECONDS="0")
                if client == "cursor":
                    self.assertIn("followup_message", stopped)
                    self.assertNotIn("decision", stopped)
                else:
                    self.assertEqual(stopped["decision"], "block")
                self.assertIn("unified_memory", stopped.get("reason") or stopped["followup_message"])

    def test_existing_nested_checkpoint_event_name_is_unchanged(self):
        self.hook("UserPromptSubmit", {"session_id": "codex", "prompt": "Synthetic"}, client="codex")
        result = self.hook(
            "PostToolUse", {"session_id": "codex", "tool_name": "Bash"},
            client="codex", UNIFIED_MEMORY_CHECKPOINT_TOOLS="1",
        )
        self.assertEqual(result["hookSpecificOutput"]["hookEventName"], "PostToolUse")


if __name__ == "__main__":
    unittest.main()
