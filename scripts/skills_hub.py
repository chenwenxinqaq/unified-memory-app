"""Discover, search, inspect, and safely install skills from Unified Memory libraries.

Skills live under ``<library_root>/skills/<slug>/SKILL.md`` in the personal
library and optionally in mounted shared libraries.  Because not every client
links the entire skill hub by default (to keep prompt context lean, or because
a skill was added on another machine / in a shared library), agents can query
this hub on demand via ``memory_skills`` or ``umem skill search`` and ask the
user before installing a relevant skill into the active client or workspace.
"""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from library_paths import (
    _atomic_write_json, global_state_dir, library_state_dir, lock_file, resolve_libraries, unlock_file,
)

VALID_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
ALNUM_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
ALNUM_PART_RE = re.compile(r"[a-z0-9]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
CJK_SPLIT_RE = re.compile(
    r"(?:请问|请帮我|帮我|麻烦|咱们|我们|你们|他们|这个|那个|这些|那些|什么|怎么|如何|可以|需要|想要|一下|有没有|是否|以及|或者|然后|就是|已经|目前|现在|当前|直接|自动)"
    r"|[的了在是和与或把被给对从到为用中里吗呢吧啊呀哦请帮我你他她它这那个一下有没不会要能可也都就再还先后]+"
)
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

STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "for", "from",
    "have", "help", "how", "i", "if", "in", "install", "is", "it", "me", "my",
    "new", "of", "on", "or", "please", "run", "skill", "skills", "that", "the",
    "this", "to", "use", "using", "want", "we", "what", "when", "with", "you",
    "技能", "安装", "使用", "查询", "查看", "检查", "一下", "帮我", "请问", "处理", "工作",
})

BROAD_GENERIC_TOKENS = frozenset({
    "agent", "agents", "app", "auto", "build", "check", "cli", "code", "config",
    "create", "data", "debug", "dev", "doc", "docs", "edit", "file", "files",
    "fix", "guide", "helper", "host", "info", "init", "list", "local", "log",
    "manage", "memory", "mode", "plan", "project", "read", "repo", "report",
    "review", "run", "script", "search", "server", "setup", "show", "status",
    "sync", "task", "team", "template", "test", "tool", "tools", "update",
    "web", "work", "workspace", "write",
    "工具", "文档", "配置", "任务", "项目", "系统", "服务", "管理", "分析", "报告",
    "设计", "创建", "更新", "检查", "修复", "同步", "记忆", "代理", "模板", "脚本",
})

CLIENT_ALIASES = {
    "claude": "claude",
    "claude-code": "claude",
    "claude code": "claude",
    "claudecode": "claude",
    "codex": "codex",
    "cursor": "cursor",
    "gemini": "gemini",
    "gemini-cli": "gemini",
    "gemini cli": "gemini",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "deepseek": "deepseek",
    "dsh": "deepseek",
    "deepseek-harness": "deepseek",
    "deepseek harness": "deepseek",
}

MAX_SKILL_READ_CHARS = 24_000
MAX_SKILL_SCAN_HEADINGS = 12


def normalize_client_id(client):
    """Map human-readable or env client names to canonical skill-install ids."""
    raw = str(client or "").strip().lower()
    if not raw:
        return ""
    if raw in CLIENT_ALIASES:
        return CLIENT_ALIASES[raw]
    collapsed = re.sub(r"[\s_]+", "-", raw)
    return CLIENT_ALIASES.get(collapsed, "")


def client_skill_dirs(client, *, home=None, workspace=""):
    """Return (primary_install_dir, extra_check_dirs, default_mode) for *client*.

    Returns ``(None, [], "symlink")`` when the client has no local skills dir
    (e.g. Claude Desktop or unknown client).  When *workspace* is given, the
    workspace's ``.agents/skills`` directory is appended to *extra_check_dirs*
    so skills installed at project scope are recognized as already installed.
    """
    use_env = home is None
    base_home = Path(home).expanduser() if home is not None else Path.home()
    cid = normalize_client_id(client)

    primary = None
    extras = []
    default_mode = "symlink"

    if cid == "claude":
        cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR") if use_env else ""
        root = Path(cfg_dir).expanduser() if cfg_dir else base_home / ".claude"
        primary = root / "skills"
    elif cid == "codex":
        codex_home = os.environ.get("CODEX_HOME") if use_env else ""
        root = Path(codex_home).expanduser() if codex_home else base_home / ".codex"
        primary = root / "skills"
    elif cid == "cursor":
        primary = base_home / ".cursor" / "skills"
    elif cid == "gemini":
        primary = base_home / ".gemini" / "skills"
    elif cid == "antigravity":
        primary = base_home / ".gemini" / "config" / "plugins" / "unified-memory" / "skills"
        extras.append(base_home / ".gemini" / "config" / "skills")
    elif cid == "deepseek":
        dsh_home = os.environ.get("DSH_HOME") if use_env else ""
        root = Path(dsh_home).expanduser() if dsh_home else base_home / ".dsh"
        primary = root / "skills"

    if workspace:
        ws_paths = [workspace] if isinstance(workspace, (str, Path)) else list(workspace)
        for raw_ws in ws_paths:
            if not raw_ws:
                continue
            ws_root = Path(raw_ws).expanduser()
            agents_skills = ws_root / ".agents" / "skills"
            if agents_skills not in extras and agents_skills != primary:
                extras.append(agents_skills)
            if cid == "deepseek":
                dsh_ws = ws_root / ".dsh" / "skills"
                if dsh_ws not in extras and dsh_ws != primary:
                    extras.append(dsh_ws)

    return primary, extras, default_mode


def parse_skill_frontmatter(skill_md_path):
    """Parse (name, description, headings_text, trigger_keywords) from a SKILL.md file."""
    try:
        text = skill_md_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return skill_md_path.parent.name, "", "", []

    name = skill_md_path.parent.name
    desc = ""
    body = text
    keywords = []

    if text.startswith("---\n"):
        header, sep, rest = text[4:].partition("\n---\n")
        if sep:
            body = rest
            desc_lines = []
            in_desc = in_keywords = False
            for line in header.splitlines():
                if in_keywords:
                    if line.startswith((" ", "\t", "- ")):
                        keywords.append(line.strip().removeprefix("- "))
                        continue
                    in_keywords = False
                if in_desc:
                    if line.startswith((" ", "\t")):
                        desc_lines.append(line.strip())
                        continue
                    in_desc = False
                key, colon, val = line.partition(":")
                if not colon:
                    continue
                k = key.strip()
                v = val.strip()
                if k == "name" and v:
                    name = v.strip("'\"")
                elif k == "trigger_keywords":
                    in_keywords = True
                    if v and v not in {"|", ">", "|-", ">-"}:
                        keywords.append(v)
                elif k == "description":
                    if v in {"|", ">", "|-", ">-"} or not v:
                        in_desc = True
                    else:
                        desc_lines.append(v.strip("'\""))
            desc = " ".join(desc_lines).strip()

    headings = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            if title:
                headings.append(title)
                if len(headings) >= MAX_SKILL_SCAN_HEADINGS:
                    break
    triggers = [word.strip(" []\t'\"。") for line in keywords for word in re.split(r"[,，、;；]", line)]
    return name, desc, " ".join(headings), list(dict.fromkeys(t for t in triggers if t))


def manifest_path():
    return global_state_dir() / ".state" / "skill-installs.json"


@contextmanager
def skill_lock():
    path = manifest_path().with_suffix(".lock")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        lock_file(handle.fileno())
        try:
            yield
        finally:
            unlock_file(handle.fileno())


def _read_object(path, *, allow_empty=False):
    try:
        raw = path.read_text(encoding="utf-8-sig").strip()
        data = {} if not raw and allow_empty else json.loads(raw)
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f"JSON 格式无效，请检查 {path}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def load_manifest():
    return _read_object(manifest_path())


def disabled_path(skills_dir):
    return library_state_dir(skills_dir.parent) / ".state" / "disabled.json"


def _settings(skills_dir):
    path = disabled_path(skills_dir)
    if path.exists():
        return _read_object(path)
    # Import old defaults lazily on the first change. Never mutate a synced file.
    legacy = skills_dir / "disabled.json"
    if legacy.is_file() and _safe_resolve_within(legacy, skills_dir.parent):
        return {"disabled": _read_object(legacy, allow_empty=True).get("disabled", [])}
    return {}


def disabled_skills(skills_dir, client=""):
    settings = _settings(skills_dir)
    disabled = set(settings.get("disabled", []))
    for slug, enabled in settings.get("clients", {}).get(client, {}).items():
        if enabled:
            disabled.discard(slug)
        else:
            disabled.add(slug)
    return disabled


def set_enabled(skills_dir, slugs, enabled, client="", *, reset=False):
    """Caller holds skill_lock. Global changes reset overrides only for the affected skills."""
    settings = _settings(skills_dir)
    clients = settings.setdefault("clients", {})
    if client:
        overrides = clients.setdefault(client, {})
        overrides.update(dict.fromkeys(slugs, enabled))
    else:
        disabled = set() if reset else set(settings.get("disabled", []))
        for overrides in clients.values():
            for slug in slugs:
                overrides.pop(slug, None)
        if enabled:
            disabled.difference_update(slugs)
        else:
            disabled.update(slugs)
        settings["disabled"] = sorted(disabled)
    _atomic_write_json(disabled_path(skills_dir), settings)


def resource_catalog(skills_dir):
    cfg = skills_dir / "resources.json"
    if not cfg.is_file():
        return {}
    if not _safe_resolve_within(cfg, skills_dir.parent):
        raise ValueError("Unsafe skills/resources.json")
    catalog = _read_object(cfg, allow_empty=True)
    for owner, folders in catalog.items():
        if not isinstance(folders, list) or not all(
            isinstance(name, str) and VALID_SLUG_RE.fullmatch(name) for name in [owner, *folders]
        ):
            raise ValueError("Invalid skill or resource folder in skills/resources.json.")
        for folder in folders:
            path = skills_dir / folder
            if not _safe_resolve_within(path, skills_dir.parent) or (path / "SKILL.md").is_file():
                raise ValueError(f"Unsafe or overlapping skill resource: {folder}")
        catalog[owner] = list(dict.fromkeys(folders))
    return catalog


def _safe_resolve_within(path, root):
    """Resolve *path* and return it only if it stays strictly inside *root*."""
    try:
        resolved_root = Path(root).resolve()
        resolved = Path(path).resolve()
    except (OSError, RuntimeError):
        return None
    if resolved == resolved_root or not resolved.is_relative_to(resolved_root):
        return None
    return resolved


def _is_linked_to(dest, src):
    """Return True if *dest* is a symlink resolving to the same target as *src*."""
    if not dest.is_symlink():
        return False
    try:
        return dest.resolve() == src.resolve()
    except (OSError, RuntimeError):
        return False


def discover_library_skills(root, library_id="personal", *, trust="personal", client="", metadata=True):
    """Discover valid skills under ``<root>/skills/<slug>/SKILL.md``."""
    root_path = Path(root).expanduser()
    skills_dir = root_path / "skills"
    if not skills_dir.is_dir() or not _safe_resolve_within(skills_dir, root_path):
        return []
    disabled = disabled_skills(skills_dir, client) if library_id == "personal" else set()
    resources = resource_catalog(skills_dir) if metadata else {}
    items = []
    for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name.casefold()):
        slug = entry.name
        if slug.startswith(".") or not VALID_SLUG_RE.fullmatch(slug):
            continue
        resolved = _safe_resolve_within(entry, root_path)
        if resolved is None or not resolved.is_dir():
            continue
        skill_md = resolved / "SKILL.md"
        if not skill_md.is_file():
            continue
        if _safe_resolve_within(skill_md, root_path) is None:
            continue
        name, desc, headings, triggers = parse_skill_frontmatter(skill_md) if metadata else (slug, "", "", [])
        ref = f"skills/{slug}/SKILL.md" if library_id == "personal" else f"{library_id}:skills/{slug}/SKILL.md"
        items.append({
            "slug": slug,
            "name": name,
            "description": desc,
            "headings": headings,
            "trigger_keywords": triggers,
            "library": library_id,
            "trust": trust,
            "ref": ref,
            "enabled": slug not in disabled,
            "source_path": str(entry),
            "resolved_source": str(resolved),
            "resources": resources.get(slug, []),
        })
    return items


def _normalize_libraries(libraries):
    """Accept either list[dict] from WorkspaceStore.list_libraries() or a root Path."""
    if isinstance(libraries, (str, Path)):
        raw = resolve_libraries(primary_root=libraries)
    else:
        raw = list(libraries or [])
    out = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        lib_id = str(item.get("id") or "personal")
        path = item.get("path")
        if not path or lib_id in seen:
            continue
        if item.get("available") is False:
            continue
        seen.add(lib_id)
        out.append({
            "id": lib_id,
            "path": Path(path).expanduser(),
            "trust": str(item.get("trust") or ("personal" if lib_id == "personal" else "shared")),
        })
    return out


def _owns(record, src, library):
    return record.get("source_library") == library and record.get("source") == str(src)


def inspect_entry(dest, src, manifest):
    """An unrelated copy or link must never grant ownership of a destination."""
    if dest.is_symlink():
        if not dest.is_dir():
            return "broken_link"
        return "linked" if _is_linked_to(dest, src) else "linked_other"
    if not dest.exists():
        return "absent"
    record = manifest.get(str(dest), {})
    if record.get("mode") == "copy" and dest.is_dir():
        return "managed_copy"
    return "standalone"


def _inspect_install_state(item, primary_dir, extra_dirs, manifest):
    fallback = ("absent", "")
    for directory in [primary_dir, *extra_dirs]:
        if directory is None:
            continue
        dest = directory / item["slug"]
        state = inspect_entry(dest, Path(item["source_path"]), manifest)
        if _installed(item, state, str(dest), manifest):
            return state, str(dest)
        if state != "absent" and not fallback[1]:
            fallback = state, str(dest)
    return fallback


def _installed(item, state, path, manifest):
    return state == "linked" or (state == "managed_copy" and
                                 _owns(manifest[path], Path(item["source_path"]), item["library"]))


def has_uninstalled_skills(root, client, workspace=""):
    """Hook fast path. Check paths and local ownership without loading skill text or hashing trees."""
    primary, extras, _ = client_skill_dirs(client, workspace=workspace)
    manifest = load_manifest()
    for lib in resolve_libraries(primary_root=root, issues=[]):
        for item in discover_library_skills(lib["path"], lib["id"], client=client, metadata=False):
            if item["slug"] == "unified-memory" or not item["enabled"]:
                continue
            state, path = _inspect_install_state(item, primary, extras, manifest)
            if not _installed(item, state, path, manifest):
                return True
    return False


def _public_skill_record(item, *, primary_dir, extra_dirs, client_id, manifest):
    install_state, installed_path = _inspect_install_state(item, primary_dir, extra_dirs, manifest)
    installed = _installed(item, install_state, installed_path, manifest)
    rec = {
        "slug": item["slug"],
        "name": item["name"],
        "description": item["description"],
        "trigger_keywords": item["trigger_keywords"],
        "library": item["library"],
        "trust": item["trust"],
        "ref": item["ref"],
        "enabled": item["enabled"],
        "installed": installed,
        "install_state": install_state,
        "can_install": primary_dir is not None,
    }
    if installed_path:
        rec["installed_path"] = installed_path
        if install_state == "managed_copy":
            rec["installed_source_library"] = manifest[installed_path]["source_library"]
    if primary_dir is not None:
        rec["target_dir"] = str(primary_dir)
    if client_id:
        rec["client"] = client_id
    if not installed:
        rec["needs_user_confirmation"] = True
    return rec


def list_skills(
    libraries,
    *,
    library="*",
    client="",
    home=None,
    workspace="",
    only_uninstalled=False,
    include_disabled=True,
    limit=0,
):
    """List hub skills across personal and mounted libraries with install state."""
    libs = _normalize_libraries(libraries)
    target_lib = str(library or "*").strip()
    if target_lib not in {"", "*", "all"}:
        libs = [l for l in libs if l["id"] == target_lib]
        if not libs:
            raise ValueError(f"Unknown or unavailable memory library: {target_lib}")

    client_id = normalize_client_id(client)
    manifest = load_manifest()
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)

    results = []
    for lib in libs:
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"], client=client_id):
            if not include_disabled and not item["enabled"]:
                continue
            rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id, manifest=manifest)
            if only_uninstalled and rec["installed"]:
                continue
            results.append(rec)

    if limit and limit > 0:
        results = results[:limit]
    return results


def _extract_query_tokens(query):
    """Extract (terms, subtokens) suitable for bilingual English + CJK skill search."""
    text = str(query or "").casefold().strip()
    if not text:
        return [], []
    terms = []
    seen_terms = set()
    subtokens = []
    seen_sub = set()

    for tok in ALNUM_TOKEN_RE.findall(text):
        if len(tok) < 2 or tok in STOP_WORDS:
            continue
        if tok not in seen_terms:
            seen_terms.add(tok)
            terms.append(tok)
        for part in ALNUM_PART_RE.findall(tok):
            if len(part) >= 2 and part not in STOP_WORDS and part not in seen_sub:
                seen_sub.add(part)
                subtokens.append(part)

    for run in CJK_RUN_RE.findall(text):
        for chunk in CJK_SPLIT_RE.split(run):
            chunk = chunk.strip()
            if len(chunk) < 2 or chunk in STOP_WORDS:
                continue
            if chunk not in seen_terms:
                seen_terms.add(chunk)
                terms.append(chunk)
            if len(chunk) == 2:
                if chunk not in seen_sub:
                    seen_sub.add(chunk)
                    subtokens.append(chunk)
            else:
                if chunk not in seen_sub:
                    seen_sub.add(chunk)
                    subtokens.append(chunk)
                for idx in range(len(chunk) - 1):
                    bg = chunk[idx : idx + 2]
                    if bg not in STOP_WORDS and bg not in seen_sub:
                        seen_sub.add(bg)
                        subtokens.append(bg)

    return terms, subtokens


def _word_boundary_match(term, field):
    """Match Latin/digit tokens with boundaries so 'git' doesn't match 'digital'."""
    if not term or not field:
        return False
    if term.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", field) is not None
    return term in field


def _score_skill(query_cf, terms, subtokens, item):
    """Return (score, match_kind, high_confidence) for one skill item."""
    slug_cf = item["slug"].casefold()
    name_cf = item["name"].casefold()
    desc_cf = item["description"].casefold()
    head_cf = item.get("headings", "").casefold()

    if not query_cf:
        return 0.0, "", False

    score = 0.0
    matched_terms = set()
    matched_specific_id = set()
    matched_specific_desc = set()
    exact_id_hit = False

    if len(slug_cf) >= 3 and _word_boundary_match(slug_cf, query_cf):
        score += 24.0
        exact_id_hit = True
    elif len(name_cf) >= 3 and name_cf != slug_cf and _word_boundary_match(name_cf, query_cf):
        score += 22.0
        exact_id_hit = True

    trigger_hit = any(
        len(word) >= 2 and word not in STOP_WORDS and word not in BROAD_GENERIC_TOKENS
        and _word_boundary_match(word, query_cf)
        for word in (keyword.casefold() for keyword in item.get("trigger_keywords", []))
    )
    if trigger_hit:
        score += 18.0

    slug_parts = set(ALNUM_PART_RE.findall(slug_cf)) | set(ALNUM_PART_RE.findall(name_cf))

    for term in terms:
        in_id = _word_boundary_match(term, slug_cf) or _word_boundary_match(term, name_cf)
        in_desc = _word_boundary_match(term, desc_cf)
        in_head = _word_boundary_match(term, head_cf)
        if not (in_id or in_desc or in_head):
            continue
        matched_terms.add(term)
        is_specific = term not in BROAD_GENERIC_TOKENS and (not term.isascii() or len(term) >= 3)
        if in_id:
            score += 9.0 if is_specific else 4.0
            if is_specific:
                matched_specific_id.add(term)
        if in_desc:
            score += 4.5 if is_specific else 2.0
            if is_specific:
                matched_specific_desc.add(term)
        if in_head:
            score += 2.0 if is_specific else 0.8

    for sub in subtokens:
        if sub in matched_terms:
            continue
        in_id = sub in slug_parts or (not sub.isascii() and (sub in slug_cf or sub in name_cf))
        in_desc = _word_boundary_match(sub, desc_cf)
        in_head = _word_boundary_match(sub, head_cf)
        if not (in_id or in_desc or in_head):
            continue
        is_specific = sub not in BROAD_GENERIC_TOKENS and (not sub.isascii() or len(sub) >= 3)
        if in_id:
            score += 5.5 if is_specific else 2.0
            if is_specific:
                matched_specific_id.add(sub)
        if in_desc:
            score += 2.2 if is_specific else 0.8
            if is_specific:
                matched_specific_desc.add(sub)
        if in_head:
            score += 1.0 if is_specific else 0.4

    if score <= 0.0:
        return 0.0, "", False

    # Suppress generic infrastructure skill unless explicitly asked for it.
    if slug_cf == "unified-memory" and not exact_id_hit and "unified" not in query_cf:
        return 0.0, "", False

    if exact_id_hit or trigger_hit or (terms and len(matched_terms) == len(terms)):
        match_kind = "full"
    elif matched_terms:
        match_kind = "partial"
    else:
        match_kind = "fuzzy"

    # High-confidence gate for automatic prompt hooks (avoids false positives on casual chat).
    distinct_specific = matched_specific_id | matched_specific_desc
    has_strong_id_token = any(
        (not t.isascii() and len(t) >= 3) or (t.isascii() and len(t) >= 4)
        for t in matched_specific_id
    )
    high_confidence = (
        exact_id_hit or trigger_hit
        or (len(matched_specific_id) >= 1 and len(distinct_specific) >= 2 and score >= 12.0)
        or (has_strong_id_token and bool(matched_specific_desc) and score >= 11.0)
        or (len(matched_specific_desc) >= 2 and score >= 11.0)
    )
    return score, match_kind, high_confidence


def search_skills(
    libraries,
    query,
    *,
    library="*",
    client="",
    home=None,
    workspace="",
    only_uninstalled=False,
    include_disabled=True,
    limit=5,
    min_confidence="any",
):
    """Search skills across personal + mounted shared libraries with install status."""
    q = str(query or "").strip()
    if not q:
        raise ValueError("search requires a non-empty 'query'.")
    libs = _normalize_libraries(libraries)
    target_lib = str(library or "*").strip()
    if target_lib not in {"", "*", "all"}:
        libs = [l for l in libs if l["id"] == target_lib]
        if not libs:
            raise ValueError(f"Unknown or unavailable memory library: {target_lib}")

    client_id = normalize_client_id(client)
    manifest = load_manifest()
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)
    query_cf = q.casefold()
    terms, subtokens = _extract_query_tokens(q)

    scored = []
    for lib in libs:
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"], client=client_id):
            if not include_disabled and not item["enabled"]:
                continue
            score, match_kind, high_conf = _score_skill(query_cf, terms, subtokens, item)
            if score <= 0.0:
                continue
            if min_confidence == "high" and not high_conf:
                continue
            rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id, manifest=manifest)
            if only_uninstalled and rec["installed"]:
                continue
            rec["match"] = match_kind
            scored.append((
                score,
                1 if item["library"] == "personal" else 0,
                1 if item["enabled"] else 0,
                item["slug"],
                rec,
            ))

    scored.sort(key=lambda row: (-row[0], -row[1], -row[2], row[3]))
    cap = max(1, int(limit or 5))
    return [row[4] for row in scored[:cap]]


def _resolve_skill_item(libraries, slug, *, library="", client_id=""):
    clean_slug = str(slug or "").strip()
    if not VALID_SLUG_RE.fullmatch(clean_slug):
        raise ValueError(f"Invalid skill slug: {slug!r}")
    libs = _normalize_libraries(libraries)
    target_lib = str(library or "").strip()
    if target_lib and target_lib not in {"*", "all"}:
        libs = [l for l in libs if l["id"] == target_lib]
        if not libs:
            raise ValueError(f"Unknown or unavailable memory library: {target_lib}")

    matches = []
    for lib in libs:
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"], client=client_id):
            if item["slug"] == clean_slug:
                matches.append((lib, item))
    if not matches:
        raise ValueError(f"Skill '{clean_slug}' was not found in the memory library.")
    if len(matches) > 1:
        # Prefer personal library when unambiguously present there; otherwise require library=.
        personal = [m for m in matches if m[0]["id"] == "personal"]
        if len(personal) == 1:
            return personal[0]
        ids = ", ".join(m[0]["id"] for m in matches)
        raise ValueError(f"Skill '{clean_slug}' exists in multiple libraries ({ids}); pass 'library' explicitly.")
    return matches[0]


def read_skill(libraries, slug, *, library="", client="", home=None, workspace="", max_chars=MAX_SKILL_READ_CHARS):
    """Read a hub skill's SKILL.md content for preview before installing."""
    lib, item = _resolve_skill_item(libraries, slug, library=library, client_id=normalize_client_id(client))
    skill_md = Path(item["resolved_source"]) / "SKILL.md"
    raw = skill_md.read_text(encoding="utf-8", errors="replace")
    truncated = len(raw) > max_chars
    content = raw[:max_chars] + ("\n…[truncated]" if truncated else "")

    client_id = normalize_client_id(client)
    manifest = load_manifest()
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)
    rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id, manifest=manifest)
    rec["content"] = content
    rec["truncated"] = truncated
    return rec


def _target_dir(client, scope, workspace, home):
    if scope == "workspace":
        if not workspace:
            raise ValueError("scope='workspace' requires a workspace.")
        root = Path(workspace).expanduser().resolve(strict=True)
        allowed = {Path.cwd().resolve()}
        for raw in os.environ.get("UNIFIED_MEMORY_WORKSPACES", "").split(os.pathsep):
            if raw and Path(raw).expanduser().is_absolute():
                allowed.add(Path(raw).expanduser().resolve())
        if not root.is_dir() or root not in allowed or root == root.parent:
            raise ValueError("Workspace must be the current directory or an explicitly allowed workspace.")
        target = root / ".agents" / "skills"
    elif scope == "client":
        target = client_skill_dirs(client, home=home)[0]
        if target is None:
            raise ValueError("Cannot determine a local skills directory for this client.")
        root = Path(home or Path.home()).expanduser()
        if not target.is_relative_to(root):
            # Only a process-configured client home may be outside HOME.
            root = target.parent
    else:
        raise ValueError("scope must be 'client' or 'workspace'.")
    if not target.is_absolute() or target.resolve() != root.resolve() / target.relative_to(root):
        raise ValueError(f"Unsafe skills directory: {target}")
    return target


COPY_EXCLUDES = (".git", "__pycache__")


def _tree_hash(source, *, source_tree=True):
    """Fingerprint relative names, types, permissions and bytes without following nested links."""
    root = source.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Not a skill directory: {source}")
    digest = sha256()

    def visit(directory):
        for path in sorted(directory.iterdir()):
            if source_tree and path.name in COPY_EXCLUDES:
                continue
            digest.update(os.fsencode(path.relative_to(root)) + b"\0")
            digest.update(str(path.lstat().st_mode).encode() + b"\0")
            if path.is_symlink():
                link = os.readlink(path)
                if os.path.isabs(link) or not _safe_resolve_within(path, root):
                    raise ValueError(f"Unsafe link inside skill: {path}")
                digest.update(os.fsencode(link) + b"\0")
            elif path.is_dir():
                visit(path)
            elif path.is_file():
                content = sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        content.update(chunk)
                digest.update(content.digest())
            else:
                raise ValueError(f"Unsupported file in skill: {path}")

    visit(root)
    return digest.hexdigest()


def _can_remove(dest, record):
    """Never delete a repointed link, changed copy or untracked directory."""
    if record.get("mode") == "symlink":
        return _is_linked_to(dest, Path(record["source"]))
    return (record.get("mode") == "copy" and not dest.is_symlink() and dest.is_dir()
            and _tree_hash(dest, source_tree=False) == record["content_hash"])


def _record(src, library, client, scope, mode, digest, resources=(), *, resource=False):
    return dict(slug=src.name, client=client, scope=scope, source_library=library, source=str(src),
                mode=mode, content_hash=digest, resources=list(resources), resource=resource)


def _stage(src, path, mode):
    if mode == "symlink":
        try:
            path.symlink_to(src, target_is_directory=True)
            return "symlink"
        except OSError:
            pass
    shutil.copytree(src.resolve(), path, symlinks=True, ignore=shutil.ignore_patterns(*COPY_EXCLUDES))
    return "copy"


def apply_entries(target, manifest, changes):
    """Stage all changes first. Keep originals until every swap and the manifest write succeed."""
    target.mkdir(parents=True, exist_ok=True)
    resolved_target = target.resolve()
    originals = {name: (target / name).lstat() if os.path.lexists(target / name) else None for name in changes}
    with tempfile.TemporaryDirectory(dir=target, prefix=".umem-") as temp:
        stage = Path(temp)
        previous = []
        for name, record in changes.items():
            key = str(target / name)
            if record is None:
                manifest.pop(key, None)
                continue
            src = Path(record["source"])
            if _safe_resolve_within(src, src.parent.parent) is None:
                raise ValueError(f"Unsafe skill source: {src}")
            record["mode"] = _stage(src, stage / name, record["mode"])
            if _tree_hash(stage / name) != record["content_hash"]:
                raise ValueError(f"Skill changed during installation: {name}")
            manifest[key] = record
        try:
            for name, record in changes.items():
                dest = target / name
                backup = stage / (".old-" + name)
                current = dest.lstat() if os.path.lexists(dest) else None
                if target.resolve() != resolved_target or current != originals[name]:
                    raise ValueError(f"Skill destination changed during installation: {name}")
                if current is not None:
                    dest.rename(backup)
                previous.append((dest, backup))
                if record is not None:
                    (stage / name).rename(dest)
            _atomic_write_json(manifest_path(), manifest)
        except BaseException:
            for dest, backup in reversed(previous):
                if dest.exists() or dest.is_symlink():
                    dest.rename(stage / dest.name)
                if backup.exists() or backup.is_symlink():
                    backup.rename(dest)
            raise


def sync_client_entries(skills_dir, target, client, enabled, removed, *, disconnect=False):
    """Reconcile personal hub links while preserving independent and frozen installs."""
    catalog = {} if disconnect else resource_catalog(skills_dir)
    manifest = load_manifest()
    resource_names = {name for names in catalog.values() for name in names}
    changes = {}
    for slug in enabled:
        src, dest = skills_dir / slug, target / slug
        previous = manifest.get(str(dest), {})
        if dest.exists() and previous and (previous.get("independent") or not _owns(previous, src, "personal")):
            continue
        state = inspect_entry(dest, src, manifest)
        if state == "managed_copy":
            continue
        record = _record(src, "personal", client, "client", "symlink", _tree_hash(src),
                         catalog.get(slug, []), resource=slug in resource_names)
        if state == "linked":
            manifest[str(dest)] = record
        elif state == "absent":
            changes[slug] = record
        else:
            raise ValueError(f"Unexpected skill conflict: {dest}")
    if disconnect:
        removed = set(removed) | {Path(path).name for path, rec in manifest.items()
                                  if Path(path).parent == target and rec.get("client") == client}
    for slug in removed:
        if not VALID_SLUG_RE.fullmatch(slug):
            raise ValueError("Invalid skill in local restore record.")
        src, dest = skills_dir / slug, target / slug
        previous = manifest.get(str(dest), {})
        if previous.get("independent") or (previous and previous.get("source_library") != "personal"):
            continue
        managed = _owns(previous, src, "personal") or (disconnect and previous.get("client") == client)
        if _is_linked_to(dest, src) or (managed and _can_remove(dest, previous)):
            changes[slug] = None
        elif not dest.exists() and not dest.is_symlink():
            manifest.pop(str(dest), None)
    if changes:
        apply_entries(target, manifest, changes)
    elif manifest or manifest_path().exists():
        _atomic_write_json(manifest_path(), manifest)
    return changes


def _approval(plan):
    """Only the interactive CLI can approve. MCP arguments cannot supply an approval."""
    argv = ["umem", "skill", plan["action"], plan["slug"], "--library", plan["library"],
            "--scope", plan["scope"], "--mode", plan["mode"], "--yes"]
    if plan["client"]:
        argv.extend(["--client", plan["client"]])
    if plan["scope"] == "workspace":
        argv.extend(["--workspace", str(Path(plan["destination"]).parents[2])])
    if plan["overwrite"]:
        argv.append("--overwrite")
    return {**plan, "status": "approval_required", "cli_argv": argv,
            "message": "请用户在本机终端核对来源、目标、内容摘要和安装方式后确认。MCP 不能代为批准。"}


def _resolve_removal(libraries, slug, library, old):
    # A deleted source still leaves a removable, recorded copy or broken link.
    if old and library in ("", "*", "all", old["source_library"]):
        src = Path(old["source"])
        if src.name == slug:
            return ({"path": src.parent.parent, "id": old["source_library"]},
                    dict(slug=slug, name=slug, description="", source_path=str(src), enabled=True,
                         trust="personal" if old["source_library"] == "personal" else "shared"))
    return _resolve_skill_item(libraries, slug, library=library)


def _change_skill(libraries, slug, *, action, library="", client="", scope="client", home=None,
                  workspace="", mode="auto", confirm=False, enable_in_hub=True, overwrite=False,
                  approved_plan=None):
    if not isinstance(slug, str) or not VALID_SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid skill slug: {slug!r}")
    cid = normalize_client_id(client)
    target = _target_dir(cid, scope, workspace, home)
    if mode not in {"auto", "symlink", "copy"}:
        raise ValueError("mode must be 'auto', 'symlink', or 'copy'.")
    dest = target / slug
    manifest = load_manifest()
    old = manifest.get(str(dest), {})
    if action == "uninstall":
        lib, item = _resolve_removal(libraries, slug, library, old)
    else:
        lib, item = _resolve_skill_item(libraries, slug, library=library, client_id=cid)
    src = Path(item["source_path"])
    library = lib["id"]
    state = inspect_entry(dest, src, manifest)
    owned = _owns(old, src, library)
    installed = state == "linked" or (state == "managed_copy" and owned)
    desired_mode = "copy" if action == "update" or mode == "copy" else "symlink"
    will_enable = action == "install" and enable_in_hub and library == "personal" and not item["enabled"]
    resources = [] if action == "uninstall" else item["resources"]
    plan = dict(action=action, slug=slug, name=item["name"], description=item["description"],
                library=library, trust=item["trust"], client=cid, scope=scope, mode=desired_mode,
                source=str(src), destination=str(dest), already_installed=installed, install_state=state,
                conflict=False, will_enable_in_hub=will_enable, resources=resources, overwrite=overwrite)

    def conflict(path):
        return {**plan, "status": "conflict", "conflict": True,
                "message": f"目标已有其他内容或本机副本已修改，未执行操作：{path}"}

    if state != "absent" and old and (old.get("resource") or
                                      (scope == "workspace" and old["client"] and old["client"] != cid)):
        return conflict(dest)
    if action == "install":
        if cid == "antigravity" and scope == "client":
            loose = client_skill_dirs(cid, home=home)[1][0] / slug
            if loose.exists():
                return conflict(loose)
        if installed and (mode == "auto" or (state == "linked") == (mode == "symlink")):
            if confirm and will_enable:
                set_enabled(src.parent, [slug], True, cid)
            return {**plan, "status": "already_installed", "mode": "copy" if state == "managed_copy" else "symlink"}
        if state != "absent":
            if not overwrite or (not dest.is_symlink() and not dest.is_dir()):
                return conflict(dest)
            plan["replaces"] = os.readlink(dest) if dest.is_symlink() else _tree_hash(dest, source_tree=False)
    elif action == "update":
        if state == "linked":
            return {**plan, "status": "up_to_date", "mode": "symlink", "source_changed": False}
        if state != "managed_copy" or not owned or not _can_remove(dest, old):
            return conflict(dest)
    elif action == "uninstall":
        if state == "absent":
            return {**plan, "status": "not_installed"}
        if not owned or not _can_remove(dest, old):
            return conflict(dest)
        plan["mode"] = old["mode"]
    else:
        raise ValueError("Unknown skill operation")

    changes = {}
    if action == "uninstall":
        changes[slug] = None
    else:
        for name in [slug, *resources]:
            path = src.parent / name
            if not _safe_resolve_within(path, lib["path"]) or not path.is_dir():
                raise ValueError(f"Unsafe or missing skill source: {name}")
            if target.resolve().is_relative_to(path.resolve()) or path.resolve().is_relative_to(target.resolve() / name):
                raise ValueError("Skill source and destination overlap.")
            digest = _tree_hash(path)
            previous = manifest.get(str(target / name), {})
            if name != slug:
                res_dest = target / name
                if res_dest.exists() or res_dest.is_symlink():
                    if not _owns(previous, path, library) or not _can_remove(res_dest, previous):
                        return conflict(res_dest)
                    if previous["mode"] != desired_mode:
                        return conflict(res_dest)
                    if previous["mode"] == "symlink" or previous["content_hash"] == digest:
                        continue
            else:
                plan["content_hash"] = digest
            changes[name] = _record(path, library, cid, scope, desired_mode, digest,
                                    resources if name == slug else (), resource=name != slug)
            # Explicit installs are independent of a client's bulk sync preference.
            changes[name]["independent"] = True
        if action == "update":
            plan["source_changed"] = (old["content_hash"] != plan["content_hash"]
                                      or resources != old["resources"] or len(changes) > 1)
            if not plan["source_changed"]:
                return {**plan, "status": "up_to_date"}

    # Release a resource only after its final owner in this destination disappears.
    for name in set(old.get("resources", [])) - set(resources):
        if not VALID_SLUG_RE.fullmatch(name):
            raise ValueError("Invalid resource in local manifest.")
        if any(Path(key).parent == target and key != str(dest) and name in rec.get("resources", [])
               for key, rec in manifest.items()):
            continue
        res_dest = target / name
        rec = manifest.get(str(res_dest), {})
        if _owns(rec, Path(old["source"]).parent / name, old["source_library"]):
            if not _can_remove(res_dest, rec):
                return conflict(res_dest)
            changes[name] = None

    plan["entries"] = {name: rec["content_hash"] if rec else None for name, rec in changes.items()}
    if not confirm:
        return {**plan, "status": "confirmation_required"}
    if approved_plan is not None and approved_plan != plan:
        raise ValueError("Skill plan changed during confirmation.")
    if action != "uninstall" and (library != "personal" or item["trust"] == "shared" or overwrite):
        if approved_plan is None:
            return _approval(plan)
    if _target_dir(cid, scope, workspace, home) != target:
        raise ValueError("Skill target changed during confirmation.")
    apply_entries(target, manifest, changes)
    if will_enable:
        set_enabled(src.parent, [slug], True, cid)
    if action == "uninstall":
        if scope == "client" and library == "personal":
            set_enabled(src.parent, [slug], False, cid)
        return {**plan, "status": "uninstalled", "already_installed": False}
    return {**plan, "mode": changes[slug]["mode"], "status": "updated" if action == "update" else "installed",
            "already_installed": True, "enabled_in_hub": will_enable,
            "installed_resources": [name for name in resources if name in changes]}


def change_skill(libraries, slug, *, action, confirm=False, approve=None, **kwargs):
    if confirm is not True:
        return _change_skill(libraries, slug, action=action, **kwargs)
    with skill_lock():
        result = _change_skill(libraries, slug, action=action, confirm=True, **kwargs)
    if result["status"] != "approval_required" or approve is None:
        return result
    # Only the interactive CLI supplies this callback. Never hold the lock
    # during human review. Rebuild and compare the whole plan under lock.
    plan = {k: v for k, v in result.items() if k not in {"status", "cli_argv", "message"}}
    if not approve(plan):
        return result
    with skill_lock():
        return _change_skill(libraries, slug, action=action, confirm=True, approved_plan=plan, **kwargs)


def install_skill(libraries, slug, **kwargs):
    return change_skill(libraries, slug, action="install", **kwargs)


def update_skill(libraries, slug, **kwargs):
    return change_skill(libraries, slug, action="update", **kwargs)


def uninstall_skill(libraries, slug, **kwargs):
    return change_skill(libraries, slug, action="uninstall", **kwargs)


def uninstalled_skill_summary(memory_root, *, client="", home=None, workspace=""):
    """Return a concise one-line SessionStart hint if uninstalled skills exist."""
    cid = normalize_client_id(client)
    if not cid:
        return ""
    try:
        items = list_skills(
            memory_root,
            library="*",
            client=cid,
            home=home,
            workspace=workspace,
            only_uninstalled=True,
            include_disabled=False,
        )
    except Exception:
        return ""
    # Exclude unified-memory itself from user-facing skill recommendations.
    uninstalled = [it for it in items if it["slug"] != "unified-memory"]
    if not uninstalled:
        return ""
    return (
        f"- 统一记忆技能库中还有 {len(uninstalled)} 个未安装到本客户端的 skill；"
        "遇到专项流程或外部工具任务时，可用 memory_skills(action='search', query='<关键词>', only_uninstalled=true) 查询，"
        "命中合适的未安装 skill 时先向用户说明用途，询问是否安装或仅本次临时加载，获同意后再加载或安装。"
    )


def extract_user_query(prompt):
    """Strip transport/gateway XML envelopes so skill matching runs on the actual user text."""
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


def prompt_skill_hint(
    memory_root,
    prompt,
    *,
    client="",
    home=None,
    workspace="",
    already_suggested=(),
    limit=2,
):
    """Return (hint_text, matched_slugs) for high-confidence uninstalled skills matching *prompt*."""
    text = extract_user_query(prompt)
    cid = normalize_client_id(client)
    if not cid or len(text) < 4:
        return "", []
    try:
        hits = search_skills(
            memory_root,
            text[:400],
            library="*",
            client=cid,
            home=home,
            workspace=workspace,
            only_uninstalled=True,
            include_disabled=False,
            limit=max(limit + len(already_suggested), 4),
            min_confidence="high",
        )
    except Exception:
        return "", []

    seen = {str(s) for s in (already_suggested or ())}
    fresh = [h for h in hits if h["slug"] not in seen and h["slug"] != "unified-memory"][:limit]
    if not fresh:
        return "", []

    brief = [
        {
            "slug": h["slug"],
            "name": h["name"],
            "library": h["library"],
            "description": " ".join(str(h.get("description") or "").split())[:140],
        }
        for h in fresh
    ]
    hint = (
        "【Unified Memory 技能推荐】统一记忆技能库中发现可能适合当前任务的未安装 skill：\n"
        + json.dumps(brief, ensure_ascii=False)
        + "\n如果确实对当前任务有帮助，请先用一两句话向用户说明用途，询问是否安装或仅本次临时加载："
        "仅本次临时加载调用 memory_skills(action='read', slug='<slug>')；"
        "永久安装则在获得用户确认后调用 memory_skills(action='install', slug='<slug>', confirm=true)（未经用户确认不要自行安装）。"
    )
    return hint, [h["slug"] for h in fresh]
