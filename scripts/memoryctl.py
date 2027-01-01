#!/usr/bin/env python3
"""Unified memory & skills control CLI."""

import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time


from library_paths import (
    ALL_LAYERS,
    config_base_dir,
    config_signature,
    DEFAULT_SHARED_LAYERS,
    FRAMEWORK_ROOT,
    SCOPE_RUNTIME_FILES,
    SCOPE_RUNTIME_MARKER,
    data_root,
    global_state_dir,
    library_unavailable_reason,
    library_descriptions,
    normalize_description,
    load_mounts_config,
    library_seed_files,
    lock_file,
    normalize_layers,
    resolve_libraries,
    unlock_file,
    update_mounts_config,
    validate_library_path,
    validate_mount_id,
    verify_scope_runtime,
)
import activation_policy
import client_components as profiles
import agent_quota
import audit_log
import isolated_reader
import async_sync
import entry_fields
import environment_scope
from entry_metadata import INDEX_LAYER_RE, INDEX_LINK_RE
import skills_hub
import sync_git
import vault

SCOPE_CONTRACT_VERSION = 1


def resolve_python_cmd():
    executable = Path(sys.executable)
    resources = executable.parent.parent.parent
    wrapper = resources / "umem-python"
    if resources.name == "Resources" and wrapper.is_file() and executable.parent.parent.name == "python":
        return str(wrapper)
    return sys.executable


SHIM_TARGETS = {
    "umem-mcp": "mcp/server.py",
    "umem-hook": "scripts/cursor_hook.py",
    "umem": "scripts/memoryctl.py",
}


def stable_bin_dir(home=None):
    """Stable launcher directory that client configs point at (survives app moves/updates)."""
    home = Path(home) if home else Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Unified Memory" / "bin"
    return home / ".local" / "share" / "unified-memory" / "bin"


def shim_path(name, home=None):
    return stable_bin_dir(home) / name


def render_shim(rel_script):
    """Return a POSIX launcher that runs `rel_script` with the current runtime.

    If the recorded runtime vanished (app moved or replaced), fall back to the app bundles in the
    usual install locations so configured clients keep working until the app regenerates the shim.
    """
    py, framework = shlex.quote(resolve_python_cmd()), shlex.quote(str(FRAMEWORK_ROOT))
    components = " ".join(f'"$2/{name}"' for name in SCOPE_RUNTIME_FILES)
    root_override = ""
    if rel_script in (SHIM_TARGETS["umem-mcp"], SHIM_TARGETS["umem-hook"]):
        root_override = """# A runtime override takes precedence over the path saved when connecting a client.
if [ -n "${UNIFIED_MEMORY_ROOT:-}" ]; then
  set -- "$@" "--memory-root=$UNIFIED_MEMORY_ROOT"
fi
"""
    return f"""#!/bin/sh
# Managed by Unified Memory; regenerated whenever the app or memoryctl runs. Do not edit.
PY={py}
FW={framework}
runtime_ready() {{
  [ -x "$1" ] && [ -f "$2/scripts/runtime_scope.json" ] || return 1
  LC_ALL=C command -p awk '
    {{ sub(/\\r$/, "") }}
    $0 == "{SCOPE_RUNTIME_MARKER}" {{ found[FILENAME] = 1 }}
    END {{ for (i=1; i<ARGC; i++) if (!(ARGV[i] in found)) exit 1 }}
  ' {components} 2>/dev/null
}}
if ! runtime_ready "$PY" "$FW"; then
  PY=
  # Tests and sandboxed callers can disable host-level app discovery.  The
  # default keeps the recovery path for a moved app without weakening the
  # normal install behavior.
  if [ "${{UNIFIED_MEMORY_DISABLE_APP_FALLBACK:-0}}" != "1" ]; then
    for APP in "$HOME/Applications/Unified Memory.app" "/Applications/Unified Memory.app"; do
      R="$APP/Contents/Resources"
      if runtime_ready "$R/umem-python" "$R/framework"; then
        PY="$R/umem-python"; FW="$R/framework"; break
      fi
    done
  fi
  if [ -z "$PY" ]; then
    echo "Environment-aware Unified Memory runtime not found. Upgrade the app or CLI, then reconnect managed clients." >&2
    exit 127
  fi
fi
{root_override}exec "$PY" -B "$FW/{rel_script}" "$@"
"""


def ensure_stable_shims(home=None):
    """Create or refresh the stable launchers. Returns the list of paths that changed."""
    verify_scope_runtime(FRAMEWORK_ROOT)
    directory = stable_bin_dir(home)
    directory.mkdir(parents=True, exist_ok=True)
    changed = []
    for name, rel in SHIM_TARGETS.items():
        target = directory / name
        content = render_shim(rel)
        if target.is_file() and not target.is_symlink() and target.read_text(encoding="utf-8") == content \
                and os.access(target, os.X_OK):
            continue
        with NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8") as tmp:
            tmp.write(content)
            staged = Path(tmp.name)
        staged.chmod(0o755)
        os.replace(staged, target)
        changed.append(str(target))
    return changed


MEMORY_ROOT = data_root()
STATE_DIR = global_state_dir()
LEGACY_STATE_DIR = MEMORY_ROOT / ".state"
RESTORE_DIR = STATE_DIR / "restore"
SKILL_BACKUP_DIR = STATE_DIR / "skill-backups"
LOCK_FILE = STATE_DIR / "integration.lock"
MCP_SERVER = FRAMEWORK_ROOT / "mcp" / "server.py"
CURSOR_HOOK_SCRIPT = FRAMEWORK_ROOT / "scripts" / "cursor_hook.py"
CURSOR_HOOK_MARKERS = ("umem-hook", "cursor_hook.py")  # second marker migrates legacy entries
CURSOR_HOOK_EVENTS = ("sessionStart", "beforeSubmitPrompt", "stop")
NESTED_HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop")
GEMINI_HOOK_EVENTS = ("SessionStart", "BeforeAgent", "AfterTool", "AfterAgent")
AGY_RECALL_HOOK = "unified-memory-recall"
AGY_REVIEW_HOOK = "unified-memory-review"
AGY_HOOK_SCRIPT = "scripts/antigravity_hook.py"
AGY_HOOK_FILES = (AGY_HOOK_SCRIPT, "scripts/skills_hub.py", "scripts/library_paths.py",
                  "scripts/runtime_scope.json", "scripts/audit_log.py", "scripts/environment_scope.py")
AGY_MCP_KEY = "unified-memory"
AGY_REVIEW_TOOLS = ("memory_libraries", "memory_search", "memory_read", "memory_upsert")
SKILLS_DIR = MEMORY_ROOT / "skills"

MD_START = "<!-- unified-memory:managed:start -->"
MD_END = "<!-- unified-memory:managed:end -->"
GEMINI_MD_OWNER = "<!-- unified-memory:client:gemini -->"
TOML_START = "# BEGIN unified-memory managed"
TOML_END = "# END unified-memory managed"
TOML_SECTION_HEADER = "[mcp_servers.unified_memory]"

BULLET_LINK_PREFIX_RE = re.compile(r"^\s*[-*+]\s+\[")

LIBRARY_TEMPLATE = FRAMEWORK_ROOT / "templates" / "library.md"
# The first L0 heading starts the index. Only the public rules belong in client instructions.
WRITING_POLICY, index_start, _ = LIBRARY_TEMPLATE.read_text(encoding="utf-8").partition("\n## L0 ")
if not index_start:
    raise ValueError("Missing L0 index heading in the public library template.")

# Fingerprints of the bundled text from earlier releases. A custom skill or
# policy is reported for review, never overwritten by an upgrade.
STOCK_LIBRARY_DOCS = {
    "MEMORY.md": {
        "bfb2315b84fb12fc66cd9f0b01d0c1649fcf7b378e0f2b0d9fd5e8b3936417a9",  # v0.1.47
        "bb3e6793dbd6bf7ac62049b680360a45816595689ed1793e17eaaf310b82e7c9",  # v0.1.42
        # Stock v0.1.39 and v0.1.40–41, before the handshake clarification.
        "e277d9392c4e75022f008fd09373054f7a6f0a2a522168f7c2104a2975d854f5",
        "9ee3fc48625746d32137c6a113dac9f04d3071879f1b10adb81c011fb4d8fd44",
        # Official v0.1.34 / v0.1.35 (identical) and v0.1.36 policies.
        "25bfedb3956771a8acffc8521295a7a152a1fe714ad9c5d514b39e3388d62443",
        "c8c7637b113ab9cc34ba42ee4cfdfe14ca6fc7c86caf3629664021ce26b02957",
        "8eca7d99ba9810b97a35bde2c6d46fe8a79dc2d0d001ef86b45e848cda0ed9f8",
        "ea9ebbefcd71ea10a05c3b9c7e530f7facb11ab24e96f284c95bf20ed7a1c4a1",
        "2392af2b48ad8d91d310968ba3af5eae5d58f9a577136c961053f0a98c938933",
        "b6c3320dec92377416889bc1e1ba51a4dc042a5332b84c261784c9c14a895d5e",
        "999c5d32d9ba9304334a5b588c087586317529d7dd4325d3f504f0cd2933c65c",
        "e949c315d31294a76d9ba3ff989cce1bda0fad7cb29509063c6ad620f4835aea",
        "b2d0e4ee0280c384f897c88a8bc3b05614c71da48e3168fbaa358e3e4cb672cb",
        "76018af5c5072e4a198ed5f362b464facc6062501d7f9a46e347e8d0d847a476",
    },
    "skills/unified-memory/SKILL.md": {
        "93bf6f02c81256d5dae507623db0b07cff6f0b0024310cfb0ec4a4ae6a74e031",  # v0.1.47
        "22c95e3d4ceb69bc7eb7925157f92caca6db617476d1297e6b3dcf4381597878",  # v0.1.42
        # Stock v0.1.39 and v0.1.40–41, before the handshake clarification.
        "2ac3c5c9fdfe297d01a46f8c4700391f7da77b2c60353af0f9070add1fbc3e6a",
        "0d8492b805c7689bbb62ff13c477fe8664d1ef335ecc575d2119d793f7e96aad",
        # Official v0.1.34 / v0.1.35 (identical) and v0.1.36 skills.
        "fca169050edd7f9e39e0e029b07ee405b536a2a36f856637b19fe3c10b936ef9",
        "bd66bafa33f5aeaa0efbbbbb3dcc30596552bc8bd1cee7399fb46d04a2312cf0",
        "8d28e85417e9c43a4624cfc167bc6fed63140e0785fd28398b95240e9e4d8c74",
        "bb9c0bc95f013482eb11eb501a1f218936e8a7e4f4b622b7c582fe4181246390",
        "05ce6a857b346e7dcb71ceebaf6073c3ba494269ed1176030510d79cc802b4d8",
        "031f0cb0589d8918709eb0b5283cb4515669bfa43f732b4948160c4ce3fe6d1e",
        "5bff3d435e3e02bedec5b4a252a4308e8899dcb1c87ee64b7ae4b11a8dbfd5c1",
        "d637920a2347959264341e70011b87a2c2356d0af4f76148b2d4e42a31207243",
        "87abf7d9a0620e08491fa83221b4f5d24d4979408728f939907f6ee500593e4b",
        "a56ef27315817e8478c2b539adcc6e5c25201604dbc94d61e38caed871eb72fc",
        "c916a4746b3e71a50ade7938fd9a8b21e062196b59551e91eb4f2d29e35eb943",
        "b584ab3ecd3d579ec4f9c431341049cd0adf95206abc04d9093ecf0de389930b",
        "8b3f46e43669b66d8ff843ce019f98c3d68d59a9c83243996b3b80824358c39e",
        "df7df8eae404bf779c244a7ddce029ac7883209bb521f6cb4557675fad13158e",
    },
}

MEMORY_ACCESS = f"""记忆库根目录由 `UNIFIED_MEMORY_ROOT` 指定，未设置时使用接入时保存的 `{MEMORY_ROOT}`。
首次使用或重连时，通过当前会话的 `memory_libraries` 核对个人库的 `scope_version=1`、`current_environment_id` 和 `memory_root`。同一会话已核对且连接正常、环境和库根未变时，切换子任务不重复运行 memory_libraries 或 umem environment。重连、配置变化或身份异常时重新核对。可用 `UNIFIED_MEMORY_ROOT=${{UNIFIED_MEMORY_ROOT:-{shlex.quote(str(MEMORY_ROOT))}}} {shlex.quote(str(shim_path("umem")))} environment` 核对本机编号和根目录。能力缺失或配置不符时暂停读写并重启已升级的客户端。
只有调用前 MCP 不可用且核对 CLI 契约、编号、库根均符合预期时，才可用同一 CLI 的 `search`、`list` 和 `read` 只读查询。禁止直接读取原始库或编辑文件、用 CLI 写入绕过审核、在写入报错或结果不明时自动重试。自动复盘仅用 MCP。"""

MANAGED_MD_BODY = f"""{MD_START}
## 统一本地记忆

{MEMORY_ACCESS}

{WRITING_POLICY.rstrip()}
{MD_END}"""

AGY_REVIEW_RULE = """---
trigger: always_on
---

首次使用 Unified Memory 或重连后，请单独调用 memory_libraries，等核对成功后再调用其他工具。不要把首调与命令、文件或其他 MCP 调用放在同一批。若客户端等待授权，说明所需工具，保留用户的审批选择。
Antigravity 的自动记忆复盘只使用 Unified Memory MCP。搜索、读取和写入优先调用模型当前可见的直接 MCP 工具；如果工具不可用或调用失败，结束复盘并说明未保存，不手工编辑条目或索引。
"""


def desired_agent_instructions(agent_id):
    body = MANAGED_MD_BODY
    if activation_policy.skill_only():
        body = f"""{MD_START}
## 统一记忆：仅 skill 模式

仅当用户手动调用 unified-memory skill，或明确要求使用统一记忆 / 统一内存 / Unified Memory 时，才为当前请求启用记忆。普通任务不要自动查询、读取、写入或沉淀记忆。调用其他技能不构成启用授权，后续任务也不自动沿用。

启用后按 unified-memory 技能指引核对环境，再通过受支持的工具读取 `MEMORY.md` §0。
{MEMORY_ACCESS}
{MD_END}"""
    if agent_id == "gemini":
        # Antigravity's legacy migration also used GEMINI.md. Ownership must
        # survive a lost restore record, so keep it in the managed block itself.
        return body.replace(MD_START, MD_START + "\n" + GEMINI_MD_OWNER, 1)
    return body


def initialize_library(target_root=None, shared=False):
    """Create missing directories and seed files while preserving existing data."""
    root = validate_library_path(target_root) if target_root is not None else MEMORY_ROOT
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folders = ("constraints", "methods", "preferences", "projects", "archive")
    if not shared:
        folders = folders + ("user-managed",)
    for folder in folders:
        (root / folder).mkdir(exist_ok=True, mode=0o700)
    for relative, source in library_seed_files(shared=shared).items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent) as staged:
            staged.write(source.read_bytes())
            staged.flush()
            try:
                os.link(staged.name, destination)
            except FileExistsError:
                pass
    return {"memory_root": str(root), "shared": shared}


def sha256_text(text):
    """Return hex SHA-256 of UTF-8 text."""
    return sha256(text.encode("utf-8")).hexdigest()


def atomic_write(path, content):
    """Atomically write UTF-8 text to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False
        ) as handle:
            staged = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def refresh_stock_library_docs(*, fix=False, only=None):
    """Migrate known personal-library defaults and leave custom edits intact."""
    changed, findings = [], []
    if not (MEMORY_ROOT / "MEMORY.md").is_file():
        return changed, findings
    with sync_git._library_lock(MEMORY_ROOT) if fix else nullcontext():
        for relative, fingerprints in STOCK_LIBRARY_DOCS.items():
            if only is not None and relative != only:
                continue
            path = MEMORY_ROOT / relative
            if not path.is_file():
                continue
            if path.is_symlink() or path.resolve() != path:
                findings.append(f"Skipped linked managed document: {path}")
                continue
            try:
                original = path.read_bytes().decode("utf-8")
            except UnicodeError:
                findings.append(f"Preserved non-UTF-8 managed document: {path}")
                continue
            if relative == "MEMORY.md":
                policy, separator, index = original.partition("\n## L0 ")
                desired = WRITING_POLICY.rstrip()
                repaired = desired + "\n" + separator + index
            else:
                policy, separator = original, "\n"
                repaired = library_seed_files()[relative].read_text(encoding="utf-8")
                desired = repaired.rstrip()
            if separator and policy.rstrip() == desired:
                continue
            if not separator or sha256_text(policy.rstrip()) not in fingerprints:
                findings.append(f"Managed document has custom edits. Preserved: {path}")
            elif fix:
                atomic_write(path, repaired)
                changed.append(f"updated bundled instructions in {path}")
            else:
                findings.append(f"Bundled instructions are outdated: {path}; run umem doctor --fix")
    return changed, findings


@contextmanager
def integration_lock():
    """Serialize config mutations using an advisory flock."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+", encoding="utf-8") as lock_fh:
        lock_file(lock_fh.fileno())
        try:
            yield
        finally:
            unlock_file(lock_fh.fileno())


def skill_category(folder_name):
    """Classify a skill folder into a clean UI group."""
    if folder_name == "unified-memory":
        return "infra"
    return "general"


def discover_hub_skills(skills_dir=None, client=""):
    return [
        {**item, "folder": item["slug"], "path": item["source_path"], "category": skill_category(item["slug"])}
        for item in skills_hub.discover_library_skills((skills_dir or SKILLS_DIR).parent, client=client)
    ]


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


def requires_memory_service(item):
    if item["folder"] == "unified-memory":
        return True
    with (Path(item["source_path"]) / "SKILL.md").open(encoding="utf-8", errors="replace") as source:
        if source.readline().strip() == "---":
            for line in source:
                if line.strip() == "---":
                    break
                if re.fullmatch(r"requires_unified_memory:\s*true\s*(?:#.*)?", line.rstrip(), re.I):
                    return True
    return False


def desired_skill_entries(skills_dir=None, client="", *, memory=True):
    """Return (enabled_folders, disabled_folders)."""
    sdir = skills_dir or SKILLS_DIR
    hub = discover_hub_skills(sdir, client)
    enabled, disabled = [], []
    for item in hub:
        include = item["enabled"] and (memory or not requires_memory_service(item))
        (enabled if include else disabled).append(item["folder"])
    catalog = skills_hub.resource_catalog(sdir)
    skill_names = set(enabled + disabled)
    all_resources = {name for folders in catalog.values() for name in folders}
    active_resources = {name for owner in enabled for name in catalog.get(owner, [])}
    if all_resources & skill_names:
        raise ValueError("Resource folders must be separate from skill folders.")
    for name in sorted(all_resources):
        if name in active_resources:
            if not (sdir / name).is_dir():
                raise ValueError(f"Missing skill resource folder: {name}")
            enabled.append(name)
        else:
            disabled.append(name)
    return enabled, disabled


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
    home = home or Path.home()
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


def restore_record_paths(agent_id):
    name = f"{agent_id}.json"
    return RESTORE_DIR / name, LEGACY_STATE_DIR / "restore" / name


def forget_restore(agent_id):
    """Clear legacy ownership too, so a later mode switch cannot reconnect the client."""
    for path in reversed(restore_record_paths(agent_id)):
        path.unlink(missing_ok=True)


def load_restore(agent_id):
    """Load saved pre-integration metadata for an agent (with legacy .state fallback)."""
    path, legacy = restore_record_paths(agent_id)
    if not path.is_file():
        if legacy.is_file():
            return _read_json_object(legacy, f"{agent_id} 接入状态记录")
        return {}
    return _read_json_object(path, f"{agent_id} 接入状态记录")


def save_restore(agent_id, payload):
    """Persist pre-integration metadata for clean disconnect."""
    RESTORE_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write(RESTORE_DIR / f"{agent_id}.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def desired_mcp_args():
    """Return (command, args) for the MCP server: always the stable launcher, never a bundle path."""
    return str(shim_path("umem-mcp")), ["--memory-root", str(MEMORY_ROOT)]


DSH_START = "# unified-memory:managed:start"
DSH_END = "# unified-memory:managed:end"
DSH_EMPTY = "# unified-memory:original-empty-sequence "
DSH_BLOCK = re.compile(
    rf"^(?P<indent> *){DSH_START}\r?\n(?:.*\n)*?^(?P=indent){DSH_END}(?:\r?\n|$)", re.MULTILINE
)
DSH_OTHER_SERVER = re.compile(r"\b(?:id|serverName)['\"]?\s*:\s*['\"]?(?:umem-unified-memory|unified_memory)(?=['\"\s,#}\]]|$)")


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


def read_json_mcp(path):
    if not path.exists():
        return {}
    data = _read_json_object(path, "MCP 配置")
    servers = data.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        raise ValueError(f"MCP 配置及 mcpServers 必须是 JSON 对象，请检查 {path}")
    return data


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
    if not isinstance(entry, dict):
        return False
    args = entry.get("args", [])
    return isinstance(args, list) and all(isinstance(arg, str) for arg in args) and is_our_mcp_entry(
        entry.get("command"), args
    )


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


def configure_agy_mcp(spec, changes, *, connect):
    """Keep one managed server in the global registry, preserving other entries."""
    path = spec["mcp_path"]
    if path.is_symlink():
        raise ValueError(f"Antigravity MCP 配置是符号链接：{path}")
    data = read_json_mcp(path)
    servers = data.get("mcpServers") or {}
    current = servers.get(AGY_MCP_KEY)
    if not connect:
        if is_our_agy_mcp(current):
            del servers[AGY_MCP_KEY]
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            changes.append(f"removed Unified Memory MCP from {path}")
        return

    old_path = spec["plugin_dir"] / "mcp_config.json"
    if old_path.is_symlink():
        raise ValueError(f"Antigravity 插件 MCP 配置是符号链接：{old_path}")
    old_data = read_json_mcp(old_path)
    old_servers = old_data.get("mcpServers") or {}
    legacy = old_servers.get(AGY_MCP_KEY)
    for candidate, candidate_path in ((servers, path), (old_servers, old_path)):
        if AGY_MCP_KEY in candidate and not is_our_agy_mcp(candidate[AGY_MCP_KEY]):
            raise ValueError(f"{candidate_path} 已有另一个同名 MCP 服务，请先核对。")
    desired = desired_agy_mcp_entry(current or legacy or {})
    if current != desired:
        servers[AGY_MCP_KEY] = desired
        data["mcpServers"] = servers
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"registered Unified Memory MCP in {path}")
    if legacy is not None:
        del old_servers[AGY_MCP_KEY]
        if not old_servers and set(old_data) == {"mcpServers"}:
            old_path.unlink()
        else:
            atomic_write(old_path, json.dumps(old_data, ensure_ascii=False, indent=2) + "\n")
        changes.append(f"removed duplicate Unified Memory MCP from {old_path}")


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


is_linked_to_hub = skills_hub._is_linked_to


def inspect_skills_dir(target_skills_dir, agent_id, *, memory=True):
    """Inspect how well target_skills_dir matches enabled/disabled hub skills."""
    enabled_folders, disabled_folders = desired_skill_entries(client=agent_id, memory=memory)
    if not target_skills_dir.exists():
        return "unmanaged", 0, len(enabled_folders), []

    manifest = skills_hub.load_manifest()
    linked_ok = 0
    unlinked = []
    stale_disabled = []
    for slug in enabled_folders:
        src = SKILLS_DIR / slug
        dest = target_skills_dir / slug
        state = skills_hub.inspect_entry(dest, src, manifest)
        if state == "linked" or (state == "managed_copy" and manifest[str(dest)]["source"] == str(src)):
            linked_ok += 1
        else:
            unlinked.append(slug)

    for slug in disabled_folders:
        src = SKILLS_DIR / slug
        dest = target_skills_dir / slug
        if manifest.get(str(dest), {}).get("independent"):
            continue
        if is_linked_to_hub(dest, src) or (dest.is_dir() and manifest.get(str(dest), {}).get("source") == str(src)):
            stale_disabled.append(slug)

    issues = []
    if linked_ok == len(enabled_folders) and not stale_disabled:
        return "managed", linked_ok, len(enabled_folders), issues
    if linked_ok == 0 and not stale_disabled:
        return "unmanaged", 0, len(enabled_folders), issues
    if unlinked:
        preview = ", ".join(unlinked[:4]) + ("…" if len(unlinked) > 4 else "")
        issues.append(f"待同步技能 ({len(unlinked)}): {preview}")
    if stale_disabled:
        issues.append(f"已停用技能仍挂载: {', '.join(stale_disabled)}")
    return "drifted", linked_ok, len(enabled_folders), issues


def sync_skills_into_dir(agent_id, target_skills_dir, restore, changes):
    with skills_hub.skill_lock():
        _sync_skills_into_dir(agent_id, target_skills_dir, restore, changes)


def _sync_skills_into_dir(agent_id, target_skills_dir, restore, changes):
    if target_skills_dir.is_symlink() or target_skills_dir.resolve().is_relative_to(SKILLS_DIR.resolve()):
        raise ValueError(f"Unsafe client skill directory: {target_skills_dir}")
    manifest = skills_hub.load_manifest()
    if (SKILLS_DIR / "disabled.json").exists() and not skills_hub.disabled_path(SKILLS_DIR).exists():
        skills_hub.set_enabled(SKILLS_DIR, [], True)
    enabled_folders, disabled_folders = desired_skill_entries(client=agent_id, memory="mcp" in restore.get("selection", ["mcp"]))
    target_skills_dir.mkdir(parents=True, exist_ok=True)
    backed_up = set(restore.get("backed_up_skills", []))
    if agent_id == "antigravity":
        loose = target_skills_dir.parents[2] / "skills"
        for name in list(enabled_folders):
            legacy = loose / name
            if legacy.exists() and not (name == "unified-memory" and is_linked_to_hub(legacy, SKILLS_DIR / name)):
                changes.append(f"skipped duplicate Antigravity skill; check {legacy}")
                enabled_folders.remove(name)
    managed = set(restore.get("managed_skills", [])) | set(enabled_folders)
    backup_root = SKILL_BACKUP_DIR / agent_id

    for slug in enabled_folders:
        src = SKILLS_DIR / slug
        dest = target_skills_dir / slug
        if is_linked_to_hub(dest, src) or (dest.exists() and str(dest) in manifest):
            continue
        if dest.is_symlink():
            # Repoint existing symlink
            prev_links = restore.setdefault("previous_skill_symlinks", {})
            if slug not in prev_links:
                prev_links[slug] = os.readlink(dest)
            dest.unlink()
        elif dest.exists():
            # Move standalone folder/file safely to .state/skill-backups/<agent>/<slug>
            backup_dest = backup_root / slug
            backup_dest.parent.mkdir(parents=True, exist_ok=True)
            if backup_dest.exists() or backup_dest.is_symlink():
                raise RuntimeError(f"技能备份已存在，已停止覆盖：{backup_dest}。请先核对或恢复旧备份。")
            shutil.move(str(dest), str(backup_dest))
            backed_up.add(slug)
            changes.append(f"backed up standalone skill {dest} -> {backup_dest}")
    applied = skills_hub.sync_client_entries(SKILLS_DIR, target_skills_dir, agent_id,
                                             enabled_folders, disabled_folders)
    for slug, record in applied.items():
        changes.append(f"{record['mode'] if record else 'unlinked disabled'} skill {target_skills_dir / slug}")

    restore["backed_up_skills"] = sorted(backed_up)
    restore["managed_skills"] = sorted(managed)


def restore_skills_dir(agent_id, target_skills_dir, restore, changes):
    """Remove hub symlinks and restore any backed-up standalone skills."""
    enabled, disabled = desired_skill_entries(client=agent_id)
    # A skill can be removed from the hub while a client is connected. Its
    # broken managed symlink must still be removed before restoring an original.
    all_hub_names = sorted(
        set(enabled + disabled)
        | set(restore.get("managed_skills", []))
        | set(restore.get("backed_up_skills", []))
        | set(restore.get("previous_skill_symlinks", {}))
    )
    if target_skills_dir.is_symlink():
        raise ValueError(f"Unsafe client skill directory: {target_skills_dir}")
    with skills_hub.skill_lock():
        applied = skills_hub.sync_client_entries(SKILLS_DIR, target_skills_dir, agent_id,
                                                 [], all_hub_names, disconnect=True)
        changes.extend(f"unlinked skill {target_skills_dir / slug}" for slug in applied)

    # Restore previous symlinks if any
    for slug, old_target in (restore.get("previous_skill_symlinks") or {}).items():
        dest = target_skills_dir / slug
        if not dest.exists() and not dest.is_symlink():
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(old_target, dest)
            changes.append(f"restored previous symlink {dest} -> {old_target}")

    # Restore backed-up standalone directories
    backup_root = SKILL_BACKUP_DIR / agent_id
    for slug in restore.get("backed_up_skills") or []:
        bpath = backup_root / slug
        dest = target_skills_dir / slug
        if (bpath.exists() or bpath.is_symlink()) and not dest.exists() and not dest.is_symlink():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(bpath), str(dest))
            changes.append(f"restored standalone skill {dest}")
    if backup_root.is_dir() and not any(backup_root.iterdir()):
        backup_root.rmdir()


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

    if not pdir.exists() and not mcp_path.is_file():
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

    if not rule_path.is_file():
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

    try:
        if mcp_path.is_symlink():
            raise ValueError(f"Antigravity MCP 配置是符号链接：{mcp_path}")
        global_servers = read_json_mcp(mcp_path).get("mcpServers") or {}
        legacy_servers = read_json_mcp(pdir / "mcp_config.json").get("mcpServers") or {}
        entry = global_servers.get(AGY_MCP_KEY)
        if AGY_MCP_KEY in global_servers and not is_our_agy_mcp(entry):
            mcp_state = "modified"
            issues.append("Global Antigravity MCP already has a different unified-memory server")
        elif entry is None:
            mcp_state = "missing"
            issues.append("Global Antigravity Unified Memory MCP or plugin manifest needs sync")
        elif (entry == desired_agy_mcp_entry(entry) and AGY_MCP_KEY not in legacy_servers
              and (not manifest_path.exists() or manifest_path.read_text(encoding="utf-8") == expected["plugin.json"])):
            from antigravity_hook import registry_problem
            problem = registry_problem(entry, shim_path("umem-mcp"), MEMORY_ROOT)
            if problem:
                # Keep custom overrides, but let doctor upgrade an older
                # managed hook so it can actually enforce this mismatch.
                mcp_state = "drifted"
                issues.append(problem)
            else:
                mcp_state = "managed"
        else:
            mcp_state = "drifted"
            issues.append("Global Antigravity Unified Memory MCP or plugin manifest needs sync")
    except (OSError, ValueError) as exc:
        mcp_state = "modified"
        issues.append(str(exc))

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
    if is_linked_to_hub(slink, SKILLS_DIR / "unified-memory"):
        slink.unlink()
        changes.append(f"removed loose skill symlink {slink}")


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


def _gemini_settings_with_integration(data, spec, plan=None):
    """Project our owned fields without modifying the caller's snapshot."""
    data = json.loads(json.dumps(data))
    servers = data.setdefault("mcpServers", {})
    entry = dict(servers.get(spec["mcp_key"], {}))
    entry.update(desired_json_mcp(spec))
    entry["env"] = {**servers.get(spec["mcp_key"], {}).get("env", {}), **spec["mcp_env"]}
    servers[spec["mcp_key"]] = entry
    if plan is None:
        plan = profiles.event_plan("gemini", profiles.HOOKS, activation_policy.skill_only())
    if plan or "hooks" in data:
        merge_events(data, "gemini", plan)
    return data


def _gemini_file_text(path):
    if path.is_symlink() and not path.is_file():
        raise RuntimeError(f"Gemini CLI 配置是失效的符号链接，已停止修改：{path}")
    if path.exists() and not path.is_file():
        raise RuntimeError(f"Gemini CLI 配置不是普通文件，已停止修改：{path}")
    # read_text translates CRLF. Snapshots must preserve original bytes.
    return path.read_bytes().decode("utf-8") if path.is_file() else None


def _write_gemini_file(path, text):
    """Keep settings symlinks, original permissions and byte-identical files."""
    if _gemini_file_text(path) == text:
        return
    target = path.resolve()
    mode = target.stat().st_mode & 0o777 if target.is_file() else 0o600
    if text is None:
        target.unlink(missing_ok=True)
    else:
        atomic_write(target, text)
        target.chmod(mode)


def _gemini_skill_preflight(spec, restore, connecting):
    directory = spec["skills_dir"]
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise RuntimeError(f"Gemini CLI skills 目录不是独立目录，已停止修改：{directory}")
    resolved = directory.resolve()
    if resolved == SKILLS_DIR.resolve() or SKILLS_DIR.resolve() in resolved.parents:
        raise RuntimeError(f"Gemini CLI skills 不能与权威技能库重合：{directory}")
    if connecting:
        enabled, _ = desired_skill_entries(client="gemini")
        restore["managed_skills"] = sorted(set(restore.get("managed_skills", [])) | set(enabled))
        pending_moves = []
        manifest = skills_hub.load_manifest()
        for slug in enabled:
            dest = directory / slug
            if is_linked_to_hub(dest, SKILLS_DIR / slug) or (dest.exists() and str(dest) in manifest):
                continue
            if dest.is_symlink():
                restore.setdefault("previous_skill_symlinks", {}).setdefault(slug, os.readlink(dest))
            elif dest.exists():
                backup = SKILL_BACKUP_DIR / "gemini" / slug
                if backup.exists() or backup.is_symlink():
                    raise RuntimeError(f"技能备份已存在，已停止覆盖：{backup}")
                backed_up = set(restore.get("backed_up_skills", []))
                backed_up.add(slug)
                restore["backed_up_skills"] = sorted(backed_up)
                pending_moves.append(slug)
        restore["gemini_pending_skill_moves"] = pending_moves
    else:
        names = set(restore.get("backed_up_skills", [])) | set(restore.get("previous_skill_symlinks", {}))
        for slug in names:
            dest = directory / slug
            if (dest.exists() or dest.is_symlink()) and not is_linked_to_hub(dest, SKILLS_DIR / slug):
                # During an interrupted first connect the original may not have moved yet.
                backup = SKILL_BACKUP_DIR / "gemini" / slug
                if slug in restore.get("gemini_pending_skill_moves", []) \
                        and not (backup.exists() or backup.is_symlink()):
                    continue
                if restore.get("gemini_disconnecting") and slug in restore.get("backed_up_skills", []) \
                        and not (backup.exists() or backup.is_symlink()):
                    # An earlier disconnect may have returned this original
                    # before a later move failed. Do not move/delete it again.
                    continue
                if dest.is_symlink() and os.readlink(dest) == restore.get("previous_skill_symlinks", {}).get(slug):
                    continue
                raise RuntimeError(f"Gemini CLI 技能已被修改，保留当前文件和备份，请先核对：{dest}")


def connect_gemini(spec, restore):
    """Merge one settings file, with a durable recovery record before any mutation."""
    settings_path = spec["mcp_path"]
    original_settings = _gemini_file_text(settings_path)
    data = read_json_mcp(settings_path)
    _validate_gemini_settings(data, settings_path)
    inst_path = gemini_instructions_path(settings_path, data)
    if restore.get("instructions_path") and restore["instructions_path"] != str(inst_path):
        raise RuntimeError("Gemini CLI context.fileName 已更改；请先断开旧接入，再接入新文件。")
    if restore.get("gemini_settings_target") and restore["gemini_settings_target"] != str(settings_path.resolve()):
        raise RuntimeError("Gemini CLI settings.json 的链接目标已更改，请先核对原备份。")
    if inst_path.is_symlink():
        raise RuntimeError(f"Gemini CLI 指令是符号链接，已停止修改：{inst_path}")
    original_md = _gemini_file_text(inst_path)
    parsed = extract_managed_md(original_md or "", inst_path)
    selected = restore["selection"]
    if "skill" in selected:
        _gemini_skill_preflight(spec, restore, connecting=True)

    restore.setdefault("hooks_key_existed", "hooks" in data)
    restore.setdefault("gemini_original_settings", original_settings)
    restore.setdefault("gemini_original_instructions", original_md)
    restore.setdefault("gemini_skills_dir_existed", spec["skills_dir"].exists())
    restore["instructions_path"] = str(inst_path)
    restore["gemini_settings_target"] = str(settings_path.resolve())
    desired_md = desired_agent_instructions("gemini")
    separator = "\n\n" if original_md else ""
    new_md = (parsed[0] + desired_md + parsed[2]) if parsed else (original_md or "") + separator + desired_md + "\n"
    if "gemini_instruction_separator" not in restore:
        restore["gemini_instruction_separator"] = separator if parsed is None else ""
    if "instructions" not in selected:
        new_md = original_md
        if parsed and restore.get("instructions_block_hash"):
            if sha256_text(parsed[1]) != restore["instructions_block_hash"]:
                raise RuntimeError(f"Gemini CLI 托管指令已被修改，请先核对 {inst_path}")
            new_md = remove_instruction_text(parsed, restore, original_md, gemini=True)
        restore.pop("instructions_block_hash", None)
    else:
        restore["instructions_block_hash"] = sha256_text(desired_md)
    restore["gemini_instructions_hash"] = sha256_text(new_md) if new_md is not None else None

    plan = profiles.event_plan("gemini", selected, activation_policy.skill_only())
    data = _gemini_settings_with_integration(data, spec, plan)
    entry = data["mcpServers"][spec["mcp_key"]]
    new_settings = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    restore["gemini_settings_hash"] = sha256_text(new_settings)
    restore["gemini_mcp_hash"] = sha256_text(json.dumps(entry, sort_keys=True, ensure_ascii=False))
    restore["gemini_pending_settings"] = original_settings
    restore["gemini_pending_instructions"] = original_md
    # Includes planned skill moves/symlinks: even an interrupted installation
    # can be disconnected without destroying an original or an older backup.
    save_restore("gemini", restore)
    changes = [f"wrote launcher {p}" for p in ensure_stable_shims()]
    if new_md != original_md:
        _write_gemini_file(inst_path, new_md)
        changes.append(f"configured Gemini CLI instructions in {inst_path}")
    if new_settings != original_settings:
        _write_gemini_file(settings_path, new_settings)
        changes.append(f"configured Gemini CLI MCP and hooks in {settings_path}")
    reconcile_skills("gemini", spec, restore, changes)
    restore.pop("gemini_pending_settings", None)
    restore.pop("gemini_pending_instructions", None)
    restore.pop("gemini_pending_skill_moves", None)
    restore.pop("gemini_disconnecting", None)
    restore.pop("gemini_disconnected_settings_hash", None)
    restore.pop("gemini_disconnected_instructions_hash", None)
    restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
    save_restore("gemini", restore)
    return {"id": "gemini", "state": inspect_agent("gemini", spec)["state"],
            "changes": changes or ["already up to date"]}


def disconnect_gemini(spec, restore, force=False):
    """Validate ownership first; keep unrelated edits and byte-exact originals."""
    if "gemini_original_settings" not in restore or "gemini_original_instructions" not in restore:
        # A same-name user MCP entry is not evidence that we own it.
        return {"id": "gemini", "state": "unmanaged", "changes": ["no recovery record; nothing removed"]}
    settings_path = spec["mcp_path"]
    if restore.get("gemini_settings_target") != str(settings_path.resolve()):
        raise RuntimeError("Gemini CLI settings.json 的链接目标已更改，请先核对原备份。")
    inst_path = Path(restore["instructions_path"])
    if inst_path.parent != settings_path.parent or inst_path.is_symlink():
        raise RuntimeError("Gemini CLI 指令路径已更改，请先核对原备份。")
    md = _gemini_file_text(inst_path)
    parsed = extract_managed_md(md or "", inst_path)
    data = read_json_mcp(settings_path)
    _validate_gemini_settings(data, settings_path)
    current_settings = _gemini_file_text(settings_path)
    original_text = restore["gemini_original_settings"]
    original_data = json.loads(original_text.lstrip("\ufeff")) if original_text and original_text.lstrip("\ufeff").strip() else {}
    original_md = restore["gemini_original_instructions"]
    original_block = extract_managed_md(original_md or "", inst_path)
    current = data.get("mcpServers", {}).get(spec["mcp_key"])
    settings_untouched = current_settings == restore["gemini_original_settings"] or (
        "gemini_pending_settings" in restore and current_settings == restore["gemini_pending_settings"]
    )
    md_untouched = md == restore["gemini_original_instructions"] or (
        "gemini_pending_instructions" in restore and md == restore["gemini_pending_instructions"]
    )
    if restore.get("gemini_disconnecting"):
        # Earlier steps may have restored a previous same-name server/block
        # before a later file/skill operation failed. Those are originals, not
        # edits to our installed configuration.
        settings_untouched = settings_untouched or (
            "gemini_disconnected_settings_hash" in restore
            and (sha256_text(current_settings) if current_settings is not None else None)
            == restore["gemini_disconnected_settings_hash"]
        )
        md_untouched = md_untouched or (
            "gemini_disconnected_instructions_hash" in restore
            and (sha256_text(md) if md is not None else None) == restore["gemini_disconnected_instructions_hash"]
        ) or (parsed is not None and original_block is not None and parsed[1] == original_block[1])
    mcp_returned = restore.get("gemini_disconnecting") and current == original_data.get("mcpServers", {}).get(spec["mcp_key"])
    if current is not None and not gemini_mcp_matches(current, spec, restore) \
            and not settings_untouched and not mcp_returned and not force:
        raise RuntimeError(f"Gemini CLI 同名 MCP 服务已被修改，保留所有配置，请先核对 {settings_path}")
    if restore.get("instructions_block_hash") and md is not None and sha256_text(md) != restore.get("gemini_instructions_hash") \
            and (parsed is None or sha256_text(parsed[1]) != restore.get("instructions_block_hash")) \
            and not md_untouched and not force:
        raise RuntimeError(f"Gemini CLI 托管指令已被修改，保留所有配置，请先核对 {inst_path}")
    plan = profiles.event_plan("gemini", restore.get("selection", profiles.HOOKS), activation_policy.skill_only())
    for event, want in desired_nested_hooks("gemini", plan).items():
        ours = [h for group in data.get("hooks", {}).get(event, []) for h in group["hooks"]
                if _is_our_gemini_hook(h)]
        original_ours = [
            h for group in original_data.get("hooks", {}).get(event, []) for h in group["hooks"]
            if _is_our_gemini_hook(h)
        ]
        hooks_returned = restore.get("gemini_disconnecting") and ours == original_ours
        if ours and ours != [want] and not settings_untouched and not hooks_returned and not force:
            raise RuntimeError(f"Gemini CLI 托管 hooks 已被修改，保留所有配置，请先核对 {settings_path}")
    _gemini_skill_preflight(spec, restore, connecting=False)

    if current_settings == original_text or data == _gemini_settings_with_integration(original_data, spec, plan):
        # Compare against a projection of the *first* snapshot, not the most
        # recently generated file (which may include new user-owned content).
        new_settings = original_text
    else:
        servers = data.get("mcpServers", {})
        if current is not None:
            if spec["mcp_key"] in original_data.get("mcpServers", {}):
                servers[spec["mcp_key"]] = original_data["mcpServers"][spec["mcp_key"]]
            else:
                servers.pop(spec["mcp_key"], None)
        if not servers and "mcpServers" not in original_data:
            data.pop("mcpServers", None)
        hooks = data.get("hooks", {})
        for event in GEMINI_HOOK_EVENTS:
            original_groups = original_data.get("hooks", {}).get(event, [])
            original_kept, had_original = _strip_our_nested_hooks(original_groups, _is_our_gemini_hook)
            current_groups = hooks.get(event, [])
            kept, removed = _strip_our_nested_hooks(current_groups, _is_our_gemini_hook)
            # A skill-only switch already removed our entries; the original
            # snapshot still owns the legacy entries we must restore.
            if removed or (had_original and event not in plan):
                if "hooks" not in data:
                    data["hooks"] = hooks
                if kept == original_kept:
                    # Preserve original matcher/sequential grouping when the
                    # user edited only other events or unrelated settings.
                    if event in original_data.get("hooks", {}):
                        hooks[event] = original_groups
                    else:
                        hooks.pop(event, None)
                    continue
                # Restore pre-existing named hooks too, without duplicating
                # unrelated hooks or overwriting ones added while connected.
                for group in original_data.get("hooks", {}).get(event, []):
                    original_ours = [h for h in group["hooks"] if _is_our_gemini_hook(h)]
                    if original_ours:
                        kept.append({**group, "hooks": original_ours})
                if kept or event in original_data.get("hooks", {}):
                    hooks[event] = kept
                else:
                    hooks.pop(event, None)
        if not hooks and "hooks" not in original_data:
            data.pop("hooks", None)
        # A reconnect may have incorporated new, unrelated user settings into
        # the generated file. Its whole-file hash is not an ownership boundary.
        # Restore exact bytes only when removing our parts recreates the
        # original data, otherwise keep every unrelated addition/edit.
        if data == original_data:
            new_settings = original_text
        else:
            new_settings = (json.dumps(data, ensure_ascii=False, indent=2) + "\n") if data or original_text is not None else None

    if "instructions" not in restore.get("selection", ["instructions"]):
        new_md = md
    elif md is None or md == original_md:
        new_md = original_md
    elif parsed:
        if original_block:
            new_md = parsed[0] + original_block[1] + parsed[2]
        else:
            before, after = parsed[0], parsed[2]
            separator = restore.get("gemini_instruction_separator", "")
            if separator and before.endswith(separator):
                before = before[:-len(separator)]
            if after.startswith("\n"):
                after = after[1:]
            new_md = before + after
            if not new_md and original_md is None:
                new_md = None
    else:
        new_md = original_md if force else md
    # All expected errors have been checked before removing any component.
    # Persist the phase before returning originals so a partially completed
    # disconnect can be retried, including after a crash between skill moves.
    restore["gemini_disconnecting"] = True
    restore["gemini_disconnected_settings_hash"] = sha256_text(new_settings) if new_settings is not None else None
    restore["gemini_disconnected_instructions_hash"] = sha256_text(new_md) if new_md is not None else None
    save_restore("gemini", restore)
    _write_gemini_file(settings_path, new_settings)
    _write_gemini_file(inst_path, new_md)
    changes = [f"removed Gemini CLI integration from {settings_path} and {inst_path}"]
    if "skill" in restore.get("selection", ["skill"]):
        restore_skills_dir("gemini", spec["skills_dir"], restore, changes)
    remaining = [
        slug for slug in restore.get("backed_up_skills", [])
        if (SKILL_BACKUP_DIR / "gemini" / slug).exists() or (SKILL_BACKUP_DIR / "gemini" / slug).is_symlink()
    ]
    unrestored_links = [
        slug for slug, target in restore.get("previous_skill_symlinks", {}).items()
        if not (spec["skills_dir"] / slug).is_symlink() or os.readlink(spec["skills_dir"] / slug) != target
    ]
    if remaining or unrestored_links:
        raise RuntimeError("Gemini CLI 技能原件尚未全部还原；已保留恢复记录和备份，请先核对。")
    if not restore.get("gemini_skills_dir_existed") and spec["skills_dir"].is_dir() \
            and not any(spec["skills_dir"].iterdir()):
        spec["skills_dir"].rmdir()
    forget_restore("gemini")
    return {"id": "gemini", "state": "unmanaged", "changes": changes}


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


def reconcile_skills(agent_id, spec, restore, changes):
    if "skills_dir" not in spec:
        return
    if "skill" in restore["selection"]:
        sync_skills_into_dir(agent_id, spec["skills_dir"], restore, changes)
    elif "managed_skills" in restore:
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        for key in ("managed_skills", "previous_skill_symlinks", "backed_up_skills"):
            restore.pop(key, None)


def integration_files(aid, spec):
    paths = set(restore_record_paths(aid))
    paths.update(spec[k] for k in ("instructions", "hooks_path", "mcp_path") if k in spec)
    if aid == "claude-desktop":
        paths.add(_agent_mcp_path(aid, spec, load_restore(aid)))
    if aid == "antigravity":
        paths.update(spec["plugin_dir"] / name for name in
                     ("plugin.json", "hooks.json", "mcp_config.json", "rules/unified-memory.md", *AGY_HOOK_FILES))
        paths.add(spec["legacy_gemini_md"])
    if aid == "gemini":
        paths.add(spec["mcp_path"].parent / "config/plugins/unified-memory/rules/unified-memory.md")
        paths.add(restore_record_paths("antigravity")[0])
    return paths


def client_revision(aid, spec):
    # No file contents or credentials are sent to the editor.
    digest = sha256(activation_policy.activation_mode().encode())
    paths = integration_files(aid, spec)
    # A Gemini-owned instruction can be created by the previous row of this batch.
    # It is read by Antigravity, but never removed as a legacy plugin rule.
    if aid == "antigravity":
        paths.add(config_base_dir() / "antigravity-desktop-quiet")
        legacy = spec["legacy_gemini_md"]
        if not legacy.exists() or (legacy.is_file() and GEMINI_MD_OWNER in legacy.read_text(encoding="utf-8")):
            paths.discard(legacy)
    if "skills_dir" in spec:
        paths.update((spec["skills_dir"], SKILLS_DIR, skills_hub.disabled_path(SKILLS_DIR)))
    for path in sorted(paths):
        digest.update(str(path).encode())
        try:
            stat = path.stat()
            digest.update(str((stat.st_ino, stat.st_size, stat.st_mtime_ns, path.resolve())).encode())
        except OSError as exc:
            digest.update(str(exc.errno).encode())
    return digest.hexdigest()


def client_defaults(home=None):
    """Machine-local defaults. The revision protects a saved draft and one-click enrollment."""
    path = config_base_dir(home=home) / "client-defaults.json"
    if path.is_symlink():
        raise ValueError("全局配置不能使用符号链接。")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {"selection": list(profiles.DEFAULT_SELECTION), "revision": "initial-start-stop-quiet-review"}
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("无法识别全局配置版本。")
    return {"selection": profiles.defaults(profiles.saved_selection(value.get("selection"))), "revision": sha256(raw).hexdigest()}


def save_client_defaults(items, revision, home=None):
    selected = profiles.defaults(items)
    with integration_lock():
        if client_defaults(home)["revision"] != revision:
            raise ValueError("全局配置已变化，请刷新后再保存。")
        path = config_base_dir(home=home) / "client-defaults.json"
        atomic_write(path, json.dumps({"version": 1, "selection": selected}, indent=2) + "\n")


def client_plan(aid, spec, requested=None, *, info=None):
    info = info or inspect_agent(aid, spec)
    if info.get("blocked"):
        raise ValueError("；".join(info["issues"]))
    if requested is None:
        if info["enrolled"] and not info["selection"]:
            raise ValueError("无法确认原有接入项，请显式选择组件。")
        requested = info["selection"] or profiles.project(client_defaults()["selection"], info["supported"])
        if not requested:
            raise ValueError(f"{spec['name']} 不支持当前全局配置，请单独选择接入项。")
    selected = profiles.selection(aid, spec, requested)
    return {"id": aid, "selection": selected, "previous": info["selection"],
            "events": profiles.event_plan(aid, selected, activation_policy.skill_only()),
            "previous_events": info["observed_events"], "revision": client_revision(aid, spec),
            "current_state": info["state"], "issues": info["issues"]}


def check_revision(aid, spec, revision):
    if revision is not None and revision != client_revision(aid, spec):
        raise ValueError(f"{spec['name']} 配置已变化，请刷新后重新预览。")


@contextmanager
def config_recovery(aid, spec):
    """Rollback ordinary configuration writes. Skill swaps have their own manifest and recovery record."""
    originals = {}
    for path in integration_files(aid, spec):
        dest = path.resolve()
        if dest.is_file():
            originals[dest] = (dest.read_bytes(), dest.stat().st_mode & 0o777)
        elif not dest.exists():
            originals[dest] = (None, None)
    try:
        yield
    except Exception:
        for dest, (before, mode) in originals.items():
            if dest.is_file() and dest.read_bytes() == before:
                continue
            if before is None:
                dest.unlink(missing_ok=True)
            else:
                atomic_write(dest, before.decode("utf-8"))
                dest.chmod(mode)
        raise


def connect_agent(agent_id, spec, dry_run=False, *, components=None, revision=None, replace_existing=False):
    if dry_run:
        return {**client_plan(agent_id, spec, components), "dry_run": True}
    with integration_lock():
        check_revision(agent_id, spec, revision)
        info = inspect_agent(agent_id, spec)
        plan = client_plan(agent_id, spec, components, info=info)
        selected = plan["selection"]
        restore = load_restore(agent_id)
        if "instructions" in info["components"] and info["components"]["instructions"]["state"] == "modified":
            raise ValueError(f"{spec['name']} 托管指令已被手动修改，请先核对。")
        if "mcp" in selected and info["components"]["mcp"]["state"] in ("drifted", "off") and (restore or not replace_existing):
            path = spec["mcp_path"]
            if spec.get("mcp_type") == "json":
                entry = read_json_mcp(path).get("mcpServers", {}).get(spec["mcp_key"])
                if entry is not None and not is_our_agy_mcp(entry):
                    raise ValueError(f"{spec['name']} 已有同名 MCP 服务，请先核对 {path}")
            elif spec.get("mcp_type") == "toml":
                loc = locate_toml_mcp(without_toml_markers(path.read_text(encoding="utf-8")), path) if path.exists() else None
                if loc and loc["main"] and not is_our_mcp_entry(*parse_toml_mcp_section(toml_range_text(loc, loc["main"]))):
                    raise ValueError(f"{spec['name']} 已有同名 MCP 服务，请先核对 {path}")
        with config_recovery(agent_id, spec) if components is not None or revision is not None else nullcontext():
            changes = []
            if (components is not None and restore and agent_id in profiles.EVENTS
                    and set(selected).intersection(profiles.BASE) == set(plan["previous"]).intersection(profiles.BASE)
                    and set(selected) != set(plan["previous"]) and info["state"] == "managed"
                    and "mcp" in selected):
                # Editing hook preferences must not re-sync unrelated rules or skills.
                restore["selection"] = selected
                if plan["events"]:
                    ensure_stable_shims()
                if agent_id == "antigravity":
                    _check_agy_plugin_dirs(spec)
                    if plan["events"]:
                        manifest = spec["plugin_dir"] / "plugin.json"
                        if not manifest.exists():
                            atomic_write(manifest, desired_agy_plugin_files(spec)["plugin.json"])
                    changes.extend(f"updated {p}" for p in install_agy_hooks(spec["plugin_dir"], restore))
                elif agent_id == "gemini":
                    path = spec["mcp_path"]
                    data = read_json_mcp(path)
                    _validate_gemini_settings(data, path)
                    merge_events(data, agent_id, plan["events"])
                    if not data.get("hooks") and not restore.get("hooks_key_existed", False):
                        data.pop("hooks", None)
                    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                    _write_gemini_file(path, new)
                    restore["gemini_settings_hash"] = sha256_text(new)
                    changes.append(f"updated hooks in {path}")
                else:
                    apply_agent_hooks(agent_id, spec, restore, changes)
                save_restore(agent_id, restore)
                result = {"id": agent_id, "changes": changes or ["saved preferences"]}
            elif "mcp" not in selected:
                if "mcp" in plan["previous"]:
                    changes.extend(_disconnect_locked(agent_id, spec)["changes"])
                    restore = {}
                restore["selection"] = selected
                if agent_id == "antigravity":
                    _check_agy_plugin_dirs(spec)
                    manifest = spec["plugin_dir"] / "plugin.json"
                    if not manifest.exists():
                        atomic_write(manifest, desired_agy_plugin_files(spec)["plugin.json"])
                        restore["plugin_manifest_created"] = True
                reconcile_skills(agent_id, spec, restore, changes)
                restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
                save_restore(agent_id, restore)
                result = {"id": agent_id, "changes": changes or ["already up to date"]}
            else:
                restore["selection"] = selected
                result = _connect_locked(agent_id, spec, restore)
            after = inspect_agent(agent_id, spec)
            result.update(state=after["state"], selection=selected, events=after["events"])
            if after["issues"]:
                result["issues"] = after["issues"]
            return result


def _connect_locked(agent_id, spec, restore):
    changes = []
    selected = restore["selection"]
    if agent_id == "gemini":
        result = connect_gemini(spec, restore)
        reconcile_agy_rule_after_gemini(result["changes"])
        return result
    for changed in ensure_stable_shims():
        changes.append(f"wrote launcher {changed}")
    if spec.get("mode") == "agy_plugin":
        _check_agy_plugin_dirs(spec)
        pdir = spec["plugin_dir"]
        expected = desired_agy_plugin_files(spec)
        rule = pdir / "rules/unified-memory.md"
        if rule.is_symlink():
            raise ValueError(f"Antigravity 插件规则是符号链接：{rule}")
        if rule.is_file() and restore.get("agy_rule_hash"):
            current_rule = rule.read_text(encoding="utf-8")
            if current_rule != expected["rules/unified-memory.md"] and sha256_text(current_rule) != restore["agy_rule_hash"]:
                raise ValueError(f"Antigravity 插件规则已有手工修改，请核对后再接入：{rule}")
        hooks_path = pdir / "hooks.json"
        if hooks_path.exists():
            _read_json_object(hooks_path, "Antigravity hooks 配置")
        configure_agy_mcp(spec, changes, connect=True)
        if "instructions" not in selected:
            expected.pop("rules/unified-memory.md")
            if restore.pop("agy_rule_hash", None) and rule.exists():
                rule.unlink()
                changes.append(f"removed {rule}")
        if not ({"instructions", "skill"} & set(selected) or set(profiles.HOOKS) & set(selected)):
            expected.pop("plugin.json")
        for rel, content in expected.items():
            dest = pdir / rel
            if not dest.is_file() or dest.read_text(encoding="utf-8") != content:
                atomic_write(dest, content)
                changes.append(f"wrote {dest}")
        # Persist rule ownership before later config operations can fail.
        if "instructions" in selected:
            restore["agy_rule_hash"] = sha256_text(expected["rules/unified-memory.md"])
        save_restore(agent_id, restore)
        changes.extend(f"wrote {path}" for path in install_agy_hooks(pdir, restore))
        reconcile_skills(agent_id, spec, restore, changes)
        if "instructions" in selected:
            _cleanup_legacy_agy_loose_files(spec, changes)
        restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
        save_restore(agent_id, restore)
        return {"id": agent_id, "changes": changes or ["already up to date"]}

    inst_path = spec.get("instructions")
    mcp_path = _agent_mcp_path(agent_id, spec, restore)

    if spec.get("mode") == "dsh_patch":
        configure_dsh(spec, restore, changes, connect=True)
    elif inst_path is not None and "instructions" not in selected:
        if restore.get("instructions_block_hash") and inst_path.is_file():
            if inst_path.is_symlink():
                raise ValueError(f"指令是符号链接：{inst_path}")
            current = inst_path.read_text(encoding="utf-8")
            parsed = extract_managed_md(current, inst_path)
            if parsed:
                _write_gemini_file(inst_path, remove_instruction_text(parsed, restore, current))
                changes.append(f"removed managed block from {inst_path}")
        for key in ("instructions_existed", "instructions_backup", "instructions_block_hash"):
            restore.pop(key, None)
    elif inst_path is not None:
        if inst_path.is_symlink():
            raise RuntimeError(f"{inst_path} is a symlink; remove or convert it to a regular file first.")
        existed_before = inst_path.is_file()
        orig_text = inst_path.read_text(encoding="utf-8") if existed_before else ""
        if "instructions_existed" not in restore:
            restore["instructions_existed"] = existed_before
            if existed_before:
                restore["instructions_backup"] = orig_text

        working_text = orig_text
        parsed = extract_managed_md(working_text, inst_path)
        if parsed is None:
            prefix = working_text.rstrip("\n")
            new_text = f"{prefix}\n\n{desired_agent_instructions(agent_id)}\n" if prefix else f"{desired_agent_instructions(agent_id)}\n"
            if new_text != orig_text:
                atomic_write(inst_path, new_text)
                changes.append(f"injected managed block into {inst_path}")
        else:
            rebuilt = parsed[0] + desired_agent_instructions(agent_id) + parsed[2]
            if rebuilt != orig_text:
                atomic_write(inst_path, rebuilt)
                changes.append(f"updated managed block in {inst_path}")
        restore["instructions_block_hash"] = sha256_text(desired_agent_instructions(agent_id))

    # 2. MCP config
    if spec.get("mcp_type") == "json":
        data = read_json_mcp(mcp_path)
        if agent_id in {"workbuddy", "claude-desktop"} and "mcp_had_previous" not in restore:
            restore["mcp_file_existed"] = mcp_path.exists()
            restore["mcp_servers_existed"] = "mcpServers" in data
        if agent_id == "claude-desktop":
            restore["mcp_path"] = str(mcp_path)
        servers = data.setdefault("mcpServers", {})
        desired = desired_json_mcp(spec)
        if "mcp_had_previous" not in restore:
            if spec["mcp_key"] in servers and not (agent_id == "cursor" and servers[spec["mcp_key"]] == desired):
                restore["mcp_had_previous"] = True
                restore["previous_mcp"] = servers[spec["mcp_key"]]
            else:
                restore["mcp_had_previous"] = False
            save_restore(agent_id, restore)  # Preserve the pre-connect entry before replacing it.
        if servers.get(spec["mcp_key"]) != desired:
            servers[spec["mcp_key"]] = desired
            atomic_write(mcp_path.resolve(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            changes.append(f"updated mcpServers.{spec['mcp_key']} in {mcp_path}")
    elif spec.get("mcp_type") == "toml":
        toml_text = mcp_path.read_text(encoding="utf-8") if mcp_path.is_file() else ""
        orig_toml = toml_text
        toml_text = restore_legacy_codex_memories(toml_text, restore)
        if toml_text != orig_toml:
            changes.append(f"restored the previous Codex memory setting in {mcp_path}")
        restore.pop("previous_codex_features_memories", None)

        block = desired_toml_block()
        exp_cmd, exp_args = desired_mcp_args()
        toml_text = without_toml_markers(toml_text)
        loc = locate_toml_mcp(toml_text, mcp_path)
        if loc is None or loc["main"] is None:
            prefix = toml_text.rstrip("\n")
            toml_text = f"{prefix}\n\n{block}\n" if prefix else f"{block}\n"
            changes.append(f"added {TOML_SECTION_HEADER} to {mcp_path}")
        else:
            main_text = toml_range_text(loc, loc["main"])
            cur_cmd, cur_args = parse_toml_mcp_section(main_text)
            if "toml_had_previous" not in restore and cur_cmd and not is_our_mcp_entry(cur_cmd, cur_args):
                restore["toml_had_previous"] = True
                restore["previous_toml_section"] = main_text.rstrip("\n")
            if cur_cmd != exp_cmd or cur_args != exp_args or not codex_env_configured(main_text):
                toml_text = replace_toml_main(loc, updated_toml_main(main_text, exp_cmd, exp_args))
                changes.append(f"updated {TOML_SECTION_HEADER} in {mcp_path}")
        if toml_text != orig_toml:
            validate_toml_change(orig_toml, toml_text, mcp_path)
            atomic_write(mcp_path, toml_text)
        restore["expected_mcp_cmd"] = exp_cmd
        restore["expected_mcp_args"] = exp_args

    # 2b. Deterministic client hooks (session context + post-turn write check)
    if spec.get("hooks_path") is not None:
        apply_agent_hooks(agent_id, spec, restore, changes)

    reconcile_skills(agent_id, spec, restore, changes)

    restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
    save_restore(agent_id, restore)

    return {"id": agent_id, "state": "managed", "changes": changes or ["already up to date"]}


def set_activation_mode(mode, home=None):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with (STATE_DIR / "activation.lock").open("a+", encoding="utf-8") as handle:
        lock_file(handle.fileno())
        try:
            return _set_activation_mode(mode, home=home)
        finally:
            unlock_file(handle.fileno())


def _set_activation_mode(mode, home=None):
    # Capture targets before changing expected templates. Do not connect new clients.
    targets, errors = [], []
    for aid, spec in agent_specs(home=home).items():
        if any(path.is_file() for path in restore_record_paths(aid)):
            targets.append((aid, spec))
            continue
        try:
            components = inspect_agent(aid, spec)["components"]
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append({"id": aid, "error": str(exc)})
            continue
        # Missing hooks count as compliant in skill-only mode, not as enrollment.
        # An unrelated MCP entry may be drifted; do not take it over implicitly.
        if any(components.get(name, {}).get("state") == "managed" for name in ("mcp", "instructions")):
            targets.append((aid, spec))
    with integration_lock():
        activation_policy.save_activation_mode(mode)
    results = []
    try:
        refresh_stock_library_docs(fix=True, only="skills/unified-memory/SKILL.md")
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append({"id": "library-skill", "error": str(exc)})
    for aid, spec in targets:
        try:
            results.append(connect_agent(aid, spec))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append({"id": aid, "error": str(exc)})
    # Retain the requested policy if a client fails. Hooks/MCP consult it live.
    return {"mode": mode, "results": results, "errors": errors,
            "restart_required": True}


def disconnect_agent(agent_id, spec, force=False, *, revision=None):
    with integration_lock():
        check_revision(agent_id, spec, revision)
        with config_recovery(agent_id, spec) if revision is not None else nullcontext():
            return _disconnect_locked(agent_id, spec, force)


def _disconnect_locked(agent_id, spec, force=False):
    changes = []
    restore = load_restore(agent_id)
    selected = restore.get("selection", profiles.ORDER)
    if "mcp" not in selected:
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        if agent_id == "antigravity" and restore.get("plugin_manifest_created"):
            manifest = spec["plugin_dir"] / "plugin.json"
            if manifest.is_file() and manifest.read_text() == desired_agy_plugin_files(spec)["plugin.json"]:
                manifest.unlink()
        forget_restore(agent_id)
        return {"id": agent_id, "state": "unmanaged", "changes": changes}
    if agent_id == "gemini":
        result = disconnect_gemini(spec, restore, force=force)
        reconcile_agy_rule_after_gemini(result["changes"])
        return result
    if spec.get("mode") == "agy_plugin":
        _check_agy_plugin_dirs(spec)
        pdir = spec["plugin_dir"]
        rule_path = pdir / "rules" / "unified-memory.md"
        if rule_path.is_file():
            saved_hash = restore.get("agy_rule_hash")
            cur_hash = sha256_text(rule_path.read_text(encoding="utf-8"))
            if saved_hash and cur_hash != saved_hash and not force:
                raise RuntimeError(
                    f"Managed rule in {rule_path} was edited manually; reconcile or re-run with --force."
                )
        configure_agy_mcp(spec, changes, connect=False)
        if "skill" in selected:
            restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        if pdir.exists():
            install_agy_hooks(pdir, {"selection": []})
            # Only remove known plugin files. Restored skills and other user
            # files must survive even when they are inside the plugin tree.
            files = []
            plugin = pdir / "plugin.json"
            if plugin.is_file() and plugin.read_text(encoding="utf-8") == desired_agy_plugin_files(spec)["plugin.json"]:
                files.append("plugin.json")
            if "instructions" in selected and restore.get("agy_rule_hash"):
                files.append("rules/unified-memory.md")
            if not (pdir / "hooks.json").exists():
                files.extend(rel for rel in AGY_HOOK_FILES if (pdir / rel).is_file()
                             and (pdir / rel).read_bytes() == (FRAMEWORK_ROOT / rel).read_bytes())
            for relative in files:
                (pdir / relative).unlink(missing_ok=True)
            for directory in (pdir / "scripts", pdir / "rules", spec["skills_dir"], pdir):
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
            changes.append(f"removed Antigravity plugin {pdir}")
        _cleanup_legacy_agy_loose_files(spec, changes)
        forget_restore(agent_id)
        return {"id": agent_id, "state": "unmanaged", "changes": changes or ["nothing to remove"]}

    inst_path = spec.get("instructions")
    mcp_path = _agent_mcp_path(agent_id, spec, restore)

    if spec.get("mode") == "dsh_patch":
        configure_dsh(spec, restore, changes, connect=False, force=force)
    elif "instructions" in selected and inst_path is not None and inst_path.is_file() and not inst_path.is_symlink():
        text = inst_path.read_text(encoding="utf-8")
        parsed = extract_managed_md(text, inst_path)
        if parsed is not None:
            saved_hash = restore.get("instructions_block_hash")
            if saved_hash and sha256_text(parsed[1]) != saved_hash and not force:
                raise RuntimeError(
                    f"Managed block in {inst_path} was edited manually; reconcile or re-run with --force."
                )
            cleaned = strip_block(parsed[0], parsed[2])
            if not cleaned and not restore.get("instructions_existed", True):
                inst_path.unlink()
                changes.append(f"removed empty {inst_path}")
            else:
                atomic_write(inst_path, cleaned)
                changes.append(f"removed managed block from {inst_path}")

    if spec.get("mcp_type") == "json" and mcp_path.is_file():
        data = read_json_mcp(mcp_path)
        servers = data.get("mcpServers") or {}
        if spec["mcp_key"] in servers:
            current = servers[spec["mcp_key"]]
            if agent_id == "workbuddy":
                ours = current == desired_json_mcp(spec)
            else:
                ours = current == desired_json_mcp(spec) or (
                    isinstance(current, dict) and is_our_mcp_entry(current.get("command"), current.get("args")))
            if not ours and not force:
                if not restore:
                    return {"id": agent_id, "state": "unmanaged", "changes": ["nothing to remove"]}
                raise RuntimeError(f"{spec['name']} 的同名服务配置已更改，请先核对 {mcp_path}，或加 --force 移除")
            if restore.get("mcp_had_previous"):
                servers[spec["mcp_key"]] = restore["previous_mcp"]
                changes.append(f"restored previous mcpServers.{spec['mcp_key']} in {mcp_path}")
            else:
                del servers[spec["mcp_key"]]
                changes.append(f"removed mcpServers.{spec['mcp_key']} from {mcp_path}")
            if not servers and restore.get("mcp_servers_existed") is False:
                data.pop("mcpServers")
            if not data and restore.get("mcp_file_existed") is False:
                mcp_path.resolve().unlink()
            else:
                atomic_write(mcp_path.resolve(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    elif spec.get("mcp_type") == "toml" and mcp_path.is_file():
        orig_toml = mcp_path.read_text(encoding="utf-8")
        text = without_toml_markers(orig_toml)
        loc = locate_toml_mcp(text, mcp_path)
        if loc is not None and loc["main"] is not None:
            cur_cmd, cur_args = parse_toml_mcp_section(toml_range_text(loc, loc["main"]))
            exp_cmd = restore.get("expected_mcp_cmd")
            exp_args = restore.get("expected_mcp_args")
            if exp_cmd and (cur_cmd != exp_cmd or cur_args != exp_args) and not force:
                raise RuntimeError(
                    f"TOML section {TOML_SECTION_HEADER} in {mcp_path} was edited manually; reconcile or re-run with --force."
                )
            if not exp_cmd and not is_our_mcp_entry(cur_cmd, cur_args) and not force:
                # Never connected here (or the restore record is gone): the table is the user's own.
                changes.append(f"kept {TOML_SECTION_HEADER} in {mcp_path}: not written by Unified Memory")
            elif restore.get("toml_had_previous") and restore.get("previous_toml_section"):
                prev_sec = without_toml_markers(restore["previous_toml_section"]).strip()
                text = replace_toml_main(loc, prev_sec)
                changes.append(f"restored previous {TOML_SECTION_HEADER} in {mcp_path}")
            else:
                # Our table plus the subtables Codex added for it (tool approvals); nothing else.
                text = remove_toml_ranges(loc, [loc["main"], *loc["subs"]])
                changes.append(f"removed {TOML_SECTION_HEADER} from {mcp_path}")
        restored_text = restore_legacy_codex_memories(text, restore)
        if restored_text != text:
            changes.append(f"restored the previous Codex memory setting in {mcp_path}")
        text = restored_text
        if text != orig_toml:
            validate_toml_change(orig_toml, text, mcp_path)
            atomic_write(mcp_path, text)

    if spec.get("hooks_path") is not None:
        remove_agent_hooks(agent_id, spec, restore, changes)

    if "skills_dir" in spec and "skill" in selected:
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)

    forget_restore(agent_id)

    return {"id": agent_id, "state": "unmanaged", "changes": changes or ["nothing to remove"]}


def set_skill_enabled(target_folder, enabled, home=None, client=""):
    """Enable or disable a skill (or 'all') and automatically re-sync connected agents."""
    hub = discover_hub_skills()
    known = {item["folder"] for item in hub}
    if target_folder != "all" and target_folder not in known:
        raise ValueError(f"Unknown skill '{target_folder}'.")

    cid = skills_hub.normalize_client_id(client)
    if client and not cid:
        raise ValueError(f"Unknown skill client: {client}")
    slugs = known if target_folder == "all" else {target_folder}
    if target_folder == "all" and not enabled:
        slugs.discard("unified-memory")
    with skills_hub.skill_lock():
        skills_hub.set_enabled(SKILLS_DIR, slugs, enabled, cid, reset=target_folder == "all")

    # A single on-demand skill alone does not enroll the client in MCP or hooks.
    synced_agents = []
    specs = agent_specs(home=home)
    for aid, spec in specs.items():
        if "skills_dir" not in spec or (cid and aid != cid):
            continue
        components = inspect_agent(aid, spec)["components"]
        if components["skill"]["state"] != "off" and (any(path.is_file() for path in restore_record_paths(aid)) or any(
            components.get(name, {}).get("state") == "managed" for name in ("mcp", "instructions")
        )):
            connect_agent(aid, spec)
            synced_agents.append(aid)
    return {"skill": target_folder, "enabled": enabled, "synced_agents": synced_agents}


def inspect_skills_matrix(home=None):
    """Return full list of hub skills with per-agent attachment states."""
    hub = discover_hub_skills()
    specs = agent_specs(home=home)
    out = []
    manifest = skills_hub.load_manifest()
    disabled = {aid: skills_hub.disabled_skills(SKILLS_DIR, aid) for aid in specs}
    for item in hub:
        slug = item["folder"]
        src = SKILLS_DIR / slug
        per_agent = {}
        for aid, spec in specs.items():
            if "skills_dir" not in spec:
                continue
            dest = spec["skills_dir"] / slug
            per_agent[aid] = skills_hub.inspect_entry(dest, src, manifest)
        out.append({**item, "agents": per_agent,
                    "enabled_by_client": {aid: slug not in disabled[aid] for aid in per_agent}})
    return out


def check_library_integrity(memory_root=MEMORY_ROOT, allow_user_managed=True, library_id="personal"):
    """Run bidirectional index <-> disk and syntax checks on a memory library."""
    from memory_library import Library

    root = Path(memory_root).expanduser().resolve()
    findings = []
    area_prefix = "" if library_id == "personal" else f"{library_id}:"
    lib = Library(root, library_id, allow_user_managed=allow_user_managed, library_id=library_id,
                  role="personal" if library_id == "personal" else "shared")
    raw_index, topics = lib.read_index(enrich=False)

    missing_topics = [p for p in topics if not (root / p).is_file()]
    if missing_topics:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Missing indexed files: {missing_topics}"}
        )

    disk_files = sorted(
        p.relative_to(root).as_posix()
        for folder in ("constraints", "methods", "preferences", "projects", "archive")
        if (root / folder).is_dir()
        for p in (root / folder).glob("*.md")
        if p.name != "README.md" and not sync_git.is_conflict_filename(p.name)
    )
    orphan_files = [p for p in disk_files if p not in topics]
    if orphan_files:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Unindexed disk files: {orphan_files}"}
        )

    unparsed_bullets = []
    current_layer = ""
    for lineno, line in enumerate(raw_index.splitlines(), start=1):
        if line.startswith("#"):
            m = INDEX_LAYER_RE.match(line)
            current_layer = m.group(1) if m else ""
            continue
        if current_layer and BULLET_LINK_PREFIX_RE.match(line) and not INDEX_LINK_RE.match(line):
            unparsed_bullets.append(f"L{lineno}: {line.strip()[:80]}")
    if unparsed_bullets:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Malformed index bullets: {unparsed_bullets}"}
        )

    if allow_user_managed:
        _, unreadable = lib.list()
        if unreadable:
            findings.append(
                {"area": f"{area_prefix}user-managed", "severity": "error", "detail": f"Unreadable entries: {unreadable}"}
            )

    conflicts = sync_git.find_conflict_files(root)
    if conflicts:
        findings.append(
            {
                "area": f"{area_prefix}sync-conflict",
                "severity": "warn",
                "detail": f"Unresolved sync conflict copies: {conflicts}",
            }
        )

    return len(topics), len(disk_files), findings


def mount_list(home=None):
    """List personal library and all configured mounted libraries with Git sync status."""
    issues = []
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home, include_disabled=True, issues=issues)
    out = []
    for lib in libs:
        path = lib["path"]
        exists = path.is_dir() and (path / "MEMORY.md").is_file()
        sync_cfg = lib.get("sync") or {}
        st = sync_git.git_status(
            path,
            remote=sync_cfg.get("remote") or "origin",
            branch=sync_cfg.get("branch") or "",
        ) if path.is_dir() else {"is_repo": False, "conflicts": []}
        item = {
            "id": lib["id"],
            "label": lib["label"],
            **(library_descriptions(lib) if exists else {"description": ""}),
            "path": str(path),
            "role": lib["role"],
            "mode": lib["mode"],
            "layers": list(lib["layers"]),
            "allow_user_managed": bool(lib["allow_user_managed"]),
            "enabled": bool(lib["enabled"]),
            "available": exists,
            "sync": sync_cfg or None,
            "git": st,
        }
        if not exists:
            item["issue"] = {
                "code": "unavailable",
                "message": library_unavailable_reason(path) or "library is unavailable",
            }
        out.append(item)
    # Entries that could not be resolved stay visible instead of silently disappearing.
    for issue in issues:
        out.append(
            {
                "id": issue["id"],
                "path": issue["path"],
                "available": False,
                "issue": {"code": issue["code"], "message": issue["message"]},
            }
        )
    return out


def _mount_description_arg(text):
    try:
        return normalize_description(text)
    except ValueError as exc:
        # argparse's default ValueError includes the original, possibly sensitive value.
        raise argparse.ArgumentTypeError(str(exc)) from exc


def mount_add(
    mount_id,
    path,
    *,
    label="",
    description="",
    mode="ro",
    layers=None,
    git_url="",
    remote="origin",
    branch="",
    auto_commit=True,
    auto_push=False,
    role="shared",
    home=None,
):
    """Mount an existing or remote Git shared memory library."""
    mid = validate_mount_id(mount_id)
    description = normalize_description(description)
    mpath = validate_library_path(path)
    mode = str(mode or "ro").strip().lower()
    if mode not in {"ro", "rw"}:
        raise ValueError("mode must be 'ro' or 'rw'.")
    role = str(role or "shared").strip().lower()
    if role not in {"shared", "personal"}:
        raise ValueError("role must be 'shared' or 'personal'.")
    resolved_layers = normalize_layers(
        layers,
        default=ALL_LAYERS if role == "personal" else DEFAULT_SHARED_LAYERS,
    )

    def check_mount_free(cfg):
        if any(item.get("id") == mid for item in cfg["mounts"]):
            raise ValueError(f"Mount '{mid}' already exists. Use 'mount update' or remove it first.")
        if mpath == MEMORY_ROOT:
            raise ValueError("Mount path cannot be the same as the personal memory root.")
        for item in cfg["mounts"]:
            try:
                taken = validate_library_path(item["path"]) if item.get("path") else None
            except (ValueError, TypeError, OSError):
                continue
            if taken == mpath:
                raise ValueError(f"Path already mounted: {mpath}")

    check_mount_free(load_mounts_config(home=home))

    cloned = False
    if git_url and (not mpath.exists() or not any(mpath.iterdir())):
        clone_info = sync_git.clone_repo(git_url, mpath, branch=branch)
        branch = branch or clone_info["branch"]
        cloned = True

    if not (mpath / "MEMORY.md").is_file():
        if mode == "ro" and not git_url and mpath.exists() and any(mpath.iterdir()):
            raise ValueError(f"MEMORY.md not found in read-only directory: {mpath}")
        initialize_library(target_root=mpath, shared=(role == "shared"))

    sync_cfg = None
    if git_url or sync_git.is_git_repo(mpath):
        info = sync_git.ensure_repo(
            mpath,
            remote_url=git_url,
            remote=remote or "origin",
            branch=branch or "main",
            writable=mode == "rw",
        )
        sync_cfg = {
            "driver": "git",
            "remote": info["remote"],
            "branch": branch or info["branch"],
            "remote_url": info["remote_url"],
            "auto_commit": bool(auto_commit and mode == "rw"),
            "auto_push": bool(auto_push and mode == "rw"),
        }

    entry = {
        "id": mid,
        "label": (label or mid).strip(),
        "description": description,
        "path": str(mpath),
        "role": role,
        "mode": mode,
        "layers": resolved_layers,
        "enabled": True,
        "sync": sync_cfg,
    }
    def append_entry(cfg):
        check_mount_free(cfg)  # re-check: another process may have mounted while we cloned
        cfg["mounts"].append(entry)

    update_mounts_config(append_entry, home=home)
    return {"mounted": entry, "cloned": cloned}


def mount_config_revision(home=None):
    """Identify the exact mount settings reviewed by a manager form."""
    return sha256(repr(config_signature(home=home)).encode()).hexdigest()


def _check_mount_revision(expected_signature, home):
    if expected_signature is not None and expected_signature != mount_config_revision(home):
        raise ValueError("挂载设置已变化，请刷新后重新核对。")


def mount_update(
    mount_id,
    *,
    label=None,
    description=None,
    mode=None,
    layers=None,
    enabled=None,
    remote_url=None,
    remote=None,
    branch=None,
    auto_commit=None,
    auto_push=None,
    home=None,
    expected_signature=None,
):
    """Update settings of an existing mounted shared library."""
    mid = validate_mount_id(mount_id)

    def apply(cfg):
        _check_mount_revision(expected_signature, home)
        target = None
        for item in cfg["mounts"]:
            if item.get("id") == mid:
                target = item
                break
        if target is None:
            raise ValueError(f"Mount '{mid}' not found.")

        if label is not None:
            target["label"] = label.strip() or mid
        if description is not None:
            target["description"] = normalize_description(description)
        if mode is not None:
            m = mode.strip().lower()
            if m not in {"ro", "rw"}:
                raise ValueError("mode must be 'ro' or 'rw'.")
            target["mode"] = m
        if layers is not None:
            target["layers"] = normalize_layers(layers)
        if enabled is not None:
            target["enabled"] = bool(enabled)

        if any(v is not None for v in (remote_url, remote, branch, auto_commit, auto_push)):
            cur_sync = dict(target.get("sync") or {"driver": "git", "remote": "origin", "branch": "main", "auto_commit": True, "auto_push": False})
            if remote is not None:
                cur_sync["remote"] = remote.strip() or "origin"
            if branch is not None:
                cur_sync["branch"] = branch.strip()
            if remote_url is not None:
                cur_sync["remote_url"] = remote_url.strip()
            if auto_commit is not None:
                cur_sync["auto_commit"] = bool(auto_commit)
            if auto_push is not None:
                cur_sync["auto_push"] = bool(auto_push)
            info = sync_git.ensure_repo(
                Path(target["path"]),
                remote_url=cur_sync.get("remote_url") or "",
                remote=cur_sync.get("remote") or "origin",
                branch=cur_sync.get("branch") or "main",
                writable=target["mode"] == "rw",
            )
            cur_sync["branch"] = cur_sync.get("branch") or info["branch"]
            cur_sync["remote_url"] = info["remote_url"]
            target["sync"] = cur_sync

        return {"updated": target}

    return update_mounts_config(apply, home=home)


def mount_remove(mount_id, home=None, *, expected_signature=None):
    """Unmount a shared library from mounts.json without deleting local files."""
    mid = validate_mount_id(mount_id)

    def apply(cfg):
        _check_mount_revision(expected_signature, home)
        before = len(cfg["mounts"])
        cfg["mounts"] = [item for item in cfg["mounts"] if item.get("id") != mid]
        if len(cfg["mounts"]) == before:
            raise ValueError(f"Mount '{mid}' not found.")

    update_mounts_config(apply, home=home)
    return {"removed": mid, "files_preserved": True}


def setup_library_sync(
    library_id="personal",
    *,
    remote_url="",
    remote="origin",
    branch="main",
    auto_commit=True,
    auto_push=False,
    home=None,
):
    """Initialize Git and configure remote sync settings for personal or a mounted library."""
    libs = {lib["id"]: lib for lib in resolve_libraries(primary_root=MEMORY_ROOT, home=home, include_disabled=True)}
    if library_id not in libs:
        raise ValueError(f"Unknown library '{library_id}'. Available: {', '.join(libs)}")
    lib = libs[library_id]
    info = sync_git.ensure_repo(
        lib["path"],
        remote_url=remote_url,
        remote=remote or "origin",
        branch=branch or "main",
        writable=lib["mode"] == "rw",
    )
    sync_cfg = {
        "driver": "git",
        "remote": info["remote"],
        "branch": branch or info["branch"],
        "remote_url": info["remote_url"],
        "auto_commit": bool(auto_commit and lib["mode"] == "rw"),
        "auto_push": bool(auto_push and lib["mode"] == "rw"),
    }
    def apply(cfg):
        if library_id == "personal":
            cfg["personal_sync"] = sync_cfg
        else:
            for item in cfg["mounts"]:
                if item.get("id") == library_id:
                    item["sync"] = sync_cfg
                    break

    update_mounts_config(apply, home=home)
    return {"library": library_id, "repo": info, "sync": sync_cfg}


def rebuild_library_index(target="personal", home=None):
    """Deterministically rebuild MEMORY.md for one library or all enabled libraries."""
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home)
    if target == "all":
        selected = libs
    else:
        selected = [lib for lib in libs if lib["id"] == target]
        if not selected:
            raise ValueError(f"Unknown library '{target}'. Available: all, {', '.join(l['id'] for l in libs)}")
    results = []
    for lib in selected:
        res = sync_git.rebuild_index(lib["path"])
        results.append({"library": lib["id"], **res})
    return {"results": results}


def sync_libraries(target="all", *, pull_only=False, push_only=False, status_only=False, home=None):
    """Inspect or execute Git synchronization for personal and/or mounted libraries."""
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home)
    if target == "all":
        selected = libs
    else:
        selected = [lib for lib in libs if lib["id"] == target]
        if not selected:
            raise ValueError(f"Unknown library '{target}'. Available: all, {', '.join(l['id'] for l in libs)}")

    results = []
    for lib in selected:
        sync_cfg = lib.get("sync") or {}
        remote = sync_cfg.get("remote") or "origin"
        branch = sync_cfg.get("branch") or ""
        if status_only:
            st = sync_git.git_status(lib["path"], remote=remote, branch=branch)
            results.append({"library": lib["id"], "mode": lib["mode"], "status": st})
            continue
        try:
            if not sync_git.is_git_repo(lib["path"]):
                results.append({"library": lib["id"], "skipped": True, "reason": "not_a_git_repo"})
                continue
            st = sync_git.git_status(lib["path"], remote=remote, branch=branch)
            if not st.get("remote_url"):
                results.append({"library": lib["id"], "skipped": True, "reason": "no_remote_configured"})
                continue
            res = sync_git.sync(
                lib["path"],
                remote=remote,
                branch=branch,
                mode=lib["mode"],
                pull_only=pull_only,
                push_only=push_only,
            )
        except (sync_git.GitSyncError, ValueError, OSError) as exc:
            res = {"status": "error", "error": sync_git._redact_remote_urls(str(exc))}
        if lib["mode"] == "rw" and sync_cfg.get("auto_push"):
            try:
                async_sync.record_external_result(lib["path"], result=res, reason="cli sync")
            except OSError as exc:
                res["status_warning"] = f"未能更新本地同步状态：{exc}"
        results.append({"library": lib["id"], **res})
    payload = {"results": results}
    if target in ("all", "personal"):
        try:
            v = vault.Vault()
            if v.auto_sync_enabled():
                payload["vault"] = (
                    v.status()
                    if status_only
                    else v.sync_if_auto(pull_only=pull_only, push_only=push_only)
                )
        except (vault.VaultError, ValueError, OSError) as exc:
            payload["vault"] = {"status": "error", "error": str(exc)}
    return payload


def probe_mcp_environment(launcher):
    """Check the process this launcher starts, not a client's already-running connection."""
    expected = environment_scope.contract(MEMORY_ROOT)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    command = [str(launcher)] if launcher.is_file() else [resolve_python_cmd(), str(MCP_SERVER)]
    probe = subprocess.run(
        command + ["--memory-root", str(MEMORY_ROOT)],
        input="".join(json.dumps(request) + "\n" for request in requests),
        text=True, capture_output=True, check=True, timeout=10,
    )
    responses = {row["id"]: row["result"] for row in map(json.loads, probe.stdout.splitlines()) if "id" in row}
    actual = responses[1]["capabilities"].get("experimental", {}).get("unified_memory", {})
    if (not isinstance(actual, dict) or type(actual.get("scope_version")) is not int
            or any(actual.get(key) != value for key, value in expected.items())):
        raise ValueError("MCP 范围契约、环境编号或个人库根目录不匹配。请检查启动器和环境配置。")
    available = {tool["name"] for tool in responses[2]["tools"]}
    if not set(AGY_REVIEW_TOOLS).issubset(available):
        raise ValueError("MCP 缺少记忆读写或范围检查工具。")
    return {**expected, "notice": "仅检查本次新启动的 MCP 进程。升级后请重开客户端会话并核对 memory_libraries。"}


def run_doctor(fix=False, home=None):
    """Diagnose library integrity, mounted libraries, MCP health, skills, and agent drift."""
    updated_docs, document_issues = refresh_stock_library_docs(fix=fix)
    indexed_count, disk_count, findings = check_library_integrity(MEMORY_ROOT, allow_user_managed=True, library_id="personal")
    repaired = []

    if fix and any(f["area"] == "index" for f in findings):
        rb = sync_git.rebuild_index(MEMORY_ROOT)
        if rb["changed"]:
            repaired.append({"library": "personal", "action": "rebuild_index", "indexed_topics": rb["indexed_topics"]})
            indexed_count, disk_count, findings = check_library_integrity(
                MEMORY_ROOT, allow_user_managed=True, library_id="personal"
            )

    if updated_docs:
        repaired.append({"library": "personal", "action": "refresh_stock_docs", "changes": updated_docs})
    findings.extend({"area": "personal:instructions", "severity": "warn", "detail": issue} for issue in document_issues)
    library_reports = []
    for lib in resolve_libraries(primary_root=MEMORY_ROOT, home=home):
        lib_id = lib["id"]
        sync_cfg = lib.get("sync") or {}
        git_st = sync_git.git_status(
            lib["path"],
            remote=sync_cfg.get("remote") or "origin",
            branch=sync_cfg.get("branch") or "",
        ) if lib["path"].is_dir() else {"is_repo": False, "conflicts": []}
        if lib_id != "personal":
            if not (lib["path"] / "MEMORY.md").is_file():
                findings.append(
                    {"area": f"{lib_id}:mount", "severity": "error", "detail": f"Mounted library missing MEMORY.md: {lib['path']}"}
                )
                lib_indexed, lib_disk = 0, 0
            else:
                lib_indexed, lib_disk, lib_findings = check_library_integrity(
                    lib["path"],
                    allow_user_managed=lib["allow_user_managed"],
                    library_id=lib_id,
                )
                if fix and lib["mode"] == "rw" and any(f["area"] == f"{lib_id}:index" for f in lib_findings):
                    rb = sync_git.rebuild_index(lib["path"])
                    if rb["changed"]:
                        repaired.append({"library": lib_id, "action": "rebuild_index", "indexed_topics": rb["indexed_topics"]})
                        lib_indexed, lib_disk, lib_findings = check_library_integrity(
                            lib["path"],
                            allow_user_managed=lib["allow_user_managed"],
                            library_id=lib_id,
                        )
                findings.extend(lib_findings)
        else:
            lib_indexed, lib_disk = indexed_count, disk_count

        library_reports.append(
            {
                "id": lib_id,
                "label": lib["label"],
                "role": lib["role"],
                "mode": lib["mode"],
                "layers": list(lib["layers"]),
                "path": str(lib["path"]),
                "indexed_topics": lib_indexed,
                "disk_topics": lib_disk,
                "git": git_st,
            }
        )

    if fix:
        ensure_stable_shims()
    launcher = shim_path("umem-mcp")
    if not launcher.is_file():
        findings.append({"area": "launcher", "severity": "warn",
                         "detail": f"stable launcher missing: {launcher} (run `memoryctl connect all` or `doctor --fix`)"})
    mcp_environment = None
    try:
        mcp_environment = probe_mcp_environment(launcher)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        findings.append({"area": "mcp", "severity": "error", "detail": f"MCP probe failed: {exc}"})

    specs = agent_specs(home=home)
    agent_reports = []
    for agent_id, spec in specs.items():
        report = inspect_agent(agent_id, spec)
        if report["state"] in {"drifted", "partial"}:
            if fix and report.get("enrolled") and not report.get("blocked") and "modified" not in {
                c["state"] for c in report["components"].values()
            }:
                try:
                    res = connect_agent(agent_id, spec)
                    repaired.append({"agent": agent_id, "changes": res["changes"]})
                    report = inspect_agent(agent_id, spec)
                except Exception as exc:
                    findings.append({"area": f"agent:{agent_id}", "severity": "error", "detail": str(exc)})
            if report["state"] in {"drifted", "partial"}:
                findings.append(
                    {
                        "area": f"agent:{agent_id}",
                        "severity": "warn",
                        "detail": "; ".join(report["issues"]) or report["state"],
                    }
                )
        if report["state"] == "managed" and agent_id == "codex":
            findings.extend({"area": "agent:codex", "severity": "warn", "detail": issue}
                            for issue in report["issues"] if "env_vars" in issue)
        agent_reports.append(report)

    stray = scan_stray_agent_memories(home=home, root=MEMORY_ROOT)
    if stray:
        findings.append(
            {
                "area": "stray-memory",
                "severity": "warn",
                "detail": f"Stray native client memory files found outside unified hub: {stray}",
            }
        )

    hub = discover_hub_skills()
    return {
        "ok": not any(f["severity"] == "error" for f in findings),
        "mcp_environment": mcp_environment,
        "activation_mode": activation_policy.activation_mode(),
        "indexed_topics": indexed_count,
        "disk_topics": disk_count,
        "total_skills": len(hub),
        "enabled_skills": sum(s["enabled"] for s in hub),
        "stray_memories": stray,
        "findings": findings,
        "repaired": repaired,
        "libraries": library_reports,
        "agents": agent_reports,
    }


def resolve_targets(target, home=None):
    """Resolve 'all', 'detected', or a specific agent id."""
    specs = agent_specs(home=home)
    if target == "all":
        return list(specs.items())
    if target == "detected":
        return [
            (aid, spec)
            for aid, spec in specs.items()
            if any(p.exists() for p in spec["detect_paths"])
        ]
    if target not in specs:
        raise SystemExit(f"Unknown agent '{target}'. Choose from: all, detected, {', '.join(specs)}")
    return [(target, specs[target])]


def _parse_bool_flag(val):
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "on"}:
        return True
    if s in {"0", "false", "no", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"Expected true/false, got: {val}")


CLI_TOOL_NAMES = {
    "list": "memory_list",
    "search": "memory_search",
    "read": "memory_read",
    "write": "memory_upsert",
    "lint": "memory_lint",
}


def _detect_cli_client():
    configured = os.environ.get("UNIFIED_MEMORY_CLIENT", "").strip()
    if configured:
        return audit_log.normalize_client(configured)
    if any(os.environ.get(k) for k in ("CODEX_THREAD_ID", "CODEX_SHELL", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE")):
        return "Codex"
    if any(os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE", "CLAUDE_CODE_ENTRYPOINT")):
        return "Claude Code"
    if any(os.environ.get(k) for k in ("CURSOR_AGENT", "CURSOR_TRACE_ID")):
        return "Cursor"
    if any(os.environ.get(k) for k in ("DSH_SESSION", "DSH_CLI")):
        return "DeepSeek Harness"
    return "CLI"


def _record_cli_audit(command, args, data, ok, ms, output_text="", error=""):
    tool = CLI_TOOL_NAMES.get(command)
    if not tool:
        return
    try:
        ev = {
            "source": "cli",
            "client": _detect_cli_client(),
            "tool": tool,
            "ok": ok,
            "ms": ms,
            "library": getattr(args, "library", None),
        }
        if command == "search":
            ev["query"] = str(getattr(args, "query", ""))[:120]
        if getattr(args, "layer", ""):
            ev["layer"] = args.layer
        if not ok:
            ev["error"] = str(error)[:160]
            audit_log.record(ev)
            return
        if output_text:
            ev["bytes"] = len(output_text.encode("utf-8"))
            ev["tokens"] = audit_log.estimate_tokens(output_text)
        if command == "search" and isinstance(data, list):
            ev["hits"] = len(data)
            ev["refs"] = [h.get("ref") for h in data[: audit_log.MAX_AUDIT_REFS] if isinstance(h, dict) and h.get("ref")]
        elif command == "list" and isinstance(data, list):
            ev["hits"] = len(data)
        elif isinstance(data, dict):
            if command == "read" and isinstance(data.get("entries"), list):
                refs = [
                    e.get("ref") or e.get("path")
                    for e in data["entries"]
                    if isinstance(e, dict) and (e.get("ref") or e.get("path"))
                ]
                ev["refs"] = refs[: audit_log.MAX_AUDIT_REFS]
                ev["hits"] = len(refs)
                libs = {e.get("library") for e in data["entries"] if isinstance(e, dict) and e.get("library")}
                if len(libs) == 1:
                    ev["library"] = next(iter(libs))
            else:
                ev["ref"] = data.get("ref") or data.get("path") or data.get("to")
                ev["library"] = data.get("library") or ev.get("library")
                if command == "write":
                    ev["action"] = data.get("status") or data.get("action")
                    if data.get("mode"):
                        ev["mode"] = data.get("mode")
                    if data.get("section_action"):
                        ev["section_action"] = data.get("section_action")
        audit_log.add_layer_metrics(ev, data)
        audit_log.record(ev)
    except Exception:
        pass


def launch_web(args, parser):
    """Hand the foreground process to this installation's Web manager."""
    manager = FRAMEWORK_ROOT / "manager" / "manager.py"
    if not manager.is_file():
        parser.exit(1, "缺少网页管理组件，请重新安装完整的 UniMem。\n")
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port 必须在 0 到 65535 之间。")
    try:
        primary = data_root(args.memory_root)
        if not (primary / "MEMORY.md").is_file():
            # A missing configured path may be an offline mount. Only bootstrap
            # a fresh, unconfigured default directory, never a broken symlink.
            default = Path.home() / "UnifiedMemory"
            if (args.memory_root is None and not os.environ.get("UNIFIED_MEMORY_ROOT")
                    and not os.path.lexists(default)):
                initialize_library(primary)
            else:
                parser.exit(2, f"找不到 {primary / 'MEMORY.md'}。请检查路径或挂载状态。"
                            f"如需创建新库，请运行 umem init --path {shlex.quote(str(primary))}。\n")
        command = [sys.executable, "-B", str(manager), "--memory-root", str(primary)]
        if args.also_root is not None:
            command.extend(("--also-root", str(data_root(args.also_root))))
        if args.port is not None:
            command.extend(("--port", str(args.port)))
        if not args.no_open:
            command.append("--open-browser")
        # No intermediate process. Ctrl+C and in-place upgrades stay with the server.
        os.execv(sys.executable, command)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"无法启动网页管理器：{exc}\n")


def approve_skill_plan(plan):
    """A terminal decision is deliberately separate from the MCP confirm argument."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return False
    print(json.dumps(plan, ensure_ascii=True, indent=2), file=sys.stderr)
    print("共享脚本可能执行代码，软链会随源库变化。请核对上方来源、目标及文件摘要。"
          "输入 approve 确认，其他输入取消：", file=sys.stderr, end="", flush=True)
    return sys.stdin.readline().strip() == "approve"


def _session_parser(sub):
    from session_access import SOURCES
    parser = sub.add_parser("session", help="Manage project and opt-in cross-project access to local conversation history.")
    actions = parser.add_subparsers(dest="session_cmd", required=True)
    actions.add_parser("status", help="Show current session search configuration, without scanning logs.")
    mode_cmd = actions.add_parser("mode", help="Set global session search scope (all, project, or off).")
    mode_cmd.add_argument("scope", choices=["all", "project", "off"],
                          help="all: cross-project (default); project: current workspace only; off: disabled.")
    mode_cmd.add_argument("--source", choices=list(SOURCES), action="append",
                          help="Repeat to limit sources. Defaults to keeping current sources (or all).")
    mode_cmd.add_argument("--exclude", action="append", metavar="PATH",
                          help="Exclude an absolute project directory and descendants. Repeatable.")
    enable = actions.add_parser("enable", help="Replace a directory or cross-project grant. Prior result references are invalidated.")
    def scope(command, required=False):
        group = command.add_mutually_exclusive_group(required=required)
        group.add_argument("--project", help="Exact absolute project directory.")
        group.add_argument("--all-projects", action="store_true",
                           help="Separate local grant for all existing and future projects from selected sources.")
    scope(enable, True)
    enable.add_argument("--exclude", action="append", default=[], metavar="PATH",
                        help="Exclude an absolute project directory and descendants. Repeatable, --all-projects only.")
    enable.add_argument("--source", choices=list(SOURCES), action="append", required=True, help="Repeat to authorize multiple sources.")
    enable.add_argument("--allow-mcp", action="store_true", help="Allow Agent access. With --all-projects, MCP clients from ANY launch directory can receive excerpts.")
    disable = actions.add_parser("disable", help="Revoke access and invalidate all result references for a project.")
    scope(disable, True)
    actions.add_parser("index", help="Update a bounded batch of the authorized cross-project index.")
    search = actions.add_parser("search", help="Search authorized local text, all terms required. Never put secrets in queries.")
    search.add_argument("query", help="1–6 terms, each with at least two characters.")
    search.add_argument("--source", choices=list(SOURCES))
    search.add_argument("--role", choices=["user", "assistant", "all"],
                        help="Default: both roles across projects, user for a single project.")
    search.add_argument("--project-id", help="Narrow --all-projects to one project_id returned by search.")
    search.add_argument("--since", help="First local date (YYYY-MM-DD, inclusive).")
    search.add_argument("--until", help="Last local date (YYYY-MM-DD, inclusive).")
    search.add_argument("--limit", type=int, choices=range(1, 9), default=5)
    read = actions.add_parser("read", help="Read bounded context around a search result.")
    read.add_argument("ref", help="Opaque result reference from session search.")
    read.add_argument("--before", type=int, choices=range(4), default=1)
    read.add_argument("--after", type=int, choices=range(5), default=2)
    read.add_argument("--follow-up", action="store_true", help="Also return the last later user message inside the date window.")
    for item in (search, read):
        scope(item)


def _session_action(args):
    import session_access
    action = args.session_cmd
    if action == "status":
        return session_access.status()
    if action == "mode":
        return session_access.configure(
            args.scope,
            sources=args.source,
            excluded=args.exclude,
            allow_mcp=(args.scope != "off"),
        )
    if action == "index":
        import session_index
        return session_index.refresh()
    if args.project == session_access.ALL:
        raise session_access.SessionError("请用 --all-projects 明确指定跨项目范围。")
    if args.all_projects and action in ("enable", "disable"):
        if action == "disable":
            return session_access.change_all(remove=True)
        return session_access.change_all(args.source, excluded=args.exclude, allow_mcp=args.allow_mcp)
    if action == "enable":
        if args.exclude:
            raise session_access.SessionError("--exclude 仅适用于 --all-projects。")
        return session_access.change(args.project, args.source, allow_mcp=args.allow_mcp)
    if action == "disable":
        return session_access.change(args.project, remove=True)
    import session_recall
    options = {k: v for k, v in vars(args).items()
               if k not in ("command", "session_cmd", "project", "all_projects") and v is not None}
    if args.all_projects:
        target = session_access.ALL
    elif args.project:
        target = args.project
    else:
        st = session_access.status()
        target = session_access.ALL if st.get("mode") == "all" and not any(
            p.get("project") == os.path.realpath(os.getcwd()) and p.get("active") for p in st.get("projects", [])
        ) else os.getcwd()
    return session_recall.call(action, target, options)


def main():
    parser = argparse.ArgumentParser(prog="umem", description=__doc__,
                                     epilog="Run 'umem web' to open the local memory library in your browser.")
    sub = parser.add_subparsers(dest="command", required=True)
    vault.add_cli(sub)

    web = sub.add_parser("web", help="Open the local Web manager in your browser.",
                         description="Start the local Web manager. Press Ctrl+C to stop.")
    web.add_argument("--no-open", action="store_true", help="Print the URL without opening a browser.")
    web.add_argument("--port", type=int, help="Local port (default: 8765 or a free port if busy, 0: automatic).")
    web.add_argument("--memory-root", type=Path, help="Use another personal library for this session.")
    web.add_argument("--also-root", type=Path, help="Show an additional local library in the switcher.")

    for command, help_text in (("list", "List memory entries."), ("search", "Search memory entries."),
                               ("read", "Read one memory by path or library:path."),
                               ("write", "Create or update a Markdown memory entry.")):
        item = sub.add_parser(command, help=help_text)
        item.add_argument("--library", default=None, help="Library ID (defaults to personal for writes).")
        if command in {"list", "search"}:
            item.add_argument("--layer", choices=ALL_LAYERS, default="")
            item.add_argument("--archived", action="store_true", help="Include archived entries and L4 archive/.")
            item.add_argument("--include-expired", action="store_true", help="Include entries past valid_until.")
        if command == "list":
            item.add_argument("--sort", choices=("updated", "created", "layer"), default="updated")
            item.add_argument("--limit", type=int, default=0, help="Optional max entries to return (0 = all).")
            item.add_argument("--compact", action="store_true", help="Omit duplicate routing/bookkeeping fields.")
        if command == "search":
            item.add_argument("query")
            item.add_argument("--limit", type=int, default=10)
            item.add_argument("--compact", action="store_true", help="Omit duplicate routing/bookkeeping fields.")
        if command == "read":
            item.add_argument("paths", nargs="+", help="One or more relative paths (optionally prefixed with '<library>:').")
            item.add_argument("--section", default="", help="Read only this '## ' section.")
            item.add_argument("--outline", action="store_true", help="Return only the intro and section outline.")
            item.add_argument("--full", action="store_true", help="Return complete files, including long entries.")
            item.add_argument("--start-line", type=int, help="First line (1-based, including frontmatter). Requires --end-line.")
            item.add_argument("--end-line", type=int, help="Last line (inclusive). Requires --start-line.")
            item.add_argument("--query", default="", help="Focused lookup or summary prompt for isolated-session preprocessing of oversized entries.")
            item.add_argument("--mode", choices=isolated_reader.READ_MODES, default="auto",
                              help="Read mode: auto (gate/distill >threshold), extract, summary, or raw (verbatim).")
        if command == "write":
            item.add_argument("--layer", choices=ALL_LAYERS, required=True)
            item.add_argument("--name", required=True)
            item.add_argument("--title", default="", help="Single-line title (required for new entries; optional when updating/appending).")
            item.add_argument("--description", default="", help="Concise retrieval cue (optional when updating/appending).")
            item.add_argument("--scope", choices=("local", "global"),
                              help="New memories default to local. Select global for portable content, including updates.")
            item.add_argument("--expected-updated-at", default="", help="Version from read, required to change scope.")
            item.add_argument("--append", action="store_true", help="Append body to an existing entry without replacing it.")
            item.add_argument("--section", default="", help="Target a single '## ' section to replace, append, or create in place.")
            for key, spelling in (("aliases", "alias"), ("keywords", "keyword")):
                group = item.add_mutually_exclusive_group()
                group.add_argument(f"--{spelling}", dest=key, action="append",
                                   help=f"Set {key}, repeat once for each term. Omit to preserve.")
                group.add_argument(f"--clear-{key}", dest=key, action="store_const", const=[],
                                   help=f"Explicitly remove all {key}.")
            item.add_argument("--verified-at", default=None, help="Optional YYYY-MM-DD verification date (empty string clears).")
            item.add_argument("--valid-until", default=None, help="Optional YYYY-MM-DD expiration date (empty string clears).")
            item.add_argument("--body", default=None, help="Inline UTF-8 Markdown body text (alternative to --body-file).")
            item.add_argument("--body-file", default=None, help="UTF-8 Markdown file, or - for standard input.")

    metadata = sub.add_parser("metadata", help="Inspect or change this device's per-library metadata switches.",
                              description="Enable writes only after upgrading every writer, including other devices and running MCP processes.")
    metadata.add_argument("--library", default="personal", help="One library ID (default personal).")
    for key, help_text in (("attribution", "Record the source of content edits"),
                           ("terms", "Allow explicit alias and keyword updates"),
                           ("recall", "Enable experimental retrieval suggestions")):
        metadata.add_argument(f"--{key}", choices=("on", "off"), help=help_text)

    p_environment = sub.add_parser("environment", help="Show the active environment ID and how it was selected.")
    p_environment.add_argument("--review", action="store_true", help="List portable entries with machine-specific hints without changing them.")
    p_init = sub.add_parser("init", help="Initialize an empty private or shared library.")
    p_init.add_argument("--path", help="Optional target library path (defaults to UNIFIED_MEMORY_ROOT).")
    p_init.add_argument("--shared", action="store_true", help="Initialize as a shared library (no personal skills/user-managed).")

    sub.add_parser("install-shims", help="Create or refresh the stable launchers client configs point at.")
    sub.add_parser("import-codex", help="Copy Codex memories into the local review queue.")
    p_import = sub.add_parser("import-memory", help="Add existing client memories to the local review queue.")
    p_import.add_argument("client", choices=tuple(agent_specs()))
    p_import.add_argument("--file", type=Path, help="A UTF-8 memory file to import.")
    sub.add_parser("interface", help="Emit machine-readable paths and capabilities.")

    p_rb = sub.add_parser("rebuild-index", help="Deterministically rebuild MEMORY.md index from disk entries.")
    p_rb.add_argument("target", nargs="?", default="personal", help="Library id ('personal', mount id, or 'all').")

    p_mount = sub.add_parser("mount", help="Manage mounted shared memory libraries.")
    mount_sub = p_mount.add_subparsers(dest="mount_cmd", required=True)
    mount_sub.add_parser("list", help="List personal and mounted libraries with sync status.")
    p_madd = mount_sub.add_parser("add", help="Mount a local or Git-backed shared library.")
    p_madd.add_argument("id", help="Mount identifier (e.g. team-kb).")
    p_madd.add_argument("--path", required=True, help="Local directory for the mounted library.")
    p_madd.add_argument("--description", default="", type=_mount_description_arg,
                        help="Local AI write scope for this mount (up to 400 characters).")
    p_madd.add_argument("--label", default="", help="Human-readable label shown in UI.")
    p_madd.add_argument("--mode", choices=("ro", "rw"), default="ro", help="Access mode: ro (read-only) or rw (read-write).")
    p_madd.add_argument("--layers", default="", help="Comma-separated allowed layers (default for shared: L1,L3,L4).")
    p_madd.add_argument("--git", default="", dest="git_url", help="Optional Git remote URL (GitHub/Gitee/self-hosted Git).")
    p_madd.add_argument("--remote", default="origin", help="Git remote name (default: origin).")
    p_madd.add_argument("--branch", default="", help="Git branch name.")
    p_madd.add_argument("--auto-commit", type=_parse_bool_flag, default=True, help="Auto-commit writes on rw Git mounts.")
    p_madd.add_argument(
        "--auto-push",
        type=_parse_bool_flag,
        default=False,
        help="Debounced background pull/push after successful writes on rw Git mounts.",
    )
    p_madd.add_argument("--role", choices=("shared", "personal"), default="shared", help="Library role.")

    p_mupd = mount_sub.add_parser("update", help="Update an existing mount configuration.")
    p_mupd.add_argument("id")
    p_mupd.add_argument("--description", default=None, type=_mount_description_arg,
                        help="Local AI write scope for this mount (up to 400 characters).")
    p_mupd.add_argument("--label", default=None)
    p_mupd.add_argument("--mode", choices=("ro", "rw"), default=None)
    p_mupd.add_argument("--layers", default=None)
    p_mupd.add_argument("--enabled", type=_parse_bool_flag, default=None)
    p_mupd.add_argument("--git", default=None, dest="remote_url")
    p_mupd.add_argument("--remote", default=None)
    p_mupd.add_argument("--branch", default=None)
    p_mupd.add_argument("--auto-commit", type=_parse_bool_flag, default=None)
    p_mupd.add_argument(
        "--auto-push",
        type=_parse_bool_flag,
        default=None,
        help="Enable or disable debounced background pull/push after writes.",
    )

    p_mrm = mount_sub.add_parser("remove", help="Unmount a shared library (keeps local files intact).")
    p_mrm.add_argument("id")

    p_sync = sub.add_parser("sync", help="Configure or execute Git sync across personal and mounted libraries.")
    sync_sub = p_sync.add_subparsers(dest="sync_cmd", required=True)
    p_srun = sync_sub.add_parser(
        "run", help="Pull and push Git-backed libraries.",
        epilog="Exit codes: 0 completed or skipped, 1 any failure, 2 unresolved conflicts without other failures.",
    )
    p_srun.add_argument("target", nargs="?", default="all", help="Library id ('personal', mount id, or 'all').")
    p_srun.add_argument("--pull-only", action="store_true")
    p_srun.add_argument("--push-only", action="store_true")

    p_sstat = sync_sub.add_parser("status", help="Inspect local Git sync status without hitting network.")
    p_sstat.add_argument("target", nargs="?", default="all")

    p_ssetup = sync_sub.add_parser("setup", help="Initialize Git and attach a remote URL to a library.")
    p_ssetup.add_argument("library", nargs="?", default="personal", help="Library id (default: personal).")
    p_ssetup.add_argument("--remote-url", required=True, help="Git remote URL (GitHub/Gitee/self-hosted Git).")
    p_ssetup.add_argument("--remote", default="origin")
    p_ssetup.add_argument("--branch", default="main")
    p_ssetup.add_argument("--auto-commit", type=_parse_bool_flag, default=True)
    p_ssetup.add_argument("--auto-push", type=_parse_bool_flag, default=False)

    p_mode = sub.add_parser("activation", help="Inspect or set automatic / skill-only memory activation.")
    p_mode.add_argument("mode", nargs="?", choices=activation_policy.MODES)

    p_agent = sub.add_parser("agent", help="Inspect or manage agent integrations.")
    agent_sub = p_agent.add_subparsers(dest="agent_cmd", required=True)
    agent_sub.add_parser("list", help="Inspect detected agents and integration states.")

    p_skill = sub.add_parser("skill", help="Inspect, search, install, update, uninstall, enable, or disable skills.")
    skill_sub = p_skill.add_subparsers(dest="skill_cmd", required=True)
    skill_sub.add_parser("list", help="List all skills in the unified hub and per-agent link status.")
    p_ssearch = skill_sub.add_parser("search", help="Search hub skills across personal and mounted libraries.")
    p_ssearch.add_argument("query", help="Task keywords or skill name.")
    p_ssearch.add_argument("--client", default="", help="Check install state for this client (claude/codex/cursor/antigravity/gemini/deepseek).")
    p_ssearch.add_argument("--workspace", default="", help="Optional workspace path to check .agents/skills.")
    p_ssearch.add_argument("--library", default="*", help="Target library id ('*' for all available libraries).")
    p_ssearch.add_argument("--uninstalled", action="store_true", help="Return only skills not yet installed in the target client.")
    p_ssearch.add_argument("--limit", type=int, default=5, help="Max results to return.")
    for action in ("install", "update", "uninstall"):
        p_sinst = skill_sub.add_parser(action, help=f"Preview or {action} a skill in a client or workspace.")
        p_sinst.add_argument("slug", help="Skill folder slug.")
        p_sinst.add_argument("--client", default="", help="Target client (claude/codex/cursor/antigravity/gemini/deepseek).")
        p_sinst.add_argument("--scope", choices=("client", "workspace"), default="client", help="Install into client global skills or workspace .agents/skills.")
        p_sinst.add_argument("--workspace", default="", help="Workspace path (required when --scope workspace).")
        p_sinst.add_argument("--library", default="", help="Source library id (defaults to personal or unique match).")
        p_sinst.add_argument("--mode", choices=("auto", "symlink", "copy"), default="auto", help="Install mode.")
        p_sinst.add_argument("--overwrite", action="store_true", help="Replace an existing standalone skill directory.")
        p_sinst.add_argument("--yes", action="store_true", help="Confirm operation (omit for dry-run plan).")
    p_sen = skill_sub.add_parser("enable", help="Enable a skill (folder name or 'all') and sync connected agents.")
    p_sen.add_argument("folder")
    p_sdis = skill_sub.add_parser("disable", help="Disable a skill (folder name) and unlink from connected agents.")
    p_sdis.add_argument("folder")
    for toggle in (p_sen, p_sdis):
        toggle.add_argument("--client", default="", help="Only change this client's local setting.")

    p_conn = sub.add_parser("connect", help=f"Connect an agent ({', '.join(agent_specs())}, detected, or all).")
    p_conn.add_argument("target", nargs="?", default="all")
    p_conn.add_argument("--dry-run", action="store_true")
    p_conn.add_argument("--replace-existing", action="store_true", help="Explicitly back up and replace a conflicting server on first connection.")
    options = p_conn.add_mutually_exclusive_group()
    options.add_argument("--preset", choices=("standard", "full", "mcp"), help="New connections use global defaults. Choose standard to disable hooks.")
    options.add_argument("--components", help="Comma-separated selection: " + ", ".join(profiles.ORDER))

    p_disc = sub.add_parser("disconnect", help="Cleanly remove unified-memory integration from an agent.")
    p_disc.add_argument("target", nargs="?", default="all")
    p_disc.add_argument("--force", action="store_true", help="Remove even if managed blocks were manually edited.")

    p_doc = sub.add_parser("doctor", help="Diagnose index, MCP server, skills, and agent integration drift.")
    p_doc.add_argument("--fix", action="store_true", help="Automatically reconcile drifted/partial integrations.")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_usage = sub.add_parser("usage", help="Report how much memory context clients received and used.")
    p_usage.add_argument("--days", type=float, default=7, help="Look back this many days (default 7).")

    _session_parser(sub)
    p_reader = sub.add_parser("reader", help="Inspect or configure isolated-session preprocessing for oversized memory reads.")
    reader_sub = p_reader.add_subparsers(dest="reader_cmd", required=True)
    reader_sub.add_parser("status", help="Show long-read gate threshold, detected backends, and cache statistics.")
    p_rcfg = reader_sub.add_parser("config", help="Update ~/.config/unified-memory/reader.json settings.")
    p_rcfg.add_argument("--enabled", type=_parse_bool_flag, default=None, help="Enable or disable the long-read gate.")
    p_rcfg.add_argument("--threshold", type=int, default=None, help="Character threshold for gating/distilling long reads (default 8000).")
    p_rcfg.add_argument("--mode", choices=isolated_reader.ALLOWED_MODES, default=None, help="hybrid, server, client, or off.")
    p_rcfg.add_argument("--backend", choices=isolated_reader.ALLOWED_BACKENDS, default=None, help="auto, agy, codex, claude, gemini, http, command, or none.")
    p_rcfg.add_argument("--fallback", default=None, help="Comma-separated fallback backends (or empty string to clear).")
    p_rcfg.add_argument("--model", default=None, help="Optional explicit model name (empty string reuses current client model).")
    p_rcfg.add_argument("--timeout", type=int, default=None, help="Timeout in seconds for isolated-session preprocessing.")
    p_rcfg.add_argument("--max-output", type=int, default=None, help="Maximum characters for distilled output.")
    p_rcfg.add_argument("--cache", type=_parse_bool_flag, default=None, help="Enable or disable content-hash distillation cache.")
    p_rcfg.add_argument("--http-api-base", default=None, help="OpenAI-compatible API base URL for http backend.")
    p_rcfg.add_argument("--http-model", default=None, help="Model name for http backend.")
    p_rcfg.add_argument("--http-api-key-env", default=None, help="Environment variable holding the API key for http backend.")
    reader_sub.add_parser("clear-cache", help="Clear cached isolated-session distillation outputs.")

    p_quota = sub.add_parser("quota", help="Inspect local usage and quota snapshots. Foreground AGY queries are configured in the workbench.")
    quota_sub = p_quota.add_subparsers(dest="quota_cmd", required=True)
    p_q_status = quota_sub.add_parser("status", help="Show local agent token usage and local quota snapshots.")
    p_q_status.add_argument("--refresh", action="store_true", help="Rescan modified local agent logs before showing status.")
    p_q_status.add_argument("--days", type=int, choices=list(agent_quota.ALLOWED_LOOKBACK_DAYS), help="Override lookback window (7, 30, or 0 for all).")
    p_q_status.add_argument("--provider", choices=list(agent_quota.PROVIDER_ORDER), help="Limit output to one agent.")
    p_q_status.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_q_enable = quota_sub.add_parser("enable", help="Enable local agent usage monitoring (globally and optionally for one agent).")
    p_q_enable.add_argument("provider", nargs="?", choices=list(agent_quota.PROVIDER_ORDER), help="Optional specific agent to enable.")
    p_q_disable = quota_sub.add_parser("disable", help="Disable local agent usage monitoring (globally or for one agent).")
    p_q_disable.add_argument("provider", nargs="?", choices=list(agent_quota.PROVIDER_ORDER), help="Optional specific agent to disable.")
    quota_sub.add_parser("clear", help="Delete local incremental scan cache.")

    p_lint = sub.add_parser("lint", help="Report consolidation problems: index drift, stale snapshots, duplicate topics.")
    p_lint.add_argument("--library", default="personal", help="Library id, or '*' for every mounted library.")
    p_lint.add_argument("--stale-days", type=int, default=90, help="Flag L3 snapshots older than this (default 90).")

    p_l0 = sub.add_parser("l0", help="Review, approve, or reject pending AI-proposed L0 constraints.")
    l0_sub = p_l0.add_subparsers(dest="l0_cmd", required=True)
    l0_sub.add_parser("list", help="List pending L0 constraint proposals waiting for human confirmation.")
    p_l0_app = l0_sub.add_parser("approve", help="Approve one pending L0 proposal and write it to constraints/.")
    p_l0_app.add_argument("proposal_id", help="Proposal id (e.g. l0-...).")
    p_l0_rej = l0_sub.add_parser("reject", help="Reject and discard one pending L0 proposal.")
    p_l0_rej.add_argument("proposal_id", help="Proposal id (e.g. l0-...).")

    p_upkeep = sub.add_parser("upkeep", help="Generate or apply Sleep-time Upkeep / Morning Note suggestions.")
    upkeep_sub = p_upkeep.add_subparsers(dest="upkeep_cmd", required=True)
    p_up_rep = upkeep_sub.add_parser("report", help="Generate the Morning Note JSON with merge/archive/trim suggestions.")
    p_up_rep.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_rep.add_argument("--stale-days", type=int, default=90, help="Flag L3 snapshots older than this many days.")
    p_up_rep.add_argument("--all", action="store_true", help="Include previously dismissed suggestions.")
    p_up_app = upkeep_sub.add_parser("apply", help="Apply one suggestion from the Morning Note.")
    p_up_app.add_argument("suggestion_id", help="Suggestion id (e.g. upkeep-merge-...).")
    p_up_app.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_app.add_argument("--stale-days", type=int, default=90, help="Stale-snapshot threshold used when resolving the suggestion.")
    p_up_dis = upkeep_sub.add_parser("dismiss", help="Dismiss one suggestion until its underlying files change.")
    p_up_dis.add_argument("suggestion_id", help="Suggestion id.")
    p_up_dis.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_dis.add_argument("--fingerprint", default="", help="Optional content fingerprint from report.")
    p_up_rst = upkeep_sub.add_parser("reset", help="Clear dismissed suggestions so they appear again.")
    p_up_rst.add_argument("suggestion_id", nargs="?", default="", help="Optional single suggestion id (omit to clear all).")
    p_up_rst.add_argument("--library", default="personal", help="Target library id (defaults to personal).")

    sub.add_parser("version", help="Print the installed Unified Memory version and runtime location.")
    p_upg = sub.add_parser("upgrade", help="Check for or apply verified standalone CLI upgrades from GitHub Releases.")
    p_upg.add_argument("--check", action="store_true", help="Only check for a newer release without modifying files.")
    p_upg.add_argument("--force", action="store_true", help="Reinstall even if the current version matches latest.")

    if len(sys.argv) == 1:
        print("UniMem\n\n"
              "  umem web                 打开网页管理器\n"
              "  umem list --limit 10     查看最近的记忆\n"
              "  umem search \"部署\"       搜索记忆\n"
              "  umem environment         查看环境编号和记忆库位置\n"
              "  umem --help              查看全部命令")
        return
    args = parser.parse_args()

    if args.command == 'vault':
        try:
            print(json.dumps(vault.cli(args), ensure_ascii=False, indent=2))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(json.dumps({'error': str(exc) if isinstance(exc, vault.VaultError) else 'Vault operation failed.'}), file=sys.stderr)
            raise SystemExit(1)
        return

    if args.command == "session":
        import session_access
        try:
            print(json.dumps(_session_action(args), ensure_ascii=False, indent=2))
        except session_access.SessionError as exc:
            parser.exit(1, f"{exc}\n")
        except (OSError, ValueError, RuntimeError):
            parser.exit(1, "会话查证未完成，请检查本机设置和文件权限。\n")
    elif args.command == "web":
        launch_web(args, parser)
    elif args.command == "metadata":
        from unimem_engine import WorkspaceStore
        store = None
        try:
            store = WorkspaceStore(MEMORY_ROOT)
            target = store._resolve_single_store(args.library)
            changes = {k: getattr(args, k) == "on" for k in entry_fields.SWITCHES if getattr(args, k)}
            if target.mode == "ro" and any(changes.get(k) for k in ("attribution", "terms")):
                raise ValueError("只读库不可开启署名或检索词写入。")
            if changes:
                with target.write_lock():
                    result = entry_fields.configure(target.root, **changes)
            else:
                result = entry_fields.settings(target.root)
            print(json.dumps({"library": target.library_id, **result}, ensure_ascii=False, indent=2))
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        finally:
            if store is not None:
                store.shutdown()
    elif args.command in {"list", "search", "read", "write", "lint"}:
        from unimem_engine import WorkspaceStore, compact_list_entry, compact_search_hit
        started = time.monotonic()
        scheduler = async_sync.DetachedSyncScheduler() if args.command == "write" else None
        store = None
        try:
            store = WorkspaceStore(MEMORY_ROOT, async_scheduler=scheduler, audit_client="CLI")
            if args.command == "list":
                result = store.list_entries(
                    library=args.library or "*",
                    layer=args.layer,
                    include_archived=args.archived,
                    include_expired=args.include_expired,
                    sort=args.sort,
                    limit=args.limit,
                )
                if args.compact:
                    result = [compact_list_entry(item) for item in result]
            elif args.command == "search":
                result = store.search(
                    args.query, library=args.library or "*", layer=args.layer,
                    include_archived=args.archived, include_expired=args.include_expired, limit=args.limit,
                )
                if args.compact:
                    result = [compact_search_hit(item) for item in result]
            elif args.command == "lint":
                result = store.lint(stale_days=args.stale_days, library=args.library or "personal")
            elif args.command == "read":
                cli_client = _detect_cli_client()
                has_lines = args.start_line is not None or args.end_line is not None
                wants_raw = args.mode == "raw" or (args.full and not args.query and args.mode == "auto")
                wants_distill = bool(args.query) or args.mode in ("extract", "summary")
                options = dict(
                    library=args.library or "",
                    section=args.section,
                    outline=args.outline,
                    full=True if ((args.mode == "raw" or wants_distill) and not args.section and not args.outline and not has_lines) else args.full,
                    start_line=args.start_line,
                    end_line=args.end_line,
                )

                def _cli_file_path(item):
                    if not isinstance(item, dict) or not item.get("path"):
                        return ""
                    try:
                        lib = item.get("library") or "personal"
                        target_store = store._stores.get(lib) or store._resolve_single_store(lib)
                        return str(target_store.resolve_safe(item["path"]))
                    except Exception:
                        return ""

                def _cli_apply_reader(item, req_path):
                    if has_lines or args.outline or wants_raw:
                        return item
                    target = item
                    if (isinstance(item, dict) and item.get("partial") and not args.section
                            and not options["full"] and args.mode == "auto" and not args.query):
                        cfg = isolated_reader.load_config()
                        if cfg.get("enabled", True) and cfg.get("mode") != "off":
                            fpath = _cli_file_path(item)
                            try:
                                raw_size = len(Path(fpath).read_text(encoding="utf-8")) if fpath else 0
                            except OSError:
                                raw_size = 0
                            if raw_size > int(cfg["threshold_chars"]):
                                target = store.read_entry(req_path, **dict(options, full=True))
                    return isolated_reader.process_read_result(
                        target,
                        query=args.query,
                        mode=args.mode,
                        outline=args.outline,
                        client_name=cli_client,
                        file_path=_cli_file_path(target),
                    )

                if len(args.paths) == 1:
                    result = vault.reference_read({'path': args.paths[0], 'library': args.library or ''})
                    if result is None:
                        raw_entry = store.read_entry(args.paths[0], **options)
                        result = _cli_apply_reader(raw_entry, args.paths[0])
                else:
                    raw_batch = store.read_entries(args.paths, **options)
                    result = {
                        **raw_batch,
                        "entries": [
                            _cli_apply_reader(item, args.paths[i] if i < len(args.paths) else item.get("ref", ""))
                            for i, item in enumerate(raw_batch.get("entries", []))
                        ],
                    }
            else:
                if args.body is not None and args.body_file is not None:
                    raise ValueError("Pass either --body or --body-file, not both.")
                if args.body is None and args.body_file is None:
                    raise ValueError("Provide either --body or --body-file.")
                if args.body is not None:
                    body = args.body
                else:
                    body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
                result = store.upsert_entry(
                    args.layer,
                    args.name,
                    args.title,
                    args.description,
                    body,
                    library=args.library or "personal",
                    scope=args.scope,
                    expected_updated_at=args.expected_updated_at,
                    aliases=args.aliases, keywords=args.keywords,
                    mode="append" if args.append else "replace",
                    section=args.section,
                    verified_at=args.verified_at,
                    valid_until=args.valid_until,
                )
                result["scope"] = "local" if result.get("environment_id") else "global"
        except (ValueError, OSError) as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            _record_cli_audit(args.command, args, None, False, elapsed_ms, error=str(exc))
            parser.exit(1, f"{exc}\n")
        finally:
            if store is not None:
                store.shutdown()
        if args.command in ('search', 'read'):
            discovery_args = {**vars(args), 'library': args.library or ('*' if args.command == 'search' else '')}
            result = vault.augment_memory_result('memory_' + args.command, discovery_args, result)
        output_text = json.dumps(entry_fields.public_result(result), ensure_ascii=False, indent=2)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        _record_cli_audit(args.command, args, result, True, elapsed_ms, output_text=output_text)
        print(output_text)
    elif args.command == "environment":
        try:
            info = environment_scope.contract(MEMORY_ROOT)
            info["source"] = environment_scope.identity_source()
            if args.review:
                from unimem_engine import MemoryStore
                entries = MemoryStore(MEMORY_ROOT).collect_entries(include_archived=True)
                info["review"] = [
                    {"path": item["path"], "title": item["title"], "updated_at": item["updated_at"]}
                    for item in entries if not item.get("environment_id")
                    and environment_scope.has_local_hints(item["title"], item["description"], item["body"])
                ]
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif args.command == "init":
        print(json.dumps(initialize_library(target_root=args.path, shared=args.shared), ensure_ascii=False, indent=2))
    elif args.command == "rebuild-index":
        print(json.dumps(rebuild_library_index(args.target), ensure_ascii=False, indent=2))
    elif args.command == "mount":
        if args.mount_cmd == "list":
            print(json.dumps({"libraries": mount_list()}, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "add":
            res = mount_add(
                args.id,
                args.path,
                label=args.label,
                description=args.description,
                mode=args.mode,
                layers=args.layers or None,
                git_url=args.git_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
                role=args.role,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "update":
            res = mount_update(
                args.id,
                label=args.label,
                description=args.description,
                mode=args.mode,
                layers=args.layers,
                enabled=args.enabled,
                remote_url=args.remote_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "remove":
            print(json.dumps(mount_remove(args.id), ensure_ascii=False, indent=2))
    elif args.command == "sync":
        if args.sync_cmd == "run":
            try:
                res = sync_libraries(args.target, pull_only=args.pull_only, push_only=args.push_only)
            except (ValueError, OSError) as exc:
                parser.exit(1, f"{exc}\n")
            print(json.dumps(res, ensure_ascii=False, indent=2))
            parser.exit(sync_git.sync_exit_code(res["results"]))
        elif args.sync_cmd == "status":
            res = sync_libraries(args.target, status_only=True)
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.sync_cmd == "setup":
            res = setup_library_sync(
                args.library,
                remote_url=args.remote_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.command == "install-shims":
        print(json.dumps({"directory": str(stable_bin_dir()), "changed": ensure_stable_shims()}, ensure_ascii=False, indent=2))
    elif args.command == "interface":
        import cli_updater
        hub = discover_hub_skills()
        print(
            json.dumps(
                {
                    "protocol_version": 4,
                    "version": cli_updater.current_version(),
                    "python_command": resolve_python_cmd(),
                    "capabilities": {
                        "encrypted_vault": 1,
                        "scope_version": SCOPE_CONTRACT_VERSION,
                        "web": True,
                        "marker_block_injection": True,
                        "antigravity_plugin_bundle": True,
                        "unified_skills_hub": True,
                        "section_aware_toml": True,
                        "bidirectional_index_doctor": True,
                        "reversible_disconnect": True,
                        "conflict_detection": True,
                        "externalized_local_state": True,
                        "multi_library_mounts": True,
                        "git_sync_driver": True,
                        "deterministic_index_rebuild": True,
                        "skill_only_activation": True,
                    },
                    "paths": {
                        "memory_root": str(MEMORY_ROOT),
                        "index": str(MEMORY_ROOT / "MEMORY.md"),
                        "mcp_server": str(MCP_SERVER),
                        "launcher": str(shim_path("umem-mcp")),
                        "skills_dir": str(SKILLS_DIR),
                        "state": str(STATE_DIR),
                    },
                    "skills_count": len(hub),
                    "libraries": [l["id"] for l in resolve_libraries(primary_root=MEMORY_ROOT)],
                    "agents": list(agent_specs().keys()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command in {"import-codex", "import-memory"}:
        from memory_import import import_memories, import_text

        if not (MEMORY_ROOT / "MEMORY.md").is_file():
            parser.error("Initialize the personal library first with umem init.")
        client = getattr(args, "client", "codex")
        source = getattr(args, "file", None)
        try:
            report = (import_text(MEMORY_ROOT, client, "", source.read_text(encoding="utf-8"), fallback_title=source.stem)
                      if source else import_memories(MEMORY_ROOT, client))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "agent" and args.agent_cmd == "list":
        reports = [inspect_agent(aid, spec) for aid, spec in agent_specs().items()]
        print(json.dumps({"agents": reports}, ensure_ascii=False, indent=2))
    elif args.command == "skill":
        if args.skill_cmd == "list":
            print(json.dumps({"skills": inspect_skills_matrix()}, ensure_ascii=False, indent=2))
        elif args.skill_cmd == "search":
            hits = skills_hub.search_skills(
                MEMORY_ROOT,
                args.query,
                library=args.library,
                client=args.client or os.environ.get("UNIFIED_MEMORY_CLIENT", ""),
                workspace=args.workspace,
                only_uninstalled=args.uninstalled,
                limit=args.limit,
            )
            print(json.dumps({"skills": hits}, ensure_ascii=False, indent=2))
        elif args.skill_cmd in {"install", "update", "uninstall"}:
            res = skills_hub.change_skill(
                MEMORY_ROOT,
                args.slug,
                action=args.skill_cmd,
                approve=approve_skill_plan,
                library=args.library,
                client=args.client or os.environ.get("UNIFIED_MEMORY_CLIENT", ""),
                scope=args.scope,
                workspace=args.workspace,
                mode=args.mode,
                confirm=args.yes,
                overwrite=args.overwrite,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.skill_cmd == "enable":
            print(json.dumps(set_skill_enabled(args.folder, True, client=args.client), ensure_ascii=False, indent=2))
        elif args.skill_cmd == "disable":
            print(json.dumps(set_skill_enabled(args.folder, False, client=args.client), ensure_ascii=False, indent=2))
    elif args.command == "activation":
        result = set_activation_mode(args.mode) if args.mode else {"mode": activation_policy.activation_mode()}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("errors"):
            raise SystemExit(1)
    elif args.command == "connect":
        targets = list(resolve_targets(args.target))
        requested = args.components if args.components is not None else args.preset
        if requested is not None:
            for aid, spec in targets:
                profiles.selection(aid, spec, requested)
        results = [connect_agent(aid, spec, dry_run=args.dry_run, components=requested, replace_existing=args.replace_existing) for aid, spec in targets]
        updated_docs, document_issues = refresh_stock_library_docs(fix=not args.dry_run)
        result = {"results": results}
        if updated_docs or document_issues:
            result["library_instructions"] = {"changes": updated_docs, "issues": document_issues}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "disconnect":
        results = [disconnect_agent(aid, spec, force=args.force) for aid, spec in resolve_targets(args.target)]
        print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    elif args.command == "doctor":
        report = run_doctor(fix=args.fix)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "usage":
        since = time.time() - args.days * 86400
        report = audit_log.usage_stats(audit_log.read_events(since=since))
        report["days"] = args.days
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "reader":
        if args.reader_cmd == "status":
            print(json.dumps(isolated_reader.status(client_name=_detect_cli_client()), ensure_ascii=False, indent=2))
        elif args.reader_cmd == "config":
            fallbacks = None
            if args.fallback is not None:
                fallbacks = [x.strip() for x in args.fallback.split(",") if x.strip()]
            cfg = isolated_reader.update_config(
                enabled=args.enabled,
                threshold_chars=args.threshold,
                mode=args.mode,
                backend=args.backend,
                fallback_backends=fallbacks,
                model=args.model,
                timeout_sec=args.timeout,
                max_output_chars=args.max_output,
                cache_enabled=args.cache,
                http_api_base=args.http_api_base,
                http_model=args.http_model,
                http_api_key_env=args.http_api_key_env,
            )
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.reader_cmd == "clear-cache":
            removed = isolated_reader.clear_cache()
            print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False, indent=2))
    elif args.command == "quota":
        if args.quota_cmd == "enable":
            providers = {args.provider: True} if args.provider else None
            cfg = agent_quota.update_config(enabled=True, providers=providers)
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "disable":
            if args.provider:
                cfg = agent_quota.update_config(providers={args.provider: False})
            else:
                cfg = agent_quota.update_config(enabled=False)
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "clear":
            cleared = agent_quota.clear_cache()
            print(json.dumps({"ok": True, "cleared": cleared}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "status":
            if args.days:
                agent_quota.update_config(lookback_days=args.days)
            svc = agent_quota.QuotaService()
            data = svc.status_payload(scan=True)
            if args.provider:
                data["providers"] = [p for p in data["providers"] if p["provider"] == args.provider]
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                cfg = data["config"]
                if not cfg["enabled"]:
                    print("Agent 用量监测当前未启用。运行 `umem quota enable` 开启。此命令只读本地用量和额度缓存。")
                else:
                    s = data["summary"]
                    w_lbl = "全部" if cfg["lookback_days"] == 0 else f"近 {cfg['lookback_days']} 天"
                    print(f"{w_lbl}合计: {s['period_tokens']:,} tokens ({s['period_turns']} 轮) | 今日: {s['today_tokens']:,} tokens")
                    for item in data["providers"]:
                        quota = item.get("quota") or {}
                        plan = f" · {quota['plan']}" if quota.get("plan") else ""
                        print(f"\n{item['display_name']}{plan} [{item['status']}]")
                        print(f"  今日: {item['today']['total_tokens']:,} tokens ({item['today']['turns']} 轮) | {w_lbl}: {item['period']['total_tokens']:,} tokens ({item['sessions_period']} 会话)")
                        if item["enabled"] and item["quota_status"]:
                            print("  " + item["quota_status"], item["quota_hint"])
                        if quota.get("source") == "agy_cli":
                            print(f"  AGY CLI 账号 · {quota['observed_at']} {item['quota_hint']}")
                        for grp in quota.get("groups") or []:
                            for w in grp.get("windows") or []:
                                reset = w.get("reset_at") or "暂未安排"
                                extra = " [已过重置时间]" if w.get("passed_reset") else ""
                                print(f"  {grp['name']} · {w['label']}: 剩余 {w['remaining_percent']:.1f}% (已用 {w['used_percent']:.1f}%) | 重置: {reset}{extra}")
    elif args.command == "l0":
        from unimem_engine import MemoryStore
        scheduler = async_sync.DetachedSyncScheduler() if args.l0_cmd == "approve" else None
        store = MemoryStore(MEMORY_ROOT, async_scheduler=scheduler)
        try:
            if args.l0_cmd == "list":
                result = {"proposals": store.list_l0_proposals()}
            elif args.l0_cmd == "approve":
                result = store.approve_l0_proposal(args.proposal_id)
            else:
                result = store.reject_l0_proposal(args.proposal_id)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "upkeep":
        from unimem_engine import WorkspaceStore
        import upkeep
        scheduler = async_sync.DetachedSyncScheduler() if args.upkeep_cmd == "apply" else None
        ws = WorkspaceStore(MEMORY_ROOT, async_scheduler=scheduler)
        try:
            store = ws._resolve_single_store(args.library or "personal")
            if args.upkeep_cmd == "report":
                result = upkeep.public_morning_note(
                    store,
                    stale_days=args.stale_days,
                    include_dismissed=args.all,
                )
            elif args.upkeep_cmd == "apply":
                result = upkeep.apply_suggestion(store, args.suggestion_id, stale_days=args.stale_days)
            elif args.upkeep_cmd == "dismiss":
                result = upkeep.dismiss_suggestion(store.root, args.suggestion_id, fingerprint=args.fingerprint)
            else:
                result = upkeep.reset_dismissed(store.root, args.suggestion_id)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        finally:
            ws.shutdown()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "version":
        import cli_updater
        info = cli_updater.inspect_install_target()
        print(
            json.dumps(
                {
                    "version": cli_updater.current_version(),
                    "install_kind": info["install_kind"],
                    "can_replace": info["can_replace"],
                    "framework_root": info["target"],
                    "python_command": resolve_python_cmd(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "upgrade":
        import cli_updater
        try:
            report = cli_updater.check_or_upgrade(apply=not args.check, force=args.force)
        except (ValueError, RuntimeError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
