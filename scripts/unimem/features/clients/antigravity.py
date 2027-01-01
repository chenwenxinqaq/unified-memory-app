"""Antigravity MCP, plugin and hook integration."""

import json
import os
import shlex
from pathlib import Path

import activation_policy
import client_components as profiles
from library_paths import FRAMEWORK_ROOT

from unimem.features.clients import state as client_state
from unimem.features.clients.catalog import agent_specs, shim_path
from unimem.features.clients.enrollment import matches_mcp_launcher
from unimem.features.clients.formats import (
    AGY_MCP_KEY, GEMINI_MD_OWNER, _read_json_object, extract_managed_md, read_json_mcp, strip_block,
)
from unimem.features.clients.launchers import resolve_python_cmd
from unimem.features.clients.skills import inspect_skills_dir, is_linked_to_hub
from unimem.features.clients.state import (
    AGY_HOOK_FILES, AGY_HOOK_SCRIPT, AGY_RECALL_HOOK, AGY_REVIEW_HOOK, AGY_REVIEW_RULE,
    AGY_REVIEW_TOOLS, MEMORY_ROOT, atomic_write, desired_agent_instructions,
    desired_mcp_args, desired_skill_entries, load_restore, save_restore, sha256_text,
)

SCOPE_CONTRACT_VERSION = 1


def _check_agy_plugin_dirs(spec):
    plugin = spec["plugin_dir"]
    for directory in (plugin.parent, plugin, plugin / "scripts", plugin / "rules", plugin / "skills"):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"Unsafe Antigravity plugin directory: {directory}")


def desired_agy_plugin_files(spec=None):
    """Return expected core files inside ~/.gemini/config/plugins/unified-memory/."""
    plugin_json = json.dumps(
        {
            "name": "unified-memory",
            "displayName": "Unified Memory & Skills",
            "version": "1.2.0",
            "description": "Shared L0-L4 local memory library, MCP server, and unified skills hub across Claude Code, Codex, and Antigravity.",
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    prefix = "---\ntrigger: always_on\n---\n" if activation_policy.skill_only() else AGY_REVIEW_RULE
    rule = prefix + "\n" + desired_agent_instructions("antigravity") + "\n"
    if spec:
        path = spec["legacy_gemini_md"]
        if path.is_file() and not path.is_symlink():
            if desired_agent_instructions("gemini") in path.read_text(encoding="utf-8"):
                rule = prefix
    return {
        "plugin.json": plugin_json,
        "rules/unified-memory.md": rule,
    }


def reconcile_agy_rule_after_gemini(changes):
    """Keep one policy copy when the default Gemini instruction file changes."""
    spec = agent_specs()["antigravity"]
    path = spec["plugin_dir"] / "rules" / "unified-memory.md"
    restore = load_restore("antigravity")
    if "instructions" not in restore.get("selection", ["instructions"]):
        return
    if not path.is_file() or path.is_symlink() or not restore.get("agy_rule_hash"):
        return
    original = path.read_text(encoding="utf-8")
    if sha256_text(original) != restore["agy_rule_hash"]:
        return
    expected = desired_agy_plugin_files(spec)["rules/unified-memory.md"]
    if expected != original:
        atomic_write(path, expected)
        restore["agy_rule_hash"] = sha256_text(expected)
        save_restore("antigravity", restore)
        changes.append(f"updated Antigravity policy sharing in {path}")


def is_our_agy_mcp(entry):
    return isinstance(entry, dict) and matches_mcp_launcher(entry.get("command"), entry.get("args", []))


def desired_agy_mcp_entry(current):
    command, args = desired_mcp_args()
    env = current.get("env", {})
    tools = current.get("tools", {})
    if not isinstance(env, dict) or not isinstance(tools, dict):
        raise ValueError("Antigravity Unified Memory MCP env 和 tools 必须是 JSON 对象。")
    for name in AGY_REVIEW_TOOLS:
        if not isinstance(tools.get(name, {}), dict):
            raise ValueError(f"Antigravity MCP 工具配置 {name} 必须是 JSON 对象。")
    eager = {name: {**tools.get(name, {}), "eager": True} for name in AGY_REVIEW_TOOLS}
    return {
        **current, "command": command, "args": args,
        "env": {**env, "UNIFIED_MEMORY_CLIENT": "Antigravity"},
        "tools": {**tools, **eager},
    }


def _agy_registries(spec):
    """Read both registries before changing either one, including on direct disconnect."""
    path = spec["mcp_path"]
    if path.is_symlink():
        raise ValueError(f"Antigravity MCP 配置是符号链接：{path}")
    old_path = spec["plugin_dir"] / "mcp_config.json"
    if spec["plugin_dir"].parent.is_symlink() or spec["plugin_dir"].is_symlink() or old_path.is_symlink():
        raise ValueError(f"Antigravity 插件 MCP 配置是符号链接：{old_path}")
    return read_json_mcp(path), read_json_mcp(old_path)


def configure_agy_mcp(spec, changes, *, connect):
    """Keep one managed server in the global registry, preserving other entries."""
    path = spec["mcp_path"]
    old_path = spec["plugin_dir"] / "mcp_config.json"
    data, old_data = _agy_registries(spec)
    servers = data.get("mcpServers") or {}
    old_servers = old_data.get("mcpServers") or {}
    current = servers.get(AGY_MCP_KEY)
    legacy = old_servers.get(AGY_MCP_KEY)
    if connect:
        for candidate, candidate_path in ((servers, path), (old_servers, old_path)):
            if AGY_MCP_KEY in candidate and not is_our_agy_mcp(candidate[AGY_MCP_KEY]):
                raise ValueError(f"{candidate_path} 已有另一个同名 MCP 服务，请先核对。")
        desired = desired_agy_mcp_entry(current or legacy or {})
        if current != desired:
            servers[AGY_MCP_KEY] = desired
            data["mcpServers"] = servers
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            changes.append(f"registered Unified Memory MCP in {path}")
    elif is_our_agy_mcp(current):
        del servers[AGY_MCP_KEY]
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"removed Unified Memory MCP from {path}")
    if is_our_agy_mcp(legacy):
        del old_servers[AGY_MCP_KEY]
        if not old_servers and set(old_data) == {"mcpServers"}:
            old_path.unlink()
        else:
            atomic_write(old_path, json.dumps(old_data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"removed legacy Unified Memory MCP from {old_path}")


def _matching_agy_handler(actual, desired, plan):
    """Desktop and standalone installations may own the same stable MCP launcher."""
    if actual == desired:
        return True
    if not isinstance(actual, dict) or not isinstance(desired, dict):
        return False
    # A different Python is valid only when it is the one selected by the managed shim.
    try:
        header = shim_path("umem-mcp").read_text(encoding="utf-8").splitlines()[:4]
        if not any("Managed by Unified Memory" in line for line in header):
            return False
        py = shlex.split(next(line for line in header if line.startswith("PY="))[3:])[0]
        if not Path(py).is_absolute() or not os.access(py, os.X_OK):
            return False
        return actual == selected_agy_hooks(actual, plan, python=py)
    except (OSError, ValueError, StopIteration, IndexError):
        return False


def selected_agy_hooks(current, plan, *, python=None):
    args = [python or resolve_python_cmd(), "-B", f"./{AGY_HOOK_SCRIPT}", str(shim_path("umem-mcp")), str(MEMORY_ROOT)]
    desired = {}
    mode = plan.get("PreInvocation", "")
    quiet = mode.startswith("quiet-")
    actions = mode.removeprefix("quiet-").split("+")

    def handler(role="", extra=()):
        command = shlex.join(args + list(extra) + (["--desktop-quiet", role] if role else []))
        return {"type": "command", "command": command, "timeout": 5}

    if "start" in actions or "prompt" in actions:
        flags = []
        if "prompt" not in actions:
            flags.append("--recall-only")
        elif "start" not in actions:
            flags.append("--skills-only")
        desired[AGY_RECALL_HOOK] = {"PreInvocation": [handler("recall", flags)]}
    if "Stop" in plan:
        review = {"Stop": [handler("review" if quiet else "")],
                  "PreToolUse": [{"matcher": ".*", "hooks": [handler()]}]}
        if quiet:
            # Keep review independently switchable even when the recall group is disabled.
            review["PreInvocation"] = [handler("review")]
        desired[AGY_REVIEW_HOOK] = review
    for name, entry in desired.items():
        previous = current.get(name)
        if isinstance(previous, dict) and previous.get("enabled") is False:
            entry["enabled"] = False
    return desired


def agy_quiet_command(actual):
    for group in actual.values():
        if isinstance(group, dict) and isinstance(group.get("PreInvocation"), list):
            for entry in group["PreInvocation"]:
                if isinstance(entry, dict) and str(entry.get("command", "")).endswith(" --desktop-quiet review"):
                    return True
    return False


def install_agy_hooks(plugin_dir, restore):
    manifest = plugin_dir / "hooks.json"
    hooks = _read_json_object(manifest, "Antigravity hooks 配置") if manifest.exists() else {}
    original = dict(hooks)
    paused = activation_policy.skill_only()
    plan = profiles.event_plan("antigravity", restore["selection"], paused)
    saved = restore.get("agy_skill_only_hooks", {})
    expected = selected_agy_hooks({**saved, **hooks}, plan)
    written = []
    for key in (AGY_RECALL_HOOK, AGY_REVIEW_HOOK):
        previous = hooks.pop(key, None)
        if previous is not None:
            if AGY_HOOK_SCRIPT not in json.dumps(previous):
                raise ValueError(f"Antigravity 同名 Hook 不属于 UniMem，请先核对 {manifest}")
            if paused:
                restore.setdefault("agy_skill_only_hooks", {})[key] = previous
    if not paused:
        restore.pop("agy_skill_only_hooks", None)
    if expected:
        for relative in AGY_HOOK_FILES:
            script = plugin_dir / relative
            source = (FRAMEWORK_ROOT / relative).read_text(encoding="utf-8")
            if not script.is_file() or script.read_text(encoding="utf-8") != source:
                atomic_write(script, source)
                written.append(script)
        hooks.update(expected)
    if hooks != original:
        if not hooks and not paused:
            manifest.unlink(missing_ok=True)
        else:
            atomic_write(manifest, json.dumps(hooks, ensure_ascii=False, indent=2) + "\n")
        written.append(manifest)
    return written


def inspect_agy_plugin(agent_id, spec):
    """Inspect Antigravity plugin bundle state."""
    detected = any(p.exists() for p in spec["detect_paths"])
    pdir = spec["plugin_dir"]
    expected = desired_agy_plugin_files(spec)
    issues = []
    try:
        restore = load_restore(agent_id)
    except ValueError as exc:
        restore = {}
        issues.append(str(exc))

    rule_path = pdir / "rules" / "unified-memory.md"
    mcp_path = spec["mcp_path"]
    manifest_path = pdir / "plugin.json"
    hooks_path = pdir / "hooks.json"

    mcp_issue = ""
    try:
        data, legacy = _agy_registries(spec)
        global_servers = data.get("mcpServers") or {}
        legacy_servers = legacy.get("mcpServers") or {}
        entry = global_servers.get(AGY_MCP_KEY)
        if AGY_MCP_KEY in global_servers and not is_our_agy_mcp(entry):
            mcp_state = "modified"
            mcp_issue = "Global Antigravity MCP already has a different unified-memory server"
        elif AGY_MCP_KEY in legacy_servers and not is_our_agy_mcp(legacy_servers[AGY_MCP_KEY]):
            mcp_state = "modified"
            mcp_issue = "Antigravity plugin already has a different unified-memory server"
        elif entry is None:
            # Legacy records predate selection. A verified plugin entry proves
            # that an existing enrollment needs migration, not a new grant.
            mcp_state = "drifted" if AGY_MCP_KEY in legacy_servers else "missing"
            mcp_issue = "Global Antigravity Unified Memory MCP or plugin manifest needs sync"
        elif (entry == desired_agy_mcp_entry(entry) and AGY_MCP_KEY not in legacy_servers
              and (not manifest_path.exists() or manifest_path.read_text(encoding="utf-8") == expected["plugin.json"])):
            from antigravity_hook import registry_problem
            problem = registry_problem(entry, shim_path("umem-mcp"), MEMORY_ROOT)
            if problem:
                # Keep custom overrides, but let doctor upgrade an older
                # managed hook so it can actually enforce this mismatch.
                mcp_state = "drifted"
                mcp_issue = problem
            else:
                mcp_state = "managed"
        else:
            mcp_state = "drifted"
            mcp_issue = "Global Antigravity Unified Memory MCP or plugin manifest needs sync"
    except (OSError, ValueError) as exc:
        mcp_state = "modified"
        mcp_issue = str(exc)

    # The global registry also belongs to other servers and can outlive a disconnect.
    no_plugin = not restore and not issues and not any(
        path.exists() or path.is_symlink() for path in (manifest_path, rule_path, hooks_path)
    )
    if mcp_state == "missing" and no_plugin:
        return {
            "id": agent_id,
            "name": spec["name"],
            "detected": detected,
            "state": "unmanaged",
            "components": {
                "instructions": {"path": str(rule_path), "state": "unmanaged"},
                "mcp": {"path": str(mcp_path), "state": "unmanaged"},
                "hooks": {"path": str(hooks_path), "state": "unmanaged"},
                "skill": {"path": str(spec["skills_dir"]), "state": "unmanaged", "linked": 0, "total": len(desired_skill_entries(client=agent_id)[0])},
            },
            "issues": issues,
        }

    if no_plugin and mcp_state == "modified":
        inst_state = "unmanaged"
    elif not rule_path.is_file():
        inst_state = "missing"
        issues.append("plugin rules/unified-memory.md missing")
    else:
        rtext = rule_path.read_text(encoding="utf-8")
        if rtext == expected["rules/unified-memory.md"]:
            inst_state = "managed"
        else:
            saved_hash = restore.get("agy_rule_hash")
            if saved_hash and sha256_text(rtext) != saved_hash:
                inst_state = "modified"
                issues.append("plugin rules/unified-memory.md was manually edited")
            else:
                inst_state = "drifted"
                issues.append("plugin rules/unified-memory.md differs from current template")

    if mcp_issue:
        issues.append(mcp_issue)
    skill_state, linked_cnt, total_cnt, skill_issues = inspect_skills_dir(spec["skills_dir"], agent_id)
    issues.extend(skill_issues)

    hook_state = "missing"  # Computed against the saved selection by inspect_agent.
    states = {inst_state, mcp_state, skill_state, hook_state}
    if states == {"managed"}:
        overall = "managed"
    elif states & {"modified", "drifted"}:
        overall = "drifted"
    else:
        overall = "partial"

    return {
        "id": agent_id,
        "name": spec["name"],
        "detected": detected,
        "state": overall,
        "components": {
            "instructions": {"path": str(rule_path), "state": inst_state},
            "mcp": {"path": str(mcp_path), "state": mcp_state},
            "hooks": {"path": str(hooks_path), "state": hook_state},
            "skill": {
                "path": str(spec["skills_dir"]),
                "state": skill_state,
                "linked": linked_cnt,
                "total": total_cnt,
            },
        },
        "issues": issues,
    }


def _cleanup_legacy_agy_loose_files(spec, changes):
    """Remove any loose legacy ~/.gemini/GEMINI.md block or skill symlink if present."""
    gem_md = spec["legacy_gemini_md"]
    if gem_md.is_file() and not gem_md.is_symlink():
        txt = gem_md.read_text(encoding="utf-8")
        parsed = extract_managed_md(txt, gem_md)
        gemini_restore = load_restore("gemini")
        owned_by_gemini = (
            parsed is not None and GEMINI_MD_OWNER in parsed[1]
        ) or gemini_restore.get("instructions_path") == str(gem_md)
        if parsed is not None and not owned_by_gemini:
            cleaned = strip_block(parsed[0], parsed[2])
            if cleaned:
                atomic_write(gem_md, cleaned)
            else:
                gem_md.unlink()
            changes.append(f"cleaned legacy block from {gem_md}")

    slink = spec["legacy_skill_link"]
    if is_linked_to_hub(slink, client_state.SKILLS_DIR / "unified-memory"):
        slink.unlink()
        changes.append(f"removed loose skill symlink {slink}")
