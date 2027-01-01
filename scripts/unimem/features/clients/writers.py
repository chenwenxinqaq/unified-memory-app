"""Build and update managed configuration blocks without discarding user settings."""

import json
import re

from unimem.features.clients.catalog import MCP_SERVER, shim_path
from unimem.features.clients.formats import (
    CODEX_ENV_VARS, DSH_EMPTY, DSH_END, DSH_OTHER_SERVER, DSH_START, LEGACY_CODEX_ENV_VARS,
    TOML_ASSIGN_KEY_RE, TOML_END, TOML_SECTION_HEADER, TOML_START, codex_env_configured,
    dsh_patch_root, extract_managed_md, read_dsh_patch, strip_block,
)
from unimem.features.clients.state import (
    atomic_write, desired_agent_instructions, desired_mcp_args, save_restore, sha256_text,
)

SCOPE_CONTRACT_VERSION = 1


def updated_toml_main(main_text, command, args):
    """Rewrite command/args in our table while keeping other keys (env, timeouts...)."""
    body = main_text.splitlines()[1:]
    extra = []
    for line in body:
        key = TOML_ASSIGN_KEY_RE.match(line)
        if line in LEGACY_CODEX_ENV_VARS or line.strip() in (TOML_START, TOML_END):
            continue
        if key and key.group(1) in ("command", "args"):
            continue
        extra.append(line)
    while extra and not extra[-1].strip():
        extra.pop()
    head = desired_toml_block(command, args, configure_env=not codex_env_configured(main_text))
    return head + ("\n" + "\n".join(extra) if extra else "")


def edit_dsh_patch(path, connect, force=False, created=False):
    bom, text, block, empty_sequence = read_dsh_patch(path)
    newline = "\r\n" if "\r\n" in text else "\n"
    if block:
        before, after = text[:block.start()], text[block.end():]
        desired = dsh_mcp_block(block["indent"], newline, empty_sequence)
        if not connect and block[0] != desired and not force:
            raise RuntimeError(f"DeepSeek Harness 的托管配置已被编辑，请核对 {path}")
        if connect:
            updated = before + desired + after
        else:
            _, remaining = dsh_patch_root(before + after)
            restored = empty_sequence if not remaining or remaining.strip() == "..." else ""
            if empty_sequence and not restored and "#" in empty_sequence:
                restored = "#" + empty_sequence.split("#", 1)[1].rstrip("\r\n") + newline
            updated = before + restored + after
    elif connect:
        if DSH_OTHER_SERVER.search(text):
            raise RuntimeError(f"DeepSeek Harness 已有同名服务，请先核对 {path}")
        offset, line = dsh_patch_root(text)
        indent = " " * (len(line) - len(line.lstrip(" ")))
        if re.fullmatch(r"\[ *\](?:[ \t]+#.*|[ \t]*)", line.strip()):
            empty_sequence = line
        elif line and not re.match(r"^ *(?:-(?:[ \t]|\r?\n|$)|\.\.\.(?:\s|$))", line):
            raise ValueError(f"DeepSeek Harness 配置需要块状 YAML 列表，请核对 {path}")
        if offset and text[offset - 1] != "\n":
            raise ValueError(f"请在 DeepSeek Harness 配置的文档起始行后换行，再重试接入。{path}")
        updated = text[:offset] + dsh_mcp_block(indent, newline, empty_sequence) + text[offset + len(empty_sequence):]
    else:
        return False

    if updated == text:
        return False
    if not updated and not bom and created:
        path.unlink()
    else:
        atomic_write(path.resolve(), bom + updated)
    return True


def inspect_dsh_patch(path):
    _, text, block, empty_sequence = read_dsh_patch(path)
    if block:
        expected = dsh_mcp_block(block["indent"], "\r\n" if "\r\n" in text else "\n", empty_sequence)
        return "managed" if block[0] == expected else "drifted"
    return "unmanaged"


def is_our_mcp_entry(command, args):
    """True for current launcher entries and legacy direct python+server.py entries."""
    return command == str(shim_path("umem-mcp")) or str(MCP_SERVER) in " ".join(args or [])


def desired_json_mcp(spec):
    """Build expected mcpServers entry for JSON-configured agents."""
    py_cmd, args = desired_mcp_args()
    entry = {"command": py_cmd, "args": args}
    if spec["mcp_path"].name == ".claude.json":
        entry = {"type": "stdio", **entry, "env": {}}
    elif "mcp_env" in spec:
        entry["env"] = spec["mcp_env"]
    return entry


def desired_toml_block(command=None, args=None, *, configure_env=True):
    """Build Codex's [mcp_servers.unified_memory] table.

    No wrapper comments: Codex inserts its own tables before a trailing comment
    and may drop the leading one, so comment markers cannot delimit ownership.
    """
    if command is None:
        command, args = desired_mcp_args()
    args_json = json.dumps(args, ensure_ascii=False)
    lines = [TOML_SECTION_HEADER, f"command = {json.dumps(command)}", f"args = {args_json}"]
    if configure_env:
        lines.append("env_vars = " + json.dumps(CODEX_ENV_VARS))
    return "\n".join(lines)


def prepare_dsh_instructions(spec, restore, *, connect, force=False):
    """Validate before editing the MCP patch. Keep user bytes outside our block intact."""
    path = spec["instructions"]
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError(f"DeepSeek Harness 指令须为普通文件：{path}")
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    parsed = extract_managed_md(old, path)
    desired = desired_agent_instructions("deepseek")
    if parsed and not force and parsed[1] != desired and sha256_text(parsed[1]) != restore.get("instructions_block_hash"):
        raise RuntimeError(f"DeepSeek Harness 的托管指令已被编辑，请核对 {path}")
    if connect:
        if not parsed:
            restore["instructions_existed"] = path.exists()
            restore["instructions_separator"] = "" if not old or old.endswith("\n") else "\n"
            new = old + restore["instructions_separator"] + desired + "\n"
        else:
            new = parsed[0] + desired + parsed[2]
        restore["instructions_block_hash"] = sha256_text(desired)
    elif parsed:
        before, _, after = parsed
        if restore.get("instructions_separator") == "\n" and before.endswith("\n"):
            before = before[:-1]
        new = before + after.removeprefix("\n")
        if not new and not restore.get("instructions_existed", True):
            return path, None
    else:
        return None
    return (path, new) if old != new else None


def configure_dsh(spec, restore, changes, *, connect, force=False):
    update = None
    if "instructions" in restore.get("selection", ["instructions"]) or restore.get("instructions_block_hash"):
        enable = connect and "instructions" in restore.get("selection", ["instructions"])
        update = prepare_dsh_instructions(spec, restore, connect=enable, force=force)
        if not enable:
            restore.pop("instructions_block_hash", None)
    path = spec["mcp_path"]
    if connect:
        restore.setdefault("dsh_patch_created", not path.exists() and not path.is_symlink())
        save_restore("deepseek", restore)
    if edit_dsh_patch(path, connect=connect, force=force, created=restore.get("dsh_patch_created", False)):
        changes.append(f"updated DeepSeek Harness MCP in {path}")
    if update:
        instructions, text = update
        if text is None:
            instructions.unlink()
        else:
            atomic_write(instructions, text)
        changes.append(f"updated DeepSeek Harness instructions in {instructions}")


def remove_instruction_text(parsed, restore, current, *, gemini=False):
    if gemini:
        if sha256_text(current) == restore.get("gemini_instructions_hash"):
            return restore.get("gemini_original_instructions")
        before, _, after = parsed
        separator = restore.get("gemini_instruction_separator", "")
        if separator and before.endswith(separator):
            before = before[:-len(separator)]
        return (before + after.removeprefix("\n")) or ("" if restore.get("gemini_original_instructions") is not None else None)
    cleaned = strip_block(parsed[0], parsed[2])
    backup = restore.get("instructions_backup")
    if backup is not None and cleaned.rstrip("\n") == backup.rstrip("\n"):
        return backup
    return cleaned if cleaned or restore.get("instructions_existed", True) else None


def dsh_mcp_block(indent, newline, empty_sequence=""):
    command, args = desired_mcp_args()
    lines = [DSH_START]
    if empty_sequence:
        lines.append(DSH_EMPTY + json.dumps(empty_sequence, ensure_ascii=False))
    lines.extend([
        "- insert:",
        "    - id: umem-unified-memory",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        "        serverName: unified_memory",
        "        transport: stdio",
        f"        command: {json.dumps(command, ensure_ascii=False)}",
        f"        args: {json.dumps(args, ensure_ascii=False)}",
        "        env:",
        "          UNIFIED_MEMORY_CLIENT: DeepSeek Harness",
        DSH_END,
    ])
    return "".join(indent + line + newline for line in lines)
