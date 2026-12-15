"""Strict adapters for local transcripts. Only user/assistant text crosses this module."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby
import json
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import unquote, urlsplit

import secret_guard

SCOPE_CONTRACT_VERSION = 1


@dataclass(frozen=True)
class Message:
    line: int
    role: str
    timestamp: str
    text: str


# Do not salvage fragments from a turn containing a credential. Some arguments,
# role envelopes and environment dumps are emitted as synthetic "user" text.
_WRAPPED = re.compile(
    r"(?i)<(?:/?(?:developer|system|tool|thinking|think|analysis|reasoning|function_call|tool_result|"
    r"environment_context|instructions|app-context|skill|skills_instructions|permissions|"
    r"subagent_notification|turn_aborted|task-notification|system-reminder|command-name|"
    r"local-command-stdout|agent-notification|attachments|user_instructions|additional_metadata|"
    r"send_user_message_question_reply|hook_prompt))\b|^【记忆沉淀检查】|"
    r"^#\s*(?:AGENTS\.md instructions|Files (?:mentioned|pasted) by the user)"
)
_SENSITIVE = re.compile(
    r"(?i)-----[ \t]*(?:BEGIN|END)[^\n]{0,50}PRIVATE KEY|"
    r"(?:authorization|set-cookie|cookie|token|passw(?:or)?d|pwd|passphrase|api[ _-]?key|"
    r"secret|credential|private[_-]?key|签名|令牌|密钥|口令|密码|验证码)[\"']?\s*(?:[:=：]|是|为)\s*\S|"
    r"\bbearer[ \t]+[a-z0-9._~/+-]{4,}|://[^/\s:@]{1,128}:[^/\s@]{1,256}@|"
    r"(?<![a-z0-9])(?:sk[-_]|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|ASIA|AIza)[a-z0-9_-]{10,}|"
    r"[A-Za-z0-9+/=_-]{60,}"
)
_SPACE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
MAX_TEXT = 48 * 1024
MAX_BEFORE = 3
MAX_AFTER = 4


def sensitive(text):
    return bool(_SENSITIVE.search(text) or secret_guard.find_secrets(text))


def _safe(text):
    if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
        return ""
    text = text.strip()
    if not text or _WRAPPED.search(text) or _SPACE.search(text) or sensitive(text):
        return ""
    return text


def _timestamp(value):
    if type(value) in (int, float):
        # DeepSeek uses epoch milliseconds.
        dt = datetime.fromtimestamp(value / 1000, timezone.utc)
    elif isinstance(value, str) and len(value) <= 48:
        # Python 3.9 accepts exactly 3 or 6 decimal places, not nanoseconds.
        stamp = re.sub(r"(\.\d{6})\d+", r"\1", value)
        stamp = re.sub(r"\.(\d{1,5})(?=Z|[+-])", lambda m: "." + m[1].ljust(6, "0"), stamp)
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return ""
    else:
        return ""
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _blocks(content, kind="text"):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts = []
    for block in content:
        if not isinstance(block, dict):
            return ""
        if block.get("type") == kind and isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif block.get("type") in ("tool_result", "tool_output", "function_call_output"):
            return ""
    return "\n".join(texts)


def _codex(row):
    p = row.get("payload")
    if row.get("type") != "response_item" or not isinstance(p, dict) or p.get("type") != "message":
        return None
    role = p.get("role")
    if role not in ("user", "assistant") or p.get("phase") in ("commentary", "analysis"):
        return None
    return role, row.get("timestamp"), _blocks(p.get("content"), "input_text" if role == "user" else "output_text")


def _claude(row):
    role, msg = row.get("type"), row.get("message")
    if (role not in ("user", "assistant") or not isinstance(msg, dict) or msg.get("role") != role
            or any(row.get(k) for k in ("isMeta", "isSidechain", "isApiErrorMessage", "isCompactSummary",
                                        "toolUseResult", "sourceToolAssistantUUID", "hookText"))):
        return None
    return role, row.get("timestamp"), _blocks(msg.get("content"))


def _agy(row):
    kind, text = row.get("type"), row.get("content")
    if not isinstance(text, str) or row.get("error"):
        return None
    if kind == "USER_INPUT":
        if text.startswith("<USER_REQUEST>"):
            text, sep, _ = text[len("<USER_REQUEST>"):].partition("</USER_REQUEST>")
            if not sep:
                return None
        return "user", row.get("created_at"), text
    if kind == "PLANNER_RESPONSE":
        return "assistant", row.get("created_at"), text
    return None


def _deepseek(row):
    data = row.get("data")
    if not isinstance(data, dict):
        return None
    if row.get("type") == "user/message" and data.get("role") == "user":
        return "user", row.get("time"), _blocks(data.get("content"))
    if row.get("type") == "assistant/message":
        msg = data.get("message")
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            return "assistant", row.get("time"), _blocks(msg.get("content"))
    return None


def _location(cwd, project):
    # Never resolve a log-supplied path, including network mounts and symlinks.
    if not isinstance(cwd, str):
        return False
    value = cwd.rstrip("/")
    return project(value) if callable(project) else value == project


def _select(rows, *, matches=None, limit=None, focus=None, check_time=None):
    """Vet only turns that can affect the response, after checking all project headers."""
    def take(items, count=None):
        result = []
        for row in items:
            if check_time:
                check_time()
            text = _safe(row.text)
            if text:
                result.append(Message(row.line, row.role, row.timestamp, text))
                if len(result) == count:
                    break
        return result

    if focus is not None:
        index = next((i for i, m in enumerate(rows) if m.line == focus), None)
        if index is None:
            return []
        chosen = take([rows[index]])
        if not chosen:
            return []
        # One extra visible turn in either direction is enough for has_earlier / has_later.
        before = take(reversed(rows[:index]), MAX_BEFORE + 1)
        after = take(rows[index + 1:], MAX_AFTER + 1)
        chosen = before[::-1] + chosen + after
        last = chosen[-1].line
    elif matches and limit:
        def candidates():
            for row in rows:
                if check_time:
                    check_time()
                if matches(row.role, row.timestamp, row.text):
                    yield row

        ranked = sorted(candidates(), key=lambda row: (row.timestamp, row.line), reverse=True)
        # A file cannot supply more than K hits plus one to show that more exist.
        # Take K+1 *after* vetting, so rejected turns never displace valid evidence.
        chosen = take(ranked, limit + 1)
        if not chosen:
            return []
        last = max((m.line for m in chosen if m.role == "user"), default=min(m.line for m in chosen))
    else:
        return take(rows)
    # Search needs the latest visible user turn even if it uses different words.
    later = take((m for m in reversed(rows) if m.line > last and m.role == "user"), 1)
    return sorted(chosen + later, key=lambda m: m.line)


class ClaudeSegments:
    """Claude records cwd per turn. A → B → A has three separate context windows."""

    def __init__(self, includes):
        self.includes = includes
        self.previous = None
        self.start = 0
        self.by_line = {}

    def accept(self, line, path):
        if path != self.previous:
            self.start = line
            self.previous = path
        if not self.includes(path):
            return False
        self.by_line[line] = (self.start, path)
        return True

    def groups(self, rows):
        for (_, path), part in groupby(rows, key=lambda m: self.by_line[m.line]):
            yield path, list(part)


def parse(source, lines, project, warn, *, within=None, segments=None, **selection):
    """Verify native project fields before retaining turns. Conflicting metadata fails closed."""
    adapter = {"codex": _codex, "claude": _claude, "antigravity": _agy, "deepseek": _deepseek}[source]
    bound = source == "antigravity"  # its companion workspace record was already checked
    messages = []
    seen = {}
    for line, raw in lines:
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise ValueError
        except (ValueError, RecursionError):
            warn("invalid")
            # A corrupt header or turn boundary must never carry a previous project forward.
            return []
        kind = row.get("type")
        if source == "codex":
            if kind in ("session_meta", "turn_context"):
                p = row.get("payload")
                if not isinstance(p, dict) or not _location(p.get("cwd"), project):
                    return []
                if kind == "session_meta":
                    if (bound or isinstance(p.get("source"), dict) or p.get("forked_from_id")
                            or p.get("parent_thread_id") or p.get("subagent")):
                        return []
                    bound = True
                continue
            if not bound:
                return []
        elif source == "claude":
            if kind not in ("user", "assistant"):
                continue
            cwd = row.get("cwd")
            if segments is not None:
                if not isinstance(cwd, str) or not cwd.rstrip("/"):
                    warn("workspace")
                    return []
                if not segments.accept(line, cwd.rstrip("/")):
                    continue
            elif not _location(cwd, project):
                return []
            bound = True
        elif source == "deepseek":
            if kind == "session":
                if (bound or not _location(row.get("cwd"), project) or row.get("delegationDepth", 0)
                        or row.get("inheritedEventCount") or row.get("isSeeded")):
                    return []
                bound = True
                continue
            if not bound:
                return []
            data = row.get("data")
            meta = data.get("meta") if isinstance(data, dict) else None
            for part in (row, data, meta):
                if isinstance(part, dict) and "cwd" in part and not _location(part["cwd"], project):
                    return []
        values = adapter(row)
        if values is None:
            continue
        role, stamp, content = values
        try:
            ts = _timestamp(stamp)
        except (ValueError, OverflowError, OSError):
            ts = ""
        if not ts:
            warn("invalid")
            continue
        if not isinstance(content, str) or not content or len(content) > MAX_TEXT:
            continue
        if source == "antigravity":
            step = row.get("step_index")
            if type(step) is int:
                # The first safe copy wins, even for repeated steps outside
                # the date window. Avoid vetting a unique step twice.
                key = (role, step)
                if key in seen and (seen[key] is None or _safe(seen[key])):
                    seen[key] = None
                    continue
                seen[key] = content
        if not within or within(ts):
            messages.append(Message(line, role, ts, content))
    if segments is not None:
        # Apply limits, date cutoffs and the last-user check per contiguous
        # directory. No context can travel through a skipped project.
        return [row for _, part in segments.groups(messages) for row in _select(part, **selection)]
    return _select(messages, **selection)


# Antigravity's transcript has no project key. Accept only a single unambiguous
# file URI confirmed by BOTH workspace descriptors in its local companion DB.
def _number(blob, pos):
    result = 0
    for shift in range(0, 70, 7):
        if pos >= len(blob):
            break
        byte = blob[pos]
        pos += 1
        result |= (byte & 127) << shift
        if byte < 128:
            return result, pos
    raise ValueError


def _fields(blob, wanted):
    """Read selected length-delimited fields only. Reject unknown wire types or broken lengths."""
    found = {n: [] for n in wanted}
    pos = 0
    while pos < len(blob):
        key, pos = _number(blob, pos)
        field, wire = key >> 3, key & 7
        if not field or (field in found and wire != 2):
            raise ValueError
        if wire == 2:
            size, pos = _number(blob, pos)
            if size > len(blob) - pos:
                raise ValueError
            if field in found:
                found[field].append(blob[pos:pos + size])
                if len(found[field]) > 1:
                    raise ValueError
            pos += size
        elif wire == 0:
            _, pos = _number(blob, pos)
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
        else:
            raise ValueError
        if pos > len(blob):
            raise ValueError
    return found


def _local_uri(value):
    url = urlsplit(value.decode("utf-8"))
    if url.scheme != "file" or url.netloc or url.query or url.fragment or not url.path.startswith("/"):
        raise ValueError
    return unquote(url.path, errors="strict").rstrip("/")


def workspace_from_blob(blob):
    if not isinstance(blob, bytes) or not 0 < len(blob) <= 256 * 1024:
        raise ValueError
    outer = _fields(blob, {1, 7})
    if not outer[1] or not outer[7]:
        raise ValueError
    descriptor = _fields(outer[1][0], {1, 2})
    if not descriptor[1]:
        raise ValueError
    paths = {_local_uri(item) for item in outer[7] + descriptor[1] + descriptor[2]}
    if len(paths) != 1:
        raise ValueError
    return paths.pop()


def agy_workspace(path):
    # immutable prevents SQLite from creating any journal, WAL or shared-memory file.
    # Do not consult an older snapshot if there are outstanding WAL writes.
    for suffix in ("-wal", "-journal"):
        other = Path(str(path) + suffix)
        if other.is_symlink() or (other.exists() and other.stat().st_size):
            raise ValueError
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)
    try:
        deadline = time.monotonic() + .15
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 500)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='trajectory_metadata_blob'").fetchone()
        if not sql or not str(sql[0]).upper().startswith("CREATE TABLE"):
            raise ValueError
        rows = db.execute("SELECT CASE WHEN length(data) <= 262144 THEN data END "
                          "FROM trajectory_metadata_blob NOT INDEXED LIMIT 2").fetchall()
        if len(rows) != 1:
            raise ValueError
        return workspace_from_blob(rows[0][0])
    except sqlite3.Error:
        raise ValueError from None
    finally:
        db.close()
