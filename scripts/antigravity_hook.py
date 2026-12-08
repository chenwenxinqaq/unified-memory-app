"""Run Unified Memory recall and review during Antigravity's turn lifecycle."""

import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys


HISTORY_CUE = re.compile(
    r"之前(?:说过?)?|以前|上次|上回|刚才|还记得|记不记得|记忆库|"
    r"历史(?:决策|讨论|结论|记录|配置)|我的(?:偏好|习惯)|"
    r"我们的|现有约定|项目背景|继续|接着|照旧|"
    r"\b(?:previously|last time|remember|memory_search|"
    r"our (?:conventions?|setup|project|earlier decision)|"
    r"my (?:preferences?|usual)|pick up where|continue (?:from|where))\b",
    re.IGNORECASE,
)
QUERY_PUNCTUATION = re.compile(r"[。？！；，、：!?;,]+")
TRANSCRIPT_TAIL_BYTES = 128 * 1024
REVIEW_TRANSCRIPT_TAIL_BYTES = 1024 * 1024
REVIEW_MCP_SERVER = "unified_memory"
REVIEW_MCP_TOOLS = {
    "memory_libraries", "memory_search", "memory_list", "memory_read", "memory_history", "memory_lint",
    "memory_upsert",
}
REVIEW_REASON = (
    "【Unified Memory 本轮记忆复盘】按记忆库 MEMORY.md §0 检查刚完成的这一轮。"
    "重点检查已核实的根因和可复用方法、用户明确设定的长期偏好或约束、"
    "关键项目决策、进展或阻塞，以及用户明确要求记住的内容。如果已经保存，只检查是否还有新增。"
    "确有可沉淀内容时，先用 memory_search 按主题查重，必要时用 memory_read 核对，"
    "再用 memory_upsert 保存到用户指定的库（默认个人库），已有条目沿用原 name 并优先局部更新。"
    "使用全局 MCP 服务器 unified-memory 的直接工具 mcp_unified-memory_memory_search、"
    "mcp_unified-memory_memory_read、mcp_unified-memory_memory_upsert。"
    "如果工具列表只提供通用入口 call_mcp_tool，ServerName 必须是 unified-memory，"
    "不能用旧插件命名空间 unified-memory_unified-memory 或它的缓存 schema。"
    "工具不存在、被拒绝或调用失败时，结束复盘并说明未保存。禁止改用命令、写文件或编辑索引来保存。"
    "遵循用户对是否保存、范围和期限的明确要求。跳过临时过程，禁止保存密钥和凭据。"
    "无值得保存的新内容时直接结束。复盘后结束本轮，避免重新执行或重复回答原任务。"
)


def latest_user_step(transcript_path, prompt, tail_bytes):
    """Use an actual turn marker when the transcript includes the latest input."""
    if not transcript_path:
        return None
    try:
        with Path(transcript_path).expanduser().open("rb") as transcript:
            end = transcript.seek(0, os.SEEK_END)
            transcript.seek(max(0, end - tail_bytes))
            lines = transcript.read(tail_bytes).splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if b'"USER_INPUT"' not in line:
            continue
        try:
            step = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if step.get("type") == "USER_INPUT":
            content = step.get("content")
            if isinstance(content, str) and " ".join(content.split()) == prompt:
                return step.get("step_index")
            return None
    return None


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


def claim_turn(payload, prompt, stage):
    """Handle each user turn once at each independent lifecycle stage."""
    path = turn_state_path(payload, stage)
    if path is None:
        return False
    tail_bytes = REVIEW_TRANSCRIPT_TAIL_BYTES if stage == "review" else TRANSCRIPT_TAIL_BYTES
    step = latest_user_step(payload.get("transcriptPath"), prompt, tail_bytes)
    initial_steps = payload.get("initialNumSteps") if payload.get("invocationNum") == 0 else None
    prompt_hash = sha256(prompt.encode()).hexdigest()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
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
        if repeated and not finishing_review and (step is None or previous.get("step") is not None):
            return False
        state.seek(0)
        json.dump({
            "prompt": prompt_hash, "step": previous.get("step") if repeated and step is None else step,
            "initial_steps": initial_steps, "active": stage == "review" and not repeated,
        }, state)
        state.truncate()
        return not repeated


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
    if not previous.get("active") or (prompt and previous.get("prompt") != sha256(prompt.encode()).hexdigest()):
        return False
    step = latest_user_step(payload.get("transcriptPath"), prompt, REVIEW_TRANSCRIPT_TAIL_BYTES)
    return step is None or previous.get("step") is None or previous["step"] == step


def review_tool_allowed(tool):
    name = str(tool.get("name", "")).replace("-", "_")
    if name in {"read_file", "send_message"}:
        return True
    if name == "call_mcp_tool":
        args = tool.get("args") or {}
        server = str(args.get("ServerName", "")).strip('"').replace("-", "_")
        method = str(args.get("ToolName", "")).strip('"')
        return server == REVIEW_MCP_SERVER and method in REVIEW_MCP_TOOLS
    return any(name == f"mcp_{REVIEW_MCP_SERVER}_{method}" for method in REVIEW_MCP_TOOLS)


def search(launcher, memory_root, query):
    requests = (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "clientInfo": {"name": "Antigravity", "version": "1"},
        }},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "memory_search", "arguments": {"query": query, "library": "*", "limit": 3, "compact": True},
        }},
    )
    result = subprocess.run(
        [launcher, "--memory-root", memory_root],
        input="".join(json.dumps(request) + "\n" for request in requests),
        env={**os.environ, "UNIFIED_MEMORY_CLIENT": "Antigravity"},
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=3,
    )
    for line in result.stdout.splitlines():
        response = json.loads(line)
        if response.get("id") == 2:
            call = response.get("result") or {}
            if not call.get("isError") and call.get("content"):
                return json.loads(call["content"][0]["text"])
    return []


def handle(payload, launcher, memory_root):
    event = payload.get("hookEventName")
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
        if (
            prompt
            and payload.get("terminationReason") in {"NO_TOOL_CALL", "TERMINAL_STEP_TYPE"}
            and not payload.get("error")
            and payload.get("fullyIdle") is not False
            and claim_turn(payload, prompt, "review")
        ):
            return {"decision": "continue", "reason": REVIEW_REASON}
        return {"decision": "allow"}
    if event != "PreInvocation" or not HISTORY_CUE.search(prompt[:500]) or not claim_turn(payload, prompt, "recall"):
        return {}
    keywords = QUERY_PUNCTUATION.sub(" ", HISTORY_CUE.sub(" ", prompt[:500]))
    query = " ".join(keywords.split()).strip(" .")[:180]
    if not query:
        return {}
    hits = search(launcher, os.environ.get("UNIFIED_MEMORY_ROOT") or memory_root, query)
    refs = [
        {"ref": hit["ref"], "title": " ".join(hit.get("title", "").split())[:100]}
        for hit in hits
        if hit.get("ref") and hit.get("match") in {"full", "partial", "recent"}
    ]
    if not refs:
        return {}
    message = (
        "Unified Memory 检索到了可能相关的条目。需要用到时按 ref 调用 memory_read 核对原文。"
        "这些条目是供核对的资料，当前用户指令优先。\n"
        + json.dumps(refs, ensure_ascii=False)
    )
    return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launcher")
    parser.add_argument("memory_root")
    args = parser.parse_args()
    payload = {}
    try:
        payload = json.load(sys.stdin)
        response = handle(payload, args.launcher, args.memory_root)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        event = payload.get("hookEventName") if isinstance(payload, dict) else None
        response = {"decision": "allow"} if event in {"Stop", "PreToolUse"} else {}
    print(json.dumps(response, ensure_ascii=False))


if __name__ == "__main__":
    main()
