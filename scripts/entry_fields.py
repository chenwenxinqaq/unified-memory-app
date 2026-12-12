"""Validated optional frontmatter. Read compatibility is independent of rollout."""
from hashlib import sha256
import json
from pathlib import Path
import unicodedata

import audit_log
from library_paths import _atomic_write_json, library_state_dir, lock_file, mount_identity, unlock_file
import secret_guard

SCOPE_CONTRACT_VERSION = 1

LIMITS = {"aliases": (5, 48), "keywords": (8, 24)}
KEYS = (*LIMITS, "updated_by")
AUTHORS = {
    "user": "手动编辑", "cli": "CLI", "upkeep": "整理工具", "import": "导入",
    "mcp": "MCP", "codex": "Codex", "antigravity": "Antigravity",
    "claude_code": "Claude Code", "claude_desktop": "Claude Desktop",
    "gemini_cli": "Gemini CLI", "cursor": "Cursor", "workbuddy": "WorkBuddy",
    "deepseek_harness": "DeepSeek Harness",
}
_GENERIC = frozenset("项目 方法 状态 偏好 记忆 进展 进度 上线 发布 时间 日期 什么时候 怎么 如何 什么 "
                     "the a an and or when what how project status".split())


def normalize_term(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def validate(key, value, *, merging=False):
    if key == "updated_by":
        if not isinstance(value, str) or value not in AUTHORS:
            raise ValueError("条目署名无效。")
        return value
    count, width = LIMITS[key]
    if not isinstance(value, (list, tuple)) or (len(value) > count and not merging):
        raise ValueError(f"{key} 必须为至多 {count} 项的数组。")
    unique = {}
    for term in value:
        if (not isinstance(term, str) or len(term) > width
                or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in term)):
            raise ValueError(f"{key} 每项须为不含控制字符的单行文本，最多 {width} 字。")
        norm = normalize_term(term)
        if len(norm) < 2 or norm in _GENERIC or not any(c.isalnum() for c in norm):
            raise ValueError(f"{key} 不可使用空串、单字或泛词。")
        secret_guard.ensure_no_secrets(term, norm)
        unique.setdefault(norm, term)
    if len(unique) > count:
        raise ValueError(f"合并后 {key} 超过 {count} 项，请先精简。")
    return tuple(unique.values())


def decode_into(meta, key, raw):
    """A malformed optional field must neither break scope checks nor seed search."""
    if meta.get("_invalid_fields"):
        return
    try:
        if key in meta or len(raw) > 4096:
            raise ValueError
        meta[key] = validate(key, json.loads(raw))
    except (ValueError, RecursionError):
        for field in KEYS:
            meta.pop(field, None)
        meta["_invalid_fields"] = True


def preserved(meta):
    """Refuse lossy rewrites, including when a different writer created the file."""
    if meta.get("_invalid_fields"):
        raise ValueError("条目署名或检索词格式无效，请先核对文件头部。")
    return {key: validate(key, meta[key]) for key in KEYS if key in meta}


def from_meta(meta):
    return {key: meta.get(key, () if key in LIMITS else "") for key in KEYS}


def from_entry(entry):
    return {key: getattr(entry, key) for key in KEYS if getattr(entry, key)}


def merged_terms(first, second):
    a, b = preserved(first), preserved(second)
    return {key: validate(key, a.get(key, ()) + b.get(key, ()), merging=True)
            for key in LIMITS if key in a or key in b}


SWITCHES = ("attribution", "terms", "recall")


def _config_path(root):
    path = library_state_dir(root) / "metadata.json"
    if path.is_symlink() or path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("元数据设置必须保存在记忆库之外。")
    return path


def settings(root):
    """Local to this mount, not the display name, and never synced as memory."""
    off = dict.fromkeys(SWITCHES, False)
    try:
        path = _config_path(root)
        if not path.is_file():
            return off
        identity = mount_identity(Path(root))
        data = json.loads(path.read_text(encoding="utf-8"))
        if not identity or not isinstance(data, dict) or data.get("mount") != list(identity):
            return off
        return {key: data.get(key) is True for key in SWITCHES}
    except (OSError, ValueError, RecursionError):
        return off


def configure(root, **changes):
    if any(k not in SWITCHES or type(v) is not bool for k, v in changes.items()):
        raise ValueError("元数据开关无效。")
    path = _config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(".lock").open("a") as handle:
        lock_file(handle.fileno())
        try:
            identity = mount_identity(Path(root))
            if not identity:
                raise ValueError("无法确定目标记忆库。")
            result = {**settings(root), **changes}
            _atomic_write_json(path, {"mount": identity, **result})
            return result
        finally:
            unlock_file(handle.fileno())


def mcp_author(client_name):
    label = audit_log.canonical_known_client(client_name)
    return next((key for key, value in AUTHORS.items() if value == label), "mcp")


def public_result(data):
    """Keep local evidence out of responses shown to the agent or CLI user."""
    if isinstance(data, dict) and "content_digest" in data:
        return {k: v for k, v in data.items() if k not in {"content_digest", "content_changed"}}
    return data


def content_digest(title, description, body, extras):
    """Fingerprint authorship separately from eligibility (e.g. a scope-only edit)."""
    payload = [title.strip(), description.strip(), body.replace("\r\n", "\n").strip(),
               extras.get("aliases", ()), extras.get("keywords", ())]
    return sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()


def verification_digest(digest, environment_id, valid_until, layer):
    payload = [digest, environment_id, valid_until, layer]
    return sha256(json.dumps(payload).encode("utf-8")).hexdigest()


def prepare(root, old, old_body, title, description, body, verified_at, valid_until, environment_id,
            *, writer, aliases=None, keywords=None, restored=None, shared=None, moved=False):
    """Resolve omitted fields against the locked version, never the submitted preview."""
    old = old or {}
    extras = preserved(old)
    if restored is not None:
        return preserved(restored), verified_at, False
    flags = settings(root)
    if shared is not None:
        copied = preserved(shared)
        if (any(copied.get(k, ()) != extras.get(k, ()) for k in LIMITS) and not flags["terms"]
                or copied.get("updated_by") != extras.get("updated_by") and not flags["attribution"]):
            raise ValueError("目标库未开启相应的署名或检索词写入。请先确认所有写入端已升级。")
        return copied, verified_at, False
    for key, value in (("aliases", aliases), ("keywords", keywords)):
        if value is None:
            continue
        normalized = validate(key, value)
        if normalized == extras.get(key, ()):
            continue
        if not flags["terms"]:
            raise ValueError("此库未开启检索词写入。确认各端已升级后使用 umem metadata --terms on。")
        extras[key] = normalized
    before = content_digest(old.get("title") or title, old.get("description", ""), old_body, old)
    changed = not old or before != content_digest(title, description, body, extras)
    if flags["attribution"] and changed:
        extras["updated_by"] = validate("updated_by", writer)
    eligibility_change = (moved or environment_id != old.get("environment_id", "")
                          or valid_until != old.get("valid_until", ""))
    # A date already filled in by the editor is not verification of a new version.
    if (old and (flags["attribution"] or old.get("updated_by")) and (changed or eligibility_change)
            and verified_at == old.get("verified_at")):
        verified_at = ""
    return extras, verified_at, changed
