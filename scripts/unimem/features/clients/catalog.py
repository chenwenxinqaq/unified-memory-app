"""Client locations, detection rules and stable launcher paths. No installer state."""

import os
import sys
from pathlib import Path

import skills_hub
from library_paths import FRAMEWORK_ROOT

from unimem.features.clients.formats import read_json_mcp

SCOPE_CONTRACT_VERSION = 1


def stable_bin_dir(home=None):
    """Stable launcher directory that client configs point at (survives app moves/updates)."""
    home = Path(home).expanduser() if home else Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Unified Memory" / "bin"
    return home / ".local" / "share" / "unified-memory" / "bin"


def shim_path(name, home=None):
    return stable_bin_dir(home) / name


MCP_SERVER = FRAMEWORK_ROOT / "mcp" / "server.py"


def scan_stray_agent_memories(home=None, root=None):
    """Find native Claude memory files that the library at ``root`` has not filed yet.

    The importer decides which files count, so this list and the import queue
    always agree. Without ``root``, every importable file is reported.
    """
    from memory_import import unfiled_sources

    try:
        return unfiled_sources("claude", root=root, home=home)
    except (OSError, ValueError):
        return []


def _claude_desktop_config_path(home, *, use_env=True):
    """Resolve Claude Desktop's claude_desktop_config.json (standard or 3p build)."""
    if use_env:
        override = os.environ.get("CLAUDE_DESKTOP_CONFIG")
        if override:
            return Path(override).expanduser()
    if sys.platform == "darwin":
        support = home / "Library" / "Application Support"
        standard_dir = support / "Claude"
        third_party_dir = support / "Claude-3p"
        standard_cfg = standard_dir / "claude_desktop_config.json"
        third_party_cfg = third_party_dir / "claude_desktop_config.json"
        if third_party_cfg.is_file() and not standard_cfg.is_file():
            return third_party_cfg
        if standard_cfg.is_file() and not third_party_cfg.is_file():
            return standard_cfg
        if standard_cfg.is_file() and third_party_cfg.is_file():
            try:
                if third_party_cfg.stat().st_mtime > standard_cfg.stat().st_mtime:
                    return third_party_cfg
            except OSError:
                pass
            return standard_cfg
        if third_party_dir.is_dir() and not standard_dir.is_dir():
            return third_party_cfg
        if standard_dir.is_dir() and third_party_dir.is_dir():
            try:
                if third_party_dir.stat().st_mtime > standard_dir.stat().st_mtime:
                    return third_party_cfg
            except OSError:
                pass
        return standard_cfg
    xdg_env = os.environ.get("XDG_CONFIG_HOME") if use_env else None
    xdg_config = Path(xdg_env or home / ".config").expanduser()
    return xdg_config / "Claude" / "claude_desktop_config.json"


def _agent_mcp_path(agent_id, spec, restore):
    """Keep Claude Desktop bound to the connected config path unless overridden via env."""
    if agent_id == "claude-desktop" and not spec.get("mcp_path_override"):
        saved = restore.get("mcp_path")
        if saved:
            return Path(saved)
    return spec["mcp_path"]


def gemini_instructions_path(settings_path, data=None):
    """Honor Gemini's context.fileName without changing it or accepting traversal."""
    data = read_json_mcp(settings_path) if data is None else data
    context = data.get("context", {})
    if not isinstance(context, dict):
        raise ValueError(f"Gemini CLI context 必须是 JSON 对象，请检查 {settings_path}")
    names = context.get("fileName", "GEMINI.md")
    names = [names] if isinstance(names, str) else names
    if not isinstance(names, list) or not names:
        raise ValueError(f"Gemini CLI context.fileName 需要至少一个安全文件名，请检查 {settings_path}")
    for name in names:
        if not isinstance(name, str) or not name or name in {".", ".."} \
                or "/" in name or "\\" in name or "\0" in name:
            raise ValueError(f"Gemini CLI context.fileName 必须是相对文件名，不能包含路径，请检查 {settings_path}")
    path = settings_path.parent / ("GEMINI.md" if "GEMINI.md" in names else names[0])
    if path.name.casefold() == "settings.json" or path.resolve() == settings_path.resolve() \
            or (path.is_file() and settings_path.is_file() and path.samefile(settings_path)):
        raise ValueError(f"Gemini CLI 指令文件不能与 settings.json 重合，请检查 {settings_path}")
    return path


def agent_specs(home=None):
    """Return per-agent paths and detection rules."""
    use_env = home is None
    skill_dirs = {cid: skills_hub.client_skill_dirs(cid, home=home)[0]
                  for cid in ("codex", "claude", "gemini", "cursor", "antigravity", "deepseek")}
    home = Path(home).expanduser() if home else Path.home()
    dsh_home = skill_dirs["deepseek"].parent
    gemini_settings = home / ".gemini" / "settings.json"
    try:
        gemini_instructions = gemini_instructions_path(gemini_settings)
    except (ValueError, OSError):
        # Listing clients must remain available to repair a malformed config.
        gemini_instructions = home / ".gemini" / "GEMINI.md"
    claude_desktop_mcp = _claude_desktop_config_path(home, use_env=use_env)
    claude_desktop_detect = [claude_desktop_mcp.parent]
    if sys.platform == "darwin":
        claude_desktop_detect.extend([
            home / "Library" / "Application Support" / "Claude",
            home / "Library" / "Application Support" / "Claude-3p",
            home / "Applications" / "Claude.app",
            Path("/Applications/Claude.app"),
        ])
    return {
        "claude": {
            "name": "Claude Code",
            "mode": "files",
            "detect_paths": [home / ".claude", home / ".local" / "bin" / "claude"],
            "instructions": home / ".claude" / "CLAUDE.md",
            "mcp_type": "json",
            "mcp_path": home / ".claude.json",
            "mcp_key": "unified-memory",
            "skills_dir": skill_dirs["claude"],
            "hooks_path": home / ".claude" / "settings.json",
            "hooks_style": "nested",
        },
        "claude-desktop": {
            "name": "Claude Desktop",
            "mode": "files",
            "detect_paths": claude_desktop_detect,
            "mcp_type": "json",
            "mcp_path": claude_desktop_mcp,
            "mcp_path_override": bool(use_env and os.environ.get("CLAUDE_DESKTOP_CONFIG")),
            "mcp_env": {"UNIFIED_MEMORY_CLIENT": "Claude Desktop"},
            "mcp_key": "unified-memory",
        },
        "codex": {
            "name": "Codex",
            "mode": "files",
            "detect_paths": [home / ".codex", home / ".local" / "bin" / "codex"],
            "instructions": home / ".codex" / "AGENTS.md",
            "mcp_type": "toml",
            "mcp_path": home / ".codex" / "config.toml",
            "mcp_key": "unified_memory",
            "skills_dir": skill_dirs["codex"],
            "hooks_path": home / ".codex" / "hooks.json",
            "hooks_style": "nested",
        },
        "cursor": {
            "name": "Cursor",
            "mode": "files",
            "detect_paths": [home / ".cursor", home / ".local" / "bin" / "cursor-agent"],
            "mcp_type": "json",
            "mcp_path": home / ".cursor" / "mcp.json",
            "mcp_key": "unified_memory",
            "skills_dir": skill_dirs["cursor"],
            "hooks_path": home / ".cursor" / "hooks.json",
            "hooks_style": "cursor",
        },
        "workbuddy": {
            "name": "WorkBuddy",
            "mode": "files",
            "detect_paths": [home / ".workbuddy", home / "Applications/WorkBuddy.app", Path("/Applications/WorkBuddy.app")],
            "mcp_type": "json",
            "mcp_path": home / ".workbuddy" / "mcp.json",
            "mcp_env": {"UNIFIED_MEMORY_CLIENT": "WorkBuddy"},
            "mcp_key": "unified_memory",
        },
        "gemini": {
            "name": "Gemini CLI",
            "mode": "gemini",
            # Antigravity alone creates ~/.gemini; that is not a CLI install.
            "detect_paths": [
                gemini_settings, gemini_instructions, home / ".gemini" / "skills",
                home / ".local" / "bin" / "gemini",
            ],
            "instructions": gemini_instructions,
            "mcp_type": "json",
            "mcp_path": gemini_settings,
            "mcp_env": {"UNIFIED_MEMORY_CLIENT": "Gemini CLI"},
            "mcp_key": "unified-memory",
            "skills_dir": skill_dirs["gemini"],
            "hooks_path": gemini_settings,
            "hooks_style": "nested",
        },
        "antigravity": {
            "name": "Antigravity",
            "mode": "agy_plugin",
            "detect_paths": [home / ".gemini" / "antigravity", home / ".gemini" / "config"],
            "plugin_dir": home / ".gemini" / "config" / "plugins" / "unified-memory",
            "skills_dir": skill_dirs["antigravity"],
            "legacy_gemini_md": home / ".gemini" / "GEMINI.md",
            "mcp_path": home / ".gemini" / "config" / "mcp_config.json",
            "legacy_skill_link": home / ".gemini" / "config" / "skills" / "unified-memory",
        },
        "deepseek": {
            "name": "DeepSeek Harness",
            "mode": "dsh_patch",
            "detect_paths": [dsh_home],
            "mcp_path": dsh_home / "cordis.patch.yml",
            "instructions": dsh_home / "AGENTS.md",
            "skills_dir": skill_dirs["deepseek"],
        },
    }
