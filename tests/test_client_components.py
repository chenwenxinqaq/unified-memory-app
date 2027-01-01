"""Run the actual CLI and hook launchers in a disposable home."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

import test_gemini_integration as fixtures

ROOT = Path(__file__).resolve().parents[1]


class ClientChoices(unittest.TestCase):
    setUp = fixtures.GeminiIntegrationTests.setUp
    environment = fixtures.GeminiIntegrationTests.environment
    run_cli = fixtures.GeminiIntegrationTests.run_cli
    cli = fixtures.GeminiIntegrationTests.cli
    agent = fixtures.GeminiIntegrationTests.agent

    def legacy_antigravity(self):
        self.cli("connect", "antigravity", "--preset", "standard")
        restore = self.state / "global/restore/antigravity.json"
        record = json.loads(restore.read_text())
        record.pop("selection")
        restore.write_text(json.dumps(record))
        config = self.gemini_dir / "config"
        registry = config / "mcp_config.json"
        legacy = config / "plugins/unified-memory/mcp_config.json"
        entry = json.loads(registry.read_text())["mcpServers"]["unified-memory"]
        legacy.write_text(json.dumps({"mcpServers": {
            "unified-memory": {"command": entry["command"], "args": entry["args"]},
            "other": {"command": "keep-plugin"},
        }}))
        registry.write_text('{"mcpServers":{"other":{"command":"keep-global"}}}')
        return registry, legacy, restore

    def test_legacy_plugin_without_selection_migrates_on_repair(self):
        registry, legacy, restore = self.legacy_antigravity()
        before = [p.read_bytes() for p in (registry, legacy, restore)]
        report = self.agent("antigravity")
        self.assertEqual(report["components"]["mcp"]["state"], "drifted")
        self.assertIn("mcp", report["selection"])
        self.assertEqual([p.read_bytes() for p in (registry, legacy, restore)], before)
        self.assertTrue(self.cli("doctor", "--fix")["ok"])
        self.assertEqual(self.agent("antigravity")["state"], "managed")
        self.assertEqual(json.loads(restore.read_text())["selection"], report["selection"])
        servers = json.loads(registry.read_text())["mcpServers"]
        self.assertIn("unified-memory", servers)
        self.assertEqual(servers["other"], {"command": "keep-global"})
        self.assertEqual(json.loads(legacy.read_text()), {"mcpServers": {"other": {"command": "keep-plugin"}}})

    def test_legacy_plugin_can_disconnect_before_migration(self):
        registry, legacy, restore = self.legacy_antigravity()
        before = registry.read_bytes()
        self.cli("disconnect", "antigravity")
        self.assertFalse(restore.exists())
        self.assertEqual(registry.read_bytes(), before)
        self.assertEqual(json.loads(legacy.read_text()), {"mcpServers": {"other": {"command": "keep-plugin"}}})
        self.assertEqual(self.agent("antigravity")["state"], "unmanaged")

    def test_legacy_plugin_conflict_never_becomes_a_managed_server(self):
        registry, legacy, restore = self.legacy_antigravity()
        other = {"command": "other", "args": ["--description", str(ROOT / "mcp/server.py")]}
        legacy.write_text(json.dumps({"mcpServers": {"unified-memory": other}}))
        before = [p.read_bytes() for p in (registry, legacy, restore)]
        report = self.agent("antigravity")
        self.assertEqual(report["state"], "drifted")
        self.assertEqual(report["components"]["mcp"]["state"], "modified")
        self.assertNotIn("mcp", report["selection"])
        self.cli("doctor", "--fix")
        self.assertNotEqual(self.run_cli("connect", "antigravity", "--preset", "standard").returncode, 0)
        # Without the old selection a skill-only transition would skip removing
        # managed rules, then hide them on the next inspection and disconnect.
        rule = legacy.parent / "rules/unified-memory.md"
        manifest = legacy.parent / "plugin.json"
        original = (rule.read_bytes(), manifest.read_bytes())
        self.assertNotEqual(self.run_cli("connect", "antigravity", "--components", "skill").returncode, 0)
        self.assertTrue(report["blocked"])
        self.assertEqual((rule.read_bytes(), manifest.read_bytes()), original)
        self.assertEqual([p.read_bytes() for p in (registry, legacy, restore)], before)
        self.cli("disconnect", "antigravity")
        self.assertEqual([p.read_bytes() for p in (registry, legacy)], before[:2])
        self.assertFalse(rule.exists())
        self.assertFalse(manifest.exists())
        self.assertFalse(restore.exists())

    def test_antigravity_skill_only_disconnect_leaves_user_files_alone(self):
        plugin = self.gemini_dir / "config/plugins/unified-memory"
        self.cli("connect", "antigravity", "--components", "skill")
        self.cli("disconnect", "antigravity")
        self.assertFalse(plugin.exists())
        self.assertEqual(self.agent("antigravity")["state"], "unmanaged")
        self.cli("connect", "antigravity", "--components", "skill")
        note = plugin / "skills/personal.txt"
        note.write_text("mine")
        self.cli("disconnect", "antigravity")
        self.assertEqual(note.read_text(), "mine")
        self.assertEqual(self.agent("antigravity")["state"], "unmanaged")

    def test_desktop_quiet_roles_and_cli_are_independent(self):
        plugin = self.gemini_dir / "config/plugins/unified-memory"
        def invoke(group, event, ident, *, desktop=True, prompt="请记住蓝色"):
            hooks = json.loads((plugin / "hooks.json").read_text())
            cmd = shlex.split(hooks["unified-memory-" + group][event][0]["command"])
            brain = "antigravity" if desktop else "antigravity-cli"
            data = dict(hookEventName=event, conversationId=ident, lastUserInput=prompt,
                        artifactDirectoryPath=str(self.gemini_dir / brain / "brain" / ident),
                        invocationNum=0, initialNumSteps=1, fullyIdle=True, terminationReason="NO_TOOL_CALL")
            result = subprocess.check_output(cmd, cwd=plugin, input=json.dumps(data), text=True,
                                             env=dict(self.environment(), PLUGIN_DATA=str(self.home / "sessions")))
            return json.loads(result)

        for components in ("mcp,quiet", "mcp,skill,quiet", "mcp,start,quiet"):
            self.assertNotEqual(self.run_cli("connect", "antigravity", "--components", components).returncode, 0)
        self.assertNotEqual(self.run_cli("connect", "gemini", "--components", "mcp,stop,quiet").returncode, 0)
        for selection in ("mcp,start", "mcp,stop,quiet", "mcp,start,stop,quiet"):
            with self.subTest(selection=selection):
                self.cli("connect", "antigravity", "--components", selection)
                info = self.agent("antigravity")
                self.assertEqual(info["state"], "managed")
                self.assertEqual(info["events"], info["observed_events"])
                self.assertEqual(info["selection"], selection.split(","))
                hooks = json.loads((plugin / "hooks.json").read_text())
                self.assertEqual("unified-memory-recall" in hooks, "start" in selection)
                self.assertEqual("unified-memory-review" in hooks, "stop" in selection)
                if "start" in selection:
                    self.assertEqual(invoke("recall", "PreInvocation", selection), {})
                if "stop" in selection:
                    first = invoke("review", "PreInvocation", selection)["injectSteps"][0]["systemMessage"]
                    self.assertEqual(first["renderInfo"], {"hidden": True})
                    self.assertIn("最终答复前", first["systemMessage"])
                    self.assertEqual(invoke("review", "PreInvocation", selection), {})
                    self.assertEqual(invoke("review", "Stop", selection), {"decision": "allow"})
                    self.assertEqual(invoke("review", "PreInvocation", selection+"cli", desktop=False), {})
                    self.assertEqual(invoke("review", "Stop", selection+"cli", desktop=False)["decision"], "continue")
        self.cli("activation", "skill-only")
        self.assertEqual(self.agent("antigravity")["observed_events"], {})
        self.cli("activation", "automatic")
        self.cli("doctor", "--fix")
        self.assertEqual(self.agent("antigravity")["selection"], ["mcp","start","stop","quiet"])
        self.cli("connect", "antigravity", "--preset", "standard")
        self.assertEqual(self.agent("antigravity")["observed_events"], {})

    def test_desktop_quiet_migrates_marker_once(self):
        self.cli("connect", "antigravity", "--preset", "full")
        restore = self.state / "global/restore/antigravity.json"
        legacy = json.loads(restore.read_text())
        legacy.pop("selection")
        restore.write_text(json.dumps(legacy))
        self.config.mkdir(exist_ok=True)
        (self.config / "antigravity-desktop-quiet").touch()
        self.assertIn("quiet", self.agent("antigravity")["selection"])
        self.cli("connect", "antigravity")
        self.assertEqual(self.agent("antigravity")["events"]["Stop"], "quiet-stop")
        self.cli("connect", "antigravity", "--components", "mcp,stop")
        self.cli("doctor", "--fix")
        info = self.agent("antigravity")
        self.assertEqual(info["events"], {"Stop": "stop", "PreToolUse": "guard"})
        self.assertNotIn("quiet", info["selection"])

    def test_fresh_default_all_and_repair(self):
        results = self.cli("connect", "all")["results"]
        self.assertEqual(len(results), 8)
        self.cli("doctor", "--fix")
        for info in self.cli("agent", "list")["agents"]:
            expected = [k for k in ("mcp", "instructions", "skill", "start", "stop", "quiet")
                        if k in info["supported"]]
            self.assertEqual(info["selection"], expected)
            self.assertEqual(info["state"], "managed", info)
            self.assertEqual(info["events"], info["observed_events"])
            self.assertNotIn("prompt", info["events"].values())
            self.assertNotIn("checkpoint", info["events"].values())
        agy = self.agent("antigravity")
        self.assertEqual(agy["events"]["PreInvocation"], "quiet-start+review")
        self.assertEqual(agy["events"]["Stop"], "quiet-stop")
        self.assertEqual(self.agent("codex")["events"], {"SessionStart":"start","UserPromptSubmit":"track",
                                                         "PostToolUse":"track","Stop":"stop"})

    def test_standard_preset_all_and_repair(self):
        results = self.cli("connect", "all", "--preset", "standard")["results"]
        self.assertEqual(len(results), 8)
        for result in results:
            self.assertEqual(result["state"], "managed", result)
            self.assertEqual(result["events"], {})
        self.cli("doctor", "--fix")
        self.assertFalse(list(self.home.rglob("hooks.json")))
        self.assertFalse((self.home/".claude/settings.json").exists())
        self.assertNotIn("hooks", json.loads(self.settings.read_text()))
        self.assertTrue(all(not a["observed_events"] for a in self.cli("agent", "list")["agents"]))

    def test_legacy_read_is_non_mutating_and_mode_roundtrip(self):
        self.cli("connect", "all", "--preset", "full")
        before = {}
        for p in (self.state/"global/restore").glob("*.json"):
            data = json.loads(p.read_text())
            before[p.stem] = data.pop("selection")
            p.write_text(json.dumps(data))
        original = fixtures.GeminiIntegrationTests.snapshot(self.home, self.state/"global/restore")
        agents = self.cli("agent", "list")["agents"]
        self.assertEqual({a["id"]:a["selection"] for a in agents}, before)
        self.assertEqual(original, fixtures.GeminiIntegrationTests.snapshot(self.home, self.state/"global/restore"))
        self.assertFalse(self.cli("activation","skill-only")["errors"])
        self.assertFalse(self.cli("activation","automatic")["errors"])
        for a in self.cli("agent","list")["agents"]:
            self.assertEqual(a["selection"],before[a["id"]])
            self.assertEqual(a["state"],"managed",a)

    def test_legacy_no_hook_and_partial_unchanged(self):
        self.cli("connect", "codex", "--components", "mcp,start")
        self.cli("connect", "claude", "--components", "mcp,skill")
        for p in (self.state/"global/restore").glob("*.json"):
            data = json.loads(p.read_text())
            data.pop("selection")
            p.write_text(json.dumps(data))
        self.cli("connect", "codex")
        self.cli("connect", "claude")
        self.assertEqual(self.agent("codex")["selection"],["mcp","start"])
        self.assertEqual(self.agent("claude")["selection"],["mcp","skill"])
        self.assertFalse((self.home/".claude/settings.json").exists())
        self.assertFalse((self.home/".codex/AGENTS.md").exists())

    def test_stop_tracks_without_recommending_or_checkpointing(self):
        self.cli("connect", "codex", "--components", "mcp,stop")
        hooks = json.loads((self.home/".codex/hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"Stop", "UserPromptSubmit", "PostToolUse"})
        env = dict(self.environment(), UNIFIED_MEMORY_CHECKPOINT_TOOLS="1", UNIFIED_MEMORY_NUDGE_MIN_TOOLS="1")
        for key in ("UserPromptSubmit","PostToolUse","Stop"):
            command = shlex.split(hooks[key][0]["hooks"][0]["command"])
            self.assertEqual("--track-only" in command,key!="Stop")
            result = subprocess.run(command,input=json.dumps({"session_id":"q","prompt":"hello","tool_name":"Read"}),
                                    text=True,capture_output=True,env=env,check=True)
            reply = json.loads(result.stdout)
            if key == "Stop":
                self.assertEqual(reply.get("decision"),"block")
            else:
                self.assertEqual(reply,{})
        self.cli("connect","codex","--components","mcp,start")
        self.assertEqual(set(json.loads((self.home/".codex/hooks.json").read_text())["hooks"]),{"SessionStart"})

    def test_turn_off_preserves_foreign_hooks_and_never_reinstalls(self):
        path = self.home/".claude/settings.json"
        path.parent.mkdir()
        foreign = {"hooks":{"Stop":[{"hooks":[{"command":"echo umem-hook"}, {"command":"echo cursor_hook.py"}]}]},"other":True}
        path.write_text(json.dumps(foreign))
        self.cli("connect","claude","--preset","full")
        self.cli("connect","claude","--preset","standard")
        self.cli("skill","disable","unified-memory","--client","claude")
        self.cli("skill","enable","unified-memory","--client","claude")
        self.cli("activation","skill-only")
        self.cli("activation","automatic")
        self.cli("doctor","--fix")
        self.cli("connect","claude")
        self.assertEqual(json.loads(path.read_text()), foreign)
        self.assertEqual(self.agent("claude")["events"],{})
        self.assertTrue((self.home/".claude/CLAUDE.md").exists())

    def test_mcp_only_and_independent_skills(self):
        skill = self.library / "skills/sample"
        skill.mkdir()
        (skill/"SKILL.md").write_text("---\nname: sample\ndescription: sample\n---\n")
        self.cli("connect","all","--preset","mcp")
        self.assertFalse(list(self.home.rglob("hooks.json")))
        self.assertFalse(list(self.home.rglob("AGENTS.md")))
        self.assertFalse(list(self.home.rglob("SKILL.md")))
        self.assertFalse((self.home/".gemini/config/plugins/unified-memory").exists())
        for cid in ("cursor","codex","claude","gemini","deepseek","antigravity"):
            with self.subTest(cid=cid):
                self.cli("connect",cid,"--components","skill")
                info = self.agent(cid)
                self.assertEqual(info["state"],"managed",info)
                self.assertEqual(info["selection"],["skill"])
                skill_dir = Path(info["components"]["skill"]["path"])
                self.assertTrue((skill_dir/"sample/SKILL.md").is_file())
                self.assertFalse((skill_dir/"unified-memory").exists())
                self.cli("connect",cid,"--preset","standard")
                self.assertTrue((skill_dir/"unified-memory/SKILL.md").is_file())
                self.cli("connect",cid,"--preset","mcp")
                self.assertFalse((skill_dir/"sample").exists())
                self.cli("disconnect",cid)

    def test_explicit_install_survives_and_dependent_skills_are_filtered(self):
        for slug in ("manual", "dependent"):
            skill = self.library / "skills" / slug
            skill.mkdir()
            extra = "requires_unified_memory: true\n" if slug == "dependent" else ""
            (skill/"SKILL.md").write_text(f"---\nname: {slug}\ndescription: test\n{extra}---\n")
        self.cli("skill", "install", "manual", "--client", "codex", "--yes")
        directory = self.home/".codex/skills"
        self.cli("connect", "codex", "--components", "skill")
        self.assertFalse((directory/"dependent").exists())
        self.cli("connect", "codex", "--preset", "standard")
        self.assertTrue((directory/"dependent").exists())
        self.cli("connect", "codex", "--preset", "mcp")
        self.assertFalse((directory/"dependent").exists())
        self.assertTrue((directory/"manual/SKILL.md").is_file())
        self.cli("disconnect", "codex")
        self.assertTrue((directory/"manual/SKILL.md").is_file())

    def test_unknown_components_and_dry_run(self):
        for agent, components in (("cursor","mcp,checkpoint"),("workbuddy","skill"),("claude","stop"),
                                  ("codex",""),("gemini","mcp,typo")):
            self.assertNotEqual(self.run_cli("connect", agent,"--components",components).returncode,0)
        self.assertEqual(self.cli("connect","codex","--dry-run")["results"][0]["selection"],
                         ["mcp","instructions","skill","start","stop"])
        self.assertFalse((self.home/".codex").exists())

    def test_batch_and_stale_revision(self):
        env = dict(self.environment(),PYTHONPATH=os.pathsep.join((str(ROOT/"scripts"),str(ROOT/"manager"))))
        code = """
import memoryctl, manager, json
specs = memoryctl.agent_specs()
plans = {a:memoryctl.client_plan(a,s) for a,s in specs.items()}
choices = {a:dict(selection=p['selection'],revision=p['revision']) for a,p in plans.items()}
assert manager.configure_clients({'choices':json.dumps(choices)},None)=='connected'
assert all(memoryctl.inspect_agent(a,s)['state']=='managed' for a,s in specs.items())
try:
    manager.configure_clients({'choices':json.dumps(choices)},None)
except ValueError:
    pass
else:
    raise AssertionError('stale revision accepted')
"""
        p = subprocess.run([sys.executable,"-B","-c",code],env=env,cwd=self.home,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)

    def test_global_defaults_apply_once_and_cli_preserves_tuning(self):
        self.config.mkdir(exist_ok=True)
        profile = self.config / "client-defaults.json"
        profile.write_text(json.dumps(dict(version=1, selection=["mcp", "start", "stop", "quiet"])))
        result = self.cli("connect", "all", "--dry-run")["results"]
        plans = {r["id"]: r["selection"] for r in result}
        self.assertEqual(plans["antigravity"], ["mcp", "start", "stop", "quiet"])
        self.assertEqual(plans["codex"], ["mcp", "start", "stop"])
        self.assertEqual(plans["workbuddy"], ["mcp"])
        self.assertFalse((self.home / ".codex").exists())
        self.cli("connect", "codex")
        self.assertEqual(self.agent("codex")["selection"], plans["codex"])
        self.cli("connect", "codex", "--components", "mcp,start")
        profile.write_text(json.dumps(dict(version=1, selection=["mcp"])))
        self.cli("connect", "codex")
        self.cli("doctor", "--fix")
        self.assertEqual(self.agent("codex")["selection"], ["mcp", "start"])
        self.cli("connect", "claude")
        self.assertEqual(self.agent("claude")["selection"], ["mcp"])
        profile.write_text(json.dumps(dict(version=1, selection=["skill"])))
        self.assertNotEqual(self.run_cli("connect", "workbuddy").returncode, 0)
        self.assertEqual(self.cli("connect","cursor","--dry-run")["results"][0]["selection"], ["skill"])

    def test_old_quiet_recall_profile_never_enables_review(self):
        self.config.mkdir(exist_ok=True)
        profile = self.config / "client-defaults.json"
        profile.write_text(json.dumps(dict(version=1, selection=["mcp","start","quiet"])))
        self.cli("connect", "antigravity")
        info = self.agent("antigravity")
        self.assertEqual(info["selection"], ["mcp","start"])
        self.assertEqual(info["events"], {"PreInvocation": "start"})
        self.assertEqual(info["observed_events"], info["events"])
        self.assertNotIn("Stop", info["events"])

    def test_global_defaults_stale_edits_and_target_protection(self):
        env = dict(self.environment(), PYTHONPATH=os.pathsep.join((str(ROOT/"scripts"),str(ROOT/"manager"))))
        code = """
from pathlib import Path
import memoryctl as ctl, manager
for name in ('.codex', '.claude'):
    (Path.home() / name).mkdir()
def fails(call):
    try:
        call()
    except (ValueError, manager.InvalidEntry):
        return
    raise AssertionError('unexpected success')
initial = ctl.client_defaults()
assert initial['selection']==['mcp','instructions','skill','start','stop','quiet']
for bad in ([],['mcp','quiet'],['mcp','start','quiet'], ['prompt'],['mcp','bogus'], 'full', ['mcp', 3]):
    fails(lambda:ctl.save_client_defaults(bad,initial['revision']))
ctl.save_client_defaults(['mcp','stop'],initial['revision'])
fails(lambda:ctl.save_client_defaults(['mcp'],initial['revision']))
specs=ctl.agent_specs()
def fields():
    return dict(defaults_revision=ctl.client_defaults()['revision'],include_codex='1',
                revision_codex=ctl.client_revision('codex',specs['codex']))
stale=fields()
ctl.save_client_defaults(['mcp','start'],stale['defaults_revision'])
fails(lambda:manager.connect_with_defaults(stale,None))
fails(lambda:manager.connect_with_defaults(dict(fields(),include_claude='1',revision_claude='bad'),None))
assert not ctl.inspect_agent('codex',specs['codex'])['enrolled']
manager.connect_with_defaults(dict(fields(),selection=['mcp','stop']),None)
assert ctl.inspect_agent('codex',specs['codex'])['selection']==['mcp','start']
assert not ctl.inspect_agent('claude',specs['claude'])['enrolled']
fails(lambda:manager.connect_with_defaults(fields(),None))
"""
        result = subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd=self.home,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
