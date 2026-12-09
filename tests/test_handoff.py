"""Tests for cross-client Session Handoff packs across MCP, CLI, hooks, and UI."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "manager"))

import cursor_hook  # noqa: E402
import handoff  # noqa: E402
from manager import Library, render_handoff_panel  # noqa: E402


class SessionHandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "library"
        self.root.mkdir()
        for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
            (self.root / folder).mkdir()
        (self.root / "MEMORY.md").write_text(
            "# M\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n",
            encoding="utf-8",
        )
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.addCleanup(self._restore_home)
        self.library = Library(self.root, "个人库")
        self.store = self.library.store

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home

    def _env(self, **extra):
        return {
            **os.environ,
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
            **extra,
        }

    def _mcp_call(self, tool_name, arguments, **extra_env):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}}
        out = subprocess.check_output(
            [sys.executable, str(CODE / "mcp/server.py")],
            input=json.dumps(req) + "\n",
            env=self._env(**extra_env),
            text=True,
        )
        return json.loads(out)["result"]

    def test_mcp_create_session_start_hint_claim_ui_and_complete(self):
        # Seed an L0 rule and an L3 project so the briefing enriches them.
        self.store.upsert_entry(
            "L0", "no-force-push", "禁止强推 main", "严禁对 main 执行 force push", "不要强推 main 分支。"
        )
        self.store.upsert_entry(
            "L3", "updater-bug", "自动更新排查", "定位到代理重定向超时", "2026-11-27 已复现。"
        )

        # 1. Codex creates a handoff pack via MCP.
        res = self._mcp_call(
            "memory_handoff",
            {
                "action": "create",
                "title": "修复自动更新代理重试",
                "summary": "根因已定位在 updater.cjs 未对 502 做退避重试。",
                "next_steps": ["给 downloadAsset 加指数退避", "补齐 updater.test.cjs 用例"],
                "files": ["desktop/updater.cjs", "desktop/updater.test.cjs"],
                "memory_refs": ["projects/updater-bug.md"],
                "target_client": "Claude Code",
                "workspace": "/repo/demo",
            },
            UNIFIED_MEMORY_CLIENT="Codex",
        )
        self.assertFalse(res.get("isError"), res)
        created = json.loads(res["content"][0]["text"])
        hid = created["id"]
        self.assertTrue(hid.startswith("handoff-"))
        self.assertEqual(created["status"], "open")
        self.assertEqual(created["source_client"], "Codex")
        self.assertIn("projects/updater-bug.md", created["briefing"])
        self.assertIn("禁止强推 main", created["briefing"])
        self.assertIn("memory_read(paths=", created["briefing"])

        # 2. SessionStart hook in Claude Code surfaces the open handoff pack.
        hook_out = cursor_hook.handle("SessionStart", {"session_id": "s-claude", "cwd": "/repo/demo"},
                                      self.root, client="claude")
        ctx = hook_out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("待接力会话交接包", ctx)
        self.assertIn(hid, ctx)
        self.assertNotIn(hid, cursor_hook.build_context(self.root, workspace="/repo/other", client_name="Claude Code"))
        self.assertNotIn(hid, cursor_hook.build_context(self.root, workspace="/repo/demo", client_name="Codex"))

        # 3. Desktop UI renders the handoff card with copyable briefing and controls.
        html = render_handoff_panel("tok", "primary", self.library)
        self.assertIn("修复自动更新代理重试", html)
        self.assertIn("复制交接包", html)
        self.assertIn("标记结单", html)

        # 4. Claude Code claims the newest active handoff via MCP without even passing id.
        claim_res = self._mcp_call(
            "memory_handoff",
            {"action": "claim"},
            UNIFIED_MEMORY_CLIENT="Claude Code",
        )
        self.assertFalse(claim_res.get("isError"), claim_res)
        claimed = json.loads(claim_res["content"][0]["text"])
        self.assertEqual(claimed["id"], hid)
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual(claimed["claimed_by"], "Claude Code")
        self.assertIn("给 downloadAsset 加指数退避", claimed["briefing"])

        # 5. Complete via MCP clears it from active list and SessionStart hint.
        done_res = self._mcp_call("memory_handoff", {"action": "complete", "handoff_id": hid})
        self.assertFalse(done_res.get("isError"), done_res)
        self.assertEqual(json.loads(done_res["content"][0]["text"])["status"], "done")
        self.assertEqual(handoff.count_active(self.root), 0)
        self.assertEqual(handoff.active_handoff_hint(self.root), "")

    def test_cli_handoff_roundtrip_and_secret_rejection(self):
        # Secret guard blocks plaintext tokens from entering handoff packs.
        with self.assertRaises(ValueError):
            handoff.create_handoff(
                self.root,
                title="泄漏测试",
                summary="token=ghp_1234567890abcdefghijklmnopqrstuvwxyz1234",
            )

        created = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    str(CODE / "scripts/memoryctl.py"),
                    "handoff",
                    "create",
                    "--title",
                    "排查构建缓存",
                    "--summary",
                    "已在本地复现缓存失效。",
                    "--next-step",
                    "验证锁定哈希",
                    "--file",
                    "Dockerfile",
                    "--from-client",
                    "Codex",
                    "--to-client",
                    "Claude Code",
                ],
                env=self._env(),
                text=True,
            )
        )
        hid = created["id"]
        md = subprocess.check_output(
            [sys.executable, str(CODE / "scripts/memoryctl.py"), "handoff", "read", "--markdown"],
            env=self._env(),
            text=True,
        )
        self.assertIn("# 跨客户端会话交接：排查构建缓存", md)
        self.assertIn("- [ ] 验证锁定哈希", md)

        subprocess.check_output(
            [sys.executable, str(CODE / "scripts/memoryctl.py"), "handoff", "delete", hid],
            env=self._env(),
            text=True,
        )
        listed = json.loads(
            subprocess.check_output(
                [sys.executable, str(CODE / "scripts/memoryctl.py"), "handoff", "list", "--all"],
                env=self._env(),
                text=True,
            )
        )
        self.assertEqual(listed["handoffs"], [])

    def test_mcp_list_treats_empty_filters_as_unfiltered_and_matches_paths(self):
        ws_demo = self.base / "demo"
        ws_sub = ws_demo / "packages" / "app"
        ws_sibling = self.base / "demo-other"
        ws_sub.mkdir(parents=True)
        ws_sibling.mkdir()

        bound = handoff.create_handoff(
            self.root,
            title="绑定项目与客户端",
            summary="只在 demo 目录和 Claude Code 下接力。",
            target_client="Claude Code",
            workspace=str(ws_demo),
        )
        unbound = handoff.create_handoff(
            self.root,
            title="通用交接包",
            summary="未绑定工作区和客户端。",
        )

        def mcp_list_ids(extra_args=None):
            args = {"action": "list"}
            if extra_args:
                args.update(extra_args)
            res = self._mcp_call("memory_handoff", args)
            self.assertFalse(res.get("isError"), res)
            return [item["id"] for item in json.loads(res["content"][0]["text"])["handoffs"]]

        omitted = mcp_list_ids()
        explicit_empty = mcp_list_ids({"workspace": "", "target_client": ""})
        whitespace_empty = mcp_list_ids({"workspace": "   ", "target_client": "  "})
        self.assertEqual(set(omitted), {bound["id"], unbound["id"]})
        self.assertEqual(explicit_empty, omitted)
        self.assertEqual(whitespace_empty, omitted)

        # Client aliases match; other clients (including Claude Desktop) do not.
        self.assertEqual(set(mcp_list_ids({"target_client": "claude"})), {bound["id"], unbound["id"]})
        self.assertEqual(set(mcp_list_ids({"target_client": "claude-code"})), {bound["id"], unbound["id"]})
        self.assertEqual(mcp_list_ids({"target_client": "Claude Desktop"}), [unbound["id"]])
        self.assertEqual(mcp_list_ids({"target_client": "Codex"}), [unbound["id"]])

        # Workspace matching uses path components: root and subdir match, sibling prefix and parent do not.
        self.assertEqual(set(mcp_list_ids({"workspace": str(ws_demo)})), {bound["id"], unbound["id"]})
        self.assertEqual(set(mcp_list_ids({"workspace": str(ws_sub)})), {bound["id"], unbound["id"]})
        self.assertEqual(mcp_list_ids({"workspace": str(ws_sibling)}), [unbound["id"]])
        self.assertEqual(mcp_list_ids({"workspace": str(self.base)}), [unbound["id"]])

    def test_client_matching_preserves_non_ascii_and_unknown_names(self):
        p_gemini = handoff.create_handoff(
            self.root,
            title="Gemini 任务",
            summary="交给 Gemini CLI。",
            target_client="Gemini CLI",
        )
        p_zh_a = handoff.create_handoff(
            self.root,
            title="中文客户端甲任务",
            summary="交给小助手甲。",
            target_client="小助手甲",
        )
        p_zh_b = handoff.create_handoff(
            self.root,
            title="中文客户端乙任务",
            summary="交给小助手乙。",
            target_client="小助手乙",
        )
        p_any = handoff.create_handoff(
            self.root,
            title="不限客户端任务",
            summary="任意客户端可接手。",
        )

        self.assertEqual(
            {it["id"] for it in handoff.list_handoffs(self.root, target_client="gemini")},
            {p_gemini["id"], p_any["id"]},
        )
        self.assertEqual(
            {it["id"] for it in handoff.list_handoffs(self.root, target_client="小助手甲")},
            {p_zh_a["id"], p_any["id"]},
        )
        self.assertEqual(
            [it["id"] for it in handoff.list_handoffs(self.root, target_client="---")],
            [p_any["id"]],
        )

        # Automatic hints exclude client-bound packs when the session client is unknown or non-matching.
        unknown_client_hint = handoff.active_handoff_hint(self.root, target_client="")
        self.assertIn(p_any["id"], unknown_client_hint)
        self.assertNotIn(p_gemini["id"], unknown_client_hint)
        self.assertNotIn(p_zh_a["id"], unknown_client_hint)

        handoff.complete_handoff(self.root, p_any["id"])
        self.assertEqual(handoff.active_handoff_hint(self.root, target_client=""), "")
        self.assertEqual(handoff.active_handoff_hint(self.root, target_client="其他客户端"), "")
        self.assertIn(p_zh_a["id"], handoff.active_handoff_hint(self.root, target_client="小助手甲"))
        self.assertNotIn(p_zh_b["id"], handoff.active_handoff_hint(self.root, target_client="小助手甲"))

    def test_session_start_hint_workspace_scoping_cursor_roots_and_filtering_before_cap(self):
        ws_a = self.base / "demo"
        ws_a_sub = ws_a / "sub" / "nested"
        ws_a_sibling = self.base / "demo-v2"
        ws_b = self.base / "other"
        ws_c = self.base / "third"
        ws_a_sub.mkdir(parents=True)
        ws_a_sibling.mkdir()
        ws_b.mkdir()
        ws_c.mkdir()

        # 1. Unknown workspace must not surface workspace-bound packs, but still surfaces matching unbound ones.
        p_claude_bound = handoff.create_handoff(
            self.root,
            title="Demo 项目交接",
            summary="绑定到 demo 目录。",
            target_client="claude",
            workspace=str(ws_a),
        )
        no_cwd_ctx = cursor_hook.handle("SessionStart", {"session_id": "s-nocwd"}, self.root, client="claude")[
            "hookSpecificOutput"
        ]["additionalContext"]
        self.assertNotIn(p_claude_bound["id"], no_cwd_ctx)

        # Subdirectory matches; sibling prefix and parent do not.
        sub_ctx = cursor_hook.handle(
            "SessionStart", {"session_id": "s-sub", "cwd": str(ws_a_sub)}, self.root, client="claude"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertIn(p_claude_bound["id"], sub_ctx)
        sibling_ctx = cursor_hook.handle(
            "SessionStart", {"session_id": "s-sib", "cwd": str(ws_a_sibling)}, self.root, client="claude"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn(p_claude_bound["id"], sibling_ctx)
        parent_ctx = cursor_hook.handle(
            "SessionStart", {"session_id": "s-par", "cwd": str(self.base)}, self.root, client="claude"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn(p_claude_bound["id"], parent_ctx)

        # Newer non-matching packs must not push older matching packs out of SessionStart hints.
        for idx in range(4):
            handoff.create_handoff(
                self.root,
                title=f"无关项目任务 {idx}",
                summary="属于其他项目。",
                target_client="Claude Code",
                workspace=str(ws_b),
            )
        after_noise_ctx = cursor_hook.handle(
            "SessionStart", {"session_id": "s-noise", "cwd": str(ws_a)}, self.root, client="claude"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertIn(p_claude_bound["id"], after_noise_ctx)

        # Unbound workspace pack still surfaces when session workspace is unknown, if client matches.
        p_claude_unbound = handoff.create_handoff(
            self.root,
            title="跨目录 Claude 任务",
            summary="没有绑定工作区。",
            target_client="Claude Code",
        )
        no_cwd_ctx_with_unbound = cursor_hook.handle(
            "SessionStart", {"session_id": "s-nocwd-2"}, self.root, client="claude"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertIn(p_claude_unbound["id"], no_cwd_ctx_with_unbound)
        self.assertNotIn(p_claude_bound["id"], no_cwd_ctx_with_unbound)
        codex_no_cwd_ctx = cursor_hook.handle(
            "SessionStart", {"session_id": "s-codex-nocwd"}, self.root, client="codex"
        )["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn(p_claude_unbound["id"], codex_no_cwd_ctx)

        # 2. Cursor sessionStart uses workspace_roots (single-root, multi-root, and empty).
        p_cursor_a = handoff.create_handoff(
            self.root,
            title="Cursor Demo 任务",
            summary="Cursor 在 demo 项目接力。",
            target_client="Cursor",
            workspace=str(ws_a),
        )
        single_root = cursor_hook.handle(
            "sessionStart", {"conversation_id": "c-single", "workspace_roots": [str(ws_a)]}, self.root, client="cursor"
        )["additional_context"]
        self.assertIn(p_cursor_a["id"], single_root)

        single_root_sub = cursor_hook.handle(
            "sessionStart",
            {"conversation_id": "c-sub", "workspace_roots": [str(ws_a_sub)]},
            self.root,
            client="cursor",
        )["additional_context"]
        self.assertIn(p_cursor_a["id"], single_root_sub)

        multi_root_match = cursor_hook.handle(
            "sessionStart",
            {"conversation_id": "c-multi-hit", "workspace_roots": [str(ws_c), str(ws_a)]},
            self.root,
            client="cursor",
        )["additional_context"]
        self.assertIn(p_cursor_a["id"], multi_root_match)

        multi_root_miss = cursor_hook.handle(
            "sessionStart",
            {"conversation_id": "c-multi-miss", "workspace_roots": [str(ws_c), str(ws_a_sibling)]},
            self.root,
            client="cursor",
        )["additional_context"]
        self.assertNotIn(p_cursor_a["id"], multi_root_miss)

        empty_roots = cursor_hook.handle(
            "sessionStart", {"conversation_id": "c-empty", "workspace_roots": []}, self.root, client="cursor"
        )["additional_context"]
        self.assertNotIn(p_cursor_a["id"], empty_roots)


if __name__ == "__main__":
    unittest.main()
