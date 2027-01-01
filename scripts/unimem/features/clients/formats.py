"""Read client JSON, TOML, DeepSeek patches and managed instruction blocks."""

import json
import re

SCOPE_CONTRACT_VERSION = 1


AGY_MCP_KEY = "unified-memory"


MD_START = "<!-- unified-memory:managed:start -->"
MD_END = "<!-- unified-memory:managed:end -->"
GEMINI_MD_OWNER = "<!-- unified-memory:client:gemini -->"
TOML_START = "# BEGIN unified-memory managed"
TOML_END = "# END unified-memory managed"
TOML_SECTION_HEADER = "[mcp_servers.unified_memory]"


def _read_json_object(path, label, *, allow_empty=True):
    """Read a JSON object from *path*, treating empty/whitespace-only files as {} when allowed."""
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label}编码无效，请检查 {path}") from exc
    stripped = raw.lstrip("\ufeff").strip()
    if not stripped:
        if allow_empty:
            return {}
        raise ValueError(f"{label}为空，请检查 {path}")
    try:
        data = json.loads(stripped)
    except ValueError as exc:
        raise ValueError(f"{label}格式无效，请检查 {path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label}必须是 JSON 对象，请检查 {path}")
    return data


def extract_block(text, start_marker, end_marker):
    """Extract (before, block, after) if both markers exist in order."""
    s_idx = text.find(start_marker)
    if s_idx == -1:
        return None
    e_idx = text.find(end_marker, s_idx)
    if e_idx == -1:
        return None
    e_end = e_idx + len(end_marker)
    return text[:s_idx], text[s_idx:e_end], text[e_end:]


def strip_block(before, after):
    """Join remaining text cleanly after removing a managed block."""
    combined = before.rstrip("\n")
    tail = after.lstrip("\n")
    if combined and tail:
        return combined + "\n\n" + tail.rstrip("\n") + "\n"
    if combined:
        return combined + "\n"
    if tail:
        return tail.rstrip("\n") + "\n"
    return ""


def extract_managed_md(text, path):
    """Return (before, block, after) for exactly one ordered managed Markdown block.

    Unbalanced markers (an orphan start or end left behind by an editor or an
    interrupted write) would otherwise make the block span user text, so refuse.
    """
    starts, ends = text.count(MD_START), text.count(MD_END)
    if starts == 0 and ends == 0:
        return None
    if starts == 1 and ends == 1 and text.find(MD_START) < text.find(MD_END):
        return extract_block(text, MD_START, MD_END)
    raise RuntimeError(
        f"{path} 里的 Unified Memory 受管标记不成对（开始 {starts} 个，结束 {ends} 个）。"
        "请手工删掉多余的标记后重试，以免误删你的内容。"
    )


_TOML_KEY = r"""(?:unified_memory|"unified_memory"|'unified_memory')"""
TOML_OUR_TABLE_RE = re.compile(rf"^\s*\[\s*mcp_servers\s*\.\s*{_TOML_KEY}\s*(\.[^\]]*)?\]\s*(?:#.*)?$")
TOML_MCP_PARENT_RE = re.compile(r"^\s*\[\s*mcp_servers\s*\]\s*(?:#.*)?$")
TOML_TOP_DOTTED_RE = re.compile(rf"^\s*mcp_servers\s*\.\s*{_TOML_KEY}\s*[.=]")
TOML_PARENT_KEY_RE = re.compile(rf"^\s*{_TOML_KEY}\s*[.=]")
TOML_ASSIGN_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=")
TOML_ENV_VARS_RE = re.compile(r"""^\s*(?:env_vars|"env_vars"|'env_vars')\s*=""", re.MULTILINE)
LEGACY_CODEX_ENV_VARS = {
    'env_vars = ["UNIFIED_MEMORY_ROOT"]',
    'env_vars = ["UNIFIED_MEMORY_ROOT", "UNIFIED_MEMORY_ENV_ID", "UNIFIED_MEMORY_STATE_DIR", "XDG_STATE_HOME"]',
}
CODEX_ENV_VARS = ("UNIFIED_MEMORY_ROOT", "UNIFIED_MEMORY_ENV_ID", "UNIFIED_MEMORY_STATE_DIR", "XDG_STATE_HOME",
                  "UNIFIED_MEMORY_CONFIG_DIR", "XDG_CONFIG_HOME")


def codex_env_configured(main_text):
    """Upgrade the old generated allowlist on reconnect, preserving custom allowlists."""
    return bool(TOML_ENV_VARS_RE.search(main_text)) and LEGACY_CODEX_ENV_VARS.isdisjoint(main_text.splitlines())


def codex_missing_env_vars(main_text):
    """Warn about missing overrides without replacing a user's custom TOML allowlist."""
    try:
        import tomllib
        allowed = tomllib.loads(main_text)["mcp_servers"]["unified_memory"]["env_vars"]
    except (ImportError, ValueError, KeyError, TypeError):
        match = TOML_ENV_VARS_RE.search(main_text)
        allowed = re.findall(r"""["']([A-Za-z0-9_]+)["']""", main_text[match.end():].split("]", 1)[0]) if match else []
    return [name for name in CODEX_ENV_VARS if name not in allowed] if isinstance(allowed, list) else list(CODEX_ENV_VARS)


def without_toml_markers(text):
    """Drop legacy wrapper comments; they are cosmetic and unstable under Codex rewrites."""
    lines = text.splitlines(keepends=True)
    kept = [line for line in lines if line.strip() not in (TOML_START, TOML_END)]
    return "".join(kept)


def locate_toml_mcp(text, path="config.toml"):
    """Find our own [mcp_servers.unified_memory] table and its subtables by line range.

    Only these tables belong to Unified Memory. Anything else, including tables
    Codex inserts next to ours, is left alone.
    """
    lines = text.splitlines(keepends=True)
    main, subs = None, []
    current, kind = None, "top"

    def close(idx):
        start, _ = current
        end = idx
        while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
        return start, end

    for idx, raw in enumerate(lines):
        if raw.lstrip().startswith("["):
            if current is not None:
                rng = close(idx)
                if current[1] == "main":
                    main = rng
                else:
                    subs.append(rng)
                current = None
            m = TOML_OUR_TABLE_RE.match(raw)
            if m:
                kind = "sub" if m.group(1) else "main"
                if kind == "main" and main is not None:
                    raise RuntimeError(f"{path} 里有多个 {TOML_SECTION_HEADER} 表，请先手工合并成一个再重试。")
                current = (idx, kind)
            elif TOML_MCP_PARENT_RE.match(raw):
                kind = "parent"
            else:
                kind = "other"
            continue
        if (kind == "top" and TOML_TOP_DOTTED_RE.match(raw)) or (kind == "parent" and TOML_PARENT_KEY_RE.match(raw)):
            raise RuntimeError(
                f"{path} 用行内表或点号键写了 unified_memory，Unified Memory 不会改写这种写法。"
                f"请改成独立的 {TOML_SECTION_HEADER} 表或删掉它后重试。"
            )
    if current is not None:
        rng = close(len(lines))
        if current[1] == "main":
            main = rng
        else:
            subs.append(rng)
    if main is None and not subs:
        return None
    return {"lines": lines, "main": main, "subs": subs}


def toml_range_text(loc, rng):
    return "".join(line if line.endswith("\n") else line + "\n" for line in loc["lines"][rng[0]:rng[1]])


def remove_toml_ranges(loc, ranges):
    """Remove line ranges, joining the remaining text the same way strip_block does."""
    text = "".join(loc["lines"])
    lines = loc["lines"]
    for start, end in sorted(ranges, reverse=True):
        before = "".join(lines[:start])
        after = "".join(lines[end:])
        text = strip_block(before, after)
        lines = text.splitlines(keepends=True)
    return text


def replace_toml_main(loc, new_main):
    """Replace only our main table, keeping its unknown keys and every other table."""
    start, end = loc["main"]
    lines = loc["lines"]
    before = "".join(lines[:start])
    after = "".join(lines[end:])
    if before and not before.endswith("\n"):
        before += "\n"
    tail = after if not after or after.startswith("\n") else "\n" + after
    return before + new_main.rstrip("\n") + "\n" + tail


def validate_toml_change(old_text, new_text, path):
    """Refuse to write a config Codex could no longer parse (when tomllib is available)."""
    try:
        import tomllib
    except ImportError:
        return
    try:
        tomllib.loads(old_text)
    except tomllib.TOMLDecodeError:
        return
    try:
        tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as exc:
        raise RuntimeError(f"改写后 {path} 将无法解析（{exc}），已停止修改。") from exc


def parse_toml_mcp_section(section_text):
    """Parse command and args from a simple [mcp_servers.unified_memory] TOML section."""
    try:
        import tomllib
        section = tomllib.loads(section_text)["mcp_servers"]["unified_memory"]
        return section.get("command"), section.get("args")
    except ImportError:
        pass
    except (ValueError, KeyError, TypeError):
        pass
    cmd = None
    args = None
    for raw in section_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("["):
            continue
        key, sep, val = line.partition("=")
        if not sep:
            continue
        k = key.strip()
        v = val.strip()
        try:
            parsed_val = json.loads(v)
        except json.JSONDecodeError:
            parsed_val = v.strip("'\"")
        if k == "command":
            cmd = parsed_val
        elif k == "args":
            args = parsed_val
    return cmd, args


def restore_legacy_codex_memories(toml_text, restore):
    """Undo the exact setting older versions wrote, if it is still in place."""
    previous = restore.get("previous_codex_features_memories")
    if previous not in {"true", "absent"}:
        return toml_text
    lines = toml_text.splitlines(keepends=True)
    in_features = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("["):
            in_features = line.split("#", 1)[0].strip() == "[features]"
        elif in_features and line.rstrip("\r\n") == "memories = false":
            if previous == "true":
                lines[index] = line.replace("false", "true")
            else:
                del lines[index]
            return "".join(lines)
    return toml_text


DSH_START = "# unified-memory:managed:start"
DSH_END = "# unified-memory:managed:end"
DSH_EMPTY = "# unified-memory:original-empty-sequence "
DSH_BLOCK = re.compile(
    rf"^(?P<indent> *){DSH_START}\r?\n(?:.*\n)*?^(?P=indent){DSH_END}(?:\r?\n|$)", re.MULTILINE
)
DSH_OTHER_SERVER = re.compile(r"\b(?:id|serverName)['\"]?\s*:\s*['\"]?(?:umem-unified-memory|unified_memory)(?=['\"\s,#}\]]|$)")


def read_dsh_patch(path):
    # Preserve the BOM and newline style when editing just our block.
    raw = path.read_bytes().decode("utf-8") if path.exists() else ""
    bom = "\ufeff" if raw.startswith("\ufeff") else ""
    text = raw[len(bom):]
    block = DSH_BLOCK.search(text)
    if text.count(DSH_START) != int(block is not None) or text.count(DSH_END) != int(block is not None):
        raise ValueError(f"DeepSeek Harness 的 Unified Memory 配置块不完整，请核对 {path}")
    empty_sequence = ""
    if block:
        second_line = block[0].splitlines()[1].lstrip()
        if second_line.startswith(DSH_EMPTY):
            try:
                empty_sequence = json.loads(second_line[len(DSH_EMPTY):])
            except ValueError as exc:
                raise ValueError(f"DeepSeek Harness 的空配置记录格式无效，请核对 {path}") from exc
            if not isinstance(empty_sequence, str) or not re.fullmatch(r" *\[ *\](?:[ \t]+#[^\r\n]*|[ \t]*)(?:\r?\n)?", empty_sequence):
                raise ValueError(f"DeepSeek Harness 的空配置记录格式无效，请核对 {path}")
    return bom, text, block, empty_sequence


def dsh_patch_root(text):
    """Locate the top-level row without interpreting Cordis tags or reformatting YAML."""
    offset = 0
    header_end = 0
    for line in text.splitlines(keepends=True):
        clean = line.strip()
        if re.fullmatch(r"---(?:\s+#.*)?", clean):
            header_end = offset + len(line)
        elif clean and not clean.startswith(("#", "%")):
            return offset, line
        offset += len(line)
    return header_end, ""


def read_json_mcp(path):
    if not path.exists():
        return {}
    data = _read_json_object(path, "MCP 配置")
    servers = data.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        raise ValueError(f"MCP 配置及 mcpServers 必须是 JSON 对象，请检查 {path}")
    return data
