"""Local environment identity and applicability of synchronized memory entries.

An id is an opaque label, not a hardware fingerprint or an access credential.
The id file lives beside the other machine-local state, never in a Git library.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
import re
import secrets

from library_paths import global_state_dir, lock_file, unlock_file, _atomic_write_bytes

SCOPE_CONTRACT_VERSION = 1
ENV_VAR = "UNIFIED_MEMORY_ENV_ID"
_request_id = ContextVar("unified_memory_environment", default=None)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# These are hints about portability, not a scan for confidential content.
_LOCAL_HINT = re.compile(
    r"本机|本环境|这台(?:电脑|设备|主机|服务器|机器)|当前(?:机器|主机|设备|环境)|"
    r"(?<![a-z0-9_/])(?:/Users/|/home/|/root/|/Volumes/|/Applications/|/opt/homebrew/|/mnt/|"
    r"~/|\$HOME/|[a-z]:[\\/]Users[\\/])|"
    r"(?<![a-z0-9_.])(?:localhost|127\.0\.0\.1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![a-z0-9_]|\.\d)|"
    r"\b(?:this (?:machine|host|device|environment)|hostname\s*[:=]|ssh\s+[\w.-]+@)",
    re.IGNORECASE,
)


def valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _validated(value):
    if not valid_id(value):
        raise ValueError(f"Invalid environment ID. Check {ENV_VAR} or the local environment-id file.")
    return value


def current_environment_id():
    """Resolve a process override or create one persistent random id under a process lock."""
    pinned = _request_id.get()
    if pinned is not None:
        return pinned
    override = os.environ.get(ENV_VAR)
    if override is not None:
        return _validated(override)
    path = global_state_dir() / "environment-id"
    try:
        return _validated(path.read_text(encoding="ascii").strip())
    except FileNotFoundError:
        pass
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as handle:
        lock_file(handle.fileno())
        try:
            if not path.exists():
                _atomic_write_bytes(path, f"env-{secrets.token_hex(12)}\n".encode("ascii"))
            return _validated(path.read_text(encoding="ascii").strip())
        finally:
            unlock_file(handle.fileno())


@contextmanager
def request_environment(expected):
    """Use the handshake identity throughout this call, even during state replacement."""
    current = current_environment_id()
    if expected is not None and current != expected:
        raise ValueError("记忆环境编号已变化，请核对配置并重新连接 MCP。")
    token = _request_id.set(current)
    try:
        yield current
    finally:
        _request_id.reset(token)


def matches(environment_id, *, role="personal", current=None, view=""):
    """Apply a single visibility rule. Only an explicit inspection view can show foreign entries."""
    if view not in ("", "local", "global", "other") or role not in ("personal", "shared"):
        return False
    if environment_id == "":
        return view in ("", "global")
    if not valid_id(environment_id):
        return False
    if view == "global":
        return False
    local = role == "personal" and environment_id == (current if current is not None else current_environment_id())
    return not local if view == "other" else local


def is_visible(environment_id, current=None):
    """Legacy entries without a binding continue to apply across environments."""
    return matches(environment_id, current=current)


def contract(root):
    return {"scope_version": SCOPE_CONTRACT_VERSION, "current_environment_id": current_environment_id(),
            "memory_root": str(Path(root).expanduser().resolve())}


def identity_source():
    return ENV_VAR if ENV_VAR in os.environ else str(global_state_dir() / "environment-id")


def ensure_local(meta):
    if not is_visible(meta.get("environment_id", "")):
        raise ValueError("这条记忆属于其他环境。请在原环境核实，或使用不同的条目名称。")


def scope_info(environment_id):
    return {"environment_id": environment_id} if environment_id else {}


def entry_scope(environment_id):
    """Explicit read/write routing for entries, including legacy unscoped documents."""
    return {"scope": "local" if environment_id else "global", **scope_info(environment_id)}


def has_local_hints(*parts):
    return any(_LOCAL_HINT.search(part or "") for part in parts)


def resolve_scope(scope, existing_meta, *, role="personal"):
    """Never infer portability from prose. Retain bindings unless a writer explicitly changes them."""
    if scope not in (None, "local", "global"):
        raise ValueError("scope must be local or global.")
    if existing_meta is not None:
        ensure_local(existing_meta)
    previous = (existing_meta or {}).get("environment_id", "")
    if role == "shared":
        if previous or scope != "global":
            raise ValueError("共享库只接受明确指定 scope='global' 的通用记忆。环境专属内容请另存到个人库。")
        return ""
    if existing_meta is not None and scope is None:
        return previous
    return "" if scope == "global" else current_environment_id()
