"""Machine-only permissions for reading project transcripts. Defaults to cross-project, configurable."""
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
MODES = ("all", "project", "off")
DEFAULT_MODE = "all"
MAX_PROJECTS = 32
ALL = "*"  # Cross-project grant target.
MAX_EXCLUSIONS = 128
BAD_EXCLUSION = "排除目录须为本机绝对路径，每行一个，不能含 . 或 ..，最多 128 个。"
DENIED = "历史会话检索未启用，或当前目录已被排除。请在「客户端接入 → 历史会话回查」检查设置。"
INVALID = "会话检索配置无效或权限不安全，已停止读取。请在本机检查 session_access.json。"
STALE = "会话检索设置已变化，请刷新后重试。"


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


@dataclass(frozen=True)
class Policy:
    mode: str
    sources: tuple
    allow_mcp: bool
    environment: str
    key: str = field(repr=False)
    excluded: tuple = ()
    default: bool = False

    def active(self):
        return self.default or self.environment == environment_scope.current_environment_id()

    def includes(self, path):
        if not _literal_path(path):
            return False
        name = _normalized(path)
        return not any(name == prefix or name.startswith(prefix + os.sep)
                       for prefix in map(_normalized, self.excluded))

    def as_all(self):
        return AllProjects(self.sources, self.allow_mcp, self.environment, self.key, self.excluded)


def _normalized(path):
    path = unicodedata.normalize("NFC", os.path.normpath(path))
    return path.casefold() if sys.platform in ("darwin", "win32") else path


def _literal_path(path):
    # Never stat or resolve directory names from a transcript. Deleted projects
    # may still have valid history. Reject ambiguous spellings before filtering.
    return (_valid_location(path) and not path.startswith(("//", "\\\\"))
            and os.path.normpath(path) == path and ".." not in Path(path).parts)


def _exclusions(values):
    if not isinstance(values, (list, tuple)):
        raise SessionError(BAD_EXCLUSION)
    cleaned = []
    for item in values:
        if not isinstance(item, str):
            raise SessionError(BAD_EXCLUSION)
        if not item:
            continue
        if not _literal_path(item):
            raise SessionError(BAD_EXCLUSION)
        cleaned.append(item)
    if len(cleaned) > MAX_EXCLUSIONS:
        raise SessionError(BAD_EXCLUSION)
    return tuple(dict.fromkeys(cleaned))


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


def _parse_legacy_row(row, *, wide=False):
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


def _parse_policy(data):
    expected = {"version", "mode", "sources", "allow_mcp", "environment", "key", "excluded"}
    if set(data) != expected:
        raise SessionError(INVALID)
    mode = data["mode"]
    sources = data["sources"]
    if not (isinstance(mode, str) and mode in MODES
            and isinstance(sources, list) and len(sources) <= len(SOURCES)
            and (mode == "off" or len(sources) > 0)
            and all(isinstance(s, str) and s in SOURCES for s in sources)
            and len(set(sources)) == len(sources)
            and type(data["allow_mcp"]) is bool
            and environment_scope.valid_id(data["environment"])
            and isinstance(data["key"], str) and re.fullmatch(r"[a-f0-9]{64}", data["key"])):
        raise SessionError(INVALID)
    ordered = tuple(s for s in SOURCES if s in sources)
    return Policy(mode, ordered, data["allow_mcp"], data["environment"], data["key"], _exclusions(data["excluded"]))


def _default_policy():
    return Policy(DEFAULT_MODE, tuple(SOURCES), True, environment_scope.current_environment_id(), "", (), default=True)


def _load(home=None):
    """Return (policy_or_None, legacy_grants_dict, revision)."""
    path = config_path(home)
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256 * 1024
                or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise SessionError(INVALID)
        raw = path.read_bytes()
        data = json.loads(raw)
        rev = sha256(raw).hexdigest()[:24]
        version = data["version"]
        if type(version) is not int:
            raise SessionError(INVALID)
        if version == 3:
            return _parse_policy(data), {}, rev
        if version not in (1, 2):
            raise SessionError(INVALID)
        rows = data["projects"]
        if not isinstance(rows, list) or len(rows) > MAX_PROJECTS:
            raise SessionError(INVALID)
        grants = {grant.project: grant for grant in map(_parse_legacy_row, rows)}
        if len(grants) != len(rows):
            raise SessionError(INVALID)
        if version == 2:
            grants[ALL] = _parse_legacy_row(data["all_projects"], wide=True)
        elif "all_projects" in data:
            raise SessionError(INVALID)
        return None, grants, rev
    except FileNotFoundError:
        return _default_policy(), {}, "default"
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        raise SessionError(INVALID) from None


def _save_policy(policy, home):
    data = {
        "version": 3,
        "mode": policy.mode,
        "sources": list(policy.sources),
        "allow_mcp": policy.allow_mcp,
        "environment": policy.environment,
        "key": policy.key,
        "excluded": list(policy.excluded),
    }
    if len(json.dumps(data, ensure_ascii=False, indent=2).encode()) >= 256 * 1024:
        raise SessionError("授权设置过长，请减少排除目录数量。")
    _atomic_write_json(config_path(home), data)


def _save_legacy(grants, home):
    data = {"version": 1, "projects": [vars(g) for p, g in grants.items() if p != ALL]}
    if ALL in grants:
        data.update(version=2, all_projects=vars(grants[ALL]))
    if len(json.dumps(data, ensure_ascii=False, indent=2).encode()) >= 256 * 1024:
        raise SessionError("授权设置过长，请减少目录数量。")
    _atomic_write_json(config_path(home), data)


def _materialize_default(home):
    """Lazily persist a per-machine HMAC key on first actual search/index in default mode."""
    with mounts_config_lock(home=home):
        policy, grants, _ = _load(home)
        if policy is not None and policy.default:
            realized = Policy(
                policy.mode,
                policy.sources,
                policy.allow_mcp,
                environment_scope.current_environment_id(),
                secrets.token_hex(32),
                policy.excluded,
                default=False,
            )
            _save_policy(realized, home)
            return realized, {}
        return policy, grants


def _discard_old(old_policy, old_grants, home):
    retired = []
    if old_policy and not old_policy.default and old_policy.mode == "all" and old_policy.key:
        retired.append(old_policy.as_all())
    if ALL in old_grants:
        retired.append(old_grants[ALL])
    if not retired:
        return False
    from session_index import discard
    return any(not discard(item, home) for item in retired)


def status(home=None):
    policy, grants, revision = _load(home)
    if policy is not None:
        active = policy.active() and policy.mode != "off"
        index_info = {}
        projects = []
        if policy.mode == "all":
            if not policy.default and policy.active():
                from session_index import summary
                index_info = summary(policy.as_all(), home)
            projects.append(dict(
                project=ALL,
                sources=list(policy.sources),
                allow_mcp=policy.allow_mcp,
                active=policy.active(),
                exclusions=list(policy.excluded),
                index=index_info,
            ))
        return {
            "revision": revision,
            "mode": policy.mode,
            "default": policy.default,
            "sources": list(policy.sources),
            "allow_mcp": policy.allow_mcp,
            "exclusions": list(policy.excluded),
            "index": index_info,
            "projects": projects,
            "enabled": active,
        }

    # Legacy v1/v2 config presentation.
    wide = grants.pop(ALL, None)
    projects = []
    for g in grants.values():
        excluded = bool(wide and wide.active() and not wide.includes(g.project))
        projects.append(dict(project=g.project, sources=list(g.sources), allow_mcp=g.allow_mcp,
                             active=g.active() and not excluded, excluded=excluded))
    index_info = {}
    if wide:
        from session_index import summary
        index_info = summary(wide, home) if wide.active() else {}
        projects.insert(0, dict(project=ALL, sources=list(wide.sources), allow_mcp=wide.allow_mcp,
                                active=wide.active(), exclusions=list(wide.excluded), index=index_info))
    enabled = any(p["active"] for p in projects)
    mode = "all" if (wide and wide.active()) else ("project" if enabled else "off")
    sources = list(wide.sources) if wide else (projects[0]["sources"] if projects else list(SOURCES))
    exclusions = list(wide.excluded) if wide else []
    allow_mcp = bool(wide.allow_mcp) if wide else any(p["allow_mcp"] for p in projects if p["active"])
    return {
        "revision": revision,
        "mode": mode,
        "default": False,
        "sources": sources,
        "allow_mcp": allow_mcp,
        "exclusions": exclusions,
        "index": index_info,
        "projects": projects,
        "enabled": enabled,
    }


def configure(mode, sources=None, *, excluded=None, allow_mcp=True, revision=None, home=None):
    """Save the global machine-local session_search configuration (all / project / off)."""
    if mode not in MODES or type(allow_mcp) is not bool:
        raise SessionError("请选择有效的会话检索范围（跨所有项目、仅当前项目或关闭）。")
    with mounts_config_lock(home=home):
        old_policy, old_grants, current = _load(home)
        if revision is not None and revision != current:
            raise SessionError(STALE)
        if sources is None:
            if old_policy is not None:
                chosen_sources = old_policy.sources or tuple(SOURCES)
            elif ALL in old_grants:
                chosen_sources = old_grants[ALL].sources
            else:
                chosen_sources = tuple(SOURCES)
        else:
            if (not isinstance(sources, (list, tuple))
                    or any(not isinstance(s, str) or s not in SOURCES for s in sources)):
                raise SessionError("请选择有效的客户端来源。")
            chosen_sources = tuple(s for s in SOURCES if s in sources)
            if mode != "off" and not chosen_sources:
                raise SessionError("请选择至少一个客户端来源。")
        if excluded is None:
            if old_policy is not None:
                chosen_excluded = old_policy.excluded
            elif ALL in old_grants:
                chosen_excluded = old_grants[ALL].excluded
            else:
                chosen_excluded = ()
        else:
            chosen_excluded = _exclusions(excluded)
        new_policy = Policy(
            mode,
            chosen_sources,
            allow_mcp if mode != "off" else False,
            environment_scope.current_environment_id(),
            secrets.token_hex(32),
            chosen_excluded,
        )
        _save_policy(new_policy, home)
    state = status(home)
    if _discard_old(old_policy, old_grants, home):
        state["cleanup_pending"] = True
    return state


def change_all(sources=(), *, excluded=(), allow_mcp=False, remove=False, revision=None, home=None):
    """Enable cross-project access or explicitly disable it."""
    if not remove:
        if (not isinstance(sources, (list, tuple)) or not sources
                or any(not isinstance(s, str) or s not in SOURCES for s in sources)
                or type(allow_mcp) is not bool):
            raise SessionError("请选择至少一个客户端来源。")
        ordered = tuple(s for s in SOURCES if s in sources)
        exclusions = _exclusions(excluded)
    with mounts_config_lock(home=home):
        old_policy, old_grants, current = _load(home)
        if revision is not None and revision != current:
            raise SessionError(STALE)
        per_project = {p: g for p, g in old_grants.items() if p != ALL}
        if remove:
            if per_project:
                _save_legacy(per_project, home)
            else:
                if old_policy is not None and old_policy.mode == "off":
                    raise SessionError(STALE)
                if old_policy is None and ALL not in old_grants:
                    raise SessionError(STALE)
                kept_sources = old_policy.sources if old_policy else (old_grants[ALL].sources if ALL in old_grants else tuple(SOURCES))
                _save_policy(Policy("off", kept_sources, False, environment_scope.current_environment_id(),
                                    secrets.token_hex(32), ()), home)
        else:
            if per_project:
                updated = dict(per_project)
                updated[ALL] = AllProjects(ordered, allow_mcp, environment_scope.current_environment_id(),
                                           secrets.token_hex(32), exclusions)
                _save_legacy(updated, home)
            else:
                _save_policy(Policy("all", ordered, allow_mcp, environment_scope.current_environment_id(),
                                    secrets.token_hex(32), exclusions), home)
    state = status(home)
    if _discard_old(old_policy, old_grants, home):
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
    """Explicit per-project CLI grant management (preserved for targeted project rules)."""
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
    with mounts_config_lock(home=home):
        old_policy, grants, current = _load(home)
        if revision is not None and current != revision:
            raise SessionError(STALE)
        if remove:
            if project not in grants:
                raise SessionError(STALE)
            del grants[project]
            _save_legacy(grants, home)
        else:
            if operation == "add" and project in grants:
                raise SessionError("该项目已添加。")
            if operation == "save" and project not in grants:
                raise SessionError(STALE)
            if ALL in grants and grants[ALL].active() and not grants[ALL].includes(project):
                raise SessionError("此目录已在跨项目设置中排除。")
            if old_policy and not old_policy.default and old_policy.mode == "all" and old_policy.active() and not old_policy.includes(project):
                raise SessionError("此目录已在跨项目设置中排除。")
            if project not in grants and len(grants) - int(ALL in grants) >= MAX_PROJECTS:
                raise SessionError("项目数量已达上限，请先移除不再使用的项目。")
            grants[project] = Grant(project, _identity(path), tuple(s for s in SOURCES if s in sources),
                                    allow_mcp, environment_scope.current_environment_id(), secrets.token_hex(32))
            _save_legacy(grants, home)
    return status(home)


def authorize(project, *, mcp=False, home=None):
    if mcp and os.environ.get("UNIFIED_MEMORY_ORIGIN") == "hook":
        raise SessionError(DENIED)
    if project != ALL and not _valid_location(project):
        raise SessionError(DENIED)
    policy, grants, _ = _load(home)
    if policy is not None and policy.default:
        policy, grants = _materialize_default(home)
    if policy is not None:
        if not policy.active() or policy.mode == "off" or (mcp and not policy.allow_mcp):
            raise SessionError(DENIED)
        if policy.mode == "all":
            if project == ALL:
                return policy.as_all()
            path = _canonical(project, home)
            if not policy.includes(str(path)):
                raise SessionError(DENIED)
            return Grant(str(path), _identity(path), policy.sources, policy.allow_mcp, policy.environment, policy.key)
        if policy.mode == "project":
            if project == ALL:
                raise SessionError(DENIED)
            path = _canonical(project, home)
            if not policy.includes(str(path)):
                raise SessionError(DENIED)
            return Grant(str(path), _identity(path), policy.sources, policy.allow_mcp, policy.environment, policy.key)
        raise SessionError(DENIED)

    wide = grants.get(ALL)
    if project != ALL and wide and wide.active() and not wide.includes(project):
        raise SessionError(DENIED)
    grant = grants.get(project)
    if not grant or (mcp and not grant.allow_mcp) or not grant.active():
        raise SessionError(DENIED)
    return grant


def mcp_mode(project, home=None):
    """Read-only check for MCP tools/list. Never creates config files or indexes."""
    if os.environ.get("UNIFIED_MEMORY_ORIGIN") == "hook":
        return None
    try:
        policy, grants, _ = _load(home)
    except (OSError, ValueError):
        return None
    if policy is not None:
        if not policy.active() or not policy.allow_mcp or policy.mode == "off":
            return None
        if policy.mode == "all":
            return ALL
        if policy.mode == "project":
            try:
                path = _canonical(project, home)
                if policy.includes(str(path)):
                    return str(path)
            except (OSError, ValueError):
                return None
        return None
    wide = grants.get(ALL)
    if wide and wide.active() and wide.allow_mcp:
        return ALL
    if project and _valid_location(project):
        if wide and wide.active() and not wide.includes(project):
            return None
        grant = grants.get(project)
        if grant and grant.active() and grant.allow_mcp:
            return project
    return None


def mcp_target(project, home=None):
    """Resolve effective MCP target without mutating disk state."""
    target = mcp_mode(project, home)
    return target if target is not None else project


def mcp_enabled(project, home=None):
    return mcp_mode(project, home) is not None
