"""Local integration state, instruction templates and recovery records."""

import json
import os
import re
import shlex
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import activation_policy
import skills_hub
from library_paths import FRAMEWORK_ROOT, data_root, global_state_dir, lock_file, unlock_file

from unimem.features.clients.catalog import shim_path
from unimem.features.clients.formats import GEMINI_MD_OWNER, MD_END, MD_START, _read_json_object

SCOPE_CONTRACT_VERSION = 1


MEMORY_ROOT = data_root()
STATE_DIR = global_state_dir()
LEGACY_STATE_DIR = MEMORY_ROOT / ".state"
RESTORE_DIR = STATE_DIR / "restore"
SKILL_BACKUP_DIR = STATE_DIR / "skill-backups"
LOCK_FILE = STATE_DIR / "integration.lock"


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


AGY_REVIEW_TOOLS = ("memory_libraries", "memory_search", "memory_read", "memory_upsert")
SKILLS_DIR = MEMORY_ROOT / "skills"


LIBRARY_TEMPLATE = FRAMEWORK_ROOT / "templates" / "library.md"
# The first L0 heading starts the index. Only the public rules belong in client instructions.
WRITING_POLICY, index_start, _ = LIBRARY_TEMPLATE.read_text(encoding="utf-8").partition("\n## L0 ")
if not index_start:
    raise ValueError("Missing L0 index heading in the public library template.")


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
