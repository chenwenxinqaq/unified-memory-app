"""Read Markdown as data. Only resolve internal links visible to this request."""

import os
from pathlib import Path
import re
from urllib.parse import unquote, urlencode, urlsplit

import unimem_engine as engine

SCOPE_CONTRACT_VERSION = 1

INLINE_TOKEN_RE = re.compile(
    r"(`[^`]+`)|(\*\*[^*]+\*\*)|(\[(.+?)\]\(([^)\s]+)\))"
)
HEADING_RE = re.compile(r"^(#{1,4}) (.*)$")
ORDERED_ITEM_RE = re.compile(r"^\s*\d+\.\s+(.+)$")
UNORDERED_ITEM_RE = re.compile(r"^\s*[-*+]\s+(.+)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")


def query(**fields):
    clean = {k: v for k, v in fields.items() if v != ""}
    return "/?" + urlencode(clean) if clean else "/"


def _resolve(ref_text, base_rel_dir, root, topics, link_params):
    """Resolve a relative or library-root Markdown ref into a local destination and label."""
    raw = (ref_text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    parsed = urlsplit(raw)
    clean_path = unquote(parsed.path)
    if parsed.scheme or parsed.netloc or clean_path.startswith("/") or not clean_path or not clean_path.lower().endswith(".md"):
        return None
    root_resolved = Path(root).resolve()
    candidates = [root / base_rel_dir / clean_path]
    if str(base_rel_dir) not in ("", "."):
        candidates.append(root / clean_path)
    for unnorm in candidates:
        resolved = unnorm.resolve()
        if not resolved.is_relative_to(root_resolved) or resolved.suffix.lower() != ".md" or not resolved.is_file():
            continue
        norm_logical = Path(os.path.normpath(unnorm))
        if norm_logical.is_relative_to(root / "skills"):
            rel_skill = norm_logical.relative_to(root / "skills")
            parts = rel_skill.parts
            if len(parts) >= 2:
                sk_folder = parts[0]
                sub_doc = "/".join(parts[1:])
                owner = link_params.get("skill", "")
                if owner:
                    import skills_hub

                    resources = skills_hub.resource_catalog(root / "skills").get(owner, [])
                    if sk_folder in resources:
                        sub_doc = "../" + "/".join(parts)
                        sk_folder = owner
                sk_params = {
                    "library": link_params["library"],
                    "tab": "skills",
                    "skill": sk_folder,
                    "doc": "" if sub_doc == "SKILL.md" else sub_doc,
                }
                if link_params.get("tab") == "skills":
                    for field in ("q", "cat", "sk_state"):
                        sk_params[field] = link_params.get(field, "")
                return [query(**sk_params) + "#detail-title", "openSkill", f"{sk_folder}/{sub_doc}"]
        if resolved.is_relative_to(root_resolved):
            rel_posix = resolved.relative_to(root_resolved).as_posix()
            if link_params.get("tab") == "skills":
                # Keep the environment that authorized the link, but leave skill filters behind.
                filters = getattr(topics, "filters", None)
                mem_params = {"library": link_params["library"], "env": filters.env if filters else ""}
            else:
                mem_params = {k: v for k, v in link_params.items() if k != "tab"}
            if rel_posix == "MEMORY.md":
                return [query(**mem_params, view="index") + "#detail-title", "open", "MEMORY.md"]
            if rel_posix.startswith("user-managed/") and len(Path(rel_posix).parts) == 2:
                name = Path(rel_posix).stem
                # Native requests use a scoped resolver. Legacy render helpers accept a plain topic map.
                visible = getattr(topics, "note_visible", None)
                if visible is not None and not visible(name):
                    return None
                return [query(**mem_params, entry=name) + "#detail-title", "openNote", rel_posix]
            if rel_posix in topics:
                topic_obj = topics[rel_posix]
                title = getattr(topic_obj, "title", "") or rel_posix
                return [query(**mem_params, topic=rel_posix) + "#detail-title", "open", title]
    return None


def resolve_link(*args):
    try:
        return _resolve(*args)
    except (ValueError, RuntimeError, OSError):
        # An invalid URL or symlink in user content must not break the reader.
        return None


def inline_tokens(text, resolve):
    tokens = []
    last = 0
    for m in INLINE_TOKEN_RE.finditer(text):
        if last < m.start():
            tokens.append(text[last:m.start()])
        code, bold, _, label, ref = m.groups()
        if code:
            tokens.append(["code", code[1:-1], resolve(code[1:-1])])
        elif bold:
            tokens.append(["strong", bold[2:-2]])
        else:
            tokens.append(["link", label, ref, resolve(ref)])
        last = m.end()
    if last < len(text):
        tokens.append(text[last:])
    return tokens


def split_table_row(line):
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def document(md_text, rel_doc_path, root, topics, link_params, skip_h1="", include_toc=True):
    """Parse Markdown into closed block and inline types. Raw HTML remains text."""
    _, body = engine.parse_frontmatter(md_text)
    base_dir = Path(rel_doc_path).parent
    links = {}

    def resolve(ref):
        if ref not in links:
            links[ref] = resolve_link(ref, base_dir, root, topics, link_params)
        return links[ref]

    def inline(text):
        return inline_tokens(text, resolve)

    lines = body.splitlines()
    blocks = []
    headings = []
    idx = 0
    skipped_first_h1 = False

    while idx < len(lines):
        raw = lines[idx]
        stripped = raw.strip()

        if not stripped:
            idx += 1
            continue

        if stripped.startswith("```"):
            fence_lang = stripped[3:].strip().split()[0][:24] if len(stripped) > 3 and stripped[3:].strip() else ""
            idx += 1
            code_lines = []
            while idx < len(lines) and not lines[idx].strip().startswith("```"):
                code_lines.append(lines[idx])
                idx += 1
            if idx < len(lines):
                idx += 1
            blocks.append(["fence", fence_lang or "code", "\n".join(code_lines)])
            continue

        heading = HEADING_RE.match(stripped)
        if heading:
            hashes = len(heading.group(1))
            htext = heading.group(2).strip()
            if hashes == 1 and not skipped_first_h1 and skip_h1 and htext == skip_h1:
                skipped_first_h1 = True
                idx += 1
                continue
            tag = f"h{min(max(hashes, 2), 4)}"
            sec_id = f"sec-{len(headings) + 1}"
            if tag in ("h2", "h3"):
                headings.append([tag, sec_id, htext])
            blocks.append([tag, inline(htext), sec_id if tag != "h4" else ""])
            idx += 1
            continue

        if "|" in stripped and idx + 1 < len(lines) and TABLE_SEP_RE.match(lines[idx + 1]):
            headers = [inline(cell) for cell in split_table_row(raw)]
            idx += 2
            rows = []
            while idx < len(lines) and "|" in lines[idx] and lines[idx].strip():
                rows.append([inline(cell) for cell in split_table_row(lines[idx])])
                idx += 1
            blocks.append(["table", headers, rows])
            continue

        if stripped.startswith(">"):
            parts = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                parts.append(lines[idx].strip().lstrip(">").strip())
                idx += 1
            blocks.append(["quote", inline(" ".join(parts))])
            continue

        if UNORDERED_ITEM_RE.match(raw) or ORDERED_ITEM_RE.match(raw):
            ordered = bool(ORDERED_ITEM_RE.match(raw))
            pattern = ORDERED_ITEM_RE if ordered else UNORDERED_ITEM_RE
            items = []
            while idx < len(lines) and (match := pattern.match(lines[idx])):
                items.append(inline(match.group(1)))
                idx += 1
            blocks.append(["ol" if ordered else "ul", items])
            continue

        para_lines = []
        while idx < len(lines):
            cur = lines[idx]
            s = cur.strip()
            if (
                not s
                or s.startswith(("```", ">"))
                or HEADING_RE.match(s)
                or UNORDERED_ITEM_RE.match(cur)
                or ORDERED_ITEM_RE.match(cur)
                or ("|" in s and idx + 1 < len(lines) and TABLE_SEP_RE.match(lines[idx + 1]))
            ):
                break
            para_lines.append(s)
            idx += 1
        blocks.append(["p", inline(" ".join(para_lines))])

    return {"blocks": blocks, "headings": headings[:18] if include_toc and len(headings) >= 3 else []}
