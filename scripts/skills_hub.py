"""Discover, search, inspect, and safely install skills from Unified Memory libraries.

Skills live under ``<library_root>/skills/<slug>/SKILL.md`` in the personal
library and optionally in mounted shared libraries.  Because not every client
links the entire skill hub by default (to keep prompt context lean, or because
a skill was added on another machine / in a shared library), agents can query
this hub on demand via ``memory_skills`` or ``umem skill search`` and ask the
user before installing a relevant skill into the active client or workspace.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil

from library_paths import _atomic_write_json, resolve_libraries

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
        primary = base_home / ".gemini" / "config" / "skills"
        extras.append(base_home / ".gemini" / "config" / "plugins" / "unified-memory" / "skills")
        default_mode = "copy"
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
    """Parse (name, description, headings_text) from a SKILL.md file."""
    try:
        text = skill_md_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return skill_md_path.parent.name, "", ""

    name = skill_md_path.parent.name
    desc = ""
    body = text

    if text.startswith("---\n"):
        header, sep, rest = text[4:].partition("\n---\n")
        if sep:
            body = rest
            desc_lines = []
            in_desc = False
            for line in header.splitlines():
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
    return name, desc, " ".join(headings)


def _load_disabled_skills(skills_dir):
    cfg = skills_dir / "disabled.json"
    if not cfg.is_file():
        return set()
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        return {str(x) for x in data.get("disabled", [])}
    except (OSError, ValueError, TypeError):
        return set()


def _save_disabled_skills(skills_dir, disabled_set):
    cfg = skills_dir / "disabled.json"
    _atomic_write_json(cfg, {"disabled": sorted(disabled_set)})


def _load_resources_catalog(skills_dir):
    cfg = skills_dir / "resources.json"
    if not cfg.is_file():
        return {}
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for owner, folders in data.items():
        if (
            isinstance(owner, str)
            and VALID_SLUG_RE.fullmatch(owner)
            and isinstance(folders, list)
            and all(isinstance(f, str) and VALID_SLUG_RE.fullmatch(f) for f in folders)
        ):
            out[owner] = list(folders)
    return out


def _safe_resolve_within(path, root):
    """Resolve *path* and return it only if it stays strictly inside *root*."""
    try:
        resolved_root = Path(root).resolve()
        resolved = Path(path).resolve()
    except OSError:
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
    except OSError:
        return False


def discover_library_skills(root, library_id="personal", *, trust="personal"):
    """Discover valid skills under ``<root>/skills/<slug>/SKILL.md``."""
    root_path = Path(root).expanduser()
    skills_dir = root_path / "skills"
    if not skills_dir.is_dir():
        return []
    disabled = _load_disabled_skills(skills_dir)
    resources = _load_resources_catalog(skills_dir)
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
        name, desc, headings = parse_skill_frontmatter(skill_md)
        ref = f"skills/{slug}/SKILL.md" if library_id == "personal" else f"{library_id}:skills/{slug}/SKILL.md"
        items.append({
            "slug": slug,
            "name": name,
            "description": desc,
            "headings": headings,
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


def _inspect_install_state(item, primary_dir, extra_dirs):
    """Return (install_state, installed_path) for *item* across candidate client dirs."""
    slug = item["slug"]
    src = Path(item["source_path"])
    check_dirs = [d for d in [primary_dir, *extra_dirs] if d is not None]
    for directory in check_dirs:
        dest = directory / slug
        if _is_linked_to(dest, src):
            return "linked", str(dest)
        if dest.is_dir() and (dest / "SKILL.md").is_file():
            return "standalone", str(dest)
        if dest.is_symlink():
            return "broken_link", str(dest)
    return "absent", ""


def _public_skill_record(item, *, primary_dir, extra_dirs, client_id):
    install_state, installed_path = _inspect_install_state(item, primary_dir, extra_dirs)
    installed = install_state in {"linked", "standalone"}
    rec = {
        "slug": item["slug"],
        "name": item["name"],
        "description": item["description"],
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
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)

    results = []
    for lib in libs:
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"]):
            if not include_disabled and not item["enabled"]:
                continue
            rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id)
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

    if exact_id_hit or (terms and len(matched_terms) == len(terms)):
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
        exact_id_hit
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
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)
    query_cf = q.casefold()
    terms, subtokens = _extract_query_tokens(q)

    scored = []
    for lib in libs:
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"]):
            if not include_disabled and not item["enabled"]:
                continue
            score, match_kind, high_conf = _score_skill(query_cf, terms, subtokens, item)
            if score <= 0.0:
                continue
            if min_confidence == "high" and not high_conf:
                continue
            rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id)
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


def _resolve_skill_item(libraries, slug, *, library=""):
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
        for item in discover_library_skills(lib["path"], lib["id"], trust=lib["trust"]):
            if item["slug"] == clean_slug:
                matches.append((lib, item))
    if not matches:
        raise ValueError(f"Skill '{clean_slug}' was not found in the memory library.")
    if len(matches) > 1 and not target_lib:
        # Prefer personal library when unambiguously present there; otherwise require library=.
        personal = [m for m in matches if m[0]["id"] == "personal"]
        if len(personal) == 1:
            return personal[0]
        ids = ", ".join(m[0]["id"] for m in matches)
        raise ValueError(f"Skill '{clean_slug}' exists in multiple libraries ({ids}); pass 'library' explicitly.")
    return matches[0]


def read_skill(libraries, slug, *, library="", client="", home=None, workspace="", max_chars=MAX_SKILL_READ_CHARS):
    """Read a hub skill's SKILL.md content for preview before installing."""
    lib, item = _resolve_skill_item(libraries, slug, library=library)
    skill_md = Path(item["resolved_source"]) / "SKILL.md"
    raw = skill_md.read_text(encoding="utf-8", errors="replace")
    truncated = len(raw) > max_chars
    content = raw[:max_chars] + ("\n…[truncated]" if truncated else "")

    client_id = normalize_client_id(client)
    primary_dir, extra_dirs, _ = client_skill_dirs(client_id, home=home, workspace=workspace)
    rec = _public_skill_record(item, primary_dir=primary_dir, extra_dirs=extra_dirs, client_id=client_id)
    rec["content"] = content
    rec["truncated"] = truncated
    return rec


def _install_one_entry(src, dest, *, mode, overwrite=False):
    """Install one skill or resource directory into *dest* via symlink or copy."""
    if _is_linked_to(dest, src):
        return "already_linked"
    if dest.exists() or dest.is_symlink():
        if not overwrite:
            return "conflict"
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
        else:
            shutil.rmtree(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        try:
            dest.symlink_to(src)
            return "symlink"
        except OSError:
            pass
    shutil.copytree(src.resolve(), dest, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    return "copy"


def install_skill(
    libraries,
    slug,
    *,
    library="",
    client="",
    scope="client",
    home=None,
    workspace="",
    mode="auto",
    confirm=False,
    enable_in_hub=True,
    overwrite=False,
):
    """Install a skill from Unified Memory into the active client or workspace.

    When *confirm* is False (the default), performs a read-only dry run and
    returns ``status="confirmation_required"`` with the exact plan so the agent
    can ask the user before making any filesystem change.
    """
    lib, item = _resolve_skill_item(libraries, slug, library=library)
    clean_scope = str(scope or "client").strip().lower()
    if clean_scope not in {"client", "workspace"}:
        raise ValueError("scope must be 'client' or 'workspace'.")

    client_id = normalize_client_id(client)
    primary_dir, extra_dirs, default_mode = client_skill_dirs(client_id, home=home, workspace=workspace)

    if clean_scope == "workspace":
        ws_str = str(workspace or "").strip()
        if not ws_str:
            raise ValueError("scope='workspace' requires a non-empty 'workspace' path.")
        target_dir = Path(ws_str).expanduser().resolve() / ".agents" / "skills"
        effective_mode = "symlink" if mode == "auto" else mode
    else:
        if primary_dir is None:
            raise ValueError(
                f"Cannot determine a local skills directory for client {client!r}; "
                "pass 'client' (claude/codex/cursor/antigravity/gemini/deepseek) or scope='workspace'."
            )
        target_dir = primary_dir
        effective_mode = default_mode if mode == "auto" else mode

    if effective_mode not in {"symlink", "copy"}:
        raise ValueError("mode must be 'auto', 'symlink', or 'copy'.")

    src = Path(item["source_path"])
    resolved_src = _safe_resolve_within(src, lib["path"])
    if resolved_src is None or not (resolved_src / "SKILL.md").is_file():
        raise ValueError(f"Skill source path is unsafe or invalid: {slug}")

    dest = target_dir / item["slug"]
    already_linked = _is_linked_to(dest, src)
    has_conflict = (dest.exists() or dest.is_symlink()) and not already_linked
    will_enable = bool(enable_in_hub and lib["id"] == "personal" and not item["enabled"])

    plan = {
        "slug": item["slug"],
        "name": item["name"],
        "description": item["description"],
        "library": lib["id"],
        "trust": item["trust"],
        "client": client_id or client,
        "scope": clean_scope,
        "mode": effective_mode,
        "source": str(src),
        "destination": str(dest),
        "already_installed": already_linked or (dest.is_dir() and (dest / "SKILL.md").is_file()),
        "conflict": has_conflict,
        "will_enable_in_hub": will_enable,
        "resources": list(item.get("resources") or []),
    }

    if not confirm:
        return {
            **plan,
            "status": "confirmation_required",
            "message": "请先向用户简要说明该 skill 的用途并获得明确同意，再调用 memory_skills(action='install', ..., confirm=true) 执行安装。",
        }

    if already_linked:
        return {**plan, "status": "already_installed"}

    if has_conflict and not overwrite:
        return {
            **plan,
            "status": "conflict",
            "message": f"目标路径已存在独立技能或文件：{dest}。为避免覆盖用户原有配置，本次未修改；如确认覆盖请显式传 overwrite=true。",
        }

    actual_mode = _install_one_entry(src, dest, mode=effective_mode, overwrite=overwrite)
    installed_resources = []
    skills_dir = lib["path"] / "skills"
    for res_folder in item.get("resources") or []:
        res_src = skills_dir / res_folder
        if _safe_resolve_within(res_src, lib["path"]) is None or not res_src.is_dir():
            continue
        res_dest = target_dir / res_folder
        res_outcome = _install_one_entry(res_src, res_dest, mode=actual_mode, overwrite=False)
        if res_outcome in {"symlink", "copy"}:
            installed_resources.append(res_folder)

    enabled_in_hub = False
    if will_enable:
        disabled = _load_disabled_skills(skills_dir)
        if item["slug"] in disabled:
            disabled.discard(item["slug"])
            _save_disabled_skills(skills_dir, disabled)
            enabled_in_hub = True

    return {
        **plan,
        "mode": actual_mode,
        "status": "installed",
        "already_installed": True,
        "conflict": False,
        "enabled_in_hub": enabled_in_hub,
        "installed_resources": installed_resources,
        "note": "技能已安装到本地目录；新会话或客户端重新加载技能列表后自动生效，当前会话也可以直接读取该 SKILL.md 按指引执行。",
    }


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
            include_disabled=True,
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
            include_disabled=True,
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
