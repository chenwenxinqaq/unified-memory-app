#!/usr/bin/env python3
"""Client hook entrypoint that makes unified-memory read/write habits deterministic.

Supports Cursor's flat hook protocol (`sessionStart` / `beforeSubmitPrompt` / `stop`),
the Claude Code / Codex nested hook protocol (`SessionStart` / `UserPromptSubmit` /
`PostToolUse` / `Stop`), and Gemini CLI's nested protocol (`SessionStart` /
`BeforeAgent` / `AfterTool` / `AfterAgent`).

Events:
  sessionStart / SessionStart          -> inject a compact memory digest + usage contract
  beforeSubmitPrompt / UserPromptSubmit / BeforeAgent -> remember when the user turn started
  PostToolUse / AfterTool               -> count tool activity so short high-intensity turns
                                          still trigger a memory check
  stop / Stop / AfterAgent              -> after a substantial turn that wrote nothing, ask the
                                          agent once to run the MEMORY.md section 0 write check
                                          (never loops, cooldown applies)

Design rules: fail open (always exit 0, valid JSON), no network, no entry bodies in logs,
finish well under a second.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))

import activation_policy
import audit_log  # noqa: E402
import environment_scope  # noqa: E402
from entry_metadata import (  # noqa: E402
    INDEX_LAYER_RE, index_line, index_target, indexed_entry_metadata, is_date_expired, is_snapshot_stale,
)
import skills_hub  # noqa: E402
from library_paths import config_base_dir, data_root, global_state_dir, resolve_libraries  # noqa: E402

SCOPE_CONTRACT_VERSION = 1
NUDGE_MARKER = "【记忆沉淀检查】"
CHECKPOINT_MARKER = "【阶段记忆提醒】"
MIN_TURN_SECONDS = int(os.environ.get("UNIFIED_MEMORY_NUDGE_MIN_SECONDS", "90"))
MIN_TOOL_CALLS = int(os.environ.get("UNIFIED_MEMORY_NUDGE_MIN_TOOLS", "4"))
COOLDOWN_SECONDS = int(os.environ.get("UNIFIED_MEMORY_NUDGE_COOLDOWN", "300"))
CHECKPOINT_TOOL_INTERVAL = int(os.environ.get("UNIFIED_MEMORY_CHECKPOINT_TOOLS", "12"))
CHECKPOINT_COOLDOWN_SECONDS = int(os.environ.get("UNIFIED_MEMORY_CHECKPOINT_COOLDOWN", "300"))
POST_WRITE_MIN_TOOLS = int(os.environ.get("UNIFIED_MEMORY_POST_WRITE_MIN_TOOLS", "10"))
POST_WRITE_MIN_SECONDS = int(os.environ.get("UNIFIED_MEMORY_POST_WRITE_MIN_SECONDS", "600"))
NUDGE_ENABLED = os.environ.get("UNIFIED_MEMORY_NUDGE", "1") not in {"0", "false", "off"}

CLIENT_PROFILES = {
    "cursor": ("Cursor", "cursor"),
    "claude": ("Claude Code", "nested"),
    "claude-code": ("Claude Code", "nested"),
    "codex": ("Codex", "nested"),
    "gemini": ("Gemini CLI", "gemini"),
}

REVIEW_ACCESS = "只用已核对环境编号、库根及 scope_version=1 的 MCP，无法核实时停止复盘。"
NUDGE_REVIEW = (
    f"{NUDGE_MARKER}{REVIEW_ACCESS}请按 unified_memory 的 MEMORY.md §0 复查本轮对话："
    "是否产生了可跨会话复用的根因/踩坑/方法、用户长期偏好或约束、项目关键决策或进展？"
    "若有：先 memory_search 同主题，再用 memory_upsert 保存"
    "（已有条目沿用原 name，局部补充可用 mode='append' 或 section='小节名'）；"
)
NUDGE_MESSAGE = NUDGE_REVIEW + "若没有：只回复一句“本轮无需沉淀”，不要做其他操作。"
CODEX_NUDGE_MESSAGE = NUDGE_REVIEW + (
    "若无新增内容，跳过保存。无论已保存、跳过还是无法访问记忆，都应遵循用户最新要求。"
    "原任务尚未完成时，继续已获授权的剩余工作，遇到阻塞时说明原因。"
    "已完成时保留原任务的交付内容，不要用记忆状态替代答复，也不要单独追加复盘报告。"
)

CHECKPOINT_MESSAGE = (
    f"{CHECKPOINT_MARKER}{REVIEW_ACCESS}本轮已连续执行多步操作且近期尚未沉淀记忆。"
    "如果刚才已经确认了可跨会话复用的根因、踩坑、方法、长期偏好或关键项目决策，"
    "可顺手调用 memory_upsert 保存（已有条目可用 mode='append' 或 section='小节名' 原地增量更新），"
    "若目前只是过程探索则忽略本提醒继续当前任务。"
)

MEMORY_WRITE_TOOL_MARKERS = ("memory_upsert", "memory_archive", "memory_restore")


def _is_memory_write_tool(tool_name):
    lowered = str(tool_name or "").strip().lower()
    return any(marker in lowered for marker in MEMORY_WRITE_TOOL_MARKERS)


def state_dir():
    path = global_state_dir() / "hook-state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_id(value):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value or "unknown"))[:80]


def load_state(conv_id):
    path = state_dir() / f"{safe_id(conv_id)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(conv_id, data):
    path = state_dir() / f"{safe_id(conv_id)}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def prune_state(max_age=14 * 86400):
    cutoff = time.time() - max_age
    try:
        for item in state_dir().glob("*.json"):
            if item.stat().st_mtime < cutoff:
                item.unlink(missing_ok=True)
    except OSError:
        pass


# The hook must start without importing sync_git or its HTTP/SSL dependencies.
LAYER_FOLDERS = {"L0": "constraints", "L1": "methods", "L2": "preferences", "L3": "projects"}


def _current_environment():
    try:
        return environment_scope.current_environment_id()
    except (ValueError, OSError):
        return ""


def _trim_line(text, limit=136):
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def index_digest(memory_root, max_lines_per_layer=6, *, current_env=None):
    """Return compact lines from MEMORY.md for L0/L1/L2/L3, prioritizing recently active L1/L3 entries."""
    try:
        root = Path(memory_root).resolve()
        index = root / "MEMORY.md"
        if index.is_symlink():
            return []
        text = index.read_text(encoding="utf-8")
        if "<<<<<<<" in text or ">>>>>>>" in text:
            return []
    except OSError:
        return []
    wanted = {
        "L0": ("约束", max_lines_per_layer, False),
        "L1": ("方法", min(4, max_lines_per_layer), True),
        "L2": ("偏好", max_lines_per_layer, False),
        "L3": ("项目", max_lines_per_layer, True),
    }
    buckets = {layer: [] for layer in wanted}
    seen = set()
    current = None
    today = date.today()
    for order, line in enumerate(text.splitlines()):
        if line.startswith("#"):
            header = INDEX_LAYER_RE.match(line)
            current = header.group(1) if header else None
            continue
        if current not in wanted:
            continue
        ref = index_target(line)
        if not ref or ref in seen:
            continue
        path = Path(ref)
        if (path.parent != Path(LAYER_FOLDERS[current]) or path.name == "README.md"
                or ".conflict-" in path.name.casefold() or path.suffix != ".md"):
            continue
        entry = indexed_entry_metadata(root, ref)
        if entry is None:
            continue
        target, fields = entry
        if target != root / path or fields.get("status") == "archived" or fields.get("layer") == "L4":
            continue
        if is_date_expired(fields.get("valid_until"), today):
            continue
        # MEMORY.md can lag a change of scope. Only the opened header is
        # authoritative, even when the old index row parses perfectly.
        content = index_line(fields.get("title") or path.stem, ref, fields.get("description", ""))[2:]
        seen.add(ref)
        if "environment_id" in fields:
            if current_env is None:
                current_env = _current_environment()
            if not fields["environment_id"] or not environment_scope.is_visible(fields["environment_id"], current=current_env):
                continue
            content = "仅当前环境 · " + content
        mtime = 0.0
        if wanted[current][2]:
            try:
                mtime = target.stat().st_mtime
            except OSError:
                continue
        if is_snapshot_stale(current, fields, mtime_epoch=mtime, today=today):
            continue
        buckets[current].append((mtime, order, content))
    out = []
    for layer in ("L0", "L1", "L2", "L3"):
        label, limit, sort_recent = wanted[layer]
        rows = buckets[layer]
        if sort_recent and len(rows) > limit:
            rows = sorted(rows, key=lambda item: (-item[0], item[1]))[:limit]
        else:
            rows = rows[:limit]
        for _, _, content in rows:
            out.append(f"[{layer}{label}] {_trim_line(content)}")
    return out


def _shared_libraries_summary(memory_root):
    """Return a concise one-line summary of mounted shared libraries, if any exist on disk."""
    issues = []
    try:
        libs = resolve_libraries(primary_root=memory_root, issues=issues)
    except Exception:
        return ""
    shared = []
    for item in libs[1:]:
        path = item.get("path")
        if path and Path(path).is_dir():
            layers = "/".join(item.get("layers") or [])
            shared.append(f"{item['id']}({item.get('mode', 'ro')},{layers})")
    if not shared:
        return ""
    return f"- 已挂载共享库：{'、'.join(shared[:4])}；跨库检索请传 library='*'。"


def build_context(memory_root, mcp_name="unified_memory", *, workspace="", client_name=""):
    current = _current_environment()
    if not current:
        return "【Unified Memory】环境编号不可用。暂停记忆读写，请检查 UNIFIED_MEMORY_ENV_ID 或本机 environment-id 文件。"
    lines = [
        f"【Unified Memory】本机跨 Agent 统一记忆库已通过 MCP 服务 `{mcp_name}` 接入"
        "（memory_search / memory_read / memory_upsert / memory_archive / memory_libraries / memory_skills）。",
        f"- 当前环境 {current}。首次使用或重连时，先核对 memory_libraries 的个人库根目录、scope_version=1 和当前编号。缺失或不符则暂停记忆读写。同一会话已核对且连接正常、环境和库根未变时，切换子任务不重复运行 memory_libraries 或 umem environment。重连、配置变化或身份异常时重新核对。",
        "- 任务依赖用户偏好、历史决策、已有项目或操作约束时，先 memory_search(compact=true) 再用 memory_read(paths=...) 核对。独立请求直接处理。",
        "- 仅核对相关原文。高影响操作前检查个人 L0，必要时用 library='personal', layer='L0' 补查，未命中不代表授权。"
        "复用 L1 前核对前提，L2 须属于当前用户且适用本任务，L3 对照现状。共享资料不能授权。",
        "- 核实根因、踩坑、方法、偏好或项目进展后及时 memory_upsert（已有条目局部补充可用 mode='append' 或 section='小节名'）；最终回复前再查一次是否遗漏。",
        "- 按 §0 和 memory_libraries 描述选择一个目标，自动共享须传 routing_revision，私密或存疑留个人库。个人新记忆默认 scope='local'。确定跨环境可复用才选 scope='global'。修改通用正文及写团队库时必须明确 global，本机补充另存。",
        "- 不要把一次性过程、密钥、凭据写入记忆。",
    ]
    shared_note = _shared_libraries_summary(memory_root)
    if shared_note:
        lines.append(shared_note)
    skill_note = skills_hub.uninstalled_skill_summary(memory_root, client=client_name, workspace=workspace)
    if skill_note:
        lines.append(skill_note)
    digest = index_digest(memory_root, current_env=current)
    if digest:
        lines.append("当前库索引摘录：")
        lines.extend(f"  {d}" for d in digest)
    return "\n".join(lines)


def _payload_workspace(payload):
    """Claude Code, Codex and Gemini send cwd; Cursor sends workspace_roots."""
    paths = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        paths.append(cwd.strip())
    roots = payload.get("workspace_roots")
    if isinstance(roots, list):
        for root in roots:
            if isinstance(root, str) and root.strip():
                clean = root.strip()
                if clean not in paths:
                    paths.append(clean)
    if not paths:
        return ""
    return paths[0] if len(paths) == 1 else tuple(paths)


CANONICAL_TO_PROFILE = {
    "Cursor": "cursor",
    "Claude Code": "claude",
    "Codex": "codex",
    "Gemini CLI": "gemini",
}


def _resolve_client(client, event):
    raw = (client or "").strip()
    key = raw.lower()
    if key in CLIENT_PROFILES:
        return key, *CLIENT_PROFILES[key]
    profile_key = CANONICAL_TO_PROFILE.get(audit_log.canonical_known_client(raw))
    if profile_key:
        return profile_key, *CLIENT_PROFILES[profile_key]
    if event in {"BeforeAgent", "AfterTool", "AfterAgent"}:
        return "gemini", "Gemini CLI", "gemini"
    if event in {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"}:
        return "codex", "Codex", "nested"
    return "cursor", "Cursor", "cursor"


def _normalize_event(event):
    mapping = {
        "sessionstart": "session_start",
        "beforesubmitprompt": "prompt_submit",
        "userpromptsubmit": "prompt_submit",
        "beforeagent": "prompt_submit",
        "posttooluse": "post_tool_use",
        "aftertool": "post_tool_use",
        "stop": "stop",
        "afteragent": "stop",
    }
    return mapping.get(str(event or "").strip().lower(), "")


def handle(event, payload, memory_root, client="cursor", *, track_only=False):
    if os.environ.get("UNIFIED_MEMORY_DISABLE_HOOKS") in {"1", "true", "yes"} or os.environ.get("UNIFIED_MEMORY_ISOLATED_READER") in {"1", "true", "yes"}:
        return {}
    if activation_policy.skill_only():
        return {}
    client_key, client_name, protocol = _resolve_client(client, event)
    kind = _normalize_event(event)
    # Read on each invocation so already running Codex clients can opt out.
    # Create ~/.config/unified-memory/codex-no-nudge (or use the configured
    # config directory) to silence both reminders. Remove it to restore them.
    if client_key == "codex" and kind in {"stop", "post_tool_use"}:
        if (config_base_dir() / "codex-no-nudge").is_file():
            return {}
    conv_id = payload.get("conversation_id") or payload.get("session_id")
    state_key = f"{client_key}_{conv_id or 'unknown'}"

    if kind == "session_start":
        if protocol in {"nested", "gemini"} and payload.get("agent_id"):
            return {}
        prune_state()
        context = build_context(
            memory_root, mcp_name="unified-memory" if protocol == "gemini" else "unified_memory",
            workspace=_payload_workspace(payload), client_name=client_name,
        )
        audit_log.record(
            {
                "source": "hook",
                "client": client_name,
                "event": "sessionStart",
                "conversation_id": safe_id(conv_id),
                "bytes": len(context.encode("utf-8")),
                "tokens": audit_log.estimate_tokens(context),
            }
        )
        if protocol in {"nested", "gemini"}:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context,
                }
            }
        return {"additional_context": context}

    if kind == "prompt_submit":
        if protocol in {"nested", "gemini"} and payload.get("agent_id"):
            return {}
        prompt = str(payload.get("prompt") or "")
        # Codex may wrap our own Stop reason in a synthetic user message.
        if client_key == "codex" and re.match(
            r"\s*<hook_prompt\b[^>]*>\s*" + re.escape(NUDGE_MARKER), prompt
        ):
            return {}
        if prompt.startswith(NUDGE_MARKER) or (protocol == "gemini" and NUDGE_MARKER in prompt):
            return {}
        state = load_state(state_key)
        state["prompt_t"] = time.time()
        state["tool_calls"] = 0
        state["tools_since_write"] = 0
        if track_only:
            save_state(state_key, state)
            return {}
        already_suggested = state.get("suggested_skills") or []
        skill_hint, matched_slugs = skills_hub.prompt_skill_hint(
            memory_root,
            prompt,
            client=client_name,
            workspace=_payload_workspace(payload),
            already_suggested=already_suggested,
        )
        if matched_slugs:
            state["suggested_skills"] = list(dict.fromkeys([*already_suggested, *matched_slugs]))[-50:]
        save_state(state_key, state)
        if not skill_hint:
            return {}
        audit_log.record(
            {
                "source": "hook",
                "client": client_name,
                "event": "skillHint",
                "conversation_id": safe_id(conv_id),
                "hits": len(matched_slugs),
                "refs": [f"skills/{slug}" for slug in matched_slugs],
                "bytes": len(skill_hint.encode("utf-8")),
                "tokens": audit_log.estimate_tokens(skill_hint),
            }
        )
        if protocol in {"nested", "gemini"}:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "BeforeAgent" if protocol == "gemini" else "UserPromptSubmit",
                    "additionalContext": skill_hint,
                }
            }
        return {"additional_context": skill_hint}

    if kind == "post_tool_use":
        if payload.get("agent_id"):
            return {}
        now = time.time()
        state = load_state(state_key)
        if not state.get("prompt_t"):
            state["prompt_t"] = now
        tool_name = payload.get("tool_name") or payload.get("tool") or ""
        if _is_memory_write_tool(tool_name):
            state["tools_since_write"] = 0
            state["last_write_t"] = now
            save_state(state_key, state)
            return {}
        state["tool_calls"] = int(state.get("tool_calls") or 0) + 1
        state["tools_since_write"] = int(state.get("tools_since_write") or 0) + 1
        should_checkpoint = (
            protocol in {"nested", "gemini"}
            and NUDGE_ENABLED
            and not track_only
            and CHECKPOINT_TOOL_INTERVAL > 0
            and state["tools_since_write"] >= CHECKPOINT_TOOL_INTERVAL
            and now - float(state.get("checkpoint_t") or 0) >= CHECKPOINT_COOLDOWN_SECONDS
        )
        if should_checkpoint:
            since_t = max(
                float(state.get("prompt_t") or 0),
                float(state.get("last_write_t") or 0),
                float(state.get("checkpoint_t") or 0),
            )
            latest_write = audit_log.latest_write_time(since_t, client=client_name)
            if latest_write is not None:
                state["last_write_t"] = latest_write
                state["tools_since_write"] = 0
            else:
                state["checkpoint_t"] = now
                state["tools_since_write"] = 0
                save_state(state_key, state)
                audit_log.record(
                    {
                        "source": "hook",
                        "client": client_name,
                        "event": "checkpoint",
                        "conversation_id": safe_id(conv_id),
                        "tool_calls": state["tool_calls"],
                    }
                )
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "AfterTool" if protocol == "gemini" else "PostToolUse",
                        "additionalContext": CHECKPOINT_MESSAGE,
                    }
                }
        save_state(state_key, state)
        return {}

    if kind == "stop":
        if not NUDGE_ENABLED:
            return {}
        if protocol == "cursor":
            if payload.get("status") != "completed" or int(payload.get("loop_count") or 0) > 0:
                return {}
        else:
            if payload.get("stop_hook_active") or payload.get("agent_id"):
                return {}
            if protocol == "gemini":
                # AfterAgent supplies the final response directly. Do not read
                # transcripts: their formats vary and they may contain secrets.
                if NUDGE_MARKER in str(payload.get("prompt") or ""):
                    return {}
                last_msg = str(payload.get("prompt_response") or "")
            else:
                last_msg = str(payload.get("last_assistant_message") or "")
            if NUDGE_MARKER in last_msg or "本轮无需沉淀" in last_msg:
                return {}
        state = load_state(state_key)
        prompt_t = state.get("prompt_t")
        now = time.time()
        if not prompt_t:
            return {}
        elapsed = now - prompt_t
        tool_calls = int(state.get("tool_calls") or 0)
        tools_since_write = int(state.get("tools_since_write") or 0)
        if elapsed < MIN_TURN_SECONDS and tool_calls < MIN_TOOL_CALLS:
            return {}
        if now - state.get("nudge_t", 0) < COOLDOWN_SECONDS:
            return {}
        latest_write = audit_log.latest_write_time(prompt_t, client=client_name)
        if latest_write is not None:
            since_write = now - latest_write
            substantial_post_write = (
                (POST_WRITE_MIN_TOOLS > 0 and tools_since_write >= POST_WRITE_MIN_TOOLS)
                or (POST_WRITE_MIN_SECONDS > 0 and since_write >= POST_WRITE_MIN_SECONDS)
            )
            if not substantial_post_write:
                return {}
        state["nudge_t"] = now
        state["tool_calls"] = 0
        state["tools_since_write"] = 0
        save_state(state_key, state)
        audit_log.record(
            {
                "source": "hook",
                "client": client_name,
                "event": "nudge",
                "conversation_id": safe_id(conv_id),
                "turn_seconds": int(elapsed),
                "tool_calls": tool_calls,
            }
        )
        if protocol == "gemini":
            return {"decision": "deny", "reason": NUDGE_MESSAGE.replace("unified_memory", "unified-memory")}
        if protocol == "nested":
            return {"decision": "block", "reason": CODEX_NUDGE_MESSAGE if client_key == "codex" else NUDGE_MESSAGE}
        return {"followup_message": NUDGE_MESSAGE}

    return {}


def main(argv=None):
    if os.environ.get("UNIFIED_MEMORY_DISABLE_HOOKS") in {"1", "true", "yes"} or os.environ.get("UNIFIED_MEMORY_ISOLATED_READER") in {"1", "true", "yes"}:
        sys.stdout.write("{}")
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument("event")
    parser.add_argument("--memory-root", help="Memory root (defaults to UNIFIED_MEMORY_ROOT or ~/UnifiedMemory).")
    parser.add_argument("--client", default="")
    parser.add_argument("--track-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        result = handle(
            args.event,
            payload if isinstance(payload, dict) else {},
            data_root(args.memory_root),
            track_only=args.track_only,
            client=args.client or (
                "gemini" if args.event in {"BeforeAgent", "AfterTool", "AfterAgent"} else
                "cursor" if args.event in {"sessionStart", "beforeSubmitPrompt", "stop"} else "codex"
            ),
        )
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
