"""Small synthetic transcripts for offline checks. No access to a real client home."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3


def stamp(day, offset=0):
    when = datetime.fromisoformat(day) + timedelta(hours=12, seconds=offset)
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def block(kind, text):
    return {"type": kind, "text": text}


def codex(role, text, ts):
    return {"type": "response_item", "timestamp": ts,
            "payload": {"type": "message", "role": role,
                        "content": [block("output_text" if role == "assistant" else "input_text", text)]}}


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def _varint(x):
    out = bytearray()
    while x >= 128:
        out.append(x % 128 + 128)
        x >>= 7
    return bytes(out) + bytes([x])


def field(key, data):
    return _varint(key * 8 + 2) + _varint(len(data)) + data


def workspace(project, second=None):
    uri = Path(project).as_uri().encode()
    return field(1, field(1, uri)) + field(7, Path(second or project).as_uri().encode())


def agy_db(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE trajectory_metadata_blob(id INTEGER, data BLOB)")
        conn.execute("INSERT INTO trajectory_metadata_blob VALUES (1, ?)", (data,))
        conn.commit()
    finally:
        conn.close()


def seed(home, project, source, slug, turns, day="2026-06-15", *, variant="antigravity"):
    """Each turn is (role, text) or (role, text, YYYY-MM-DD in local time)."""
    home = Path(home)
    cwd = str(project)
    if source == "codex":
        path = home / ".codex/sessions/2026/06/15" / f"rollout-{slug}.jsonl"
        data = [{"type": "session_meta", "payload": {"cwd": cwd, "id": slug}}]
    elif source == "claude":
        path = home / ".claude/projects/test" / f"{slug}.jsonl"
        data = []
    elif source == "antigravity":
        directory = home / ".gemini" / variant
        agy_db(directory / "conversations" / (slug + ".db"), workspace(project))
        path = directory / "brain" / slug / ".system_generated/logs/transcript.jsonl"
        data = []
    elif source == "deepseek":
        path = home / ".dsh/sessions/demo" / slug / "session.jsonl"
        data = [{"type": "session", "cwd": cwd, "id": slug, "createdAt": 1700000000000}]
    else:
        raise ValueError("unknown source")
    for i, (role, text, *days) in enumerate(turns):
        ts = stamp(days[0] if days else day, i)
        if source == "codex":
            data.append(codex(role, text, ts))
        elif source == "claude":
            content = text if role == "user" else [block("text", text)]
            data.append(dict(type=role, cwd=cwd, timestamp=ts, message=dict(role=role, content=content)))
        elif source == "antigravity":
            kind = "USER_INPUT" if role == "user" else "PLANNER_RESPONSE"
            if role == "user":
                text = "<USER_REQUEST>\n" + text + "\n</USER_REQUEST>\n<ADDITIONAL_METADATA>excluded</ADDITIONAL_METADATA>"
            data.append(dict(type=kind, content=text, step_index=i, created_at=ts, thinking="hidden"))
        else:
            body = dict(role=role, content=[block("text", text)])
            ms = int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
            data.append(dict(type=role + "/message", seq=i, time=ms, data=body if role == "user" else {"message": body}))
    return write(path, data)
