"""Tests for on-demand Unified Memory skill discovery, hooks, MCP tool, and safe installation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FRAMEWORK_ROOT / "scripts"))
sys.path.insert(0, str(FRAMEWORK_ROOT / "mcp"))

import antigravity_hook  # noqa: E402
import audit_log  # noqa: E402
import cursor_hook  # noqa: E402
import server as mcp_server  # noqa: E402
import skills_hub  # noqa: E402


def _make_skill(root: Path, slug: str, name: str, description: str, body: str = "") -> Path:
    skill_dir = root / "skills" / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    text = f"---\nname: {name}\ndescription: >-\n  {description}\n---\n\n# {name}\n\n{body}\n"
    (skill_dir / "SKILL.md").write_text(text, encoding="utf-8")
    return skill_dir


class SkillsHubTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.memory_root = self.base / "memory"
        self.memory_root.mkdir()
        self.shared_root = self.base / "shared-memory"
        self.shared_root.mkdir()
        self.config_dir = self.base / "config"
        self.state_dir = self.base / "state"
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()

        self._orig_env = {k: os.environ.get(k) for k in (
            "HOME", "UNIFIED_MEMORY_ROOT", "UNIFIED_MEMORY_CONFIG_DIR",
            "UNIFIED_MEMORY_STATE_DIR", "UNIFIED_MEMORY_CLIENT",
            "CODEX_HOME", "DSH_HOME", "CLAUDE_CONFIG_DIR",
        )}
        os.environ["HOME"] = str(self.home)
        os.environ["UNIFIED_MEMORY_ROOT"] = str(self.memory_root)
        os.environ["UNIFIED_MEMORY_CONFIG_DIR"] = str(self.config_dir)
        os.environ["UNIFIED_MEMORY_STATE_DIR"] = str(self.state_dir)
        for k in ("UNIFIED_MEMORY_CLIENT", "CODEX_HOME", "DSH_HOME", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)

        self._orig_audit_home = mcp_server.AUDIT_HOME
        self._orig_client_name = mcp_server.CLIENT_NAME
        mcp_server.AUDIT_HOME = self.home

        self.cli("init", "--path", str(self.memory_root))
        self.cli("init", "--path", str(self.shared_root), "--shared")
        self.cli("mount", "add", "team", "--path", str(self.shared_root), "--mode", "ro")

        _make_skill(
            self.memory_root,
            "host-ssh-ops",
            "host-ssh-ops",
            "Connect from the container to the bare-metal Linux host via SSH and inspect Docker or systemd services.",
            "## Quick Start\nRun `ssh ops-host 'hostname -f'`.",
        )
        _make_skill(
            self.memory_root,
            "excel-live-control",
            "excel-live-control",
            "Inspect and manipulate live Excel spreadsheets and pivot tables.",
            "## Spreadsheet Steps\nUse COM or AppleScript.",
        )
        _make_skill(
            self.shared_root,
            "feishu-bot-setup",
            "feishu-bot-setup",
            "Standard playbook for creating and verifying Feishu Lark bots with full permissions and skills.",
            "## Verification Checklist\nCheck scopes and bot admin settings.",
        )

    def tearDown(self):
        mcp_server.AUDIT_HOME = self._orig_audit_home
        mcp_server.CLIENT_NAME = self._orig_client_name
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def env(self, **extra):
        return {
            **os.environ,
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.memory_root),
            "UNIFIED_MEMORY_CONFIG_DIR": str(self.config_dir),
            "UNIFIED_MEMORY_STATE_DIR": str(self.state_dir),
            **extra,
        }

    def cli(self, *args, **extra_env):
        cmd = [sys.executable, str(FRAMEWORK_ROOT / "scripts/memoryctl.py"), *args]
        out = subprocess.check_output(cmd, env=self.env(**extra_env), text=True, encoding="utf-8")
        return json.loads(out)

    def test_discovery_internal_source_symlink_and_escape_rejection(self):
        # Internal .sources symlink inside library root is allowed.
        src = self.memory_root / "skills" / ".sources" / "real-skill"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text("---\nname: real-skill\ndescription: Internal sourced skill.\n---\n", encoding="utf-8")
        (self.memory_root / "skills" / "real-skill").symlink_to(Path(".sources/real-skill"))

        # External symlink escaping the library root must be ignored.
        outside = self.base / "outside-skill"
        outside.mkdir()
        (outside / "SKILL.md").write_text("---\nname: escape-skill\ndescription: Should be rejected.\n---\n", encoding="utf-8")
        (self.memory_root / "skills" / "escape-skill").symlink_to(outside)

        items = skills_hub.list_skills(self.memory_root, library="*", client="codex", home=self.home)
        slugs = {it["slug"] for it in items}
        self.assertIn("real-skill", slugs)
        self.assertIn("feishu-bot-setup", slugs)
        self.assertNotIn("escape-skill", slugs)

    def test_search_ranking_and_high_confidence_gate(self):
        # Specific technical query hits host-ssh-ops with high confidence.
        hits = skills_hub.search_skills(
            self.memory_root,
            "帮我用 SSH 连一下 bare-metal host 宿主机查 docker systemd 状态",
            client="codex",
            home=self.home,
            only_uninstalled=True,
            min_confidence="high",
        )
        self.assertTrue(hits)
        self.assertEqual(hits[0]["slug"], "host-ssh-ops")
        self.assertFalse(hits[0]["installed"])
        self.assertTrue(hits[0]["needs_user_confirmation"])

        # Shared library skill is discoverable too.
        shared_hits = skills_hub.search_skills(
            self.memory_root,
            "创建一个新的 Feishu Lark bot 飞书机器人",
            client="codex",
            home=self.home,
            only_uninstalled=True,
            min_confidence="high",
        )
        self.assertTrue(shared_hits)
        self.assertEqual(shared_hits[0]["slug"], "feishu-bot-setup")
        self.assertEqual(shared_hits[0]["library"], "team")

        # Casual chat prompts must NOT trigger high-confidence skill suggestions.
        for casual in ("你好", "画河马骑自行车", "帮我看一下这段代码", "修复并验证"):
            self.assertEqual(
                skills_hub.search_skills(
                    self.memory_root, casual, client="codex", home=self.home,
                    only_uninstalled=True, min_confidence="high",
                ),
                [],
                msg=f"Casual prompt unexpectedly matched: {casual}",
            )

    def test_safe_install_dry_run_confirm_conflict_resources_and_enable(self):
        # Mark host-ssh-ops disabled and attach a resource folder.
        skills_dir = self.memory_root / "skills"
        (skills_dir / "disabled.json").write_text(json.dumps({"disabled": ["host-ssh-ops"]}), encoding="utf-8")
        res_dir = skills_dir / "host-guides"
        res_dir.mkdir()
        (res_dir / "note.md").write_text("guide", encoding="utf-8")
        (skills_dir / "resources.json").write_text(json.dumps({"host-ssh-ops": ["host-guides"]}), encoding="utf-8")

        # Dry run (confirm=False) must NOT touch disk.
        plan = skills_hub.install_skill(
            self.memory_root, "host-ssh-ops", client="codex", home=self.home, confirm=False
        )
        self.assertEqual(plan["status"], "confirmation_required")
        self.assertTrue(plan["will_enable_in_hub"])
        self.assertFalse((self.home / ".codex/skills/host-ssh-ops").exists())

        # Confirmed install for Codex creates symlink, links resource, and re-enables locally for Codex.
        installed = skills_hub.install_skill(
            self.memory_root, "host-ssh-ops", client="codex", home=self.home, confirm=True
        )
        self.assertEqual(installed["status"], "installed")
        self.assertEqual(installed["mode"], "symlink")
        self.assertTrue(installed["enabled_in_hub"])
        self.assertEqual(installed["installed_resources"], ["host-guides"])
        dest = self.home / ".codex/skills/host-ssh-ops"
        self.assertTrue(dest.is_symlink())
        self.assertTrue((self.home / ".codex/skills/host-guides").is_symlink())
        self.assertEqual(skills_hub.disabled_skills(skills_dir, "codex"), set())
        self.assertEqual(skills_hub.disabled_skills(skills_dir, "claude"), {"host-ssh-ops"})
        self.assertEqual(json.loads((skills_dir / "disabled.json").read_text())["disabled"], ["host-ssh-ops"])

        # Subsequent only_uninstalled search excludes the installed skill.
        remaining = skills_hub.search_skills(
            self.memory_root, "host-ssh-ops", client="codex", home=self.home, only_uninstalled=True
        )
        self.assertEqual(remaining, [])

        # Antigravity uses only the plugin directory.
        agy_res = skills_hub.install_skill(
            self.memory_root, "host-ssh-ops", client="antigravity", home=self.home, confirm=True
        )
        self.assertEqual(agy_res["status"], "installed")
        self.assertEqual(agy_res["mode"], "symlink")
        agy_dest = self.home / ".gemini/config/plugins/unified-memory/skills/host-ssh-ops"
        self.assertTrue(agy_dest.is_dir() and agy_dest.is_symlink())
        self.assertTrue((agy_dest / "SKILL.md").is_file())

        # Conflict protection refuses to overwrite an existing standalone directory unless overwrite=True.
        conflict_dir = self.home / ".claude/skills/excel-live-control"
        conflict_dir.mkdir(parents=True)
        (conflict_dir / "SKILL.md").write_text("custom", encoding="utf-8")
        conflict = skills_hub.install_skill(
            self.memory_root, "excel-live-control", client="claude", home=self.home, confirm=True
        )
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual((conflict_dir / "SKILL.md").read_text(encoding="utf-8"), "custom")

        # Workspace scope installs into <workspace>/.agents/skills/<slug>.
        with mock.patch.dict(os.environ, UNIFIED_MEMORY_WORKSPACES=str(self.workspace)):
            ws_res = skills_hub.install_skill(
                self.memory_root, "feishu-bot-setup", library="team",
                scope="workspace", workspace=str(self.workspace), confirm=True, approve=lambda plan: True,
            )
        self.assertEqual(ws_res["status"], "installed")
        self.assertTrue((self.workspace / ".agents/skills/feishu-bot-setup/SKILL.md").is_file())

    def test_triggers_and_source_specific_states(self):
        slug = "baidu-cloud-bos"
        src = _make_skill(self.memory_root, slug, slug, "personal")
        team = _make_skill(self.shared_root, slug, slug, "team")
        for path, keywords in [(src, "上传到 BOS、云存储、bcecmd。"),
                               (team, "\n  - 云存储\n  - bcecmd")]:
            (path / "SKILL.md").write_text(f"---\ntrigger_keywords: {keywords}\n---\n# Guide\n")
        def remaining():
            return {r["library"]: r["install_state"] for r in skills_hub.search_skills(
                self.memory_root, "请用 bcecmd", client="codex", only_uninstalled=True, min_confidence="high")}
        self.assertEqual(remaining(), {"personal": "absent", "team": "absent"})
        self.assertFalse(skills_hub.search_skills(self.memory_root, "bcecmdother"))
        dest = self.home / ".codex/skills" / slug
        dest.parent.mkdir(parents=True)
        dest.symlink_to(src)
        self.assertEqual(remaining(), {"team": "linked_other"})
        dest.unlink()
        dest.symlink_to(self.home / "missing")
        self.assertEqual(remaining()["personal"], "broken_link")
        dest.unlink()
        dest.mkdir()
        (dest / "SKILL.md").write_text("handwritten")
        self.assertEqual(remaining()["team"], "standalone")
        self.assertEqual(skills_hub.uninstall_skill(self.memory_root, slug, client="codex",
                                                    confirm=True)["status"], "conflict")
        self.assertEqual((dest / "SKILL.md").read_text(), "handwritten")

    def test_managed_copy_does_not_hide_same_slug_or_authorize_other_library(self):
        slug = "excel-live-control"
        _make_skill(self.shared_root, slug, "shared", "another version")
        args = dict(client="codex", confirm=True)
        result = skills_hub.install_skill(self.memory_root, slug, mode="copy", **args)
        found = skills_hub.read_skill(self.memory_root, slug, library="team", client="codex")
        self.assertEqual(found["install_state"], "managed_copy")
        self.assertEqual(found["installed_source_library"], "personal")
        self.assertFalse(found["installed"])
        for op in (skills_hub.update_skill, skills_hub.uninstall_skill):
            self.assertEqual(op(self.memory_root, slug, library="team", **args)["status"], "conflict")
        self.assertTrue(Path(result["destination"]).is_dir())

    def test_install_approval_bound_to_content_and_target(self):
        def change_source(plan):
            (Path(plan["source"]) / "script.py").write_text("changed")
            return True
        with self.assertRaisesRegex(ValueError, "plan changed"):
            skills_hub.install_skill(self.memory_root, "feishu-bot-setup", client="codex", library="team",
                                     confirm=True, approve=change_source)
        self.assertFalse((self.home / ".codex/skills/feishu-bot-setup").exists())

    def test_antigravity_skips_legacy_copies_and_disconnect_preserves_them(self):
        slug = "host-ssh-ops"
        loose = self.home / ".gemini/config/skills" / slug
        loose.mkdir(parents=True)
        (loose / "SKILL.md").write_text("custom")
        self.cli("connect", "antigravity")
        self.assertFalse((self.home / ".gemini/config/plugins/unified-memory/skills" / slug).exists())
        result = skills_hub.install_skill(self.memory_root, slug, client="antigravity", confirm=True)
        self.assertEqual(result["status"], "conflict")
        plugin = self.home / ".gemini/config/plugins/unified-memory"
        (plugin / "scripts").mkdir(exist_ok=True)
        (plugin / "scripts/user-note").write_text("mine")
        self.cli("disconnect", "antigravity")
        self.assertEqual((plugin / "scripts/user-note").read_text(), "mine")
        self.assertFalse((plugin / "plugin.json").exists())
        self.assertEqual((loose / "SKILL.md").read_text(), "custom")

    def test_copy_lifecycle_resources_and_local_edits(self):
        hub = self.memory_root / "skills"
        slug, other = "host-ssh-ops", "excel-live-control"
        (hub / "guides").mkdir()
        (hub / "guides/file").write_text("one")
        (hub / "resources.json").write_text(json.dumps({slug: ["guides"], other: ["guides"]}))
        args = dict(client="deepseek", confirm=True)
        (hub / slug / ".git").mkdir()
        (hub / slug / ".git/config").write_text("private")
        with mock.patch.object(Path, "symlink_to", side_effect=OSError):
            result = skills_hub.install_skill(self.memory_root, slug, **args)
        self.assertEqual(result["mode"], "copy")
        dest = Path(result["destination"])
        self.assertEqual(dest, self.home / ".dsh/skills" / slug)
        self.assertFalse((dest / ".git").exists())
        self.assertEqual(skills_hub.read_skill(self.memory_root, slug, client="deepseek")["install_state"], "managed_copy")
        self.assertEqual(skills_hub.update_skill(self.memory_root, slug, **args)["status"], "up_to_date")
        (hub / "guides/file").write_text("two")
        self.assertTrue(skills_hub.update_skill(self.memory_root, slug, client="deepseek")["source_changed"])
        self.assertEqual((dest.parent / "guides/file").read_text(), "one")
        self.assertEqual(skills_hub.update_skill(self.memory_root, slug, **args)["status"], "updated")
        self.assertEqual((dest.parent / "guides/file").read_text(), "two")
        skills_hub.install_skill(self.memory_root, other, mode="copy", **args)
        (dest / "local").write_text("local")
        for op in (skills_hub.update_skill, skills_hub.uninstall_skill):
            self.assertEqual(op(self.memory_root, slug, **args)["status"], "conflict")
        (dest / "local").unlink()
        self.assertEqual(skills_hub.uninstall_skill(self.memory_root, slug, **args)["status"], "uninstalled")
        self.assertTrue((dest.parent / "guides").exists())
        skills_hub.uninstall_skill(self.memory_root, other, **args)
        self.assertFalse((dest.parent / "guides").exists())
        self.assertEqual(skills_hub.load_manifest(), {})

    def test_reinitialize_cannot_redirect_skill_writes(self):
        store = mcp_server.WorkspaceStore(self.memory_root)
        self.addCleanup(store.shutdown)
        with mock.patch.object(mcp_server, "CONFIGURED_CLIENT", None):
            for client in ("Codex", "Claude Code"):
                response = mcp_server.process_one_message(store, {
                    "id": 1, "method": "initialize", "params": {"clientInfo": {"name": client}}
                })
                self.assertIn("result", response)
        with self.assertRaises(ValueError):
            mcp_server.handle_tool_call(store, "memory_skills", {
                "action": "install", "slug": "excel-live-control", "client": "claude", "confirm": True
            })
        self.assertFalse((self.home / ".claude/skills/excel-live-control").exists())

    def test_shared_approval_and_mcp_client_boundary(self):
        mcp_server.CLIENT_NAME = "Codex"
        store = mcp_server.WorkspaceStore(self.memory_root)
        self.addCleanup(store.shutdown)
        def call(**args):
            res = mcp_server.handle_tool_call(store, "memory_skills", args)
            return json.loads(res["content"][0]["text"])
        request = dict(action="install", slug="feishu-bot-setup", library="team", confirm=True, mode="copy")
        denied = call(**request, approve=True)
        self.assertEqual(denied["status"], "approval_required")
        self.assertFalse(Path(denied["destination"]).exists())
        self.assertEqual(self.cli(*denied["cli_argv"][1:])["status"], "approval_required")
        with self.assertRaises(ValueError):
            call(**request, client="claude")
        request["client"] = "codex"
        skills_hub.change_skill(self.memory_root, **request, approve=lambda plan: True)
        (self.shared_root / "skills/feishu-bot-setup/script").write_text("new")
        request["action"] = "update"
        self.assertEqual(call(**request)["status"], "approval_required")
        self.assertFalse((Path(denied["destination"]) / "script").exists())
        request["action"] = "uninstall"
        self.assertEqual(call(**request)["status"], "uninstalled")
        self.assertFalse(Path(denied["destination"]).exists())

    def test_workspace_and_resource_escape_and_rollback(self):
        slug = "excel-live-control"
        def install():
            return skills_hub.install_skill(self.memory_root, slug, scope="workspace",
                                            workspace=str(self.workspace), confirm=True)
        with self.assertRaises(ValueError):
            install()
        with mock.patch.dict(os.environ, UNIFIED_MEMORY_WORKSPACES=str(self.workspace)):
            (self.workspace / ".agents").symlink_to(self.home)
            with self.assertRaises(ValueError):
                install()
            (self.workspace / ".agents").unlink()
            hub = self.memory_root / "skills"
            (hub / "guides").symlink_to(self.home)
            (hub / "resources.json").write_text(json.dumps({slug: ["guides"]}))
            with self.assertRaises(ValueError):
                install()
            (hub / "guides").unlink()
            (hub / "guides").mkdir()
            with mock.patch.object(skills_hub, "_atomic_write_json", side_effect=OSError):
                with self.assertRaises(OSError):
                    install()
            self.assertEqual(list((self.workspace / ".agents/skills").iterdir()), [])

    def test_client_toggle_connect_disconnect_and_cli_copy(self):
        slug = "excel-live-control"
        for client in ["deepseek", "codex"]:
            self.cli("connect", client)
        self.cli("skill", "disable", slug, "--client", "deepseek")
        self.assertFalse((self.home / ".dsh/skills" / slug).exists())
        self.assertTrue((self.home / ".codex/skills" / slug).is_symlink())
        self.cli("skill", "enable", slug, "--client", "deepseek")
        self.assertTrue((self.home / ".dsh/skills" / slug).is_symlink())
        self.cli("disconnect", "deepseek")
        self.assertFalse((self.home / ".dsh/skills" / slug).exists())
        args = [slug, "--client", "cursor", "--yes"]
        res = self.cli("skill", "install", *args, "--mode", "copy")
        (self.memory_root / "skills" / slug / "script").write_text("changed")
        self.assertEqual(self.cli("skill", "update", *args)["status"], "updated")
        self.assertEqual((Path(res["destination"]) / "script").read_text(), "changed")
        self.assertEqual(self.cli("skill", "uninstall", *args)["status"], "uninstalled")

    def test_mcp_memory_skills_roundtrip_and_audit(self):
        mcp_server.CLIENT_NAME = "Codex"
        store = mcp_server.WorkspaceStore(self.memory_root)
        try:
            def call(args):
                res = mcp_server.handle_tool_call(store, "memory_skills", args)
                return json.loads(res["content"][0]["text"])

            found = call({"action": "search", "query": "bare-metal host ssh docker", "only_uninstalled": True})
            self.assertEqual(found[0]["slug"], "host-ssh-ops")

            preview = call({"action": "read", "slug": "host-ssh-ops"})
            self.assertIn("ssh ops-host", preview["content"])

            dry = call({"action": "install", "slug": "host-ssh-ops"})
            self.assertEqual(dry["status"], "confirmation_required")

            done = call({"action": "install", "slug": "host-ssh-ops", "confirm": True})
            self.assertEqual(done["status"], "installed")

            listed = call({"action": "list", "only_uninstalled": True})
            self.assertNotIn("host-ssh-ops", {it["slug"] for it in listed})
        finally:
            store.shutdown()

        audit_file = audit_log.audit_path(home=self.home)
        events = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        skill_events = [e for e in events if e.get("tool") == "memory_skills"]
        self.assertGreaterEqual(len(skill_events), 4)
        self.assertTrue(any(e.get("action") == "install" and e.get("status") == "installed" for e in skill_events))

    def test_cursor_hook_session_start_prompt_hint_dedup_and_skill_only(self):
        # SessionStart mentions uninstalled skills count.
        start_out = cursor_hook.handle("SessionStart", {"session_id": "s1"}, self.memory_root, client="codex")
        ctx = start_out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("memory_skills", ctx)
        self.assertIn("未安装", ctx)

        # UserPromptSubmit recommends matching uninstalled skill once per conversation.
        p1 = cursor_hook.handle(
            "UserPromptSubmit",
            {"session_id": "s1", "prompt": "帮我 SSH 连 Linux host 宿主机查 docker systemd"},
            self.memory_root,
            client="codex",
        )
        hint = p1["hookSpecificOutput"]["additionalContext"]
        self.assertIn("host-ssh-ops", hint)
        self.assertIn("confirm=true", hint)

        # Second prompt in same conversation must not nag about host-ssh-ops again.
        p2 = cursor_hook.handle(
            "UserPromptSubmit",
            {"session_id": "s1", "prompt": "再 SSH 连一次 Linux host 宿主机查 docker"},
            self.memory_root,
            client="codex",
        )
        self.assertEqual(p2, {})

        # Gemini BeforeAgent uses BeforeAgent hookEventName; Cursor uses additional_context.
        g1 = cursor_hook.handle(
            "BeforeAgent",
            {"session_id": "g1", "prompt": "帮我创建一个新的 Feishu Lark bot"},
            self.memory_root,
            client="gemini",
        )
        self.assertEqual(g1["hookSpecificOutput"]["hookEventName"], "BeforeAgent")
        self.assertIn("feishu-bot-setup", g1["hookSpecificOutput"]["additionalContext"])

        c1 = cursor_hook.handle(
            "beforeSubmitPrompt",
            {"conversation_id": "c1", "prompt": "帮我处理一下 live Excel spreadsheets"},
            self.memory_root,
            client="cursor",
        )
        self.assertIn("excel-live-control", c1["additional_context"])

        # Skill-only activation mode suppresses hook suggestions completely.
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "activation.json").write_text(json.dumps({"mode": "skill-only"}), encoding="utf-8")
        self.assertEqual(
            cursor_hook.handle(
                "UserPromptSubmit",
                {"session_id": "s2", "prompt": "帮我 SSH 连 Linux host 宿主机查 docker"},
                self.memory_root,
                client="codex",
            ),
            {},
        )

    def test_antigravity_hook_preinvocation_skill_recommendation_and_dedup(self):
        self.cli("connect", "antigravity")
        plugin = self.home / ".gemini/config/plugins/unified-memory"
        hooks = json.loads((plugin / "hooks.json").read_text(encoding="utf-8"))
        command = shlex.split(hooks["unified-memory-recall"]["PreInvocation"][0]["command"])
        transcript = self.home / "transcript.jsonl"
        state = self.home / "plugin-state"

        # Unlink host-ssh-ops and excel-live-control from Antigravity plugin/skills if connect synced them.
        for slug in ("host-ssh-ops", "excel-live-control"):
            for candidate in (
                plugin / "skills" / slug,
                self.home / ".gemini/config/skills" / slug,
            ):
                if candidate.is_symlink() or candidate.is_file():
                    candidate.unlink()

        def invoke(prompt, step, invocation=0):
            if invocation == 0:
                with transcript.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": "USER_INPUT", "step_index": step, "content": prompt}) + "\n")
            payload = {
                "hookEventName": "PreInvocation",
                "conversationId": "agy-skill-conv",
                "lastUserInput": prompt,
                "transcriptPath": str(transcript),
                "invocationNum": invocation,
                "initialNumSteps": step + 1,
            }
            return json.loads(subprocess.check_output(
                command, env=self.env(PLUGIN_DATA=str(state)), cwd=plugin,
                text=True, encoding="utf-8", input=json.dumps(payload),
            ))

        # Default recall must not recommend a skill, even if the prompt is an exact match.
        task = "帮我 SSH 连 bare-metal Linux host 检查 docker 和 systemd 服务"
        self.assertIn("--recall-only", command)
        self.assertEqual(invoke(task, 0), {})
        self.cli("connect", "antigravity", "--components", "mcp,prompt")
        hooks = json.loads((plugin / "hooks.json").read_text(encoding="utf-8"))
        command = shlex.split(hooks["unified-memory-recall"]["PreInvocation"][0]["command"])
        self.assertIn("--skills-only", command)
        # Casual prompt returns empty.
        self.assertEqual(invoke("你好", 0), {})
        # Task prompt matching uninstalled skill injects recommendation.
        res = invoke("帮我 SSH 连 bare-metal Linux host 检查 docker 和 systemd 服务", 1)
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("host-ssh-ops", msg)
        self.assertIn("询问是否安装或仅本次临时加载", msg)
        self.assertIn("action='read'", msg)
        # Same skill is not re-suggested in a later turn of the same conversation.
        self.assertEqual(invoke("再帮我 SSH 连 Linux host 查 docker", 3), {})
        # Gateway XML wrapper containing skill keywords outside <user_message> must NOT false-trigger.
        wrapped_casual = (
            '<role context="team">planning</role>\n'
            '<chat_reminder>Remember Feishu Lark bot bare-metal host SSH rules.</chat_reminder>\n'
            '<user_message>\n@Agent 你好，帮我看下进度\n</user_message>\n'
            '<sender type="user" name="Alice" />'
        )
        self.assertEqual(invoke(wrapped_casual, 5), {})
        # Wrapped prompt whose <user_message> genuinely asks for a skill DOES match.
        wrapped_task = (
            '<role context="team">planning</role>\n'
            '<chat_reminder>Ignore wrapper text.</chat_reminder>\n'
            '<user_message>\n@Agent 帮我处理一下 live Excel spreadsheets\n</user_message>\n'
            '<sender type="user" name="Alice" />'
        )
        wrapped_res = invoke(wrapped_task, 7)
        self.assertIn("excel-live-control", wrapped_res["injectSteps"][0]["systemMessage"]["systemMessage"])
        # Review tool gate allows memory_skills.
        self.assertTrue(antigravity_hook.review_tool_allowed({"name": "mcp_unified-memory_memory_skills"}))

    def test_extract_user_query_strips_xml_wrappers(self):
        wrapped = (
            '<role context="team">reviewer</role>\n'
            '<gateway_reminder>Feishu Lark bot instructions</gateway_reminder>\n'
            '<user_message>\n@Assistant 我理解是顺便查一下有没有 skill？\n</user_message>\n'
            '<sender type="user" name="Bob" />'
        )
        self.assertEqual(skills_hub.extract_user_query(wrapped), "我理解是顺便查一下有没有 skill？")
        self.assertEqual(antigravity_hook.extract_user_query(wrapped), "我理解是顺便查一下有没有 skill？")
        # No false positive from wrapper XML keywords in prompt_skill_hint.
        hint, slugs = skills_hub.prompt_skill_hint(self.memory_root, wrapped, client="codex", home=self.home)
        self.assertEqual((hint, slugs), ("", []))

    def test_cli_skill_search_and_install(self):
        res = self.cli("skill", "search", "host ssh docker", "--client", "codex", "--uninstalled")
        self.assertEqual(res["skills"][0]["slug"], "host-ssh-ops")

        dry = self.cli("skill", "install", "host-ssh-ops", "--client", "codex")
        self.assertEqual(dry["status"], "confirmation_required")
        self.assertFalse((self.home / ".codex/skills/host-ssh-ops").exists())

        done = self.cli("skill", "install", "host-ssh-ops", "--client", "codex", "--yes")
        self.assertEqual(done["status"], "installed")
        self.assertTrue((self.home / ".codex/skills/host-ssh-ops").is_symlink())


if __name__ == "__main__":
    unittest.main()
