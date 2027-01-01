"""Compare current client state with the intended integration."""

import json
from pathlib import Path

import activation_policy
import client_components as profiles
from library_paths import config_base_dir

from unimem.features.clients.antigravity import agy_quiet_command, inspect_agy_plugin, is_our_agy_mcp
from unimem.features.clients.catalog import _agent_mcp_path
from unimem.features.clients.formats import (
    codex_env_configured, codex_missing_env_vars, extract_managed_md, locate_toml_mcp,
    parse_toml_mcp_section, read_json_mcp, restore_legacy_codex_memories, toml_range_text,
    without_toml_markers,
)
from unimem.features.clients.hooks import hook_selection, hook_status, managed_events
from unimem.features.clients.skills import inspect_skills_dir
from unimem.features.clients.state import (
    desired_agent_instructions, desired_mcp_args, load_restore, sha256_text,
)
from unimem.features.clients.writers import desired_json_mcp, inspect_dsh_patch

SCOPE_CONTRACT_VERSION = 1


def _inspect_agent(agent_id, spec):
    """Inspect detection and integration state without modifying anything."""
    if spec.get("mode") == "agy_plugin":
        return inspect_agy_plugin(agent_id, spec)

    detected = any(p.exists() for p in spec["detect_paths"])
    issues = []
    try:
        restore = load_restore(agent_id)
    except ValueError as exc:
        restore = {}
        issues.append(str(exc))
    inst_path = spec.get("instructions")
    if agent_id == "gemini" and restore.get("instructions_path"):
        saved_path = Path(restore["instructions_path"])
        if saved_path.parent == spec["mcp_path"].parent:
            if saved_path != inst_path:
                issues.append("Gemini CLI context.fileName 已更改；请先断开旧接入，再接入新文件。")
            inst_path = saved_path
    if inst_path is None:
        inst_state = None
    elif inst_path.is_symlink():
        inst_state = "symlink"
        issues.append(f"instructions is a symlink ({inst_path})")
    elif inst_path.is_file():
        text = inst_path.read_text(encoding="utf-8")
        try:
            parsed = extract_managed_md(text, inst_path)
        except RuntimeError as exc:
            parsed = False
            inst_state = "drifted"
            issues.append(str(exc))
        if parsed is False:
            pass
        elif parsed is None:
            inst_state = "unmanaged"
        else:
            block = parsed[1]
            expected_hash = sha256_text(desired_agent_instructions(agent_id))
            saved_hash = restore.get("instructions_block_hash")
            if sha256_text(block) == expected_hash:
                inst_state = "managed"
            elif saved_hash and sha256_text(block) != saved_hash:
                inst_state = "modified"
                issues.append("managed instruction block was manually edited")
            else:
                inst_state = "drifted"
                issues.append("managed instruction block drifted or conflicts with legacy block")
    else:
        inst_state = "missing"

    mcp_path = _agent_mcp_path(agent_id, spec, restore)
    exp_cmd, exp_args = desired_mcp_args()
    if spec.get("mode") == "dsh_patch":
        try:
            mcp_state = inspect_dsh_patch(mcp_path)
        except (ValueError, OSError) as exc:
            issues.append(str(exc))
            mcp_state = "modified"
    elif spec["mcp_type"] == "json":
        if mcp_path.is_file():
            try:
                current = read_json_mcp(mcp_path).get("mcpServers", {}).get(spec["mcp_key"])
            except (ValueError, OSError) as exc:
                issues.append(str(exc))
                mcp_state = "modified"
            else:
                if current is None:
                    mcp_state = "unmanaged"
                elif (gemini_mcp_matches(current, spec, restore) if agent_id == "gemini"
                      else current == desired_json_mcp(spec)):
                    mcp_state = "managed"
                else:
                    mcp_state = "drifted"
                    issues.append("MCP entry differs from current server path/args")
        else:
            mcp_state = "missing"
    else:
        if mcp_path.is_file():
            text = mcp_path.read_text(encoding="utf-8")
            try:
                loc = locate_toml_mcp(without_toml_markers(text), mcp_path)
            except RuntimeError as exc:
                loc = {"main": None, "error": str(exc)}
            if loc is None or (loc["main"] is None and "error" not in loc):
                mcp_state = "unmanaged"
            elif "error" in loc:
                mcp_state = "drifted"
                issues.append(loc["error"])
            else:
                main_text = toml_range_text(loc, loc["main"])
                cmd, args = parse_toml_mcp_section(main_text)
                if cmd == exp_cmd and args == exp_args and codex_env_configured(main_text):
                    mcp_state = "managed"
                    missing = codex_missing_env_vars(main_text)
                    if missing:
                        issues.append("保留了自定义 env_vars。若使用以下变量，需手动添加后重启 Codex 以保证环境一致：" + ", ".join(missing))
                else:
                    mcp_state = "drifted"
                    issues.append("Codex [mcp_servers.unified_memory] drifted")
                if restore_legacy_codex_memories(text, restore) != text:
                    mcp_state = "drifted"
                    issues.append("此版本可恢复此前接入时被关闭的 Codex 记忆设置，请点「同步」。")
        else:
            mcp_state = "missing"

    components = {"mcp": {"path": str(mcp_path), "state": mcp_state}}
    if inst_path is not None:
        components["instructions"] = {"path": str(inst_path), "state": inst_state}
    if "skills_dir" in spec:
        skill_state, linked, total, skill_issues = inspect_skills_dir(spec["skills_dir"], agent_id)
        if agent_id == "gemini" and mcp_path.is_file():
            try:
                settings = read_json_mcp(mcp_path)
                if isinstance(settings.get("skills"), dict) and settings["skills"].get("enabled") is False:
                    skill_state = "disabled"
                    skill_issues.append("Gemini CLI skills.enabled=false；保留用户的禁用设置。")
            except (ValueError, OSError):
                pass
        issues.extend(skill_issues)
        components["skill"] = {"path": str(spec["skills_dir"]), "state": skill_state, "linked": linked, "total": total}
    if "hooks_path" in spec:
        components["hooks"] = {"path": str(spec["hooks_path"]), "state": "missing"}
    if agent_id == "gemini" and restore.get("instructions_path") and inst_path != spec["instructions"]:
        components["instructions"]["state"] = "drifted"

    states = {component["state"] for name, component in components.items()
              if not (activation_policy.skill_only() and name == "hooks" and component["state"] == "managed")}
    if states == {"managed"}:
        overall = "managed"
    elif states & {"modified", "conflict", "drifted", "symlink"}:
        overall = "drifted"
    elif "managed" in states:
        overall = "partial"
    else:
        overall = "unmanaged"

    return {
        "id": agent_id,
        "name": spec["name"],
        "detected": detected,
        "state": overall,
        "components": components,
        "issues": issues,
    }


def inspect_agent(agent_id, spec):
    """Compare only opted-in components. Legacy enrollment is inferred without writing files."""
    report = _inspect_agent(agent_id, spec)
    components, issues = report["components"], report["issues"]
    supported = profiles.capabilities(agent_id, spec)
    report.update(supported=supported, selection=[], events={}, observed_events={}, enrolled=False)
    try:
        restore = load_restore(agent_id)
        actual = managed_events(agent_id, spec)
        saved = restore.get("selection")
        if saved is not None:
            selected = profiles.selection(agent_id, spec, profiles.saved_selection(saved))
        else:
            # Do not treat a single on-demand skill or a foreign same-name server as enrollment.
            selected = [k for k in ("mcp", "instructions") if components.get(k, {}).get("state") == "managed"]
            if restore:
                if components["mcp"]["state"] == "drifted" and "mcp" not in selected:
                    selected.append("mcp")
                if components.get("instructions", {}).get("state") in ("modified", "drifted"):
                    selected.append("instructions")
            if not selected and actual and spec.get("mcp_type") == "json" and components["mcp"]["state"] == "drifted":
                existing = read_json_mcp(spec["mcp_path"]).get("mcpServers", {}).get(spec["mcp_key"])
                if is_our_agy_mcp(existing):
                    selected.append("mcp")
            if selected or restore:
                if components.get("skill", {}).get("linked") or ("managed_skills" in restore and
                                                               not components.get("skill", {}).get("total")):
                    selected.append("skill")
                selected.extend(hook_selection(agent_id, actual))
                if agent_id == "antigravity" and "stop" in selected and (
                        agy_quiet_command(actual) or (config_base_dir() / "antigravity-desktop-quiet").is_file()):
                    selected.append("quiet")
            selected = [k for k in supported if k in selected]
        report.update(selection=selected, enrolled=bool(restore or selected))
        plan = profiles.event_plan(agent_id, selected, activation_policy.skill_only())
        report["events"] = plan
        if "hooks" in components:
            observed = {}
            if agent_id == "antigravity":
                registered = hook_selection(agent_id, actual)
                if agy_quiet_command(actual):
                    registered.append("quiet")
                observed = profiles.event_plan(agent_id, registered)
                live = {e for group in actual.values() if isinstance(group, dict) for e in group}
                observed = {e: purpose for e, purpose in observed.items() if e in live}
            else:
                for key, event in profiles.EVENTS[agent_id].items():
                    if event in actual:
                        observed[event] = key if key in hook_selection(agent_id, actual) else "track"
            report["observed_events"] = observed
            state = hook_status(agent_id, spec, actual, plan)
            components["hooks"]["state"] = state
            if state == "disabled":
                issues.append("Gemini CLI hooksConfig.enabled=false；保留用户的禁用设置。")
            elif state in {"drifted", "missing"}:
                issues.append(f"{spec['name']} Unified Memory hooks need sync")
    except (ValueError, OSError, TypeError, RuntimeError) as exc:
        if str(exc) not in issues:
            issues.append(str(exc))
        report.update(state="drifted", blocked=True)
        return report
    if not report["enrolled"] and report["state"] == "managed":
        report["state"] = "unmanaged"
    if not report["enrolled"]:
        if actual and report["state"] != "drifted":
            report["state"] = "partial"
        elif report["state"] == "partial" and not issues:
            report["state"] = "unmanaged"
        return report

    # Missing selection is not an opt-out. Rewriting it during a conflict
    # would lose the old rules and hooks needed for an explicit disconnect.
    if agent_id == "antigravity" and saved is None and components["mcp"]["state"] == "modified":
        report.update(state="drifted", blocked=True)
        return report
    if "skill" in selected and "mcp" not in selected:
        status, count, total, notes = inspect_skills_dir(spec["skills_dir"], agent_id, memory=False)
        components["skill"].update(state=status, linked=count, total=total)
        issues[:] = [i for i in issues if not i.startswith(("待同步技能", "待移除技能"))]
        issues.extend(notes)
    required = set(selected) & set(profiles.BASE)
    if "hooks" in components and (plan or actual):
        required.add("hooks")
    for name in profiles.BASE:
        if name not in selected and name in components:
            components[name]["state"] = "off"
    if "instructions" not in selected:
        issues[:] = [i for i in issues if not i.startswith("plugin rules/")]
    if "skill" not in selected:
        issues[:] = [i for i in issues if not i.startswith(("待同步技能", "待移除技能", "Gemini CLI skills."))]
    if "mcp" not in selected:
        issues[:] = [i for i in issues if not i.startswith("Global Antigravity Unified Memory MCP")]
    states = {components[k]["state"] for k in required}
    report["state"] = ("managed" if states and states <= {"managed", "disabled"} else
                       "drifted" if states & {"modified", "drifted", "conflict", "symlink"} else "partial")
    return report


def gemini_mcp_matches(current, spec, restore=None):
    if not isinstance(current, dict):
        return False
    expected = desired_json_mcp(spec)
    if current.get("command") != expected["command"] or current.get("args") != expected["args"] \
            or not isinstance(current.get("env"), dict) \
            or current["env"].get("UNIFIED_MEMORY_CLIENT") != "Gemini CLI":
        return False
    saved = (restore or {}).get("gemini_mcp_hash")
    return not saved or saved == sha256_text(json.dumps(current, sort_keys=True, ensure_ascii=False))
