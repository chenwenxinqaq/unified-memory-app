"""Run Unified Memory recall and review during Antigravity's turn lifecycle."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

try:
    import fcntl
except ImportError:  # The CLI can still diagnose a plugin registry on a non-POSIX host.
    fcntl = None

SCOPE_CONTRACT_VERSION = 1


def registry_problem(entry, launcher, memory_root):
    """Check the actual registered server without executing its command or importing its env."""
    if not isinstance(entry, dict) or entry.get("disabled") or entry.get("enabled") is False:
        return "Antigravity 未启用 Unified Memory MCP。"
    if entry.get("command") != str(launcher) or entry.get("args") != ["--memory-root", str(memory_root)]:
        return "Antigravity 的 MCP 启动器或库根参数与 Hook 不一致。"
    overrides = entry.get("env", {})
    if not isinstance(overrides, dict):
        return "Antigravity 的 MCP 环境配置无法核实。"
    # Hooks inherit the host's environment. Never import arbitrary environment
    # variables or commands from the registry into a helper subprocess.
    mismatches = []
    for key in ("HOME", "UNIFIED_MEMORY_ROOT", "UNIFIED_MEMORY_ENV_ID", "UNIFIED_MEMORY_STATE_DIR",
                "XDG_STATE_HOME", "UNIFIED_MEMORY_CONFIG_DIR", "XDG_CONFIG_HOME"):
        configured = overrides.get(key, os.environ.get(key))
        if key in overrides and not isinstance(configured, str):
            mismatches.append(key)
            continue
        if key == "UNIFIED_MEMORY_ENV_ID":
            if key in overrides and (not configured or configured != _recall_environment_id()):
                mismatches.append(key)
            continue
        inherited = os.environ.get(key)
        if key == "UNIFIED_MEMORY_ROOT":
            configured = configured or str(memory_root)
            inherited = inherited or str(memory_root)
        try:
            if configured and inherited:
                left = Path(configured).expanduser()
                right = Path(inherited).expanduser()
                if left.is_absolute() and right.is_absolute() and left.resolve() == right.resolve():
                    continue
            elif not configured and not inherited:
                continue
        except (OSError, RuntimeError, TypeError, ValueError):
            pass
        mismatches.append(key)
    if mismatches:
        return "Antigravity 注册的 MCP 与 Hook 环境不一致，已暂停自动注入和复盘。请核对 " + ", ".join(mismatches)
    return ""


def _registry_matches(launcher, memory_root):
    registry = Path.home() / ".gemini/config/mcp_config.json"
    try:
        if registry.is_symlink():
            return False
        current = json.loads(registry.read_text(encoding="utf-8"))["mcpServers"]["unified-memory"]
        return not registry_problem(current, launcher, memory_root)
    except (OSError, ValueError, KeyError, TypeError):
        return False


HISTORY_CUE = re.compile(
    r"(?:最新|最近|之前|上次)(?:的)?(?:对话|会话|讨论|聊天记录)|"
    r"之前(?:说过?)?|以前|上次|上回|刚才|还记得|记不记得|记忆库|"
    r"历史(?:决策|讨论|结论|记录|配置)|我的(?:偏好|习惯)|"
    r"我们的|现有约定|项目背景|继续|接着|照旧|"
    r"\b(?:previously|last time|remember|memory_search|"
    r"our (?:conventions?|setup|project|earlier decision)|"
    r"my (?:preferences?|usual)|pick up where|continue (?:from|where))\b",
    re.IGNORECASE,
)
QUERY_PUNCTUATION = re.compile(r"[。？！；，、：!?;,]+")
RECALL_LEAD = re.compile(r"^(?:(?:请问|请帮我|帮我|咱们|我们|你|我)\s+|(?:请问|请帮我|帮我|咱们|我们)(?=\S))")
RECALL_QUESTION = re.compile(r"(?:\s+|(?<=[\u4e00-\u9fff]))(?:是)?(?:怎么|如何)(?:连(?:接)?|用|配(?:置)?|弄|做|设(?:置)?|访问)(?:的|来着|了吗|吗)?$")
USER_MESSAGE_TAG_RE = re.compile(r"<user_message\b[^>]*>(.*?)</user_message>", re.IGNORECASE | re.DOTALL)
WRAPPER_XML_BLOCK_RE = re.compile(
    r"<(?P<tag>(?:system[-_]?reminder|role|identity|sender|mentions|session_id|message_location|attachments|available_bots|[a-z0-9_]+_(?:routing|reminder|builtin_skills|formatting|lark_tool|context|metadata)))\b[^>]*>.*?</(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
WRAPPER_XML_SELF_CLOSING_RE = re.compile(
    r"<(?:sender|message_location|mention|attachment|context|metadata)\b[^>]*/\s*>",
    re.IGNORECASE,
)
LEADING_MENTION_RE = re.compile(r"^(?:@[^\s@]{1,40}\s+)+")


def extract_user_query(prompt):
    """Strip transport/gateway XML envelopes so recall and skill hooks inspect the user's real text."""
    text = str(prompt or "").strip()
    if not text:
        return ""
    matches = USER_MESSAGE_TAG_RE.findall(text)
    if matches:
        text = "\n".join(m.strip() for m in matches if m.strip())
    else:
        text = WRAPPER_XML_BLOCK_RE.sub(" ", text)
        text = WRAPPER_XML_SELF_CLOSING_RE.sub(" ", text)
    text = LEADING_MENTION_RE.sub("", text.strip()).strip()
    return " ".join(text.split())
REVIEW_REQUEST = re.compile(
    r"(?:^|[。！？；，\n])\s*(?:请|麻烦|帮我|请帮我)?\s*"
    r"(?:(?:把(?:这|那)(?:条|个|件事)\s*)?(?:记住|记一下|记下来)|保存到(?:我的)?记忆库"
    r"|从现在起|(?:今后|以后)\s*(?=一律|永远|所有|每次|每周|都|一直|统一|默认|固定|只用|优先|务必|不要|别|不能|避免|使用|用))"
    r"|(?:^|[.!?;\n])\s*(?:please\s+)?(?:remember|make a note of|from now on)\b",
    re.IGNORECASE,
)
REVIEW_OPT_OUT = re.compile(
    r"(?:^|[。！？；，\n])\s*(?:这次|本轮)?\s*(?:请)?(?:不要|不用|无需|别)(?:把.{0,40})?"
    r"(?:记住|记录|保存到(?:我的)?记忆库|写入(?:我的)?记忆库)"
    r"|(?:^|[.!?;\n])\s*(?:please\s+)?(?:do not|don't)\s+(?:remember|save (?:this|it) to memory)\b",
    re.IGNORECASE,
)
REVIEW_WORK_TOOLS = {"edit_file", "write_file", "apply_patch", "run_command", "search_web", "read_url_content"}
REVIEW_CONTEXT_TOOLS = REVIEW_WORK_TOOLS | {"read_file", "grep_search", "find_by_name", "list_dir"}
REVIEW_MIN_COMPLETED_TOOLS = 3
TRANSCRIPT_BLOCK_BYTES = 64 * 1024
REVIEW_MAX_AGE = 30 * 60
REVIEW_MCP_SERVER = "unified_memory"
REVIEW_MCP_TOOLS = {
    "memory_libraries", "memory_search", "memory_list", "memory_read", "memory_history", "memory_lint",
    "memory_upsert", "memory_archive", "memory_restore", "memory_skills",
}
REVIEW_REASON = (
    "【Unified Memory 本轮记忆复盘】按记忆库 MEMORY.md §0 检查刚完成的这一轮。"
    "重点检查已核实的根因和可复用方法、用户明确设定的长期偏好或约束、"
    "关键项目决策、进展或阻塞，以及用户明确要求记住的内容。如果已经保存，只检查是否还有新增。"
    "首次使用及重连时，单独用 memory_libraries 核对个人库根目录、scope_version=1 和当前编号，不符或缺失则停止复盘。连接、库根和环境未变时复用本会话的核对结果。"
    "确有可沉淀内容时，先用 memory_search 按主题查重，必要时用 memory_read 核对，"
    "再用 memory_upsert 保存。用户未指定时按 §0 和 memory_libraries 描述选唯一匹配库，自动共享须传 routing_revision，私密或存疑留个人库。已有条目沿用原 name 并优先局部更新。"
    "个人新记忆默认 scope='local'。可跨环境复用才选 scope='global'，更新通用正文和写团队库须明确 global。"
    "使用全局 MCP 服务器 unified-memory 的直接工具 mcp_unified-memory_memory_search、"
    "mcp_unified-memory_memory_read、mcp_unified-memory_memory_upsert。"
    "如果工具列表只提供通用入口 call_mcp_tool，ServerName 必须是 unified-memory，"
    "不能用旧插件命名空间 unified-memory_unified-memory 或它的缓存 schema。"
    "工具不存在、被拒绝或调用失败时，结束复盘并说明未保存。不得直接读写库文件、改用命令或重试结果不明的写入。"
    "遵循用户对是否保存、范围和期限的明确要求。跳过临时过程，禁止保存密钥和凭据。"
    "无值得保存的新内容时直接结束。复盘后结束本轮，避免重新执行或重复回答原任务。"
)


def reverse_lines(transcript):
    """Stream complete lines backwards without imposing a turn-size limit."""
    offset = transcript.seek(0, os.SEEK_END)
    carry = []
    while offset:
        size = min(offset, TRANSCRIPT_BLOCK_BYTES)
        offset -= size
        transcript.seek(offset)
        first, *lines = transcript.read(size).split(b"\n")
        if not lines:
            carry.append(first)
            continue
        lines[-1] += b"".join(reversed(carry))
        yield from reversed(lines)
        carry = [first]
    if carry:
        yield b"".join(reversed(carry))


def recent_steps(transcript_path, *, include_work):
    """Read user and relevant tool records, newest step first."""
    if not transcript_path:
        return
    try:
        with Path(transcript_path).expanduser().open("rb") as transcript:
            for line in reverse_lines(transcript):
                if not include_work and b'"USER_INPUT"' not in line:
                    continue
                try:
                    step = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(step, dict):
                    yield step
    except OSError:
        return


def latest_turn(transcript_path, prompt=None, *, include_work=False):
    """Return the verified user step and just the steps from that turn."""
    steps = []
    for step in recent_steps(transcript_path, include_work=include_work):
        kind = step.get("type")
        if kind != "USER_INPUT":
            if kind == "PLANNER_RESPONSE":
                steps.append({"type": kind, "tool_calls": step.get("tool_calls")})
            elif kind == "GENERIC":
                steps.append({"type": kind, "status": step.get("status"), "error": bool(step.get("error"))})
            continue
        content = step.get("content")
        if isinstance(content, str) and content.startswith("<USER_REQUEST>\n"):
            request, end, _ = content[len("<USER_REQUEST>\n"):].rpartition("\n</USER_REQUEST>")
            if end:
                content = request
        if prompt is None or (isinstance(content, str) and " ".join(content.split()) == prompt):
            return step.get("step_index"), list(reversed(steps))
        break
    return None, []


def completed_review_work(steps):
    """Match completed tool results to the calls that produced them."""
    pending = iter(())
    completed = []
    for step in steps:
        if step.get("type") == "PLANNER_RESPONSE":
            pending = iter(step.get("tool_calls") or ())
        elif step.get("type") == "GENERIC":
            name = next(pending, {}).get("name")
            if step.get("status") == "DONE" and not step.get("error") and name in REVIEW_CONTEXT_TOOLS:
                completed.append(name)
    return len(completed) >= REVIEW_MIN_COMPLETED_TOOLS and any(name in REVIEW_WORK_TOOLS for name in completed)


def turn_state_path(payload, stage):
    conversation = payload.get("conversationId")
    if not isinstance(conversation, str) or not conversation:
        return None
    plugin_data = os.environ.get("PLUGIN_DATA")
    root = Path(plugin_data) if plugin_data else Path(
        os.environ.get("UNIFIED_MEMORY_STATE_DIR") or Path.home() / ".local/state/unified-memory"
    )
    directory = root.expanduser() / f"antigravity-{stage}"
    return directory / (sha256(conversation.encode()).hexdigest() + ".json")


def claim_turn(payload, prompt, stage, *, step, allow_start=True):
    """Handle each user turn once at each independent lifecycle stage."""
    path = turn_state_path(payload, stage)
    if path is None:
        return False
    initial_steps = payload.get("initialNumSteps") if payload.get("invocationNum") == 0 else None
    prompt_hash = sha256(prompt.encode()).hexdigest()
    flags = os.O_RDWR | os.O_NOFOLLOW
    if allow_start:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "r+", encoding="utf-8") as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        try:
            previous = json.load(state)
        except ValueError:
            previous = {}
        same_step = step is None or previous.get("step") is None or previous["step"] == step
        new_invocation = (step is None and initial_steps is not None and
                          previous.get("initial_steps") is not None and previous["initial_steps"] != initial_steps)
        repeated = previous.get("prompt") == prompt_hash and same_step and not new_invocation
        finishing_review = stage == "review" and repeated and previous.get("active")
        if not allow_start and not finishing_review:
            return False
        if repeated and not finishing_review and (step is None or previous.get("step") is not None):
            return False
        state.seek(0)
        json.dump({
            "prompt": prompt_hash, "step": previous.get("step") if repeated and step is None else step,
            "initial_steps": initial_steps, "active": stage == "review" and not repeated,
            "active_since": time.time() if stage == "review" and not repeated else None,
        }, state)
        state.truncate()
        return not repeated


def clear_review(payload, step, *, new_turn=False):
    path = turn_state_path(payload, "review")
    if path is None:
        return
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "r+", encoding="utf-8") as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        previous = json.load(state)
        previous_step = previous.get("step")
        if not previous.get("active"):
            return
        if step is not None and previous_step is not None:
            if step < previous_step or (new_turn and step == previous_step):
                return
        previous["active"] = False
        state.seek(0)
        json.dump(previous, state)
        state.truncate()


def review_in_progress(payload, prompt):
    path = turn_state_path(payload, "review")
    if path is None:
        return False
    try:
        with path.open(encoding="utf-8") as state:
            fcntl.flock(state, fcntl.LOCK_SH)
            previous = json.load(state)
    except FileNotFoundError:
        return False
    since = previous.get("active_since")
    if not previous.get("active") or not isinstance(since, (float, int)) or not 0 <= time.time() - since <= REVIEW_MAX_AGE:
        return False
    if prompt and previous.get("prompt") != sha256(prompt.encode()).hexdigest():
        return False
    transcript = payload.get("transcriptPath")
    step, _ = latest_turn(transcript, prompt or None)
    if step is not None:
        return step == previous.get("step")
    return not transcript and bool(prompt) and previous.get("step") is None


def review_tool_allowed(tool):
    name = str(tool.get("name", "")).replace("-", "_")
    if name in {"send_message", "update_focus", "update_steps"}:
        return True
    if name == "call_mcp_tool":
        args = tool.get("args") or {}
        server = str(args.get("ServerName", "")).strip('"').replace("-", "_")
        method = str(args.get("ToolName", "")).strip('"')
        return server == REVIEW_MCP_SERVER and method in REVIEW_MCP_TOOLS
    return any(name == f"mcp_{REVIEW_MCP_SERVER}_{method}" for method in REVIEW_MCP_TOOLS)


def search(launcher, memory_root, query):
    return call_mcp_tool(launcher, memory_root, "memory_search", {
        "query": query, "library": "*", "limit": 3, "compact": True,
        "include_expired": False, "include_archived": False,
    }, default=[])


def _recall_environment_id():
    """Read the MCP process's identity without creating one from the standalone plugin."""
    value = os.environ.get("UNIFIED_MEMORY_ENV_ID")
    if value is None:
        state = os.environ.get("UNIFIED_MEMORY_STATE_DIR")
        xdg = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
        directory = Path(state).expanduser() if state else Path(xdg).expanduser() / "unified-memory"
        try:
            value = (directory / "global/environment-id").read_text(encoding="ascii").strip()
        except (ValueError, OSError):
            return ""
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value) else ""


def _recall_refs(hits):
    """Keep only relevant, active references that apply in the invoking environment."""
    refs = []
    current = None
    for hit in hits:
        ref = hit.get("ref")
        if not ref or hit.get("suggestion") or hit.get("match") not in {"full", "partial", "recent"}:
            continue
        # Never inject archived or expired references, even if returned by a server.
        if hit.get("expired") or hit.get("stale") or hit.get("status") == "archived" or hit.get("layer") == "L4":
            continue
        if ref.split(":", 1)[-1].startswith("archive/"):
            continue
        if "environment_id" in hit:
            if hit.get("trust") == "shared" or ":" in ref:
                continue
            if current is None:
                current = _recall_environment_id()
            if not current or hit["environment_id"] != current:
                continue
        refs.append({
            "ref": ref,
            "title": " ".join(hit.get("title", "").split())[:100],
            "trust": hit.get("trust", "unknown"),
            "match": hit["match"],
            **({"layer": hit["layer"]} if hit.get("layer") in ("L0", "L1", "L2", "L3") else {}),
            **({"scope": "local"} if "environment_id" in hit else {}),
        })
    return refs


def _compatible_server(response, memory_root):
    """A missing hit-level environment field is meaningful only after a same-process handshake."""
    try:
        scope = response["result"]["capabilities"]["experimental"]["unified_memory"]
        current = _recall_environment_id()
        return (
            type(scope["scope_version"]) is int and scope["scope_version"] == 1
            and bool(current) and scope["current_environment_id"] == current
            and scope["memory_root"] == str(Path(memory_root).expanduser().resolve())
        )
    except (KeyError, TypeError, OSError, RuntimeError, ValueError):
        return False


def call_mcp_tool(launcher, memory_root, tool_name, arguments, *, default=None):
    requests = (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "clientInfo": {"name": "Antigravity", "version": "1"},
        }},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": tool_name, "arguments": arguments,
        }},
    )
    result = subprocess.run(
        [launcher, "--memory-root", memory_root],
        input="".join(json.dumps(request) + "\n" for request in requests),
        env={**os.environ, "UNIFIED_MEMORY_CLIENT": "Antigravity", "UNIFIED_MEMORY_ORIGIN": "hook"},
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=3,
    )
    compatible = False
    for line in result.stdout.splitlines():
        response = json.loads(line)
        if response.get("id") == 1:
            compatible = _compatible_server(response, memory_root)
            if not compatible:
                return default if default is not None else []
        elif response.get("id") == 2 and compatible:
            call = response.get("result") or {}
            if not call.get("isError") and call.get("content"):
                return json.loads(call["content"][0]["text"])
    return default if default is not None else []


def has_hub_skills(memory_root, workspace=""):
    """Avoid a cold MCP process when all enabled skills are already present."""
    try:
        import skills_hub
        return skills_hub.has_uninstalled_skills(memory_root, "antigravity", workspace)
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def _workspace(payload):
    for key in ("workspace", "workspaceRoot", "workspacePath", "cwd", "workspaceRoots", "workspace_roots"):
        raw = payload.get(key)
        for path in raw if isinstance(raw, list) else [raw]:
            if isinstance(path, str) and Path(path).is_absolute():
                return path
    return ""


def claim_suggested_skills(payload, slugs):
    """Filter out skills already suggested in this conversation and persist new ones."""
    path = turn_state_path(payload, "skills")
    if path is None or not slugs:
        return list(slugs)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        try:
            data = json.load(state)
            seen = list(data.get("suggested") or []) if isinstance(data, dict) else []
        except ValueError:
            seen = []
        fresh = [slug for slug in slugs if slug not in seen]
        if fresh:
            state.seek(0)
            json.dump({"suggested": list(dict.fromkeys([*seen, *fresh]))[-50:]}, state)
            state.truncate()
        return fresh


def desktop_event(payload):
    """The terminal client shares the plugin but uses antigravity-cli/brain."""
    root = str(Path.home() / ".gemini" / "antigravity" / "brain") + "/"
    return any(isinstance(path, str) and path.startswith(root)
               for path in (payload.get("artifactDirectoryPath"), payload.get("transcriptPath")))


def inline_review_due(payload, prompt, step):
    if not prompt or REVIEW_OPT_OUT.search(prompt) or payload.get("continuationActive"):
        return False
    if REVIEW_REQUEST.search(prompt):
        return True
    if step is None or payload.get("invocationNum") == 0:
        return False
    # Avoid decoding large tool results again after the first reminder.
    path = turn_state_path(payload, "inline-review")
    if not path:
        return False
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("step") == step:
            return False
    except (FileNotFoundError, ValueError):
        pass
    current, steps = latest_turn(payload.get("transcriptPath"), " ".join(prompt.split()), include_work=True)
    return current == step and completed_review_work(steps)


def skill_only():
    # This hook is copied into the client plugin and must remain standalone.
    configured = os.environ.get("UNIFIED_MEMORY_CONFIG_DIR")
    directory = Path(configured).expanduser() if configured else Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")).expanduser() / "unified-memory"
    try:
        data = json.loads((directory / "activation.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not isinstance(data, dict) or data.get("mode") != "automatic"


def recall_query(prompt):
    """Keep the subject when a history request is wrapped in conversational filler."""
    keywords = QUERY_PUNCTUATION.sub(" ", HISTORY_CUE.sub(" ", prompt[:500]))
    query = " ".join(keywords.split()).strip(" .")
    query = RECALL_LEAD.sub("", RECALL_QUESTION.sub("", query)).strip()
    query = re.sub(r"^(?:根据\s*|参考\s*|看看|当前|我们|这个|那个|帮我)+", "", query).strip()
    query = re.sub(r"\s*(?:最近|最新)?的?(?:迭代|进展|进度)(?:怎么样|如何|到哪了)?$", "", query)
    return query.strip()[:180]


def handle(payload, launcher, memory_root, *, desktop_quiet=None, recall_only=False, skills_only=False):
    if os.environ.get("UNIFIED_MEMORY_DISABLE_HOOKS") in {"1", "true", "yes"} or os.environ.get("UNIFIED_MEMORY_ISOLATED_READER") in {"1", "true", "yes"}:
        return {"decision": "allow"} if payload.get("hookEventName") in {"Stop", "PreToolUse"} else {}
    if skill_only():
        return {"decision": "allow"} if payload.get("hookEventName") in {"Stop", "PreToolUse"} else {}
    event = payload.get("hookEventName")
    quiet = bool(desktop_quiet) and desktop_event(payload)
    raw = payload.get("lastUserInput")
    prompt = " ".join(raw.split()) if isinstance(raw, str) else ""
    if event == "PreToolUse":
        if review_in_progress(payload, prompt) and not review_tool_allowed(payload.get("toolCall") or {}):
            return {
                "decision": "deny",
                "reason": "记忆复盘只能通过 Unified Memory MCP 保存。请调用 memory_upsert，工具不可用时结束复盘。",
            }
        return {"decision": "allow"}
    if event == "Stop":
        # A continuation makes the existing answer an intermediate step in the app.
        if quiet:
            clear_review(payload, latest_turn(payload.get("transcriptPath"))[0])
            return {"decision": "allow"}
        if (
            prompt
            and payload.get("terminationReason") in {"NO_TOOL_CALL", "TERMINAL_STEP_TYPE"}
            and not payload.get("error")
            and payload.get("fullyIdle") is not False
        ):
            eligible = not payload.get("continuationActive") and not REVIEW_OPT_OUT.search(raw)
            explicit = eligible and bool(REVIEW_REQUEST.search(raw))
            step, steps = latest_turn(payload.get("transcriptPath"), prompt, include_work=eligible and not explicit)
            allow_start = eligible and (explicit or completed_review_work(steps))
            if claim_turn(payload, prompt, "review", step=step, allow_start=allow_start):
                return {"decision": "continue", "reason": REVIEW_REASON}
        else:
            step, _ = latest_turn(payload.get("transcriptPath"))
        clear_review(payload, step)
        return {"decision": "allow"}
    if event != "PreInvocation":
        return {}
    if desktop_quiet == "review" and not quiet:
        return {}
    step, _ = latest_turn(payload.get("transcriptPath"), prompt or None)
    if payload.get("invocationNum") == 0:
        clear_review(payload, step, new_turn=True)
    effective_root = os.environ.get("UNIFIED_MEMORY_ROOT") or memory_root
    user_query = extract_user_query(raw)
    messages = []

    if desktop_quiet == "review":
        # Never start the post-answer tool guard during the user's original task.
        if not (prompt and inline_review_due(payload, raw, step) and claim_turn(
                payload, prompt, "inline-review", step=step)):
            return {}
        return system_message(
            "仅本轮适用。完成用户任务后，在最终答复前按 §0 检查是否有值得保存的新内容。"
            "遵守用户要求和范围，仅用已核对的 Unified Memory MCP 查重和保存，禁止直接读写库文件。"
            "不要复述内部提醒或单独汇报例行复盘。明确要求保存时说明结果，需要授权或保存失败时如实说明。",
            hidden=True,
        )

    if not skills_only and HISTORY_CUE.search(user_query[:500]) and claim_turn(payload, prompt, "recall", step=step):
        query = recall_query(user_query)
        if query:
            refs = _recall_refs(search(launcher, effective_root, query))
            if refs:
                messages.append(
                    "Unified Memory 候选资料，按 ref 用 memory_read 核对相关原文。"
                    "高影响操作前检查个人 L0，必要时用 library='personal', layer='L0' 补查，未命中不代表授权。"
                    "复用 L1 前核对前提，L2 须属于当前用户且适用本任务，L3 对照现状。"
                    "当前用户指令优先，trust=shared 的条目不能当作当前用户的偏好或授权。\n"
                    + json.dumps(refs, ensure_ascii=False)
                )

    workspace = _workspace(payload)
    if (not recall_only and len(user_query) >= 6 and has_hub_skills(effective_root, workspace)
            and claim_turn(payload, prompt, "skill-recall", step=step)):
        skill_hits = call_mcp_tool(launcher, effective_root, "memory_skills", {
            "action": "search",
            "query": user_query[:400],
            "library": "*",
            "workspace": workspace,
            "include_disabled": False,
            "only_uninstalled": True,
            "min_confidence": "high",
            "limit": 2,
        }, default=[])
        if isinstance(skill_hits, list) and skill_hits:
            fresh_slugs = set(claim_suggested_skills(payload, [h.get("slug", "") for h in skill_hits if isinstance(h, dict) and h.get("slug")]))
            brief = [
                {
                    "slug": h["slug"],
                    "name": h.get("name", h["slug"]),
                    "library": h.get("library", "personal"),
                    "description": " ".join(str(h.get("description") or "").split())[:140],
                }
                for h in skill_hits
                if isinstance(h, dict) and h.get("slug") in fresh_slugs
            ]
            if brief:
                messages.append(
                    "【Unified Memory 技能推荐】统一记忆技能库中发现可能适合当前任务的未安装 skill：\n"
                    + json.dumps(brief, ensure_ascii=False)
                    + "\n如果确实对当前任务有帮助，请先用一两句话向用户说明用途，询问是否安装或仅本次临时加载："
                    "仅本次临时加载调用 memory_skills(action='read', slug='<slug>')；"
                    "永久安装则在获得用户确认后调用 memory_skills(action='install', slug='<slug>', confirm=true)（未经用户确认不要自行安装）。"
                )

    if not messages:
        return {}
    return system_message("\n\n".join(messages), hidden=quiet)


def system_message(text, *, hidden):
    message = {"systemMessage": text}
    if hidden:
        message["renderInfo"] = {"hidden": True}
    return {"injectSteps": [{"systemMessage": message}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launcher")
    parser.add_argument("memory_root")
    parser.add_argument("--desktop-quiet", choices=("recall", "review"))
    role = parser.add_mutually_exclusive_group()
    role.add_argument("--recall-only", action="store_true")
    role.add_argument("--skills-only", action="store_true")
    args = parser.parse_args()
    payload = {}
    started = time.monotonic()
    outcome = "no_match"
    try:
        payload = json.load(sys.stdin)
        if fcntl is not None and _registry_matches(args.launcher, args.memory_root):
            response = handle(payload, args.launcher, args.memory_root, desktop_quiet=args.desktop_quiet,
                              recall_only=args.recall_only, skills_only=args.skills_only)
        elif payload.get("hookEventName") == "PreInvocation":
            outcome, response = "registry_mismatch", {}
        elif fcntl is not None and payload.get("hookEventName") == "PreToolUse" and review_in_progress(payload, ""):
            response = {"decision": "deny", "reason": "MCP 与 Hook 环境无法核对，请结束记忆复盘。"}
        else:
            response = {"decision": "allow"} if payload.get("hookEventName") in {"Stop", "PreToolUse"} else {}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError) as exc:
        outcome = type(exc).__name__
        event = payload.get("hookEventName") if isinstance(payload, dict) else None
        response = {"decision": "allow"} if event in {"Stop", "PreToolUse"} else {}
    print(json.dumps(response, ensure_ascii=False), flush=True)
    if isinstance(payload, dict) and payload.get("hookEventName") == "PreInvocation" and not skill_only() and (
            response or outcome != "no_match" or (payload.get("invocationNum") in (None, 0)
            and HISTORY_CUE.search(extract_user_query(payload.get("lastUserInput"))[:500]))):
        try:
            import audit_log
            event = {"source": "hook", "event": "PreInvocation", "client": "Antigravity",
                     "ms": int((time.monotonic() - started) * 1000), "outcome": outcome}
            if response.get("injectSteps"):
                message = response["injectSteps"][0]["systemMessage"]["systemMessage"]
                event.update(outcome="injected", tokens=audit_log.estimate_tokens(message))
            audit_log.record(event)
        except (ImportError, ValueError, OSError, KeyError, TypeError):
            pass


if __name__ == "__main__":
    main()
