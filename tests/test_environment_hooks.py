"""Environment-scoped notes must stay out of automatic context on other devices."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import antigravity_hook  # noqa: E402
import cursor_hook  # noqa: E402
import environment_scope  # noqa: E402


class EnvironmentHookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "memory"
        self.root.mkdir()
        env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.root),
            "UNIFIED_MEMORY_CONFIG_DIR": str(self.home / "config"),
            "UNIFIED_MEMORY_STATE_DIR": str(self.home / "state"),
            "UNIFIED_MEMORY_ENV_ID": "work",
            "PLUGIN_DATA": str(self.home / "plugin"),
        })
        env.start()
        self.addCleanup(env.stop)

    def write_index(self):
        lines = ["# Memory"]
        now = time.time()
        for number, folder in enumerate(("constraints", "methods", "preferences", "projects", "archive")):
            lines.append(f"## L{number}")
            (self.root / folder).mkdir()
            for label, env_id in (("remote", "lab"), ("local", "work"), ("common", "")):
                ref = f"{folder}/{label}.md"
                binding = f'environment_id: "{env_id}"\n' if env_id else ""
                meta = f'---\n{binding}title: "[L{number}] {label}"\ndescription: "{label} summary"\n---\n'
                (self.root / ref).write_text(meta + "# Private body\n", encoding="utf-8")
                # For L1/L3 the newest entry wins. Other layers use index order.
                timestamp = {"remote": 3, "local": 2, "common": 1}[label] + now
                os.utime(self.root / ref, (timestamp, timestamp))
                lines.append(f"- [Old {label}]({ref}) — outdated index fields")
        (self.root / "MEMORY.md").write_text("\n".join(lines), encoding="utf-8")

    def test_startup_filters_before_limits_across_all_clients_and_layers(self):
        self.write_index()
        digest = cursor_hook.index_digest(self.root, max_lines_per_layer=1)
        self.assertEqual(len(digest), 4)
        self.assertTrue(all("local.md" in line for line in digest))
        for client in ("codex", "claude", "gemini", "cursor"):
            with self.subTest(client=client):
                result = cursor_hook.handle("SessionStart", {"session_id": client}, self.root, client=client)
                if client == "cursor":
                    context = result["additional_context"]
                else:
                    context = result["hookSpecificOutput"]["additionalContext"]
                self.assertEqual(context.count("local summary"), 4)
                self.assertEqual(context.count("common summary"), 4)
                self.assertNotIn("remote", context)
                self.assertNotIn("Private body", context)
                self.assertNotIn("outdated index fields", context)
                self.assertIn("scope='local'", context)
                self.assertIn("scope='global'", context)
                self.assertIn("library='personal', layer='L0'", context)
                self.assertIn("未命中不代表授权", context)
                for layer in ("L1", "L2", "L3"):
                    self.assertIn(layer, context.partition("当前库索引摘录")[0])

        os.environ["UNIFIED_MEMORY_ENV_ID"] = "lab"
        switched = "\n".join(cursor_hook.index_digest(self.root))
        self.assertIn("remote summary", switched)
        self.assertNotIn("local summary", switched)

    def test_invalid_identity_never_exposes_scoped_notes(self):
        self.write_index()
        os.environ["UNIFIED_MEMORY_ENV_ID"] = "invalid value"
        digest = cursor_hook.index_digest(self.root)
        self.assertEqual(len(digest), 4)
        self.assertTrue(all("common summary" in line for line in digest))

    def test_review_reminders_require_a_verified_mcp(self):
        for message in (cursor_hook.NUDGE_MESSAGE, cursor_hook.CHECKPOINT_MESSAGE, antigravity_hook.REVIEW_REASON):
            self.assertIn("scope_version=1", message)
            self.assertIn("停止复盘", message)

    def test_startup_skips_unverified_rows_and_corrupt_headers(self):
        methods = self.root / "methods"
        methods.mkdir()
        lines = ["## L1", "- Unknown non-link", "- [Missing](methods/missing.md)", "- [Outside](../outside.md)"]
        for slug, body in (
            ("empty", '---\nenvironment_id: ""\n---\n'),
            ("duplicate", '---\nenvironment_id: lab\nenvironment_id: work\n---\n'),
            ("truncated", '---\nname: damaged\n'),
            ("invalid", '---\nenvironment_id: bad id\n---\n'),
            ("broken.conflict-20261212-123456", "# Conflict copy"),
            ("legacy", "# Plain legacy note"),
        ):
            (methods / f"{slug}.md").write_text(body, encoding="utf-8")
            lines.append(f"- [{slug}](methods/{slug}.md)")
        index = self.root / "MEMORY.md"
        index.write_text("\n".join(lines), encoding="utf-8")
        self.assertEqual(cursor_hook.index_digest(self.root), ["[L1方法] [legacy](methods/legacy.md)"])
        index.write_text("<<<<<<< HEAD\n" + "\n".join(lines) + "\n>>>>>>> branch\n", encoding="utf-8")
        self.assertEqual(cursor_hook.index_digest(self.root), [])

    def test_plugin_requires_compatible_handshake_in_the_same_batch(self):
        expected = environment_scope.contract(self.root)
        hits = [{"ref": "methods/example.md", "title": "legacy signal", "match": "full"}]
        call = {"id": 2, "result": {"content": [{"text": json.dumps(hits)}]}}
        with mock.patch.object(antigravity_hook.subprocess, "run") as run:
            for info in (expected, {}, None, {**expected, "scope_version": 2},
                         {**expected, "current_environment_id": "lab"}, {**expected, "memory_root": "/other"}):
                with self.subTest(handshake=info):
                    init = {"id": 1, "result": {"capabilities": {"experimental": {"unified_memory": info}}}}
                    batch = [init, call] if info is not None else [call]
                    run.return_value.stdout = "\n".join(map(json.dumps, batch))
                    result = antigravity_hook.search("test", self.root, "example")
                    self.assertEqual(result, hits if info == expected else [])

    def test_antigravity_filters_scoped_refs_including_shared_libraries(self):
        hits = [
            {"ref": "team:methods/other.md", "match": "full", "environment_id": "lab"},
            {"ref": "team:projects/scoped.md", "match": "full", "environment_id": "work"},
            {"ref": "projects/here.md", "match": "full", "environment_id": "work"},
            {"ref": "team:methods/common.md", "match": "partial"},
        ]
        payload = {"hookEventName": "PreInvocation", "conversationId": "example", "lastUserInput": "之前的环境"}
        with mock.patch.object(antigravity_hook, "call_mcp_tool", return_value=hits):
            result = antigravity_hook.handle(payload, "test", str(self.root))
        context = result["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("other.md", context)
        self.assertNotIn("scoped.md", context)
        self.assertIn("projects/here.md", context)
        self.assertIn("team:methods/common.md", context)
        self.assertIn("scope='local'", antigravity_hook.REVIEW_REASON)
        self.assertIn("scope='global'", antigravity_hook.REVIEW_REASON)

    def test_antigravity_quiet_work_review_once_and_respects_opt_out(self):
        log = self.home / ".gemini/antigravity/brain/work/.system_generated/logs/transcript.jsonl"
        log.parent.mkdir(parents=True)
        payload = dict(hookEventName="PreInvocation", transcriptPath=str(log), conversationId="work")

        def run(**fields):
            return antigravity_hook.handle(dict(payload, **fields), "test", str(self.root), desktop_quiet="review")

        for index, prompt in enumerate(("修复异常", "不要记录，修复异常", "修复异常")):
            payload["lastUserInput"] = prompt
            steps = [{"type": "USER_INPUT", "step_index": index * 10, "content": prompt},
                     {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command"}] * 3}]
            steps.extend([{"type": "GENERIC", "status": "DONE"}] * 3)
            log.write_text("\n".join(json.dumps(s) for s in steps))
            self.assertEqual(run(invocationNum=0), {})
            result = run(invocationNum=1)
            if index == 1:
                self.assertEqual(result, {})
            else:
                self.assertTrue(result["injectSteps"][0]["systemMessage"]["renderInfo"]["hidden"])
            self.assertEqual(run(invocationNum=2), {})
            self.assertEqual(run(hookEventName="Stop", terminationReason="NO_TOOL_CALL"), {"decision": "allow"})

    def test_antigravity_projects_only_known_layers_and_reference_metadata(self):
        hits = [
            {"ref": "constraints/check.md", "match": "full", "layer": "L0", "trust": "personal",
             "environment_id": "work", "snippet": "private rule"},
            {"ref": "user-managed/tone.md", "match": "partial", "layer": "L2", "trust": "personal",
             "description": "private preference"},
            {"ref": "projects/legacy.md", "match": "full", "layer": "invalid"},
            {"ref": "projects/old.md", "match": "partial", "layer": "L3", "stale": True},
            {"ref": "methods/retired.md", "match": "full", "layer": "L1", "expired": True},
        ]
        refs = antigravity_hook._recall_refs(hits)
        self.assertEqual([r.get("layer") for r in refs], ["L0", "L2", None])
        self.assertEqual(refs[0]["scope"], "local")
        self.assertEqual([r["match"] for r in refs], ["full", "partial", "full"])
        self.assertNotIn("private", str(refs))
        self.assertNotIn("invalid", str(refs))

    def test_antigravity_prunes_installed_paths_and_passes_workspace(self):
        source = self.root / "skills/sample"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("demo")
        project = self.home / "work"
        dest = project / ".agents/skills/sample"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(source)
        payload = dict(hookEventName="PreInvocation", lastUserInput="sample report", invocationNum=0,
                       conversationId="test", workspaceRoots=[str(project)])
        with mock.patch.object(antigravity_hook.subprocess, "run") as run:
            self.assertEqual(antigravity_hook.handle(payload, "launcher", self.root), {})
            run.assert_not_called()
        dest.unlink()
        with mock.patch.object(antigravity_hook, "call_mcp_tool", return_value=[]) as call:
            antigravity_hook.handle(payload, "launcher", self.root)
            self.assertEqual(call.call_args.args[3]["workspace"], str(project))
        dest = self.home / ".gemini/config/plugins/unified-memory/skills/sample"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(source)
        self.assertFalse(antigravity_hook.has_hub_skills(self.root))
        team = self.home / "team"
        (team / "skills/sample").mkdir(parents=True)
        (team / "skills/sample/SKILL.md").write_text("team")
        cfg = self.home / "config/mounts.json"
        cfg.parent.mkdir(exist_ok=True)
        cfg.write_text(json.dumps({"version": 2, "mounts": [{"id": "team", "path": str(team)}]}))
        self.assertTrue(antigravity_hook.has_hub_skills(self.root))

    def test_standalone_plugin_reads_the_same_local_id_without_generating_it(self):
        os.environ.pop("UNIFIED_MEMORY_ENV_ID")
        os.environ["XDG_STATE_HOME"] = str(self.home / "xdg")
        for location in ("UNIFIED_MEMORY_STATE_DIR", "XDG_STATE_HOME", "HOME"):
            with self.subTest(location=location):
                self.assertEqual(antigravity_hook._recall_environment_id(), "")
                current = environment_scope.current_environment_id()
                self.assertTrue(current)
                self.assertEqual(antigravity_hook._recall_environment_id(), current)
            if location != "HOME":
                os.environ.pop(location)


if __name__ == "__main__":
    unittest.main()
