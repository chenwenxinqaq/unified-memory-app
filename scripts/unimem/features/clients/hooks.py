"""Merge and remove only UniMem-owned client hooks."""

import json
import re
import shlex
from pathlib import Path

import activation_policy
import client_components as profiles
from library_paths import FRAMEWORK_ROOT, config_base_dir

from unimem.features.clients.antigravity import (
    _matching_agy_handler, desired_agy_plugin_files, selected_agy_hooks,
)
from unimem.features.clients.catalog import (
    _agent_mcp_path, agent_specs, gemini_instructions_path, shim_path,
)
from unimem.features.clients.formats import _read_json_object, read_json_mcp
from unimem.features.clients.state import (
    AGY_HOOK_FILES, AGY_HOOK_SCRIPT, AGY_RECALL_HOOK, AGY_REVIEW_HOOK, CURSOR_HOOK_EVENTS,
    GEMINI_HOOK_EVENTS, MEMORY_ROOT, NESTED_HOOK_EVENTS, STATE_DIR, atomic_write, load_restore,
)

SCOPE_CONTRACT_VERSION = 1


def desired_cursor_hooks(plan=None):
    """Return {event: hook-entry} that wire Cursor into the memory read/write contract."""
    entries = {}
    for event in CURSOR_HOOK_EVENTS:
        command = " ".join(
            shlex.quote(part)
            for part in [str(shim_path("umem-hook")), event, "--memory-root", str(MEMORY_ROOT)]
        )
        if plan is not None and event not in plan:
            continue
        if plan and plan[event] == "track":
            command += " --track-only"
        entry = {"command": command, "timeout": 10}
        if event == "stop":
            entry["loop_limit"] = 1
        entries[event] = entry
    return entries


def desired_nested_hooks(agent_id, plan=None):
    """Return native command hooks (Gemini timeouts are milliseconds, not seconds)."""
    entries = {}
    events = GEMINI_HOOK_EVENTS if agent_id == "gemini" else NESTED_HOOK_EVENTS
    for event in events:
        command = " ".join(
            shlex.quote(part)
            for part in [
                str(shim_path("umem-hook")),
                event,
                "--client",
                agent_id,
                "--memory-root",
                str(MEMORY_ROOT),
            ]
        )
        if plan is not None and event not in plan:
            continue
        if plan and plan[event] == "track":
            command += " --track-only"
        entries[event] = {"type": "command", "command": command, "timeout": 10000 if agent_id == "gemini" else 10}
        if agent_id == "gemini":
            entries[event]["name"] = f"unified-memory-{event}"
    return entries


def _is_our_hook(entry):
    command = str(entry.get("command", "")) if isinstance(entry, dict) else ""
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if not args:
        return False
    if Path(args[0]).name == "umem-hook":
        return True
    # Older clients invoked the script directly or via the Python interpreter.
    if re.fullmatch(r"python(?:\d+(?:\.\d+)?)?(?:\.exe)?", Path(args[0]).name):
        args = args[1:]
        while args and args[0] in ("-B", "-u", "-I", "-E", "-s"):
            args = args[1:]
    return bool(args) and Path(args[0]).name == "cursor_hook.py" and "--memory-root" in args


def _strip_our_nested_hooks(groups, predicate=None):
    """Remove our managed hook entries from nested matcher groups, preserving unrelated hooks."""
    kept_groups = []
    removed = False
    predicate = predicate or _is_our_hook
    for group in groups or []:
        if isinstance(group, dict) and isinstance(group.get("hooks"), list):
            orig = group["hooks"]
            kept = [h for h in orig if not predicate(h)]
            if len(kept) != len(orig):
                removed = True
                if not kept and set(group.keys()) == {"hooks"}:
                    continue
                updated = dict(group)
                updated["hooks"] = kept
                kept_groups.append(updated)
            else:
                kept_groups.append(group)
        else:
            kept_groups.append(group)
    return kept_groups, removed


def managed_events(agent_id, spec):
    if agent_id not in profiles.EVENTS:
        return {}
    if agent_id == "antigravity":
        path = spec["plugin_dir"] / "hooks.json"
        data = _read_json_object(path, "Antigravity hooks 配置") if path.is_file() else {}
        return {name: data[name] for name in (AGY_RECALL_HOOK, AGY_REVIEW_HOOK) if name in data}
    path = spec["hooks_path"]
    data = _read_json_object(path, "hooks") if path.is_file() else {}
    if agent_id == "gemini":
        _validate_gemini_settings(data, path)
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{path}: hooks must be an object")
    result = {}
    predicate = _is_our_gemini_hook if agent_id == "gemini" else _is_our_hook
    for event in profiles.EVENTS[agent_id].values():
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"{path}: hook events must be arrays")
        entries = groups if agent_id == "cursor" else [
            entry for group in groups if isinstance(group, dict) and isinstance(group.get("hooks"), list)
            for entry in group["hooks"]]
        found = [entry for entry in entries if predicate(entry)]
        if found:
            result[event] = found
    return result


def hook_selection(agent_id, actual):
    if agent_id == "antigravity":
        selected = []
        if AGY_RECALL_HOOK in actual:
            group = actual[AGY_RECALL_HOOK]
            entries = group.get("PreInvocation", []) if isinstance(group, dict) else []
            # Older handlers without a role flag ran both recall and recommendations.
            flags = set()
            for entry in entries if isinstance(entries, list) else []:
                if isinstance(entry, dict):
                    flags.update(shlex.split(str(entry.get("command", ""))))
            if "--skills-only" not in flags:
                selected.append("start")
            if "--recall-only" not in flags:
                selected.append("prompt")
        if AGY_REVIEW_HOOK in actual:
            selected.append("stop")
        return selected
    return [key for key, event in profiles.EVENTS.get(agent_id, {}).items()
            if any(not item["command"].endswith(" --track-only") for item in actual.get(event, []))]


def hook_status(agent_id, spec, actual, plan):
    if not plan:
        return "drifted" if actual else ("managed" if activation_policy.skill_only() else "off")
    if not actual:
        return "missing"
    if agent_id == "antigravity":
        desired = selected_agy_hooks(actual, plan)
        pdir = spec["plugin_dir"]
        if not _matching_agy_handler(actual, desired, plan) or not all(
                (pdir / rel).is_file() and (pdir / rel).read_bytes() == (FRAMEWORK_ROOT / rel).read_bytes()
                for rel in AGY_HOOK_FILES):
            return "drifted"
    else:
        desired = desired_cursor_hooks(plan) if agent_id == "cursor" else desired_nested_hooks(agent_id, plan)
        if actual != {name: [entry] for name, entry in desired.items()}:
            return "drifted"
        if agent_id == "gemini" and read_json_mcp(spec["mcp_path"]).get("hooksConfig", {}).get("enabled") is False:
            return "disabled"
    return "managed"


def merge_events(data, agent_id, plan):
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("hooks must be an object")
    flat = agent_id == "cursor"
    desired = desired_cursor_hooks(plan) if flat else desired_nested_hooks(agent_id, plan)
    for event in profiles.EVENTS[agent_id].values():
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"{event}: hook events must be arrays")
        if flat:
            kept = [entry for entry in groups if not _is_our_hook(entry)]
        else:
            predicate = _is_our_gemini_hook if agent_id == "gemini" else _is_our_hook
            kept, _ = _strip_our_nested_hooks(groups, predicate)
        if event in desired:
            kept.append(desired[event] if flat else {"hooks": [desired[event]]})
        if kept != groups:
            if kept:
                hooks[event] = kept
            else:
                hooks.pop(event, None)


def apply_agent_hooks(agent_id, spec, restore, changes):
    plan = profiles.event_plan(agent_id, restore["selection"], activation_policy.skill_only())
    path = spec["hooks_path"]
    if not plan:
        remove_agent_hooks(agent_id, spec, restore, changes, strict=True)
        return
    existed = path.is_file()
    data = _read_json_object(path, "hooks") if existed else {}
    original = json.dumps(data, sort_keys=True)
    if agent_id == "cursor":
        restore.setdefault("cursor_hooks_file_existed", existed)
        data.setdefault("version", 1)
    else:
        restore.setdefault("hooks_file_existed", existed)
        restore.setdefault("hooks_key_existed", "hooks" in data)
    merge_events(data, agent_id, plan)
    if original != json.dumps(data, sort_keys=True):
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"updated {spec['name']} hooks in {path}")


def remove_cursor_hooks(hooks_path, restore, changes, *, strict=False):
    """Remove only managed hook entries; delete the file if we created it and nothing else is left."""
    if not hooks_path.is_file():
        return
    try:
        data = _read_json_object(hooks_path, "Cursor hooks 配置")
    except ValueError:
        if strict:
            raise
        return
    if not isinstance(data.get("hooks", {}), dict):
        if strict:
            raise ValueError(f"{hooks_path}: hooks must be an object")
        return
    hooks = data.get("hooks") or {}
    if strict and any(not isinstance(entries, list) for entries in hooks.values()):
        raise ValueError(f"{hooks_path}: hook events must be arrays")
    touched = False
    for event in list(hooks):
        kept = [e for e in (hooks.get(event) or []) if not _is_our_hook(e)]
        if len(kept) == len(hooks.get(event) or []):
            continue
        touched = True
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not touched:
        return
    if (not hooks and not restore.get("cursor_hooks_file_existed", True)
            and data == {"version": 1, "hooks": {}}):
        hooks_path.unlink()
        changes.append(f"removed {hooks_path}")
    else:
        data["hooks"] = hooks
        atomic_write(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"removed managed Cursor hooks from {hooks_path}")


def remove_nested_hooks(agent_id, spec, restore, changes, *, strict=False):
    """Remove only managed nested hook entries while preserving unrelated hooks and settings."""
    hooks_path = spec["hooks_path"]
    if not hooks_path.is_file():
        return
    try:
        data = _read_json_object(hooks_path, f"{spec['name']} hooks 配置")
    except ValueError:
        if strict:
            raise
        return
    if not isinstance(data.get("hooks", {}), dict):
        if strict:
            raise ValueError(f"{hooks_path}: hooks must be an object")
        return
    hooks = data.get("hooks", {})
    if strict and any(not isinstance(entries, list) for entries in hooks.values()):
        raise ValueError(f"{hooks_path}: hook events must be arrays")
    touched = False
    for event in list(hooks):
        kept, removed = _strip_our_nested_hooks(hooks.get(event) or [])
        if removed:
            touched = True
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    if not touched:
        return
    if not hooks and restore.get("hooks_key_existed") is False:
        data.pop("hooks", None)
    if not data and not restore.get("hooks_file_existed", True):
        hooks_path.unlink()
        changes.append(f"removed {hooks_path}")
    else:
        atomic_write(hooks_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"removed managed {spec['name']} hooks from {hooks_path}")


def remove_agent_hooks(agent_id, spec, restore, changes, *, strict=False):
    if spec.get("hooks_style") == "nested":
        remove_nested_hooks(agent_id, spec, restore, changes, strict=strict)
    else:
        remove_cursor_hooks(spec["hooks_path"], restore, changes, strict=strict)


def _is_our_gemini_hook(entry):
    return (
        isinstance(entry, dict)
        and entry.get("name") in {f"unified-memory-{event}" for event in GEMINI_HOOK_EVENTS}
        and _is_our_hook(entry)
    )


def _validate_gemini_settings(data, path):
    """Validate every field we merge before touching any client files."""
    inst_path = gemini_instructions_path(path, data)
    home = path.parent.parent
    other_client_roots = [
        home / relative for relative in (
            ".gemini/config", ".gemini/antigravity", ".gemini/antigravity-ide",
            ".claude", ".codex", ".cursor", ".workbuddy", ".dsh",
            "Library/Application Support/Claude", "Library/Application Support/Claude-3p",
        )
    ]
    other_client_files = []
    for agent_id, other in agent_specs(home=home).items():
        if agent_id == "gemini":
            continue
        if "mcp_path" in other:
            other_client_files.append(_agent_mcp_path(agent_id, other, load_restore(agent_id)))
        other_client_files.extend(other[key] for key in ("instructions", "hooks_path") if key in other)
        if "plugin_dir" in other:
            other_client_files.extend(other["plugin_dir"] / relative for relative in desired_agy_plugin_files())
            other_client_files.extend(other["plugin_dir"] / relative
                                      for relative in ("mcp_config.json", "hooks.json", AGY_HOOK_SCRIPT))
    for target in (path.resolve(), inst_path.resolve()):
        protected_roots = (MEMORY_ROOT, FRAMEWORK_ROOT, STATE_DIR.parent, config_base_dir())
        if any(target == root or root in target.parents for root in protected_roots):
            raise ValueError(f"Gemini CLI 配置不能位于权威记忆库、框架或内部状态目录内，已停止修改：{target}")
        if any(target == root.resolve() or root.resolve() in target.parents for root in other_client_roots):
            raise ValueError(f"Gemini CLI 配置不能改写其他客户端的目录，已停止修改：{target}")
        if any(target == other.resolve() or (target.is_file() and other.is_file() and target.samefile(other))
               for other in other_client_files):
            raise ValueError(f"Gemini CLI 配置与其他客户端文件重合，已停止修改：{target}")
    if path.parent.is_symlink():
        raise ValueError(f"Gemini CLI 主目录是符号链接，已停止修改以免影响其他客户端：{path.parent}")
    for key in ("mcpServers", "hooks", "hooksConfig", "skills"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"Gemini CLI {key} 必须是 JSON 对象，请检查 {path}")
    entry = data.get("mcpServers", {}).get("unified-memory")
    if "unified-memory" in data.get("mcpServers", {}) and not isinstance(entry, dict):
        raise ValueError(f"Gemini CLI 同名 MCP 服务必须是 JSON 对象，请检查 {path}")
    if isinstance(entry, dict) and "env" in entry and not isinstance(entry["env"], dict):
        raise ValueError(f"Gemini CLI MCP env 必须是 JSON 对象，请检查 {path}")
    for event in GEMINI_HOOK_EVENTS:
        groups = data.get("hooks", {}).get(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"Gemini CLI hooks.{event} 必须是数组，请检查 {path}")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list) \
                    or any(not isinstance(h, dict) for h in group["hooks"]):
                raise ValueError(f"Gemini CLI hooks.{event} 的 hooks 必须是对象数组，请检查 {path}")
            for hook in group["hooks"]:
                if hook.get("name") in {f"unified-memory-{e}" for e in GEMINI_HOOK_EVENTS} \
                        and not _is_our_gemini_hook(hook):
                    raise ValueError(f"Gemini CLI 已有同名的非托管 hook，请先核对 {path}")
