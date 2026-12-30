"""Client-local integration choices. Names in this module are also CLI/API values."""

BASE = ("mcp", "instructions", "skill")
DEFAULT_SELECTION = BASE + ("start", "stop", "quiet")
HOOKS = ("start", "prompt", "checkpoint", "stop")
ORDER = BASE + HOOKS + ("quiet",)
EVENTS = {
    "cursor": dict(start="sessionStart", prompt="beforeSubmitPrompt", stop="stop"),
    "gemini": dict(zip(HOOKS, ("SessionStart", "BeforeAgent", "AfterTool", "AfterAgent"))),
    "antigravity": dict(start="PreInvocation", prompt="PreInvocation", stop="Stop"),
}
for _client in ("claude", "codex"):
    EVENTS[_client] = dict(zip(HOOKS, ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop")))


def capabilities(aid, spec):
    supported = ["mcp"]
    if "instructions" in spec or aid == "antigravity":
        supported.append("instructions")
    if "skills_dir" in spec:
        supported.append("skill")
    return supported + list(EVENTS.get(aid, {})) + (["quiet"] if aid == "antigravity" else [])


def selection(aid, spec, requested):
    return _validated(capabilities(aid, spec), spec["name"], requested)


def saved_selection(items):
    """Older profiles could request quiet recall without a review hook."""
    if isinstance(items, list) and "quiet" in items and "start" in items and "stop" not in items:
        return [item for item in items if item != "quiet"]
    return items


def defaults(requested):
    if not isinstance(requested, list) or not all(isinstance(k, str) for k in requested):
        raise ValueError("请选择全局接入项。")
    return _validated(ORDER, "全局配置", requested)


def project(defaults, supported):
    """Resolve a one-time selection, never add a component that was not requested."""
    return [item for item in supported if item in defaults]


def _validated(supported, name, requested):
    if requested == "standard":
        return [item for item in BASE if item in supported]
    if requested == "full":
        return [k for k in supported if k != "quiet"]
    if isinstance(requested, str):
        requested = requested.split(",")
    if not isinstance(requested, (list, tuple)) or not requested or any(
            item not in supported for item in requested):
        raise ValueError(f"{name} 接入项无效。可选项为 {', '.join(supported)}")
    if "quiet" in requested and "stop" not in requested:
        raise ValueError("请先开启回合复盘，再启用 AGY 静默复盘。")
    if "mcp" not in requested and set(requested) != {"skill"}:
        raise ValueError("指令规则与自动 Hook 需要 MCP 服务。可选择仅同步独立技能。")
    return [item for item in supported if item in requested]


def event_plan(aid, selected, paused=False):
    """Return native event -> behavior. 'track' never injects a hint or checkpoint."""
    if paused:
        return {}
    mapping = EVENTS.get(aid, {})
    if aid == "antigravity":
        # Multiple independent actions share the same native event.
        quiet = "stop" in selected and "quiet" in selected
        before = [k for k in ("start", "prompt") if k in selected]
        plan = {}
        if "stop" in selected:
            plan.update(Stop="quiet-stop" if quiet else "stop", PreToolUse="guard")
            if quiet:
                before.append("review")
        if before:
            plan["PreInvocation"] = ("quiet-" if quiet else "") + "+".join(before)
        return plan
    plan = {event: key for key, event in mapping.items() if key in selected}
    if "stop" in selected:
        for key in ("prompt", "checkpoint"):
            if key in mapping:
                plan.setdefault(mapping[key], "track")
    return plan
