"""Machine-only permissions for reading project transcripts. No log discovery here."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import unicodedata

import environment_scope
from library_paths import _atomic_write_json, config_base_dir, mounts_config_lock

SCOPE_CONTRACT_VERSION = 1

SOURCES = {
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude": "Claude Code",
    "deepseek": "DeepSeek Harness",
}
MAX_PROJECTS = 32
ALL = "*"  # Only explicit cross-project settings can create this grant.
MAX_EXCLUSIONS = 128
BAD_EXCLUSION = "排除目录须为本机绝对路径，每行一个，不能含 . 或 ..，最多 128 个。"
DENIED = "当前项目未授权会话查证，或授权已失效。请在本机检查项目目录、来源和权限。"
INVALID = "会话查证配置无效或权限不安全，已停止读取。请在本机检查 session_access.json。"
STALE = "项目授权已变化，请刷新后重新确认。"


class SessionError(ValueError):
    """Only static, display-safe messages may leave the transcript boundary."""


@dataclass(frozen=True)
class Grant:
    project: str
    directory: tuple
    sources: tuple
    allow_mcp: bool
    environment: str
    key: str = field(repr=False)

    def active(self):
        try:
            return (self.environment == environment_scope.current_environment_id()
                    and _identity(Path(self.project)) == self.directory)
        except (ValueError, RuntimeError, OSError):
            return False


def _normalized(path):
    path = unicodedata.normalize("NFC", os.path.normpath(path))
    return path.casefold() if sys.platform in ("darwin", "win32") else path


def _literal_path(path):
    # Never stat or resolve directory names from a transcript. Deleted projects
    # may still have valid history. Reject ambiguous spellings before filtering.
    return (_valid_location(path) and not path.startswith(("//", "\\\\"))
            and os.path.normpath(path) == path and ".." not in Path(path).parts)


def _exclusions(values):
    if (not isinstance(values, (tuple, list)) or len(values) > MAX_EXCLUSIONS
            or not all(_literal_path(p) for p in values)):
        raise SessionError(BAD_EXCLUSION)
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True)
class AllProjects:
    sources: tuple
    allow_mcp: bool
    environment: str
    key: str = field(repr=False)
    excluded: tuple = ()
    project = ALL

    def active(self):
        return self.environment == environment_scope.current_environment_id()

    def includes(self, path):
        if not _literal_path(path):
            return False
        name = _normalized(path)
        return not any(name == prefix or name.startswith(prefix + os.sep)
                       for prefix in map(_normalized, self.excluded))


def config_path(home=None):
    return config_base_dir(home) / "session_access.json"


def _identity(path):
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path:
        raise SessionError(DENIED)
    return info.st_dev, info.st_ino


def _valid_location(value):
    return (isinstance(value, str) and 1 <= len(value) <= 2048
            and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)
            and Path(value).is_absolute() and Path(value).parent != Path(value))


def _parse(row, *, wide=False):
    if not isinstance(row, dict):
        raise SessionError(INVALID)
    sources = row["sources"]
    if not (isinstance(sources, list) and 0 < len(sources) <= len(SOURCES)
            and all(isinstance(s, str) and s in SOURCES for s in sources)
            and len(set(sources)) == len(sources)
            and type(row["allow_mcp"]) is bool
            and environment_scope.valid_id(row["environment"])
            and isinstance(row["key"], str) and re.fullmatch(r"[a-f0-9]{64}", row["key"])):
        raise SessionError(INVALID)
    common = (tuple(sources), row["allow_mcp"], row["environment"], row["key"])
    if wide:
        if set(row) != {"sources", "allow_mcp", "environment", "key", "excluded"}:
            raise SessionError(INVALID)
        return AllProjects(*common, _exclusions(row["excluded"]))
    p, identity = row["project"], row["directory"]
    if not (_valid_location(p) and isinstance(identity, list) and len(identity) == 2
            and all(type(n) is int and n >= 0 for n in identity)):
        raise SessionError(INVALID)
    return Grant(p, tuple(identity), *common)


def _load(home=None):
    path = config_path(home)
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256 * 1024
                or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise SessionError(INVALID)
        raw = path.read_bytes()
        data = json.loads(raw)
        rows = data["projects"]
        if (type(data["version"]) is not int or data["version"] not in (1, 2)
                or not isinstance(rows, list) or len(rows) > MAX_PROJECTS):
            raise SessionError(INVALID)
        grants = {grant.project: grant for grant in map(_parse, rows)}
        if len(grants) != len(rows):
            raise SessionError(INVALID)
        if data["version"] == 2:
            grants[ALL] = _parse(data["all_projects"], wide=True)
        elif "all_projects" in data:
            raise SessionError(INVALID)
        return grants, sha256(raw).hexdigest()[:24]
    except FileNotFoundError:
        return {}, "disabled"
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        raise SessionError(INVALID) from None


def status(home=None):
    grants, revision = _load(home)
    wide = grants.pop(ALL, None)
    projects = []
    for g in grants.values():
        excluded = bool(wide and wide.active() and not wide.includes(g.project))
        projects.append(dict(project=g.project, sources=list(g.sources), allow_mcp=g.allow_mcp,
                             active=g.active() and not excluded, excluded=excluded))
    if wide:
        from session_index import summary
        projects.insert(0, dict(project=ALL, sources=list(wide.sources), allow_mcp=wide.allow_mcp,
                                active=wide.active(), exclusions=list(wide.excluded),
                                index=summary(wide, home) if wide.active() else {}))
    return {"revision": revision, "projects": projects, "enabled": any(p["active"] for p in projects)}


def _save(grants, home):
    data = {"version": 1, "projects": [vars(g) for p, g in grants.items() if p != ALL]}
    if ALL in grants:
        data.update(version=2, all_projects=vars(grants[ALL]))
    if len(json.dumps(data, ensure_ascii=False, indent=2).encode()) >= 256 * 1024:
        raise SessionError("授权设置过长，请减少目录数量。")
    _atomic_write_json(config_path(home), data)


def change_all(sources=(), *, excluded=(), allow_mcp=False, remove=False, revision=None, home=None):
    """A separate, one-machine opt-in. Never infer it from existing directory grants."""
    if not remove:
        if (not isinstance(sources, (list, tuple)) or not sources
                or any(not isinstance(s, str) or s not in SOURCES for s in sources)
                or type(allow_mcp) is not bool):
            raise SessionError("请选择至少一个客户端来源。")
        new = AllProjects(tuple(s for s in SOURCES if s in sources), allow_mcp,
                          environment_scope.current_environment_id(), secrets.token_hex(32), _exclusions(excluded))
    with mounts_config_lock(home=home):
        grants, current = _load(home)
        if revision is not None and revision != current:
            raise SessionError(STALE)
        old = grants.pop(ALL, None)
        if remove:
            if not old:
                raise SessionError(STALE)
        else:
            grants[ALL] = new
        _save(grants, home)
    state = status(home)
    if old:
        from session_index import discard
        if not discard(old, home):
            state["cleanup_pending"] = True
    return state


def _canonical(project, home=None):
    message = "请填写已存在的项目绝对路径。不能授权用户主目录或文件系统根目录。"
    if not _valid_location(project):
        raise SessionError(message)
    try:
        path = Path(project).resolve(strict=True)
        base = (Path(home) if home else Path.home()).resolve()
        if path.parent == path or path == base or path in base.parents or not path.is_dir():
            raise SessionError(message)
        return path
    except (OSError, RuntimeError, ValueError):
        raise SessionError(message) from None


def change(project, sources=(), *, allow_mcp=False, remove=False, revision=None, home=None, operation=None):
    """Explicit local UI / CLI action only. Reissuing a grant invalidates earlier references."""
    if project == ALL:
        raise SessionError(DENIED)
    if not remove:
        path = _canonical(project, home)
        if operation == "save" and str(path) != project:
            raise SessionError(STALE)
        project = str(path)
        if not _valid_location(project):
            raise SessionError(DENIED)
        if (not isinstance(sources, (list, tuple)) or not sources
                or any(not isinstance(s, str) or s not in SOURCES for s in sources)
                or type(allow_mcp) is not bool):
            raise SessionError("请明确选择至少一个可读取的客户端来源。")
    # Serialize config edits with the framework's machine-local settings lock.
    with mounts_config_lock(home=home):
        grants, current = _load(home)
        if revision is not None and current != revision:
            raise SessionError(STALE)
        if remove:
            if project not in grants:
                raise SessionError(STALE)
            del grants[project]
        else:
            if operation == "add" and project in grants:
                raise SessionError("该项目已添加，请在「管理访问」中修改。")
            if operation == "save" and project not in grants:
                raise SessionError(STALE)
            if ALL in grants and grants[ALL].active() and not grants[ALL].includes(project):
                raise SessionError("此目录已在跨项目设置中排除。")
            if project not in grants and len(grants) - int(ALL in grants) >= MAX_PROJECTS:
                raise SessionError("项目数量已达上限，请先移除不再使用的项目。")
            grants[project] = Grant(project, _identity(path), tuple(s for s in SOURCES if s in sources),
                                    allow_mcp, environment_scope.current_environment_id(), secrets.token_hex(32))
        _save(grants, home)
    return status(home)


def authorize(project, *, mcp=False, home=None):
    if project != ALL and not _valid_location(project):
        raise SessionError(DENIED)
    grants, _ = _load(home)
    wide = grants.get(ALL)
    if project != ALL and wide and wide.active() and not wide.includes(project):
        raise SessionError(DENIED)
    grant = grants.get(project)
    if (not grant or (mcp and (not grant.allow_mcp or os.environ.get("UNIFIED_MEMORY_ORIGIN") == "hook"))
            or not grant.active()):
        raise SessionError(DENIED)
    return grant


def mcp_target(project, home=None):
    """An explicit machine grant can apply to an MCP launched outside any project."""
    try:
        authorize(ALL, mcp=True, home=home)
        return ALL
    except SessionError:
        return project


def mcp_enabled(project, home=None):
    try:
        authorize(mcp_target(project, home), mcp=True, home=home)
        return True
    except (OSError, ValueError):
        return False
