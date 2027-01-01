"""Resolve enrolled transcript providers from local records and live MCP configuration."""

import json
import re
from pathlib import Path

from library_paths import global_state_dir

from unimem.features.clients.catalog import MCP_SERVER, agent_specs, shim_path
from unimem.features.clients.formats import (
    AGY_MCP_KEY, locate_toml_mcp, parse_toml_mcp_section, read_dsh_patch, read_json_mcp,
    toml_range_text, without_toml_markers,
)

SCOPE_CONTRACT_VERSION = 1


def session_mcp_connected(spec, home=None):
    """Check just the local MCP launch target, independent of hook or skill template drift."""
    path = spec["mcp_path"]
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return False
    if spec["mode"] == "dsh_patch":
        _, _, block, _ = read_dsh_patch(path)
        if not block or not re.search(r"(?m)^[ \t]+serverName:[ \t]+unified_memory[ \t]*\r?$", block[0]):
            return False
        if re.search(r"(?m)^[ \t]+(?:enabled:[ \t]*false|disabled:[ \t]*true)\b", block[0]):
            return False
        # The managed block emits command and args as JSON scalars/arrays.
        fields = re.findall(r"(?m)^[ \t]+(command|args):[ \t]*(.+)$", block[0])
        if [k for k, _ in fields] != ["command", "args"]:
            return False
        command, args = (json.loads(value) for _, value in fields)
    elif spec.get("mcp_type") == "toml":
        if not path.is_file():
            return False
        loc = locate_toml_mcp(without_toml_markers(path.read_text(encoding="utf-8")), path)
        if not loc or not loc["main"]:
            return False
        table = toml_range_text(loc, loc["main"])
        if re.search(r"""(?m)^[ \t]*["']?enabled["']?[ \t]*=[ \t]*false\b""", table):
            return False
        command, args = parse_toml_mcp_section(table)
    else:
        key = spec.get("mcp_key", AGY_MCP_KEY)
        servers = read_json_mcp(path).get("mcpServers") or {}
        if spec["mode"] == "agy_plugin" and key not in servers:
            plugin = spec["plugin_dir"]
            legacy = plugin / "mcp_config.json"
            if plugin.parent.is_symlink() or plugin.is_symlink() or legacy.is_symlink() or not legacy.is_file():
                return False
            servers = read_json_mcp(legacy).get("mcpServers") or {}
        entry = servers.get(key)
        if not isinstance(entry, dict) or entry.get("disabled") or entry.get("enabled") is False:
            return False
        command, args = entry.get("command"), entry.get("args", [])
    return matches_mcp_launcher(command, args, home)


def matches_mcp_launcher(command, args, home=None):
    """Recognize the stable launcher or an exact legacy Python invocation."""
    if not isinstance(command, str) or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return False
    if command == str(shim_path("umem-mcp", home)):
        return True
    # Legacy direct invocation. Never match a foreign command just because
    # an argument contains the server path as a substring.
    if not re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", Path(command).name):
        return False
    script = args[1:] if args[:1] == ["-B"] else args
    return script[:1] == [str(MCP_SERVER)]


def connected_sources(sources, home=None):
    """Use only machine-local MCP enrollments, never the existence of client logs."""
    folder = global_state_dir(home) / "restore"
    connected = []
    specs = None
    for name in sources:
        path = folder / f"{name}.json"
        try:
            if path.is_symlink() or not path.is_file():
                continue
            record = json.loads(path.read_bytes())
            if not isinstance(record, dict) or not record:
                continue
            selected = record.get("selection")
            if "selection" in record and (not isinstance(selected, list) or "mcp" not in selected):
                continue
            # Some old records predate selection, and even a recent record can
            # outlive the actual client configuration. Check both on every use.
            if specs is None:
                specs = agent_specs(home)
            if session_mcp_connected(specs[name], home):
                connected.append(name)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            continue
    return tuple(connected)
