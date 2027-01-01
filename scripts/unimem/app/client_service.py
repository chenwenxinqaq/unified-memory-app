"""Client configuration snapshots and revision-checked batch operations."""

from itertools import combinations
import os
import time

import activation_policy
import audit_log
import client_components as profiles
import memory_import
from memory_entries import InvalidEntry

from unimem.app import control, session_service, sync_status
from unimem.features.clients.catalog import scan_stray_agent_memories

SCOPE_CONTRACT_VERSION = 1


def can_batch_connect(info):
    return (info.get("detected") and info["state"] == "unmanaged" and not info.get("issues")
            and not info.get("enrolled") and not info.get("blocked"))


def _recent_clients(home):
    try:
        events = audit_log.read_events(since=time.time() - 7 * 86400, home=home)
        tools = audit_log.READ_TOOLS | audit_log.WRITE_TOOLS
        return {e["client"] for e in events
                if e.get("source") == "mcp" and e.get("ok") and e.get("tool") in tools and e.get("client")}
    except (AttributeError, OSError, TypeError, ValueError):
        # Older or damaged logs must not prevent access to connection settings.
        return set()


def _editor(aid, spec, info, projected, paused):
    available = [k for k in info["supported"] if k not in profiles.BASE]
    plans = {",".join(keys): profiles.event_plan(aid, keys, paused)
             for n in range(len(available) + 1) for keys in combinations(available, n)}
    return {
        "plans": plans,
        "defaults": projected,
        "resumeEvents": list(profiles.event_plan(aid, info["selection"])),
        "supported": info["supported"],
        "selection": info["selection"],
        "current": info["observed_events"],
        "enrolled": info["enrolled"],
        "paused": paused,
        "blocked": info.get("blocked", False),
        "events": profiles.EVENTS.get(aid, {}),
        "revision": "" if info.get("blocked") else control.client_revision(aid, spec),
        "paths": {k: str(v["path"]) for k, v in info["components"].items()},
    }


def _pending_count(root, aid):
    if root is None or aid not in memory_import.CLIENTS:
        return 0
    try:
        return len(memory_import.pending(root, aid))
    except (OSError, ValueError):
        return 0


def panel_state(home=None, *, personal_root=None, include_sessions=False, include_recent=False):
    """Collect local state once, without passing library objects or client specs to templates."""
    mode = activation_policy.activation_mode()
    defaults_error = ""
    try:
        defaults = control.client_defaults(home)
    except (ValueError, OSError) as exc:
        defaults_error = f"全局配置读取失败，请检查 client-defaults.json。{exc}"
        defaults = {"selection": [], "revision": ""}
    agents = {}
    selectable = []
    for aid, spec in control.agent_specs(home=home).items():
        info = control.inspect_agent(aid, spec)
        projected = profiles.project(defaults["selection"], info["supported"])
        eligible = can_batch_connect(info)
        if eligible and projected:
            selectable.append(aid)
        agents[aid] = {
            **info,
            "eligible": eligible,
            "pending_count": _pending_count(personal_root, aid),
            "editor": _editor(aid, spec, info, projected, mode == "skill-only"),
        }
    return {
        "agents": agents,
        "selectable": selectable,
        "defaults": defaults,
        "defaults_error": defaults_error,
        "activation_mode": mode,
        "recent": _recent_clients(home) if include_recent else set(),
        # Only receipts in the personal library can clear the import queue.
        "stray": scan_stray_agent_memories(home=home, root=personal_root) if personal_root is not None else [],
        "sessions": session_service.settings(home) if include_sessions else None,
        "trial": bool(os.environ.get("UNIFIED_MEMORY_TRIAL_HOME")),
    }


def _session_view(settings):
    if not settings:
        return None
    if "error" in settings:
        return {"error": str(settings["error"])}
    result = {k: settings[k] for k in (
        "mode", "revision", "sources", "source_labels", "connected", "follow_connected", "can_edit_filters",
        "exact", "allow_mcp", "enabled", "current_environment",
    )}
    result["default"] = bool(settings.get("default"))
    result["exclusions"] = settings.get("exclusions", [])
    result["directories"] = [{k: rule[k] for k in ("project", "sources", "active", "allow_mcp")}
                             for rule in settings["directories"]]
    index = settings.get("index") or {}
    result["index"] = {k: index.get(k, 0) for k in ("projects", "files")}
    return result


def clients_page(key, library, home=None):
    """Only send visible summaries and the plans and revisions used by the editor."""
    personal = key == "primary" and library.role == "personal"
    try:
        state = panel_state(home, personal_root=library.root if personal else None,
                            include_sessions=personal, include_recent=True)
        sync = sync_status.summary(library)
    except OSError:
        return {"failed": True}
    agents = []
    for aid, info in state["agents"].items():
        parts = {key: {k: value[k] for k in ("state", "linked", "total") if k in value}
                 for key, value in info["components"].items()}
        status = info["state"]
        priority = 0 if status in {"drifted", "partial"} else (
            2 if status == "managed" else 1 if info.get("detected") else 3)
        agents.append({
            "id": aid, "name": info["name"], "state": status, "priority": priority,
            "recent": info["name"] in state["recent"], "eligible": info["eligible"],
            "editor": info["editor"], "components": parts, "issues": info["issues"],
            "inbox": personal and aid in memory_import.CLIENTS,
            "automatic": personal and aid in memory_import.AUTOMATIC_CLIENTS,
            "pending": info["pending_count"],
        })
    stray = state["stray"] if personal else []
    return {
        "library": key, "sync": sync, "trial": state["trial"],
        "agents": sorted(agents, key=lambda a: a["priority"]), "selectable": state["selectable"],
        "defaults": dict(state["defaults"], supported=list(profiles.ORDER)),
        "defaults_error": state["defaults_error"], "mode": state["activation_mode"],
        "sessions": _session_view(state["sessions"]), "stray": stray[:20], "stray_count": len(stray),
    }


def selected_agent_targets(chosen, home):
    """Check every submitted ID before changing any configuration. Never expand the selection."""
    if not chosen:
        raise InvalidEntry("请至少选择一个要接入的客户端。")
    specs = control.agent_specs(home=home)
    if not chosen.issubset(specs):
        raise InvalidEntry("客户端列表已变化，请刷新后重新选择。")
    targets = [(aid, spec) for aid, spec in specs.items() if aid in chosen]
    for aid, spec in targets:
        if not can_batch_connect(control.inspect_agent(aid, spec)):
            raise InvalidEntry(f"{spec['name']} 的接入状态已变化，请刷新后重新选择。")
    return targets


def connect_with_defaults(chosen, defaults_revision, revisions, home):
    """Only eligible checked clients receive a snapshot. Never accept client-supplied components."""
    defaults = control.client_defaults(home)
    if defaults_revision != defaults["revision"]:
        raise InvalidEntry("全局配置已变化，请刷新后重新接入。")
    choices = {}
    for aid, spec in selected_agent_targets(chosen, home):
        items = profiles.project(defaults["selection"], profiles.capabilities(aid, spec))
        if not items:
            raise InvalidEntry(f"{spec['name']} 不支持当前全局配置，请单独选择接入项。")
        choices[aid] = {"selection": items, "revision": revisions.get(aid)}
    return configure_clients(choices, home)


def configure_clients(requests, home):
    specs = control.agent_specs(home=home)
    if not isinstance(requests, dict) or not requests or not requests.keys() <= specs.keys():
        raise InvalidEntry("请选择要配置的客户端。")
    for aid, request in requests.items():
        spec = specs[aid]
        if not isinstance(request, dict) or not isinstance(request.get("selection"), list) or not request.get("revision"):
            raise InvalidEntry("请刷新后重新选择接入项。")
        control.check_revision(aid, spec, request["revision"])
        if request["selection"]:
            control.client_plan(aid, spec, request["selection"])
        elif not control.inspect_agent(aid, spec)["enrolled"]:
            raise InvalidEntry("不能断开尚未接入的客户端。")
    applied, failures = [], []
    for aid, request in requests.items():
        spec = specs[aid]
        try:
            if request["selection"]:
                result = control.connect_agent(aid, spec, components=request["selection"], revision=request["revision"])
                if result["state"] != "managed":
                    raise RuntimeError("已保存，配置仍待检查。" + "；".join(result.get("issues", [])))
            else:
                control.disconnect_agent(aid, spec, revision=request["revision"])
            applied.append(spec["name"])
        except (ValueError, RuntimeError, OSError) as exc:
            failures.append(f"{spec['name']} · {exc}")
    if failures:
        done = ("已完成 " + "、".join(applied) + "。") if applied else ""
        raise RuntimeError(done + "；".join(failures))
    return "connected" if any(r["selection"] for r in requests.values()) else "disconnected"
