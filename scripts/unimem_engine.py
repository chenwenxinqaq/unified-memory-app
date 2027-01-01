"""Local UniMem engine. No MCP transport, HTTP framework or CLI dependencies."""

from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import threading
import time
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit


from library_paths import (
    ALL_LAYERS,
    config_signature,
    data_root,
    LIBRARY_DESCRIPTION_FILE,
    library_descriptions,
    normalize_description,
    read_library_description,
    library_state_dir,
    lock_file,
    mount_availability,
    mount_identity,
    resolve_libraries,
    unlock_file,
)
import audit_log
import entry_fields
import environment_scope
import isolated_reader
import l0_guard
import memory_lint
import secret_guard
import sync_git
from async_sync import AsyncSyncScheduler
from entry_metadata import (
    INDEX_LAYER_RE, INDEX_LINK_RE, STALE_SNAPSHOT_DAYS, index_line, index_target,
    is_date_expired, is_snapshot_stale, parse_frontmatter, parse_index_text,
)

from memory_query import (
    DEFAULT_SEARCH_LIBRARY, SEARCH_RANKERS, SearchScorer, RetrievalTerms, supplemental_results, _layer_anchor, _task_results,
    apply_freshness, bm25f_scores, build_query_features, cjk_chunks,
    literal_query_match, literal_query_position, match_strength, plan_query, procedure_phrase_variants, relevance,
    score_fields, search_ranker, search_tokens,
)

SCOPE_CONTRACT_VERSION = 1
LAYER_DIRS = {
    "L0": "constraints",
    "L1": "methods",
    "L2": "preferences",
    "L3": "projects",
    "L4": "archive",
}
LAYER_DEFAULT_TYPE = {
    "L0": "feedback",
    "L1": "reference",
    "L2": "feedback",
    "L3": "project",
    "L4": "reference",
}
ALLOWED_LAYER_TYPES = {
    "L0": {"feedback", "reference"},
    "L1": {"reference"},
    "L2": {"feedback"},
    "L3": {"project"},
    "L4": {"reference"},
}
VALID_TOPIC_TYPES = {"user", "feedback", "project", "reference"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# Keep the original bytes intact. New version names carry the source namespace
# and layer, which indexed Markdown files themselves do not record.
TRASH_FILE_RE = re.compile(
    r"^(?P<stamp>\d{8}-\d{6})-(?:(?P<origin>L[0-4]|U)-(?P<reason>update|archive|layer-change)-"
    r"(?P<slug>[A-Za-z0-9._-]+)-[0-9a-f]{16}|(?P<legacy>.+)-[0-9a-f]{4})\.md$"
)

CLIENT_NAME = audit_log.normalize_client(os.environ.get("UNIFIED_MEMORY_CLIENT"))
AUDIT_HOME = None


def now_iso(previous=""):
    """Stamp a write newer than its previous version, even if the clock repeats."""
    now = datetime.now().astimezone()
    if previous:
        try:
            old, has_clock_time = parse_timestamp(previous)
            if has_clock_time and old >= now:
                now = old + timedelta(microseconds=1)
        except (ValueError, OverflowError):
            pass  # An unparseable legacy timestamp is not a clock floor.
    return now.isoformat(timespec="microseconds")


def local_tz():
    """Return current system local tzinfo."""
    return datetime.now().astimezone().tzinfo


def normalize_iso_date(value, field_name="date"):
    """Validate an optional YYYY-MM-DD date string; return '' when empty."""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError(f"{field_name} must be a YYYY-MM-DD date.")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.") from exc


def parse_timestamp(ts_str, fallback_epoch=None):
    """Parse ISO 8601 datetime or YYYY-MM-DD date into (aware_datetime, has_clock_time)."""
    tz = local_tz()
    s = (ts_str or "").strip()
    if s:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            d = date.fromisoformat(s)
            return datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=tz), False
        iso_norm = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso_norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        else:
            dt = dt.astimezone(tz)
        return dt, True
    if fallback_epoch is not None:
        return datetime.fromtimestamp(fallback_epoch, tz=tz), True
    return datetime.now().astimezone(), True


def file_timestamps(md_path, meta):
    """Resolve (created_at_str, updated_at_str, created_epoch, updated_epoch) for a file."""
    st = md_path.stat()
    mtime_epoch = st.st_mtime
    btime_epoch = min(getattr(st, "st_birthtime", mtime_epoch), mtime_epoch)

    raw_upd = str(meta.get("updated_at") or "").strip()
    raw_cre = str(meta.get("created_at") or "").strip()

    try:
        upd_dt, upd_has_time = parse_timestamp(raw_upd, fallback_epoch=mtime_epoch)
    except ValueError:
        upd_dt, upd_has_time = parse_timestamp("", fallback_epoch=mtime_epoch)
        raw_upd = ""

    try:
        if raw_cre:
            cre_dt, cre_has_time = parse_timestamp(raw_cre, fallback_epoch=btime_epoch)
        else:
            cre_dt, cre_has_time = parse_timestamp("", fallback_epoch=btime_epoch)
            if cre_dt > upd_dt:
                cre_dt, cre_has_time = upd_dt, upd_has_time
    except ValueError:
        cre_dt, cre_has_time = upd_dt, upd_has_time
        raw_cre = ""

    if cre_dt > upd_dt:
        cre_dt, cre_has_time = upd_dt, upd_has_time

    upd_out = raw_upd if raw_upd else (upd_dt.isoformat(timespec="microseconds") if upd_has_time else upd_dt.strftime("%Y-%m-%d"))
    cre_out = raw_cre if raw_cre else (cre_dt.isoformat(timespec="seconds") if cre_has_time else cre_dt.strftime("%Y-%m-%d"))
    return cre_out, upd_out, cre_dt.timestamp(), upd_dt.timestamp()


def is_newly_created(created_at_str, updated_at_str):
    """Return True when updated_at is effectively the initial creation timestamp."""
    if not created_at_str or not updated_at_str:
        return True
    if created_at_str == updated_at_str:
        return True
    try:
        cre_dt, cre_has_time = parse_timestamp(created_at_str)
        upd_dt, upd_has_time = parse_timestamp(updated_at_str)
    except ValueError:
        return False
    if not cre_has_time and not upd_has_time:
        return cre_dt.date() == upd_dt.date()
    return abs((upd_dt - cre_dt).total_seconds()) < 600


def format_relative_zh(ts_str, now_dt=None):
    """Format a timestamp string into (relative_zh, full_display, machine_datetime)."""
    now_dt = now_dt or datetime.now().astimezone()
    try:
        dt, has_time = parse_timestamp(ts_str)
    except ValueError:
        return "未知时间", ts_str or "", ts_str or ""

    days_diff = (now_dt.date() - dt.date()).days
    if has_time:
        diff_sec = max(0.0, (now_dt - dt).total_seconds())
        full_disp = dt.strftime("%Y-%m-%d %H:%M")
        iso_attr = dt.isoformat(timespec="seconds")
        if diff_sec < 60:
            rel = "刚刚"
        elif diff_sec < 3600:
            rel = f"{int(diff_sec // 60)}分钟前"
        elif diff_sec < 86400 and days_diff == 0:
            rel = f"{int(diff_sec // 3600)}小时前"
        elif days_diff == 1 or (diff_sec < 86400 and days_diff <= 1):
            rel = f"昨天 {dt.strftime('%H:%M')}"
        elif days_diff < 7:
            rel = f"{days_diff}天前"
        elif days_diff < 30:
            rel = f"{max(1, days_diff // 7)}周前"
        elif days_diff < 365:
            rel = f"{max(1, days_diff // 30)}个月前"
        else:
            rel = f"{max(1, days_diff // 365)}年前"
        return rel, full_disp, iso_attr

    full_disp = dt.strftime("%Y-%m-%d")
    iso_attr = full_disp
    if days_diff <= 0:
        rel = "今天"
    elif days_diff == 1:
        rel = "昨天"
    elif days_diff < 7:
        rel = f"{days_diff}天前"
    elif days_diff < 30:
        rel = f"{max(1, days_diff // 7)}周前"
    elif days_diff < 365:
        rel = f"{max(1, days_diff // 30)}个月前"
    else:
        rel = f"{max(1, days_diff // 365)}年前"
    return rel, full_disp, iso_attr


SECTION_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
# Progressive disclosure: large entries get a section outline so an agent can read
# one section instead of the whole file (MemGPT-style paging over Markdown).
DEFAULT_READ_MAX_CHARS = 4000
OUTLINE_MIN_CHARS = 1200
# Explicit outlines are bounded per file, including in a batch. Full reads
# retain the complete section list for callers that need every heading.
OUTLINE_PREVIEW_CHARS = 512
OUTLINE_MAX_SECTIONS = 24
OUTLINE_TITLE_CHARS = 1024
# Entries that cite each other turn a flat library into a small graph: reading one
# conclusion shows the neighbours worth reading next (A-MEM, HippoRAG).
ENTRY_LINK_RE = re.compile(r"\b(constraints|methods|preferences|projects|archive|user-managed)/([A-Za-z0-9][A-Za-z0-9._-]*)\.md\b")
MAX_ENTRY_LINKS = 5
SEE_ALSO_LIMIT = 3
MAX_BATCH_READ = 10


def heading_line(preamble):
    """Return the leading "# Title" line of a body, if present."""
    for line in preamble.split("\n"):
        if line.startswith("# "):
            return line.strip()
    return ""


def split_sections(body):
    """Split a Markdown body into (preamble, [{"title", "text"}]) on "## " headings."""
    preamble = []
    sections = []
    current = None
    in_fence = ""
    for line in body.replace("\r\n", "\n").split("\n"):
        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)[0]
            if not in_fence:
                in_fence = marker
            elif in_fence == marker:
                in_fence = ""
        match = None if in_fence else SECTION_HEADING_RE.match(line)
        if match and len(match.group(1)) == 2:
            if current is not None:
                sections.append(current)
            current = {"title": match.group(2).strip(), "lines": [line]}
        elif current is not None:
            current["lines"].append(line)
        else:
            preamble.append(line)
    if current is not None:
        sections.append(current)
    out = []
    for sec in sections:
        text = "\n".join(sec["lines"]).strip("\n")
        out.append({"title": sec["title"], "text": text})
    intro = "\n".join(preamble).strip("\n")
    title_line = heading_line(intro)
    if out and intro and intro != title_line:
        # The text before the first "## " heading (for MEMORY.md: the whole §0 rules)
        # is a readable section too, named after the document title.
        out.insert(0, {"title": title_line[2:].strip() or "intro", "text": intro})
    return title_line, out


def patch_markdown_section(existing_body, section_query, new_body, mode="replace"):
    """Replace or append a single '## ' section without disturbing the rest of the entry.

    Returns (patched_body, resolved_section_title, section_action).
    If no existing section matches, appends a new '## <section_query>' section at the end.
    """
    wanted = (section_query or "").strip()
    if not wanted or "\n" in wanted:
        raise ValueError("section must be a single non-empty heading title.")
    if wanted.startswith("#"):
        wanted = wanted.lstrip("#").strip()
    if not wanted:
        raise ValueError("section must be a single non-empty heading title.")

    preamble_lines = []
    sections = []
    current = None
    in_fence = ""
    for line in (existing_body or "").replace("\r\n", "\n").split("\n"):
        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)[0]
            if not in_fence:
                in_fence = marker
            elif in_fence == marker:
                in_fence = ""
        match = None if in_fence else SECTION_HEADING_RE.match(line)
        if match and len(match.group(1)) == 2:
            if current is not None:
                sections.append(current)
            current = {"title": match.group(2).strip(), "lines": [line]}
        elif current is not None:
            current["lines"].append(line)
        else:
            preamble_lines.append(line)
    if current is not None:
        sections.append(current)

    folded = wanted.casefold()
    exact_idx = [i for i, sec in enumerate(sections) if sec["title"].casefold() == folded]
    if exact_idx:
        match_idx = exact_idx[0]
    else:
        sub_idx = [i for i, sec in enumerate(sections) if folded in sec["title"].casefold()]
        if len(sub_idx) > 1:
            candidates = ", ".join(sections[i]["title"] for i in sub_idx)
            raise ValueError(f"Ambiguous section '{wanted}'. Matches: {candidates}")
        match_idx = sub_idx[0] if len(sub_idx) == 1 else None

    chunk = (new_body or "").strip()
    if match_idx is not None:
        target = sections[match_idx]
        resolved_title = target["title"]
        if mode == "append":
            first_line, _, rest = chunk.partition("\n")
            first_match = SECTION_HEADING_RE.match(first_line)
            if first_match and len(first_match.group(1)) == 2 and first_match.group(2).strip().casefold() == resolved_title.casefold():
                chunk = rest.strip()
            existing_sec_text = "\n".join(target["lines"]).rstrip()
            target["lines"] = (f"{existing_sec_text}\n\n{chunk}" if chunk else existing_sec_text).split("\n")
            action = "appended"
        else:
            first_line = chunk.split("\n", 1)[0]
            first_match = SECTION_HEADING_RE.match(first_line)
            if first_match and len(first_match.group(1)) == 2:
                resolved_title = first_match.group(2).strip()
                replacement = chunk
            else:
                replacement = f"## {resolved_title}\n\n{chunk}"
            target["lines"] = replacement.split("\n")
            action = "replaced"
    else:
        first_line = chunk.split("\n", 1)[0]
        first_match = SECTION_HEADING_RE.match(first_line)
        if first_match and len(first_match.group(1)) == 2:
            resolved_title = first_match.group(2).strip()
            new_block = chunk
        else:
            resolved_title = wanted
            new_block = f"## {wanted}\n\n{chunk}"
        sections.append({"title": resolved_title, "lines": new_block.split("\n")})
        action = "created"

    blocks = []
    preamble_text = "\n".join(preamble_lines).strip()
    if preamble_text:
        blocks.append(preamble_text)
    for sec in sections:
        sec_text = "\n".join(sec["lines"]).strip()
        if sec_text:
            blocks.append(sec_text)
    return "\n\n".join(blocks), resolved_title, action


def section_outline(sections):
    """Describe each section with its size so agents can budget a targeted read."""
    return [
        {
            "section": sec["title"],
            "chars": len(sec["text"]),
            "tokens": audit_log.estimate_tokens(sec["text"]),
        }
        for sec in sections
    ]


def _read_batch(read_entry, rel_paths, **options):
    if not isinstance(rel_paths, (list, tuple)):
        raise ValueError("paths must be a list of relative markdown paths.")
    cleaned = []
    for raw in rel_paths:
        text = str(raw or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    if not cleaned:
        raise ValueError("paths must contain at least one relative markdown path.")
    if len(cleaned) > MAX_BATCH_READ:
        raise ValueError(f"At most {MAX_BATCH_READ} paths can be read in one batch.")
    entries, errors = [], []
    for path in cleaned:
        try:
            entries.append(read_entry(path, **options))
        except (ValueError, isolated_reader.ReaderError) as exc:
            errors.append({"path": path, "error": str(exc)})
    if not entries and errors:
        raise ValueError(errors[0]["error"])
    result = {"count": len(entries), "entries": entries}
    if errors:
        result["errors"] = errors
    return result


def read_for_client(store, args, *, client_name="", home=None):
    """Share the CLI/MCP read policy. Process each path inside the batch error boundary."""
    path, paths = args.get("path"), args.get("paths")
    has_path = bool(str(path or "").strip())
    if has_path and paths is not None:
        raise ValueError("Pass either 'path' or 'paths' to memory_read, not both.")
    if not has_path and paths is None:
        raise ValueError("memory_read requires 'path' or a non-empty 'paths' list.")
    opts = dict(section=args.get("section", ""), outline=args.get("outline", False),
                full=args.get("full", False), start_line=args.get("start_line"), end_line=args.get("end_line"))
    _check_read_options(**opts)
    if isinstance(store, WorkspaceStore):
        opts["library"] = args.get("library") or ""
    cfg = isolated_reader.load_config(home=home)
    mode = str(args.get("mode") or "auto").strip().lower()
    query = str(args.get("query") or "").strip()
    enabled = isolated_reader.enabled(cfg)
    wants_distill = bool(query) or mode in ("extract", "summary")
    # read_entry gives a section precedence over outline for older clients.
    # An entire section still needs the same reader policy as a document.
    targeted = (opts["outline"] and not opts["section"].strip()) or opts["start_line"] is not None
    raw = mode == "raw" or (opts["full"] and not wants_distill and mode == "auto")
    if not targeted and not opts["section"].strip() and (raw or (enabled and wants_distill)):
        opts["full"] = True

    def read_one(request):
        entry = store.read_entry(request, **opts)
        if targeted or raw:
            return entry
        # Size is measured on the scope-filtered text. Never reopen a raw filesystem path.
        if (enabled and entry.get("partial") and not opts["full"] and not opts["section"].strip()
                and entry.get("chars", 0) > cfg["threshold_chars"]):
            entry = store.read_entry(request, **dict(opts, full=True))
        return isolated_reader.process_read_result(entry, query=query, mode=mode,
                                                   client_name=client_name, home=home, config=cfg)

    return _read_batch(read_one, paths) if paths is not None else read_one(path)


def _check_read_options(section, outline, full, start_line, end_line):
    if not isinstance(full, bool) or not isinstance(outline, bool):
        raise ValueError("full and outline must be booleans.")
    if not isinstance(section, str):
        raise ValueError("section must be a string.")
    ranged = start_line is not None or end_line is not None
    if ranged and (type(start_line) is not int or type(end_line) is not int
                   or not 1 <= start_line <= end_line):
        raise ValueError("Provide both start_line and end_line as integers with 1 <= start_line <= end_line.")
    # Older callers combine section and outline. The section still takes precedence.
    if (full and ranged) or ((full or ranged) and (section.strip() or outline)):
        raise ValueError("Choose one of full, start_line/end_line, or a section/outline read.")


def _line_window(text, start_line, end_line):
    # Use the normalized, scope-filtered text, so numbering matches full=true.
    lines = text.splitlines(keepends=True)
    if start_line > len(lines):
        raise ValueError(f"start_line exceeds the file length ({len(lines)} lines).")
    end_line = min(end_line, len(lines))
    return {
        "content": "".join(lines[start_line - 1:end_line]),
        "partial": start_line != 1 or end_line != len(lines),
        "start_line": start_line,
        "end_line": end_line,
        "total_lines": len(lines),
    }


def _bounded_outline(text, body, heading, sections):
    """Return a contiguous prefix of whole, directly addressable section titles."""
    if not sections:
        truncated = len(text) > OUTLINE_PREVIEW_CHARS
        return {
            "partial": truncated,
            "content": body[:OUTLINE_PREVIEW_CHARS] if truncated else text,
            "sections": [],
            "section_count": 0,
            "outline_truncated": truncated,
            "notice": ("No '## ' sections. Preview only. Use start_line and end_line (1-based, inclusive) or full=true."
                       if truncated else "No '## ' sections. The whole short entry is shown."),
        }

    selected = []
    remaining = OUTLINE_TITLE_CHARS
    for section in sections:
        size = len(section["title"])
        if size > remaining:
            break
        selected.append(section)
        remaining -= size
        if len(selected) == OUTLINE_MAX_SECTIONS or not remaining:
            break
    truncated = len(selected) < len(sections) or len(heading) > OUTLINE_PREVIEW_CHARS
    notice = "Outline only."
    if len(selected) < len(sections):
        notice = f"Showing the first {len(selected)} of {len(sections)} sections." if selected else (
            f"The first title exceeds the outline budget. All {len(sections)} sections are omitted."
        )
    elif truncated:
        notice = "Intro truncated. All sections shown."
    return {
        "partial": True,
        "content": heading[:OUTLINE_PREVIEW_CHARS],
        "sections": section_outline(selected),
        "section_count": len(sections),
        "outline_truncated": truncated,
        "notice": notice + ' Call memory_read with section="<title>" for one section, start_line and end_line (1-based, inclusive) for lines, or full=true for all content.',
    }


def strip_generated_header(body):
    """Drop frontmatter and the H1 that the server writes itself.

    A full read returns the whole file, so agents that edit it and pass it back to
    memory_upsert would otherwise nest a second frontmatter block and title.
    """
    text = body.replace("\r\n", "\n").strip()
    while True:
        meta, rest = parse_frontmatter(text + "\n")
        if meta and rest.strip() != text:
            text = rest.strip()
            continue
        first, _, remainder = text.partition("\n")
        if first.startswith("# ") and remainder.lstrip().startswith("---\n"):
            meta, rest = parse_frontmatter(remainder.lstrip() + "\n")
            if meta and rest.strip() != remainder.strip():
                text = rest.strip()
                continue
        return text


def extract_title(body, fallback):
    """Extract first Markdown H1 heading if present."""
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback


SNIPPET_CHARS = 240
SNIPPET_SECTION_CHARS = 120


def _snippet_window(line, folded, matched):
    """Keep the densest group of distinct matches inside the 240-character budget."""
    positions = {term: pos for term in matched if (pos := literal_query_position(term, folded)) >= 0}
    if len(line) <= SNIPPET_CHARS or not positions:
        return len(positions), line
    width = SNIPPET_CHARS - 2  # reserve room for both ellipses
    count = center = 0
    while len(positions) > count:
        start = min(positions.values())
        ends = [pos + min(len(term), width) for term, pos in positions.items()]
        visible = [end for end in ends if end <= start + width]
        if len(visible) > count:
            count, center = len(visible), (start + max(visible)) // 2
        if count == len(positions):
            break
        # Jump to the next window that can add a distinct term. Earlier
        # terms may recur alongside it, even far beyond their first mention.
        lower = min(end for end in ends if end > start + width) - width
        for term, pos in list(positions.items()):
            if pos < lower:
                pos = literal_query_position(term, folded, lower)
                if pos < 0:
                    del positions[term]
                else:
                    positions[term] = pos
    # Some characters (e.g. ß) expand under casefold. Slice the original text.
    if len(folded) != len(line):
        offset = 0
        for center_in_line, char in enumerate(line):
            offset += len(char.casefold())
            if offset > center:
                center = center_in_line
                break
    start = max(0, min(center - width // 2, len(line) - width))
    end = start + width
    return count, ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")


def _passage(lines, index, snippet, heading, section, offset, in_fence):
    """Add short, contiguous evidence without crossing paragraph or Markdown boundaries."""
    start = end = offset + index + 1
    if not in_fence:
        # An ATX heading often has a blank line before the first paragraph.
        # Keep at most two following content lines for headings, one for prose.
        remaining = 2 if heading else 1
        for i in range(index + 1, min(len(lines), index + 5)):
            raw = lines[i]
            line = raw.strip()
            if not line:
                if heading and end == start:
                    continue
                break
            if (SECTION_HEADING_RE.match(line) or FENCE_RE.match(line)
                    or line in ("---", "***", "___") or secret_guard.find_secrets(raw)):
                break
            gap = "\n" * (offset + i + 1 - end)
            budget = SNIPPET_CHARS - len(snippet) - len(gap)
            if budget < 2 or secret_guard.find_secrets(snippet + gap + line):
                break
            snippet += gap + (line if len(line) <= budget else line[:budget - 1] + "…")
            end = offset + i + 1
            remaining -= 1
            if not remaining or len(snippet) == SNIPPET_CHARS:
                break
    result = {"snippet": snippet, "start_line": start, "end_line": end}
    if section and len(section) <= SNIPPET_SECTION_CHARS and not secret_guard.find_secrets(section):
        result["section"] = section
    return result


def _search_snippet(item, matched):
    """Locate the strongest safe line in the ranked snapshot. None denotes a recency query."""
    if matched is not None and not matched:
        return {"snippet": ""}
    # A project name repeated in prose must not displace a different term
    # that only appears in a section heading. Score evidence, not the file again.
    title = item["title"].casefold()
    focus = [term for term in (matched or ()) if literal_query_position(term, title) < 0]
    best, winner = (0, 0, False), None
    repeated = {item["title"].casefold(), (item.get("description") or "").strip().casefold()}
    lines = item["body"].splitlines()
    section = fence = ""
    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        marker = FENCE_RE.match(raw)
        if marker:
            kind = marker.group(1)[0]
            if not fence or fence == kind:
                fence = "" if fence else kind
            continue
        heading = None if fence else SECTION_HEADING_RE.match(raw)
        if heading and heading.group(1) == "##":
            section = heading.group(2).strip()
        if matched is None:
            if not heading and not fence and not secret_guard.find_secrets(line):
                winner = (index, line[:SNIPPET_CHARS], False, section, False)
                break
            continue
        folded = line.casefold()
        if (heading.group(2).casefold() if heading else folded) in repeated:
            continue
        count, candidate = _snippet_window(line, folded, matched)
        if not count:
            continue
        visible = candidate.casefold()
        specific = sum(literal_query_position(term, visible) >= 0 for term in focus)
        rank = (specific, count, not heading)
        if rank <= best or secret_guard.find_secrets(line):
            continue
        best = rank
        winner = (index, candidate, bool(heading), section, bool(fence))
        if best == (len(focus), len(matched), True):
            break
    if not winner:
        return {"snippet": ""}
    index, snippet, heading, section, in_fence = winner
    return _passage(lines, index, snippet, heading, section, item["body_offset"], in_fence)


def _render_search_snippets(hits, snapshots):
    """Resolve only selected hits, using their original visible library snapshots."""
    for hit in hits:
        source = hit.pop("_snippet_source", None)
        if source is not None:
            position, matched = source
            _, items = snapshots[hit["library"]]
            hit.update(_search_snippet(items[position], matched))


def atomic_write(path, content):
    """Atomically write UTF-8 text or restore an exact byte snapshot."""
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = isinstance(content, bytes)
    staged = None
    try:
        with NamedTemporaryFile(
            mode="wb" if binary else "w", encoding=None if binary else "utf-8",
            dir=path.parent, prefix=".tmp-", delete=False,
        ) as handle:
            staged = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def atomic_create(path, content):
    """Atomically create a new UTF-8 text file, raising FileExistsError if it exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False
        ) as handle:
            staged = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def format_topic_markdown(name, description, entry_type, created_at, updated_at, body,
                          *, title="", verified_at="", valid_until="", environment_id="", extras=None):
    """Serialize an indexed L0-L4 Markdown memory entry with canonical frontmatter."""
    name_serialized = name if NAME_RE.fullmatch(name) else json.dumps(name, ensure_ascii=False)
    desc_serialized = json.dumps(description, ensure_ascii=False)
    extra_fm = ""
    if title:
        extra_fm += f"title: {json.dumps(title, ensure_ascii=False)}\n"
    if verified_at:
        extra_fm += f"verified_at: {json.dumps(verified_at)}\n"
    if valid_until:
        extra_fm += f"valid_until: {json.dumps(valid_until)}\n"
    if environment_id:
        extra_fm += f"environment_id: {json.dumps(environment_id, ensure_ascii=False)}\n"
    for key, value in entry_fields.preserved(extras or {}).items():
        extra_fm += f"{key}: {json.dumps(value, ensure_ascii=False)}\n"
    return (
        f"---\n"
        f"name: {name_serialized}\n"
        f"description: {desc_serialized}\n"
        f"type: {entry_type}\n"
        f"created_at: {json.dumps(created_at)}\n"
        f"updated_at: {json.dumps(updated_at)}\n"
        f"{extra_fm}"
        f"---\n\n"
        f"{body.strip()}\n"
    )


def format_user_markdown(name, title, description, entry_type, layer, status, created_at, updated_at, body,
                         *, verified_at="", valid_until="", environment_id="", extras=None):
    """Serialize a user-managed Markdown entry with canonical frontmatter."""
    meta = {
        "name": name,
        "title": title,
        "description": description,
        "type": entry_type,
        "layer": layer,
        "status": status,
        "created_at": created_at or updated_at,
        "updated_at": updated_at,
    }
    if verified_at:
        meta["verified_at"] = verified_at
    if valid_until:
        meta["valid_until"] = valid_until
    if environment_id:
        meta["environment_id"] = environment_id
    meta.update(entry_fields.preserved(extras or {}))
    header = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
    return f"---\n{header}\n---\n\n{body}\n"


_ENTRY_CACHE = {}
_ENTRY_CACHE_LOCK = threading.Lock()
ENTRY_CACHE_LIMIT = 20000
# A file changed this recently can change again without its timestamps moving on a
# filesystem with coarse timestamps, so it is read from disk until it settles.
ENTRY_CACHE_SETTLE_NS = 2_000_000_000


def load_entry(path, *, with_offset=False):
    """Read one Markdown entry and return its frontmatter fields and body.

    Search and listing read every entry on each call. The parsed result is kept
    in memory and reused while the file's modification time, change time, size
    and inode all stay the same.
    """
    path = Path(path)
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
    key = str(path)
    with _ENTRY_CACHE_LOCK:
        hit = _ENTRY_CACHE.get(key)
    if hit and hit[0] == stamp:
        return (dict(hit[1]), hit[2], hit[3]) if with_offset else (dict(hit[1]), hit[2])
    # Match the Web manager: a stray non-UTF-8 file must not break every query.
    text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter(text)
    # parse_frontmatter removes the header and all leading blank lines after it.
    # Count the actual prefix in the same snapshot, using memory_read line boundaries.
    prefix = text[:len(text) - len(body)]
    offset = len(prefix.splitlines()) if prefix.endswith("\n") else 0
    settled = time.time_ns() - max(stat.st_mtime_ns, stat.st_ctime_ns) > ENTRY_CACHE_SETTLE_NS
    with _ENTRY_CACHE_LOCK:
        if settled:
            if len(_ENTRY_CACHE) >= ENTRY_CACHE_LIMIT:
                _ENTRY_CACHE.clear()
            _ENTRY_CACHE[key] = (stamp, meta, body, offset)
        else:
            _ENTRY_CACHE.pop(key, None)
    return (dict(meta), body, offset) if with_offset else (dict(meta), body)


def cited_paths(body, known, shown, limit=SEE_ALSO_LIMIT):
    """List the entry paths a body cites that exist in ``known`` and are not in ``shown``."""
    seen = set(shown)
    found = []
    for folder, stem in ENTRY_LINK_RE.findall(body or ""):
        ref = f"{folder}/{stem}.md"
        if ref not in known or ref in seen:
            continue
        seen.add(ref)
        found.append(ref)
        if len(found) >= limit:
            break
    return found


def valid_entry_name(name):
    """Use the same grammar for CLI, agent and interactive entry names."""
    return (isinstance(name, str) and bool(NAME_RE.fullmatch(name))
            and name.lower() != "readme" and not sync_git.is_conflict_filename(f"{name}.md"))


class MemoryStore:
    """Read, search, upsert, and archive entries in one L0-L4 Markdown library."""

    def __init__(
        self,
        root,
        *,
        library_id="personal",
        label="统一本地记忆",
        role="personal",
        mode="rw",
        allowed_layers=None,
        allow_user_managed=True,
        sync_config=None,
        async_scheduler=None,
        audit_source="sync",
        audit_client=None,
        log_sync_warnings=False,
    ):
        self.root = data_root(root).resolve(strict=True)
        self.index_path = self.root / "MEMORY.md"
        self._root_identity = mount_identity(self.root)
        if self._root_identity is None:
            raise ValueError(f"MEMORY.md not found under {self.root}")
        self.library_id = library_id
        self.label = label
        self.role = role
        self.mode = mode
        self.allowed_layers = frozenset(allowed_layers if allowed_layers is not None else ALL_LAYERS)
        self.allow_user_managed = bool(allow_user_managed)
        self.sync_config = sync_config
        # The scheduler is supplied by WorkspaceStore so all mounted libraries in
        # this MCP process share one lightweight worker registry.  Keeping this
        # optional preserves the small, directly-testable MemoryStore API.
        self.async_scheduler = async_scheduler
        self.audit_source = audit_source
        self.audit_client = audit_client
        self.log_sync_warnings = bool(log_sync_warnings)
        self.last_sync_status = None
        self.state_dir = library_state_dir(self.root)
        self.lock_path = self.state_dir / "library.lock"
        self.trash_dir = self.state_dir / "trash"

    @contextmanager
    def write_lock(self):
        """Serialize concurrent writes across multiple MCP servers and Web UI."""
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as fh:
            lock_file(fh.fileno())
            try:
                # A different volume can be mounted at an unchanged path while
                # a request is waiting for another writer to release the lock.
                if mount_identity(self.root) != self._root_identity:
                    raise ValueError("记忆库目录已更换或不可用，请重新打开并核对目标库。")
                yield
            finally:
                unlock_file(fh.fileno())

    def _similar_entries(self, query, name, limit=3):
        """Find existing entries on the same topic so a new write can merge instead of fork."""
        try:
            # Duplicate detection needs nearest neighbours, not task diversity.
            hits, _ = self._search_candidates(query, limit=limit + 3, diversify=False)
        except Exception:
            return []
        out = []
        for hit in hits:
            if name and Path(hit.get("path", "")).stem == name:
                continue
            if hit.get("suggestion") or (hit.get("score") or 0) < 8:
                continue
            out.append({
                "ref": hit.get("ref", ""),
                **environment_scope.scope_info(hit.get("environment_id", "")),
                "path": hit.get("path", ""),
                "layer": hit.get("layer", ""),
                "title": hit.get("title", ""),
                "description": hit.get("description", ""),
                "updated_at": hit.get("updated_at", ""),
            })
            if len(out) >= limit:
                break
        return out

    def similar_entries(self, query, exclude_name="", limit=3):
        """Public helper to suggest existing entries that overlap a draft or import candidate."""
        if not str(query or "").strip():
            return []
        return self._similar_entries(str(query).strip(), exclude_name, limit=limit)

    @staticmethod
    def _check_expected_updated(expected_updated_at, old_meta=None, target=None):
        """Reject a write whose base version is stale (lost-update protection)."""
        expected = (expected_updated_at or "").strip()
        if not expected:
            return
        if target is None:
            raise ValueError("Entry changed since you read it: no current entry exists. Read it again before writing.")
        meta = old_meta or {}
        actual = str(meta.get("updated_at") or "").strip()
        if not actual:
            _, actual, _, _ = file_timestamps(target, meta)
        if expected != actual:
            raise ValueError(
                "Entry changed since you read it: expected_updated_at="
                f"{expected} but the entry is at {actual}. Read it again, merge, then write."
            )

    @staticmethod
    def _previous_receipt(old_meta, old_body, backup):
        """Describe the version that a write is about to replace."""
        return {
            "updated_at": str(old_meta.get("updated_at") or "").strip(),
            "chars": len(old_body or ""),
            "backup": backup or "",
        }

    @staticmethod
    def _attach_previous(result, previous, new_body):
        """Report the replaced version and warn when a write drops most of it."""
        if not previous:
            return result
        result["previous"] = previous
        old_chars = previous.get("chars") or 0
        new_chars = len(new_body or "")
        if old_chars >= 400 and new_chars < old_chars * 0.6:
            result["content_warning"] = (
                f"This write replaced {old_chars} chars with {new_chars}. If that was not"
                " intended, the previous version is in the backup path above."
            )
        return result

    def _backup_to_trash(self, src_path, slug_hint):
        """Save a safety backup copy into local state trash before overwriting or removing a file."""
        if not src_path.is_file() or src_path.is_symlink() or self.trash_dir.is_symlink():
            raise ValueError("无法安全备份当前条目，请核对文件和历史目录。")
        self.trash_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        origin = next((layer for layer, folder in LAYER_DIRS.items() if src_path.parent.name == folder), "U")
        slug = src_path.stem
        reason = {f"migrated-{slug}": "layer-change", f"archive-{slug}": "archive",
                  f"archive-user-{slug}": "archive"}.get(slug_hint, "update")
        dest = self.trash_dir / f"{stamp}-{origin}-{reason}-{slug}-{secrets.token_hex(8)}.md"
        shutil.copy2(src_path, dest)
        return str(dest)

    def _maybe_auto_commit(self, message):
        """Auto-commit to Git while keeping the primary memory write non-fatal.

        The write API intentionally remains backward compatible: a Git failure is returned as
        status metadata and is surfaced on the write result as ``sync_warning``.  It is also
        recorded separately so a successful memory write cannot hide a failed Git snapshot.
        """
        self.last_sync_status = None
        if not self.sync_config or self.sync_config.get("driver") != "git":
            return None
        if not self.sync_config.get("auto_commit", True):
            return None

        def redacted(value):
            text = str(value or "")
            redact_url = getattr(sync_git, "_redact_remote_urls", None)
            if callable(redact_url):
                text = redact_url(text)
            return text[:320]

        def failure(result, *, error=""):
            if isinstance(result, dict):
                status = dict(result)
            else:
                status = {"committed": False, "reason": "sync_error"}
            status["committed"] = False
            reason = redacted(status.get("reason") or "unknown")
            detail = redacted(error or status.get("error") or "")
            status["reason"] = reason
            if detail:
                status["error"] = detail
            status["warning"] = f"记忆已保存，但 Git 快照未提交（原因：{reason}）。"
            self.last_sync_status = status
            audit_log.record(
                {
                    "source": self.audit_source,
                    "event": "git_auto_commit",
                    "client": self.audit_client or CLIENT_NAME,
                    "tool": "git_auto_commit",
                    "ok": False,
                    "library": self.library_id,
                    "message": redacted(message),
                    "reason": reason,
                    "error": detail,
                },
                home=AUDIT_HOME,
            )
            if self.log_sync_warnings:
                try:
                    print(f"[unified-memory] {status['warning']}", file=sys.stderr)
                except Exception:
                    pass
            return status

        try:
            result = sync_git.auto_commit(self.root, message)
        except Exception as exc:
            return failure(None, error=exc)
        if isinstance(result, dict) and not result.get("committed") and result.get("reason") in {
            "clean",
            "nothing_allowed",
        }:
            self.last_sync_status = result
            return result
        if not isinstance(result, dict) or not result.get("committed"):
            return failure(result)
        self.last_sync_status = result
        return result

    @staticmethod
    def _with_sync_warning(result, sync_status):
        """Attach a non-fatal Git warning without changing successful write payloads."""
        if isinstance(sync_status, dict) and sync_status.get("warning"):
            result["sync_warning"] = sync_status["warning"]
        return result

    def _enqueue_async_sync(self, message):
        """Queue a debounced remote sync after a successful local write.

        Async push is deliberately best-effort: the memory write and local
        ``auto_commit`` result remain authoritative, while the scheduler persists
        any remote failure in ``.state/sync-status.json`` for later inspection.
        The scheduler itself filters read-only, non-Git, and ``auto_push=false``
        libraries, so callers can invoke this uniformly for every write path.
        """
        scheduler = self.async_scheduler
        if scheduler is None:
            return None
        config = self.sync_config or {}
        if (
            self.mode != "rw"
            or str(config.get("driver") or "").casefold() != "git"
            or not bool(config.get("auto_push", False))
        ):
            return None
        try:
            return scheduler.enqueue(
                self.root,
                sync_config=config,
                mode=self.mode,
                reason=message,
            )
        except Exception:
            # Never turn an already successful memory write into an error because
            # a process-local background scheduler is unavailable.
            return None

    def async_sync_status(self):
        """Return the latest background sync status for this library.

        The scheduler keeps an in-memory copy while the MCP process is alive and
        persists the same bounded payload under the library's private ``.state``
        directory.  Reading through the scheduler also makes a status left by a
        previous process visible to the current process.
        """
        scheduler = self.async_scheduler
        if scheduler is not None:
            try:
                return scheduler.status(self.root)
            except Exception:
                pass
        path = self.state_dir / "sync-status.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (FileNotFoundError, OSError, ValueError):
            return {}

    def resolve_safe(self, rel_path):
        """Resolve a relative path and enforce confinement inside self.root."""
        candidate = (self.root / rel_path).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("Path escapes memory root.")
        return candidate

    def parse_index(self):
        """Parse L0-L4 index entries from MEMORY.md."""
        return parse_index_text(self.index_path.read_text(encoding="utf-8"))

    def collect_entries(self, include_archived=False, *, hidden_paths=None):
        """Collect all indexed and user-managed memory entries with metadata and timestamps."""
        # Index and document replacement are separate operations. Never borrow
        # display fields from a different snapshot than the environment binding.
        items = []
        today = date.today()
        current = None

        def visible(meta, rel):
            nonlocal current
            owner = meta.get("environment_id", "")
            if owner == "":
                return True
            if current is None:
                current = environment_scope.current_environment_id()
            if environment_scope.matches(owner, role=self.role, current=current):
                return True
            if hidden_paths is not None:
                hidden_paths.add(rel)
            return False

        for layer, folder in LAYER_DIRS.items():
            if layer not in self.allowed_layers:
                continue
            dir_path = self.root / folder
            for md in self._iter_safe_md_files(dir_path):
                if md.name == "README.md" or sync_git.is_conflict_filename(md.name):
                    continue
                rel = md.relative_to(self.root).as_posix()
                meta, body, offset = load_entry(md, with_offset=True)
                if not visible(meta, rel):
                    continue
                cre_at, upd_at, cre_ep, upd_ep = file_timestamps(md, meta)
                verified_at = (meta.get("verified_at") or "").strip()
                valid_until = (meta.get("valid_until") or "").strip()
                # Only the physical directory decides a record's layer and authority.
                eff_layer = layer
                expired_flag = is_date_expired(valid_until, today)
                stale_flag = (not expired_flag) and is_snapshot_stale(
                    eff_layer,
                    meta,
                    mtime_epoch=upd_ep,
                    today=today,
                )
                items.append(
                    {
                        "library": self.library_id,
                        "library_role": self.role,
                        "library_mode": self.mode,
                        "path": rel,
                        **environment_scope.scope_info(meta.get("environment_id", "")),
                        "source": "index",
                        "layer": eff_layer,
                        "name": meta.get("name", md.stem),
                        "title": meta.get("title") or extract_title(body, md.stem),
                        "description": meta.get("description", ""),
                        "type": meta.get("type", LAYER_DEFAULT_TYPE[layer]),
                        "status": meta.get("status", "active"),
                        "created_at": cre_at,
                        "updated_at": upd_at,
                        **entry_fields.from_meta(meta),
                        "verified_at": verified_at,
                        "valid_until": valid_until,
                        "expired": expired_flag,
                        "stale": stale_flag,
                        "created_epoch": cre_ep,
                        "updated_epoch": upd_ep,
                        "body": body,
                        "body_offset": offset,
                    }
                )

        user_dir = self.root / "user-managed"
        if self.allow_user_managed and user_dir.is_dir():
            for md in self._iter_safe_md_files(user_dir):
                if md.name == "README.md" or sync_git.is_conflict_filename(md.name):
                    continue
                rel = md.relative_to(self.root).as_posix()
                meta, body, offset = load_entry(md, with_offset=True)
                if not visible(meta, rel):
                    continue
                status = meta.get("status", "active")
                if status == "archived" and not include_archived:
                    continue
                layer_val = meta.get("layer", "L2")
                if layer_val not in self.allowed_layers:
                    continue
                cre_at, upd_at, cre_ep, upd_ep = file_timestamps(md, meta)
                verified_at = (meta.get("verified_at") or "").strip()
                valid_until = (meta.get("valid_until") or "").strip()
                expired_flag = is_date_expired(valid_until, today)
                stale_flag = (not expired_flag) and is_snapshot_stale(
                    layer_val,
                    meta,
                    mtime_epoch=upd_ep,
                    today=today,
                )
                items.append(
                    {
                        "library": self.library_id,
                        "library_role": self.role,
                        "library_mode": self.mode,
                        "path": rel,
                        **environment_scope.scope_info(meta.get("environment_id", "")),
                        "source": "user-managed",
                        "layer": layer_val,
                        "name": meta.get("name", md.stem),
                        "title": meta.get("title") or extract_title(body, md.stem),
                        "description": meta.get("description", ""),
                        "type": meta.get("type", "feedback"),
                        "status": status,
                        "created_at": cre_at,
                        "updated_at": upd_at,
                        **entry_fields.from_meta(meta),
                        "verified_at": verified_at,
                        "valid_until": valid_until,
                        "expired": expired_flag,
                        "stale": stale_flag,
                        "created_epoch": cre_ep,
                        "updated_epoch": upd_ep,
                        "body": body,
                        "body_offset": offset,
                    }
                )

        if include_archived:
            return items
        return [item for item in items if item.get("status", "active") != "archived"]

    def inspection_entries(self, include_archived=True):
        """Exclude foreign rows from both sides of lint and upkeep index comparisons."""
        hidden = set()
        entries = self.collect_entries(include_archived=include_archived, hidden_paths=hidden)
        folders = {Path(LAYER_DIRS[k]) for k in self.allowed_layers}
        index = {path: {"layer": meta["layer"]} for path, meta in self.parse_index().items()
                 if meta.get("layer", "") in self.allowed_layers and path not in hidden
                 and Path(path).parent in folders
                 and not sync_git.is_conflict_filename(Path(path).name)}
        return entries, index

    def _visible_index_text(self, text, entries):
        """Keep the policy, then allow only verified, in-scope rows in layer sections."""
        allowed = {item["path"]: item for item in entries if item["source"] == "index"}
        out = []
        in_policy = True
        projected = {}
        layer = ""
        for line in text.splitlines(keepends=True):
            heading = INDEX_LAYER_RE.match(line)
            if heading:
                in_policy = False
                layer = heading[1]
                if layer in self.allowed_layers:
                    out.append(line)
                continue
            if line.startswith("## ") and not line.startswith("## §0"):
                in_policy = False
                layer = ""
            match = INDEX_LINK_RE.match(line)
            if not match:
                if not line.strip() or (in_policy and not line.lstrip().startswith(("- [", "* [", "+ ["))):
                    out.append(line)
                continue
            try:
                url = urlsplit(match[2] or match[3])
                ref = Path(unquote(url.path)).as_posix()
            except ValueError:
                continue
            item = allowed.get(ref)
            if not url.scheme and not url.netloc and item and item["layer"] == layer and ref not in projected:
                out.append(index_line(item["title"], ref, item["description"]) + "\n")
                projected[ref] = layer
        return "".join(out), projected

    def _entry_ref(self, rel_path):
        return rel_path if self.library_id == "personal" else f"{self.library_id}:{rel_path}"

    def _result_metadata(self):
        """Return routing and trust metadata for every entry-facing result."""
        return {
            "library": self.library_id,
            "library_role": self.role,
            "library_mode": self.mode,
            "source_library": self.library_id,
            "provenance": self.role,
            "trust": "personal" if self.role == "personal" else "shared",
            "read_only": self.mode == "ro",
        }

    def _iter_safe_md_files(self, directory):
        """Yield non-symlink Markdown files directly inside a memory layer directory."""
        if directory.is_symlink():
            raise ValueError(f"Symlinked memory directory is not allowed: {directory}")
        if not directory.exists():
            return
        if not directory.is_dir():
            raise ValueError(f"Memory path is not a directory: {directory}")
        for md in sorted(directory.glob("*.md")):
            if md.is_symlink():
                raise ValueError(f"Symlinked memory file is not allowed: {md}")
            resolved = md.resolve(strict=True)
            if not resolved.is_relative_to(self.root):
                raise ValueError(f"Memory file resolves outside the library root: {md}")
            if not resolved.is_file():
                raise ValueError(f"Memory path is not a regular file: {md}")
            yield md

    def _retrieval_entries(self, *, layer="", include_archived=False, include_expired=False):
        """Apply the same visibility rules before ranking, listing or expanding citations."""
        return [
            it for it in self.collect_entries(include_archived=include_archived)
            if (not layer or it["layer"] == layer)
            and (include_archived or layer == "L4" or it["layer"] != "L4")
            and (include_expired or not it["expired"])
        ]

    def search(self, query, layer="", include_archived=False, limit=10, ranker=None, *, include_expired=False):
        """Search entries by query terms, CJK bigrams, and temporal recency cues.

        ``score_fields`` decides literal and fragment matches; a related
        procedure title can supply a weak fallback. ``ranker`` decides result
        order: "legacy" (default, fixed field points), "hybrid" (field points
        plus weighted BM25F), or "bm25f"; overridable with
        UNIFIED_MEMORY_SEARCH_RANKER.
        """
        capped_limit = max(1, min(int(limit), 50))
        ranked, items = self._search_candidates(
            query, layer, include_archived, capped_limit, ranker, include_expired=include_expired,
        )
        selected = _task_results(supplemental_results(ranked), capped_limit, query)
        if items:
            _render_search_snippets(selected, {self.library_id: (self, items)})
            self._attach_see_also(selected, items)
        return selected

    def _search_candidates(self, query, layer="", include_archived=False, limit=10, ranker=None, *,
                           include_expired=False, diversify=True):
        """Return ranked candidates and their visible snapshot for final citations."""
        ranker = search_ranker(ranker)
        q_stripped = query.strip()
        if not q_stripped:
            return self.list_entries(layer=layer, include_archived=include_archived, sort="updated",
                                     limit=limit, include_expired=include_expired), None

        plan = plan_query(q_stripped)
        has_temporal_cue = plan.temporal

        all_items = self._retrieval_entries(
            layer=layer, include_archived=include_archived, include_expired=include_expired,
        )
        if diversify and plan.updated_window:
            all_items = [item for item in all_items if plan.includes_update(item["updated_epoch"])]

        # Pure temporal query (e.g. "刚刚做了什么", "最近工作", "最近进展"): return most recently updated active work
        if plan.pure_temporal:
            all_items.sort(key=lambda it: (bool(it.get("expired")), -it["updated_epoch"], it["layer"], it["path"]))
            return [
                {
                    "score": 7 if it.get("expired") else 10,
                    "match": "recent",
                    **self._result_metadata(),
                    "ref": self._entry_ref(it["path"]),
                    "path": it["path"],
                    "source": it["source"],
                    **environment_scope.entry_scope(it.get("environment_id", "")),
                    "layer": it["layer"],
                    "title": it["title"],
                    "description": it["description"],
                    "status": it["status"],
                    "created_at": it["created_at"],
                    "updated_at": it["updated_at"],
                    "chars": len(it.get("body") or ""),
                    **({"oversized": True} if len(it.get("body") or "") > isolated_reader.effective_threshold() else {}),
                    **({"verified_at": it["verified_at"]} if it.get("verified_at") else {}),
                    **({"valid_until": it["valid_until"]} if it.get("valid_until") else {}),
                    **({"expired": True} if it.get("expired") else {}),
                    **({"stale": True} if it.get("stale") else {}),
                    **_search_snippet(it, None),
                }
                for it in all_items[:limit]
            ], None

        raw_terms = plan.terms
        # Internal similarity checks pass diversify=False and cannot use recall hints.
        task_query = diversify
        terms = RetrievalTerms(self.root, plan) if diversify and layer != "L4" else None
        diversify = diversify and not (layer or include_archived or include_expired or has_temporal_cue)
        now_ep = datetime.now().astimezone().timestamp()

        def fields(item):
            return item["name"], item["title"], item["description"], item["body"]

        scorer = SearchScorer(plan, (fields(item) for item in all_items), ranker, task_query=task_query)
        results = []
        for pos, item in enumerate(all_items):
            score, matched, matched_phrase, legacy_score = scorer.score(
                pos, fields(item), now_ep - item["updated_epoch"],
                bool(item.get("expired")) and item["layer"] != "L4",
            )
            via = ""
            if (terms and (item.get("aliases") or item.get("keywords")) and item["layer"] != "L4"
                    and item.get("status") == "active" and not item.get("expired")):
                via = terms.match(item.get("aliases"), item.get("keywords"), item["title"], item["description"])
            if score == 0 and not via:
                continue
            strength = "fuzzy" if scorer.suggestions_only else match_strength(raw_terms, matched)
            anchor = (
                diversify and strength == "full" and not item.get("stale")
                and item.get("status") == "active"
                and (item["layer"] not in ("L0", "L2")
                     or (self.library_id == "personal" and self.role == "personal"))
                and _layer_anchor(raw_terms, item)
            )
            results.append(
                {
                    "score": score,
                    "match": strength,
                    **({"_via": via, "_term_only": not score} if via else {}),
                    **({"suggestion": True} if scorer.suggestions_only else {}),
                    "_anchor": anchor,
                    **({"matched_phrase": matched_phrase} if matched_phrase else {}),
                    **self._result_metadata(),
                    "ref": self._entry_ref(item["path"]),
                    "path": item["path"],
                    "source": item["source"],
                    **environment_scope.entry_scope(item.get("environment_id", "")),
                    "layer": item["layer"],
                    "title": item["title"],
                    "description": item["description"],
                    "status": item["status"],
                    "created_at": item["created_at"],
                    "updated_at": item["updated_at"],
                    "chars": len(item.get("body") or ""),
                    **({"oversized": True} if len(item.get("body") or "") > isolated_reader.effective_threshold() else {}),
                    **({"verified_at": item["verified_at"]} if item.get("verified_at") else {}),
                    **({"valid_until": item["valid_until"]} if item.get("valid_until") else {}),
                    **({"expired": True} if item.get("expired") else {}),
                    **({"stale": True} if item.get("stale") else {}),
                    "_updated_epoch": item["updated_epoch"],
                    "_legacy_score": legacy_score,
                    "_snippet_source": (pos, matched),
                }
            )

        results.sort(key=lambda r: (-r["score"], -r["_legacy_score"], -r["_updated_epoch"], r["layer"], r["path"]))
        # A full match below a mount's top-k must still veto supplementary terms.
        return (results if terms else results[:limit]), all_items

    def _attach_see_also(self, results, items, limit=SEE_ALSO_LIMIT):
        """Give the top hit the entries it cites that the search did not return.

        HippoRAG (arXiv 2405.14831) and "From RAG to Memory" (2502.14802) find
        that following associations recovers facts a single lookup misses. Our
        associations are the ``methods/xxx.md`` citations agents write, so the
        cheapest one-hop step is to name the top hit's citations.
        """
        if not results or results[0].get("match") == "fuzzy":
            return
        by_path = {it["path"]: it for it in items}
        top = by_path.get(results[0]["path"])
        if not top:
            return
        see_also = [
            {"ref": self._entry_ref(ref), "title": by_path[ref].get("title", "")}
            for ref in cited_paths(top.get("body"), by_path,
                                   {r["path"] for r in results if r["library"] == self.library_id}, limit)
        ]
        if see_also:
            results[0]["see_also"] = see_also

    def list_entries(self, layer="", include_archived=False, sort="updated", limit=0, *, include_expired=False):
        """List entries optionally filtered by layer and sorted by updated/created/layer."""
        collected = self._retrieval_entries(
            layer=layer, include_archived=include_archived, include_expired=include_expired,
        )
        if sort == "created":
            collected.sort(key=lambda it: (-it["created_epoch"], -it["updated_epoch"], it["path"]))
        elif sort == "layer":
            collected.sort(key=lambda it: (it["layer"], -it["updated_epoch"], it["path"]))
        else:
            collected.sort(key=lambda it: (-it["updated_epoch"], it["layer"], it["path"]))
        cap = max(0, int(limit or 0))
        if cap:
            collected = collected[:cap]

        return [
            {
                **self._result_metadata(),
                "ref": self._entry_ref(item["path"]),
                "path": item["path"],
                "source": item["source"],
                **environment_scope.entry_scope(item.get("environment_id", "")),
                "layer": item["layer"],
                "title": item["title"],
                "description": item["description"],
                "status": item["status"],
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
                "chars": len(item.get("body") or ""),
                **({"oversized": True} if len(item.get("body") or "") > isolated_reader.effective_threshold() else {}),
                **{k: item[k] for k in entry_fields.KEYS if item.get(k)},
                **({"verified_at": item["verified_at"]} if item.get("verified_at") else {}),
                **({"valid_until": item["valid_until"]} if item.get("valid_until") else {}),
                **({"expired": True} if item.get("expired") else {}),
                **({"stale": True} if item.get("stale") else {}),
            }
            for item in collected
        ]

    def read_entry(self, rel_path, section="", outline=False, *, full=False, start_line=None, end_line=None):
        """Read a visible Markdown entry, defaulting to a bounded overview for long files."""
        _check_read_options(section, outline, full, start_line, end_line)
        target = self.resolve_safe(rel_path)
        if not target.is_file() or target.suffix.lower() != ".md":
            raise ValueError(f"Not a readable markdown file: {rel_path}")
        rel_posix = target.relative_to(self.root).as_posix()
        top_part = Path(rel_posix).parts[0] if Path(rel_posix).parts else ""
        # Case-insensitive filesystems may return the requested spelling from
        # resolve(). Only canonical paths can pass the index and layer checks.
        if rel_posix != "MEMORY.md" and top_part not in {*LAYER_DIRS.values(), "user-managed", "templates", "skills"}:
            raise ValueError("Use MEMORY.md or a canonical entry or template path.")
        if sync_git.is_conflict_filename(target.name):
            raise ValueError("Resolve the conflict in the manager before reading this entry.")
        if top_part == "user-managed" and not self.allow_user_managed:
            raise ValueError(f"user-managed/ is not enabled for library '{self.library_id}'.")
        folder_to_layer = {folder: lyr for lyr, folder in LAYER_DIRS.items()}
        if top_part in folder_to_layer and folder_to_layer[top_part] not in self.allowed_layers:
            raise ValueError(
                f"Layer {folder_to_layer[top_part]} is not enabled for library '{self.library_id}'."
            )
        text = target.read_text(encoding="utf-8")
        index_entries = []
        if rel_posix == "MEMORY.md":
            index_entries = self.collect_entries()
            text, projected = self._visible_index_text(text, index_entries)
        meta, body = parse_frontmatter(text)
        environment_scope.ensure_local(meta)
        if self.role == "shared" and meta.get("environment_id"):
            raise ValueError("不能在共享库使用环境专属记忆。")
        if top_part == "user-managed" and meta.get("layer", "L2") not in self.allowed_layers:
            raise ValueError("This layer is not enabled for this library.")
        base = {
            **self._result_metadata(),
            "ref": self._entry_ref(rel_posix),
            "path": rel_posix,
            "chars": len(text),
            **entry_fields.preserved(meta),
            **environment_scope.entry_scope(meta.get("environment_id", "")),
        }
        if meta.get("updated_at"):
            # Agents pass this back as expected_updated_at to avoid clobbering a
            # parallel session's edit.
            base["updated_at"] = str(meta["updated_at"]).strip()
        elif top_part in folder_to_layer or top_part == "user-managed":
            base["updated_at"] = file_timestamps(target, meta)[1]
        verified_at = str(meta.get("verified_at") or "").strip()
        valid_until = str(meta.get("valid_until") or "").strip()
        if verified_at:
            base["verified_at"] = verified_at
        if valid_until:
            base["valid_until"] = valid_until
            if is_date_expired(valid_until):
                base["expired"] = True
        eff_layer = meta.get("layer", "L2") if top_part == "user-managed" else folder_to_layer.get(top_part)
        if eff_layer and rel_posix.count("/") == 1 and target.name.casefold() != "readme.md":
            base["layer"] = eff_layer
        if eff_layer == "L4" or meta.get("status") == "archived":
            base["archived"] = True
        if not base.get("expired") and eff_layer == "L3":
            if is_snapshot_stale("L3", meta, mtime_epoch=target.stat().st_mtime):
                base["stale"] = True
        def annotate_expiry(selected=None):
            if rel_posix != "MEMORY.md":
                return
            layer = selected.split()[0] if selected else None
            expired_refs = [self._entry_ref(it["path"]) for it in index_entries
                            if it.get("expired") and it["layer"] != "L4" and it["path"] in projected
                            and (not layer or projected[it["path"]] == layer)]
            if expired_refs:
                base["expired_refs"] = expired_refs
                base["expired_note"] = "These indexed entries have passed valid_until and need re-verification."

        if start_line is not None:
            return {**base, **_line_window(text, start_line, end_line)}
        preamble, sections = split_sections(body)
        wanted = section.strip()
        if wanted:
            if not sections:
                raise ValueError(f"{rel_posix} has no '## ' sections to read.")
            folded = wanted.casefold()
            picked = next((sec for sec in sections if sec["title"].casefold() == folded), None)
            if picked is None:
                picked = next((sec for sec in sections if folded in sec["title"].casefold()), None)
            if picked is None:
                available = ", ".join(sec["title"] for sec in sections[:OUTLINE_MAX_SECTIONS])
                if len(sections) > OUTLINE_MAX_SECTIONS or len(available) > OUTLINE_TITLE_CHARS:
                    available = available[:OUTLINE_TITLE_CHARS] + "… (use outline=true or full=true)"
                raise ValueError(f"Section '{wanted}' not found in {rel_posix}. Available: {available}")
            annotate_expiry(picked["title"])
            title_line = preamble if preamble not in picked["text"] else ""
            parts = [part for part in (title_line, picked["text"]) if part]
            return {
                **base,
                "section": picked["title"],
                "partial": True,
                "content": "\n\n".join(parts) + "\n",
            }
        if outline or (not full and len(text) > DEFAULT_READ_MAX_CHARS):
            heading = (preamble or f"# {rel_posix}") + "\n"
            result = _bounded_outline(text, body, heading, sections)
            result["total_lines"] = len(text.splitlines())
            if not outline:
                # Prefer the author's summary. For a document without one, show
                # a bounded excerpt even when its only preamble is the title.
                summary = meta.get("description", "").strip()
                if summary:
                    result["summary"] = summary[:OUTLINE_PREVIEW_CHARS]
                elif sections:
                    result["content"] = body[:OUTLINE_PREVIEW_CHARS]
                result["notice"] = "Long entry. " + result["notice"]
            return {**base, **result}
        annotate_expiry()
        result = {**base, "partial": False, "content": text}
        if len(sections) >= 2 and len(text) >= OUTLINE_MIN_CHARS:
            result["sections"] = section_outline(sections)
        links, backlinks = self.entry_links(rel_posix, body, include_history=False)
        if links:
            result["links"] = links
        if backlinks:
            result["backlinks"] = backlinks
        return result

    def read_entries(self, rel_paths, section="", outline=False, *, full=False, start_line=None, end_line=None):
        """Read up to MAX_BATCH_READ Markdown entries in a single call."""
        return _read_batch(self.read_entry, rel_paths, section=section, outline=outline,
                           full=full, start_line=start_line, end_line=end_line)

    def entry_links(self, rel_posix, body, limit=MAX_ENTRY_LINKS, *, include_history=True):
        """Entries this one cites, and entries that cite it.

        The manager browses the complete graph. Automatic read suggestions
        follow the default search policy without modifying the requested file.
        The index lists every entry, so links from MEMORY.md say nothing.
        """
        if rel_posix == self.index_path.name:
            return [], []
        wanted = {}
        for folder, stem in ENTRY_LINK_RE.findall(body):
            ref = f"{folder}/{stem}.md"
            if ref != rel_posix:
                wanted.setdefault(ref, True)
        entries = {}
        backlinks = []
        for item in self._retrieval_entries(include_archived=include_history, include_expired=include_history):
            entries[item["path"]] = item
            if item["path"] == rel_posix:
                continue
            if rel_posix in (item.get("body") or ""):
                backlinks.append({"ref": self._entry_ref(item["path"]), "title": item.get("title", "")})
        links = [
            {"ref": self._entry_ref(ref), "title": entries[ref].get("title", "")}
            for ref in wanted
            if ref in entries
        ]
        return links[:limit], backlinks[:limit]

    def _entry_path(self, rel, *, user_managed=False):
        """Validate the logical namespace and disallow writes through aliases."""
        parts = Path(rel).parts
        if len(parts) != 2 or rel != "/".join(parts):
            raise ValueError("Invalid entry path.")
        folder, filename = parts
        if user_managed:
            allowed = folder == "user-managed" and self.allow_user_managed
        else:
            allowed = any(folder == LAYER_DIRS[layer] for layer in self.allowed_layers)
        if not allowed:
            raise ValueError(f"This layer or entry type is not allowed in library '{self.library_id}'.")
        if not filename.endswith(".md") or not valid_entry_name(filename[:-3]):
            raise ValueError("Invalid entry name or conflict copy.")
        path = self.root / rel
        if path.is_symlink() or path.parent.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Cannot write linked or non-regular memory entries.")
        return path

    def _check_owner(self, meta, *, user_managed=False):
        environment_scope.ensure_local(meta)
        if self.role == "shared" and meta.get("environment_id"):
            raise ValueError("共享库不允许使用环境专属记忆，请另存到个人库。")
        if user_managed and (not self.allow_user_managed or meta.get("layer", "L2") not in self.allowed_layers):
            raise ValueError("This user-managed layer is not enabled for this library.")

    def _write_scope(self, scope, previous, *, version_checked=False,
                     partial=False, reviewed_form=False, expected_owner=None):
        """Decide scope only after inspecting the actual source under the library lock."""
        owner = environment_scope.resolve_scope(scope, previous, role=self.role)
        if previous is not None:
            old = previous.get("environment_id", "")
            if expected_owner is not None and old != expected_owner:
                raise ValueError("条目范围已变化，请重新核对再整理。")
            if old != owner:
                if partial:
                    raise ValueError("更改范围需要整篇提交，不能使用 append 或 section。")
                if not (version_checked or reviewed_form):
                    raise ValueError("更改范围需要 expected_updated_at 或经过版本校验的表单。")
            elif not old and scope != "global" and not reviewed_form:
                raise ValueError("修改通用记忆须明确指定 scope='global'。本环境的内容请另存为不同名称。")
        return owner

    def upsert_entry(self, layer, name, title="", description="", body="", topic_type="", user_managed=False,
                     expected_updated_at="", mode="replace", section="", verified_at=None, valid_until=None,
                     require_l0_approval=False, client_name="", _approved_proposal=None, _in_batch=False,
                     scope=None, _expected_owner=None, _restored_status=None, _restored_fields=None,
                     aliases=None, keywords=None, _writer="", _before_mutation=None):
        """Create or update a memory entry under lock, backing up previous versions to trash.

        ``expected_updated_at`` turns the write into a compare-and-set: if the entry
        changed since the agent read it, the write is rejected instead of silently
        dropping the other session's edit. ``mode="append"`` appends ``body`` to an
        existing entry without needing to read and re-emit the entire document. Passing
        ``section`` targets a single ``## `` section (replace or append, or create if
        absent) without rewriting the rest of the document.
        """
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if layer not in LAYER_DIRS:
            raise ValueError(f"Invalid layer: {layer}. Expected L0-L4.")
        if layer not in self.allowed_layers:
            allowed_str = ", ".join(sorted(self.allowed_layers))
            raise ValueError(f"Layer {layer} is not allowed in library '{self.library_id}' (allowed: {allowed_str}).")
        if user_managed and not self.allow_user_managed:
            raise ValueError(f"Library '{self.library_id}' does not allow user-managed entries.")
        if not valid_entry_name(name):
            raise ValueError("name must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$ and not be 'readme'.")
        mode = (mode or "replace").strip().lower()
        if mode not in {"replace", "append"}:
            raise ValueError("mode must be 'replace' or 'append'.")
        section = (section or "").strip()
        if "\n" in section:
            raise ValueError("section must be a single heading title.")
        title = (title or "").strip()
        description = (description or "").strip()
        body = (body or "").strip() if user_managed else strip_generated_header(body or "")
        if len(title.splitlines()) > 1:
            raise ValueError("title must be a single non-empty line.")
        if len(description.splitlines()) > 1:
            raise ValueError("description must be a single line.")
        if not body:
            raise ValueError("body must not be empty.")
        secret_guard.ensure_no_secrets(title, description, body)
        norm_verified = None if verified_at is None else normalize_iso_date(verified_at, "verified_at")
        norm_valid_until = None if valid_until is None else normalize_iso_date(valid_until, "valid_until")

        resolved_type = topic_type or LAYER_DEFAULT_TYPE[layer]
        allowed_types = ALLOWED_LAYER_TYPES[layer] if user_managed else VALID_TOPIC_TYPES
        if resolved_type not in allowed_types:
            raise ValueError(f"type '{resolved_type}' is invalid for {layer}.")

        related = []
        if not user_managed and not (self.root / LAYER_DIRS[layer] / f"{name}.md").is_file():
            if title or description:
                related = self._similar_entries(f"{title} {description}", name)

        writer = _writer or (entry_fields.mcp_author(client_name) if client_name or require_l0_approval else "cli")
        approval = self._consume_l0_proposal(_approved_proposal) if _approved_proposal else nullcontext()
        with (nullcontext() if _in_batch else self.write_lock()), approval:
            if _before_mutation is not None:
                _before_mutation()
            ts_now = now_iso()
            current_rel, current_layer, _ = self._current_entry_path(name, user_managed=user_managed)
            if require_l0_approval and layer == "L0" and (user_managed or self.role == "shared"):
                raise ValueError("手记或共享库 L0 变更无法通过此审核队列提交，请人工处理。")
            if require_l0_approval and current_layer == "L0" and layer != "L0":
                raise ValueError("不能通过移层绕过 L0 审核，请人工处理。")
            if user_managed:
                target = self._entry_path(f"user-managed/{name}.md", user_managed=True)
                status = "active"
                cre_at = ts_now
                previous = None
                effective_title = title
                effective_desc = description
                merged_body = body
                resolved_section = ""
                section_action = ""
                old_verified = ""
                old_valid_until = ""
                old_meta = None
                old_body = ""
                if target.is_file():
                    old_text = target.read_text(encoding="utf-8")
                    old_meta, old_body = parse_frontmatter(old_text)
                    self._check_owner(old_meta, user_managed=True)
                    if require_l0_approval and old_meta.get("layer") == "L0":
                        raise ValueError("不能通过手记修改 L0，请人工处理。")
                    self._check_expected_updated(expected_updated_at, old_meta, target)
                    base_updated_at = file_timestamps(target, old_meta)[1]
                    ts_now = now_iso(base_updated_at)
                    status = old_meta.get("status", "active")
                    cre_at = old_meta.get("created_at") or old_meta.get("updated_at") or ts_now
                    old_verified = (old_meta.get("verified_at") or "").strip()
                    old_valid_until = (old_meta.get("valid_until") or "").strip()
                    if not topic_type and old_meta.get("type") in ALLOWED_LAYER_TYPES[layer]:
                        resolved_type = old_meta["type"]
                    effective_title = title or old_meta.get("title") or extract_title(old_body, name)
                    effective_desc = description or old_meta.get("description", "")
                    if section:
                        merged_body, resolved_section, section_action = patch_markdown_section(
                            old_body, section, body, mode=mode
                        )
                    elif mode == "append" and old_body.strip():
                        merged_body = f"{old_body.strip()}\n\n{body}"
                else:
                    self._check_expected_updated(expected_updated_at)
                    if section:
                        merged_body, resolved_section, section_action = patch_markdown_section(
                            "", section, body, mode=mode
                        )
                if not effective_title:
                    raise ValueError("title must be a single non-empty line.")
                eff_verified = old_verified if norm_verified is None else norm_verified
                eff_valid_until = old_valid_until if norm_valid_until is None else norm_valid_until
                if eff_verified and eff_valid_until and eff_valid_until < eff_verified:
                    raise ValueError("valid_until must not be earlier than verified_at.")
                environment_id = self._write_scope(
                    scope, old_meta,
                    version_checked=bool((expected_updated_at or "").strip()), partial=bool(section or mode == "append"),
                    expected_owner=_expected_owner,
                )
                if _restored_status is not None:
                    status = _restored_status
                if (old_meta is None or old_meta.get("environment_id", "") != environment_id
                        or old_meta.get("layer", "L2") != layer or old_meta.get("status", "active") != status):
                    sync_git.ensure_no_pending_conflict(self.root, f"user-managed/{name}.md")
                extras, eff_verified, changed = entry_fields.prepare(
                    self.root, old_meta, old_body, effective_title, effective_desc, merged_body,
                    eff_verified, eff_valid_until, environment_id, writer=writer, aliases=aliases,
                    keywords=keywords, restored=_restored_fields, moved=bool(old_meta and old_meta.get("layer") != layer),
                )
                if old_meta is not None:
                    backup = self._backup_to_trash(target, f"user-{name}")
                    previous = self._previous_receipt(old_meta, old_body, backup)
                    previous["updated_at"] = base_updated_at
                content = format_user_markdown(
                    name,
                    effective_title,
                    effective_desc,
                    resolved_type,
                    layer,
                    status,
                    cre_at,
                    ts_now,
                    merged_body,
                    extras=extras,
                    verified_at=eff_verified,
                    valid_until=eff_valid_until,
                    environment_id=environment_id,
                )
                atomic_write(target, content)
                rel_out = target.relative_to(self.root).as_posix()
                sync_status = None
                if not _in_batch:
                    message = f"memory({self.library_id}): upsert {rel_out}"
                    sync_status = self._maybe_auto_commit(message)
                    self._enqueue_async_sync(message)
                res = {
                    **self._result_metadata(),
                    **environment_scope.scope_info(environment_id),
                    "ref": self._entry_ref(rel_out),
                    "path": rel_out,
                    "indexed": False,
                    "mode": mode,
                    "created_at": cre_at,
                    "updated_at": ts_now,
                }
                if resolved_section:
                    res["section"] = resolved_section
                    res["section_action"] = section_action
                if eff_verified:
                    res["verified_at"] = eff_verified
                if eff_valid_until:
                    res["valid_until"] = eff_valid_until
                    if is_date_expired(eff_valid_until):
                        res["expired"] = True
                res["content_digest"] = entry_fields.content_digest(effective_title, effective_desc, merged_body, extras)
                res["content_changed"] = changed
                self._attach_previous(res, previous, merged_body)
                return self._with_sync_warning(res, sync_status)

            folder = LAYER_DIRS[layer]
            rel_path = f"{folder}/{name}.md"
            target = self._entry_path(rel_path)

            # A move replaces the live entry in its source layer, not the
            # (usually absent) destination. Find and validate it under lock.
            current = self.root / current_rel if current_rel else None
            migrated_from = [current_rel] if current and current != target else []
            if _approved_proposal and _approved_proposal.get("base_path") != current_rel:
                raise ValueError("该 L0 提案提交后原条目位置或存在状态已变化，请重新核对。")
            previous = None
            preserved_created = None
            existing_meta = {}
            existing_body = ""
            base_updated_at = ""
            stage_only = bool(require_l0_approval and layer == "L0")
            if current:
                existing_meta, existing_body = parse_frontmatter(current.read_text(encoding="utf-8"))
                self._check_owner(existing_meta)
                self._check_expected_updated(expected_updated_at, existing_meta, current)
                if _approved_proposal and (
                    _approved_proposal.get("source_environment_id") != existing_meta.get("environment_id", "")
                    or _approved_proposal.get("base_digest") != l0_guard.file_digest(current)
                ):
                    raise ValueError("该 L0 提案提交后原条目内容或范围已变化，请重新核对。")
                preserved_created, base_updated_at, _, _ = file_timestamps(current, existing_meta)
                previous = self._previous_receipt(existing_meta, existing_body, "")
                previous["updated_at"] = base_updated_at
                ts_now = now_iso(base_updated_at)
            else:
                self._check_expected_updated(expected_updated_at)
            if _approved_proposal:
                l0_guard.check_proposal_index(self.root, _approved_proposal)
            cre_at = preserved_created or ts_now

            existing_title = existing_meta.get("title") or (extract_title(existing_body, name) if previous else "")
            effective_title = title or existing_title
            if not effective_title:
                raise ValueError("title must be a single non-empty line.")
            effective_desc = description or existing_meta.get("description", "") or effective_title
            if mode == "append" and current == target and not topic_type:
                if existing_meta.get("type") in VALID_TOPIC_TYPES:
                    resolved_type = existing_meta["type"]
            old_verified = (existing_meta.get("verified_at") or "").strip()
            old_valid_until = (existing_meta.get("valid_until") or "").strip()
            eff_verified = old_verified if norm_verified is None else norm_verified
            eff_valid_until = old_valid_until if norm_valid_until is None else norm_valid_until
            if eff_verified and eff_valid_until and eff_valid_until < eff_verified:
                raise ValueError("valid_until must not be earlier than verified_at.")

            resolved_section = ""
            section_action = ""
            if section:
                if existing_body.strip():
                    base_body = existing_body.strip()
                    if base_body.startswith("# "):
                        if title:
                            _, _, rest = base_body.partition("\n")
                            base_body = f"# {effective_title}\n{rest}" if rest else f"# {effective_title}"
                    else:
                        base_body = f"# {effective_title}\n\n{base_body}"
                else:
                    base_body = f"# {effective_title}"
                formatted_body, resolved_section, section_action = patch_markdown_section(
                    base_body, section, body, mode=mode
                )
            elif mode == "append" and existing_body.strip():
                base_body = existing_body.strip()
                if base_body.startswith("# "):
                    if title:
                        _, _, rest = base_body.partition("\n")
                        base_body = f"# {effective_title}\n{rest}" if rest else f"# {effective_title}"
                else:
                    base_body = f"# {effective_title}\n\n{base_body}"
                formatted_body = f"{base_body}\n\n{body}"
            else:
                formatted_body = body if body.lstrip().startswith("# ") else f"# {effective_title}\n\n{body}"

            environment_id = self._write_scope(
                scope, existing_meta if current else None,
                version_checked=bool((expected_updated_at or "").strip()), partial=bool(section or mode == "append"),
                expected_owner=_expected_owner,
            )
            related = [item for item in related if item.get("environment_id", "") == environment_id]
            if _approved_proposal and migrated_from:
                sync_git.ensure_no_pending_conflict(self.root, rel_path)
            if _approved_proposal or not current or migrated_from or existing_meta.get("environment_id", "") != environment_id:
                sync_git.ensure_no_pending_conflict(self.root, current_rel or rel_path)
            extras, eff_verified, changed = entry_fields.prepare(
                self.root, existing_meta, existing_body, effective_title, effective_desc, formatted_body,
                eff_verified, eff_valid_until, environment_id, writer=writer, aliases=aliases,
                keywords=keywords, restored=_restored_fields, moved=bool(migrated_from),
            )
            if stage_only:
                action = "update" if current else "create"
                proposal = l0_guard.stage_proposal(
                    self.root,
                    name=name,
                    title=effective_title,
                    description=effective_desc,
                    body=formatted_body,
                    topic_type=resolved_type,
                    action=action,
                    client=entry_fields.AUTHORS[entry_fields.mcp_author(client_name or self.audit_client or CLIENT_NAME)],
                    mode=mode,
                    section=resolved_section or section,
                    base_updated_at=base_updated_at,
                    base_path=current_rel,
                    base_digest=l0_guard.file_digest(current) if current else "",
                    verified_at=eff_verified,
                    valid_until=eff_valid_until,
                    migrated_from=migrated_from,
                    environment_id=environment_id,
                    source_environment_id=existing_meta.get("environment_id", ""),
                    extras=extras,
                )
                res = {
                    **self._result_metadata(),
                    **environment_scope.scope_info(proposal.get("environment_id", "")),
                    "ref": self._entry_ref(rel_path),
                    "path": rel_path,
                    "indexed": False,
                    "status": "pending_approval",
                    "pending_approval": True,
                    "proposal_id": proposal["id"],
                    "action": action,
                    "mode": mode,
                    "updated_at": proposal["updated_at"],
                    "notice": (
                        "L0 constraint writes require human confirmation before taking effect. "
                        f"Proposal {proposal['id']} has been staged; ask the user to review and approve it "
                        f"in Unified Memory or run `umem l0 approve {proposal['id']}`."
                    ),
                }
                if resolved_section:
                    res["section"] = resolved_section
                    res["section_action"] = section_action
                if related and previous is None:
                    res["related"] = related
                return res

            # Check every source before taking any backups: an unrelated
            # environment's file must never be copied into local history.
            if current:
                previous["backup"] = self._backup_to_trash(current, name if current == target else f"migrated-{name}")
            content = format_topic_markdown(
                name,
                effective_desc,
                resolved_type,
                cre_at,
                ts_now,
                formatted_body,
                title=effective_title,
                extras=extras,
                verified_at=eff_verified,
                valid_until=eff_valid_until,
                environment_id=environment_id,
            )
            self._write_topic_and_index(
                target,
                rel_path,
                layer,
                effective_title,
                effective_desc,
                content,
                move_from=current_rel if migrated_from else "",
            )

            message = f"memory({self.library_id}): upsert {rel_path}"
            sync_status = None
            if not _in_batch:
                sync_status = self._maybe_auto_commit(message)
                self._enqueue_async_sync(message)
            res = {
                **self._result_metadata(),
                **environment_scope.scope_info(environment_id),
                "ref": self._entry_ref(rel_path),
                "path": rel_path,
                "indexed": True,
                "mode": mode,
                "created_at": cre_at,
                "updated_at": ts_now,
            }
            if resolved_section:
                res["section"] = resolved_section
                res["section_action"] = section_action
            if eff_verified:
                res["verified_at"] = eff_verified
            if eff_valid_until:
                res["valid_until"] = eff_valid_until
                if is_date_expired(eff_valid_until):
                    res["expired"] = True
            if migrated_from:
                res["migrated_from"] = migrated_from
            if related and previous is None and not migrated_from:
                res["related"] = related
                res["notice"] = (
                    "New entry created. The entries in 'related' look close to it: if one"
                    " covers the same topic, fold this content into that entry and archive"
                    " the duplicate, so the library keeps one current conclusion per topic."
                )
            res["content_digest"] = entry_fields.content_digest(effective_title, effective_desc, formatted_body, extras)
            res["content_changed"] = changed
            self._attach_previous(res, previous, formatted_body)
            return self._with_sync_warning(res, sync_status)

    def _write_topic_and_index(self, target, rel_path, layer, title, idx_desc, content, *, move_from=""):
        """Keep the original file until both writes succeed. A failed removal rolls them back."""
        source = self._entry_path(move_from) if move_from else None
        if source == target:
            raise ValueError("迁层的源文件与目标相同。")
        prev_target_bytes = target.read_bytes() if target.is_file() else None
        prev_index_bytes = self.index_path.read_bytes()
        atomic_write(target, content)
        try:
            if source is not None:
                self._remove_index_line(move_from)
            self._upsert_index_line(layer, title, rel_path, idx_desc)
            if source is not None:
                source.unlink(missing_ok=True)
        except Exception:
            try:
                if prev_target_bytes is None:
                    target.unlink(missing_ok=True)
                else:
                    atomic_write(target, prev_target_bytes)
            finally:
                if not self.index_path.is_file() or self.index_path.read_bytes() != prev_index_bytes:
                    atomic_write(self.index_path, prev_index_bytes)
            raise

    def list_l0_proposals(self):
        if self.role == "shared" or "L0" not in self.allowed_layers:
            return []
        return [item for item in l0_guard.list_proposals(self.root) if self._proposal_source_allowed(item)]

    def _proposal_source_allowed(self, item):
        source = item.get("base_path")
        return not source or any(source == f"{LAYER_DIRS[layer]}/{item['name']}.md"
                                 for layer in self.allowed_layers)

    @contextmanager
    def _consume_l0_proposal(self, proposal):
        """Validate and remove only this revision, with the library lock held."""
        with l0_guard.queue_lock(self.root) as directory:
            pending = l0_guard.read_proposal(self.root, proposal["id"])
            if pending.get("revision") != proposal.get("revision"):
                raise ValueError("该 L0 提案内容已更新，请刷新后重新核对。")
            yield
            (directory / f"{l0_guard.proposal_id_for_name(pending['name'])}.json").unlink(missing_ok=True)

    def approve_l0_proposal(self, proposal_id, revision="", *, title=None, description=None, body=None):
        """Approve one staged L0 constraint proposal and write it into constraints/."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if self.role == "shared" or "L0" not in self.allowed_layers:
            raise ValueError(f"Layer L0 is not allowed in library '{self.library_id}'.")
        proposal = l0_guard.read_proposal(self.root, proposal_id)
        if not self._proposal_source_allowed(proposal):
            raise ValueError("This proposal's source layer is not enabled in this library.")
        if revision and revision != proposal.get("revision"):
            raise ValueError("该 L0 提案内容已更新，请刷新后重新核对。")
        if proposal.get("action") == "update" and not proposal.get("base_updated_at"):
            raise ValueError("该 L0 提案缺少原条目版本，请重新提交后复核。")
        revised = any(value is not None and str(value).strip() != proposal[key].strip()
                      for key, value in (("title", title), ("description", description), ("body", body)))
        source = entry_fields.mcp_author(proposal.get("client"))
        res = self.upsert_entry(
            layer="L0",
            aliases=proposal.get("aliases"), keywords=proposal.get("keywords"),
            _writer="user" if revised else source,
            name=proposal["name"],
            title=proposal["title"] if title is None else str(title).strip(),
            description=proposal["description"] if description is None else str(description).strip(),
            body=proposal["body"] if body is None else str(body).strip(),
            topic_type=proposal.get("topic_type") or "feedback",
            mode="replace",
            # Staging resolved omitted dates against the reviewed source.
            # An explicit empty string here clears the old date.
            verified_at=proposal.get("verified_at"),
            valid_until=proposal.get("valid_until"),
            expected_updated_at=proposal.get("base_updated_at") or "",
            _approved_proposal=proposal,
            scope="local" if proposal.get("environment_id") else "global",
        )
        res["approved_proposal"] = proposal["id"]
        audit_log.record({"source": "manager", "tool": "approve_l0", "ok": True, "ref": res["ref"],
                          "proposal_id": proposal["id"], "proposer": source, "revised": revised,
                          "library": self.library_id, "content_digest": res["content_digest"]})
        return res

    def reject_l0_proposal(self, proposal_id, revision=''):
        """Discard one staged L0 constraint proposal without modifying the library."""
        if self.mode == "ro" or self.role == "shared" or "L0" not in self.allowed_layers:
            raise ValueError("This library does not allow L0 review.")
        with self.write_lock():
            removed = l0_guard.read_proposal(self.root, proposal_id)
            if not self._proposal_source_allowed(removed):
                raise ValueError("This proposal's source layer is not enabled in this library.")
            if revision and revision != removed.get("revision"):
                raise ValueError("该 L0 提案内容已更新，请刷新后重新核对。")
            with self._consume_l0_proposal(removed):
                pass
        return {
            **self._result_metadata(),
            **environment_scope.scope_info(removed.get("environment_id", "")),
            "rejected_proposal": removed["id"],
            "name": removed["name"],
            "target_path": removed.get("target_path") or f"constraints/{removed['name']}.md",
        }

    def _writable_metadata(self, path):
        """Read the persisted owner under the write lock, independently of form fields."""
        meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
        self._check_owner(meta, user_managed=path.parent.name == "user-managed")
        entry_fields.preserved(meta)
        return meta

    def _record_verification(self, path, title, description, body, extras, environment_id, valid_until, layer):
        digest = entry_fields.content_digest(title, description, body, extras)
        audit_log.record({
            "source": "manager", "tool": "verify", "ok": True, "ref": self._entry_ref(path),
            "environment_id": environment_scope.current_environment_id(), "library": self.library_id,
            "verified_digest": entry_fields.verification_digest(digest, environment_id, valid_until, layer),
        })

    def save_topic_entry(
        self,
        *,
        layer,
        title,
        description,
        body,
        slug="",
        orig_rel="",
        entry_type="",
        frontmatter_name="",
        file_description=None,
        created_at="",
        previous_updated_at="",
        verified_at="",
        valid_until="",
        before_write=None,
        after_write=None,
        scope=None,
        aliases=None,
        keywords=None,
        _writer="user",
        _shared_fields=None,
        _verified=False,
    ):
        """Create or update an indexed topic via the shared write, backup, index, and sync kernel.

        Used by the Web/Desktop manager so UI edits share the exact same atomic
        write, trash version backup, MEMORY.md update, rollback, auto-commit,
        and async Git push path as MCP writes.
        """
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if layer not in LAYER_DIRS or layer not in self.allowed_layers:
            raise ValueError(f"Layer {layer} is not allowed in library '{self.library_id}'.")
        with self.write_lock():
            if before_write is not None:
                overrides = before_write()
                if isinstance(overrides, dict):
                    orig_rel = overrides.get("orig_rel", orig_rel)
                    slug = overrides.get("slug", slug)
                    entry_type = overrides.get("entry_type", entry_type)
                    frontmatter_name = overrides.get("frontmatter_name", frontmatter_name)
                    file_description = overrides.get("file_description", file_description)
                    created_at = overrides.get("created_at", created_at)
                    previous_updated_at = overrides.get("previous_updated_at", previous_updated_at)
                    verified_at = overrides.get("verified_at", verified_at)
                    valid_until = overrides.get("valid_until", valid_until)
            if not NAME_RE.fullmatch(slug or "") or (slug or "").lower() == "readme":
                raise ValueError("Invalid entry name.")
            new_folder = LAYER_DIRS[layer]
            new_rel = f"{new_folder}/{slug}.md"
            new_file = self._entry_path(new_rel)
            current_rel, _, _ = self._current_entry_path(slug, user_managed=False)
            existing_meta = None
            if current_rel:
                orig_file = self._entry_path(current_rel)
                existing_meta = self._writable_metadata(orig_file)
            if current_rel != orig_rel:
                raise ValueError("条目已移动或存在同名文件，请刷新后核对，或使用不同名称。")
            environment_id = self._write_scope(
                scope, existing_meta, reviewed_form=before_write is not None,
            )
            if (not orig_rel or orig_rel != new_rel
                    or existing_meta.get("environment_id", "") != environment_id):
                sync_git.ensure_no_pending_conflict(self.root, orig_rel or new_rel)
            idx_desc = description.strip() or title
            fm_desc = idx_desc if file_description is None else file_description
            extras, verified_at, changed = entry_fields.prepare(
                self.root, existing_meta, load_entry(orig_file)[1] if orig_rel else "", title, fm_desc, body,
                verified_at, valid_until, environment_id, writer=_writer, aliases=aliases, keywords=keywords,
                shared=_shared_fields, moved=bool(orig_rel and new_rel != orig_rel),
            )
            if orig_rel:
                backup_hint = slug if new_rel == orig_rel else f"migrated-{slug}"
                self._backup_to_trash(orig_file, backup_hint)
                ts_now = now_iso(previous_updated_at or file_timestamps(orig_file, existing_meta)[1])
                cre_at = created_at or ts_now
                action = "update"
            else:
                ts_now = now_iso()
                cre_at = ts_now
                action = "create"

            fm_name = frontmatter_name or slug
            fm_type = entry_type if entry_type in VALID_TOPIC_TYPES else LAYER_DEFAULT_TYPE[layer]
            content = format_topic_markdown(
                fm_name,
                fm_desc,
                fm_type,
                cre_at,
                ts_now,
                body,
                title=title,
                extras=extras,
                verified_at=verified_at,
                valid_until=valid_until,
                environment_id=environment_id,
            )
            self._write_topic_and_index(new_file, new_rel, layer, title, idx_desc, content,
                                        move_from=orig_rel if new_rel != orig_rel else "")
            if (verified_at and _shared_fields is None and _writer == "user"
                    and (_verified or verified_at != (existing_meta or {}).get("verified_at"))):
                self._record_verification(new_rel, title, fm_desc, body, extras, environment_id, valid_until, layer)
            if after_write is not None:
                # Capture the approved bytes before another writer can change them.
                after_write(new_rel, content)
            message = f"memory({self.library_id}): {action} {new_rel}"
            self._maybe_auto_commit(message)
            self._enqueue_async_sync(message)
            return new_rel

    def save_user_entry(
        self,
        *,
        name,
        title,
        description,
        body,
        layer="L2",
        entry_type="",
        status="active",
        created_at="",
        verified_at="",
        valid_until="",
        exclusive_create=False,
        before_write=None,
        scope=None,
        aliases=None,
        keywords=None,
        _verified=False,
    ):
        """Create or update a user-managed entry through the unified locked write path."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if not self.allow_user_managed:
            raise ValueError(f"Library '{self.library_id}' does not allow user-managed entries.")
        if layer not in LAYER_DIRS or layer not in self.allowed_layers:
            raise ValueError(f"Layer {layer} is not allowed in library '{self.library_id}'.")
        if not valid_entry_name(name):
            raise ValueError("Invalid entry name.")
        with self.write_lock():
            target = self._entry_path(f"user-managed/{name}.md", user_managed=True)
            self._current_entry_path(name, user_managed=True)
            prev_updated = ""
            if before_write is not None:
                overrides = before_write()
                if isinstance(overrides, dict):
                    prev_updated = overrides.get("previous_updated_at", prev_updated)
                    created_at = overrides.get("created_at", created_at)
            existing_meta = self._writable_metadata(target) if target.is_file() else None
            environment_id = self._write_scope(
                scope, existing_meta,
                reviewed_form=before_write is not None and not exclusive_create,
            )
            if (existing_meta is None or existing_meta.get("environment_id", "") != environment_id
                    or existing_meta.get("layer", "L2") != layer or existing_meta.get("status", "active") != status):
                sync_git.ensure_no_pending_conflict(self.root, f"user-managed/{name}.md")
            extras, verified_at, changed = entry_fields.prepare(
                self.root, existing_meta, load_entry(target)[1] if existing_meta else "", title, description, body,
                verified_at, valid_until, environment_id, writer="user", aliases=aliases, keywords=keywords,
                moved=bool(existing_meta and existing_meta.get("layer") != layer),
            )
            if not exclusive_create and existing_meta is not None:
                self._backup_to_trash(target, f"user-{name}")
                prev_updated = prev_updated or file_timestamps(target, existing_meta)[1]
            ts_now = now_iso(prev_updated)
            cre_at = created_at or ts_now
            allowed = ALLOWED_LAYER_TYPES.get(layer, {"feedback"})
            resolved_type = entry_type if entry_type in allowed else LAYER_DEFAULT_TYPE[layer]
            content = format_user_markdown(
                name,
                title,
                description,
                resolved_type,
                layer,
                status,
                cre_at,
                ts_now,
                body,
                extras=extras,
                verified_at=verified_at,
                valid_until=valid_until,
                environment_id=environment_id,
            )
            if exclusive_create:
                atomic_create(target, content)
            else:
                atomic_write(target, content)
            if (verified_at and status == "active"
                    and (_verified or verified_at != (existing_meta or {}).get("verified_at"))):
                self._record_verification(f"user-managed/{name}.md", title, description, body, extras,
                                          environment_id, valid_until, layer)
        message = f"memory({self.library_id}): save user-managed/{name}.md"
        self._maybe_auto_commit(message)
        self._enqueue_async_sync(message)
        return f"user-managed/{name}.md"

    def delete_entry(self, rel_path="", *, user_managed=False, slug_hint="", before_delete=None):
        """Delete an indexed topic or user-managed entry after backing it up to trash."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if user_managed and not self.allow_user_managed:
            raise ValueError(f"Library '{self.library_id}' does not allow user-managed entries.")
        with self.write_lock():
            if before_delete is not None:
                overrides = before_delete()
                if isinstance(overrides, dict):
                    rel_path = overrides.get("rel_path", rel_path)
                    slug_hint = overrides.get("slug_hint", slug_hint)
            target = self._entry_path(rel_path, user_managed=user_managed)
            self._writable_metadata(target)
            sync_git.ensure_no_pending_conflict(self.root, rel_path)
            self._backup_to_trash(target, slug_hint or target.stem)
            target.unlink()
            if not user_managed:
                self._remove_index_line(rel_path)
        message = f"memory({self.library_id}): delete {rel_path}"
        self._maybe_auto_commit(message)
        self._enqueue_async_sync(message)
        return rel_path

    def save_library_description(self, text, expected_description):
        """Treat a library's Git-visible scope like other managed library edits."""
        if self.mode != "rw":
            raise ValueError("记忆库为只读挂载，不能执行此操作。")
        text = normalize_description(text)
        with self.write_lock():
            current = read_library_description(self.root)
            if current != expected_description:
                raise ValueError("记忆库描述已变化，请刷新后重新核对。")
            if current == text:
                return
            atomic_write(self.root / LIBRARY_DESCRIPTION_FILE, text + "\n")
        message = f"memory({self.library_id}): update library description"
        self._maybe_auto_commit(message)
        self._enqueue_async_sync(message)

    def save_index_text(self, normalized_text, *, before_write=None):
        """Atomically overwrite MEMORY.md under the library write lock and trigger sync."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        with self.write_lock():
            if before_write is not None:
                before_write()
            atomic_write(self.index_path, normalized_text + "\n")
        message = f"memory({self.library_id}): update MEMORY.md"
        self._maybe_auto_commit(message)
        self._enqueue_async_sync(message)

    def discard_unindexed_topic(self, slug, *, expected_body=None, expected_layer=None):
        """Recover one interrupted import without displacing an unrelated topic."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if not NAME_RE.fullmatch(slug or ""):
            return []
        with self.write_lock():
            rel, layer, _ = self._current_entry_path(slug, user_managed=False)
            if not rel or rel in self.parse_index():
                return []
            path = self.root / rel
            meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
            self._check_owner(meta)
            # Even a partially written legacy header cannot prove ownership.
            if not meta.get("environment_id"):
                raise ValueError("存在同名未索引的通用条目，请先核对并修复索引。")
            if not expected_body or layer != expected_layer or body.strip() != expected_body.strip():
                raise ValueError("存在同名未索引条目，无法确认是上次导入的内容。请先核对并修复索引。")
            sync_git.ensure_no_pending_conflict(self.root, rel)
            self._backup_to_trash(path, slug)
            path.unlink()
            return [rel]

    def _remove_index_line(self, rel_path):
        """Remove any index line referencing rel_path from MEMORY.md."""
        lines = [
            line for line in self.index_path.read_text(encoding="utf-8").splitlines()
            if index_target(line) != rel_path
        ]
        atomic_write(self.index_path, "\n".join(lines) + "\n")

    def _upsert_index_line(self, layer, title, rel_path, description):
        """Update or insert a single index bullet under ## <layer> in MEMORY.md."""
        lines = self.index_path.read_text(encoding="utf-8").splitlines()
        new_line = index_line(title, rel_path, description)

        current_layer = ""
        found_same_layer = False
        cleaned_lines = []
        for line in lines:
            if line.startswith("#"):
                m = INDEX_LAYER_RE.match(line)
                current_layer = m.group(1) if m else ""
            if index_target(line) == rel_path:
                if current_layer == layer and not found_same_layer:
                    cleaned_lines.append(new_line)
                    found_same_layer = True
                continue
            cleaned_lines.append(line)

        if not found_same_layer:
            inserted = []
            in_target = False
            did_insert = False
            for idx, line in enumerate(cleaned_lines):
                if line.startswith("## "):
                    m = INDEX_LAYER_RE.match(line)
                    if in_target and not did_insert:
                        if inserted and inserted[-1].strip() == "":
                            inserted.insert(len(inserted) - 1, new_line)
                        else:
                            inserted.append(new_line)
                        did_insert = True
                    in_target = bool(m and m.group(1) == layer)
                inserted.append(line)
                if idx == len(cleaned_lines) - 1 and in_target and not did_insert:
                    inserted.append(new_line)
                    did_insert = True
            cleaned_lines = inserted

        atomic_write(self.index_path, "\n".join(cleaned_lines) + "\n")

    def _current_entry_path(self, name, *, user_managed=None):
        """Resolve a single slug even on case-sensitive hosts and restricted mounts."""
        filename = f"{name}.md"
        groups = []
        if user_managed is not True:
            groups.append((False, LAYER_DIRS.items()))
        if user_managed is not False and self.allow_user_managed:
            groups.append((True, [("", "user-managed")]))
        for note, folders in groups:
            found = []
            for layer, folder in folders:
                directory = self.root / folder
                if directory.is_symlink():
                    raise ValueError("Cannot write through linked memory directories.")
                if not directory.is_dir():
                    continue
                with os.scandir(directory) as files:
                    for path in files:
                        if path.name.casefold() == filename.casefold():
                            if path.name != filename:
                                raise ValueError("已有大小写不同的同名条目，请核对原文件名或另存。")
                            found.append((f"{folder}/{filename}", layer, note))
            if len(found) > 1:
                raise ValueError(
                    "Entry changed since you read it: multiple layers contain this name. "
                    "Reconcile the duplicate entries or use a different name."
                )
            if found:
                self._entry_path(found[0][0], user_managed=note)
                return found[0]
        return "", "", bool(user_managed)

    def lint(self, stale_days=memory_lint.STALE_DAYS, include_archived=True):
        """Report consolidation problems: index drift, stale snapshots, duplicate topics."""
        entries, index = self.inspection_entries(include_archived)
        findings = memory_lint.lint_entries(entries, index=index, stale_days=stale_days)
        result = {
            "library": self.library_id,
            "entries": len(entries),
            "stale_days": stale_days,
            "summary": memory_lint.summarize(findings),
            "findings": findings,
        }
        result.update(self._result_metadata())
        if not findings:
            result["notice"] = "No consolidation problems found."
        return result

    def _backup_info(self, match):
        """Validate the backup's own permissions before using any of its text."""
        path = self.trash_dir / match[0]
        if self.trash_dir.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError(f"No saved version named {path.name} in this library.")
        text = path.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(text)
        origin = match["origin"] or ""
        note = origin == "U" if origin else "status" in meta and "layer" in meta
        self._check_owner(meta, user_managed=note)
        source_layer = meta.get("layer", "L2") if note else origin
        # Older topic backups lack a layer, so restricted mounts cannot prove
        # authorization from the live entry (which may have moved).
        if (source_layer and source_layer not in self.allowed_layers) or (
            not source_layer and not set(LAYER_DIRS).issubset(self.allowed_layers)
        ):
            raise ValueError("This backup's source layer is not enabled in this library.")
        slug = match["slug"]
        reason = match["reason"]
        if not slug:
            hint = match["legacy"]
            if hint.startswith(("conflict-local-", "conflict-remote-", "conflict-discard-")):
                raise ValueError("同步冲突副本需要通过冲突管理页复核。")
            slug = str(meta.get("name") or "").strip()
            if not slug:
                slug = re.sub(r"^(?:archive-user|user|migrated|archive)-", "", hint)
            accepted = {slug: "update", f"user-{slug}": "update", f"migrated-{slug}": "layer-change",
                        f"archive-{slug}": "archive", f"archive-user-{slug}": "archive"}
            if hint not in accepted:
                raise ValueError("Legacy backup does not identify a single source entry.")
            reason = accepted[hint]
        if not NAME_RE.fullmatch(slug) or sync_git.is_conflict_filename(f"{slug}.md"):
            raise ValueError("Could not identify a valid source entry for this backup.")
        return slug, source_layer, note, reason, meta, body, text

    def entry_history(self, name, limit=10, *, user_managed=None):
        """List the saved previous versions of an entry kept in local trash backups."""
        if not NAME_RE.fullmatch(name):
            raise ValueError("Invalid entry name.")
        wanted = {
            name: "update",
            f"user-{name}": "update",
            f"migrated-{name}": "layer-change",
            f"archive-{name}": "archive",
            f"archive-user-{name}": "archive",
        }
        versions = []
        if not self.trash_dir.is_symlink() and self.trash_dir.is_dir():
            for path in sorted(self.trash_dir.iterdir()):
                match = TRASH_FILE_RE.fullmatch(path.name)
                if not match or (match["slug"] != name and match["legacy"] not in wanted):
                    continue
                stamp = match["stamp"]
                try:
                    slug, source_layer, note, reason, meta, body, _ = self._backup_info(match)
                except (OSError, ValueError):
                    continue
                if slug != name or (user_managed is not None and user_managed != note):
                    continue
                versions.append({
                    **environment_scope.scope_info(meta.get("environment_id", "")),
                    "version": path.name,
                    "user_managed": note,
                    "layer": source_layer,
                    "saved_at": (
                        f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}T"
                        f"{stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}"
                    ),
                    "reason": reason,
                    "updated_at": str(meta.get("updated_at") or "").strip(),
                    "title": meta.get("title") or extract_title(body, name),
                    "chars": len(body),
                })
        versions.sort(key=lambda row: (row["saved_at"], row["updated_at"]), reverse=True)
        current = None
        try:
            rel_path, layer, note = self._current_entry_path(name, user_managed=user_managed)
            if rel_path:
                meta = self._writable_metadata(self.root / rel_path)
                current = {
                    "path": rel_path, "layer": layer or meta.get("layer", "L2"), "user_managed": note,
                    **environment_scope.scope_info(meta.get("environment_id", "")),
                }
        except (ValueError, OSError):
            pass
        result = {
            **self._result_metadata(),
            "name": name,
            "current": current,
            "versions": versions[: max(1, int(limit or 10))],
            "total_versions": len(versions),
        }
        if versions:
            result["notice"] = (
                "Read a version with memory_restore(..., dry_run=true) first; restoring"
                " backs up the current version, so nothing is lost either way."
            )
        return result

    def restore_entry(self, version, name="", layer="", dry_run=False, *, require_l0_approval=False,
                      before_restore=None):
        """Put a saved previous version back as the current entry (or just show it)."""
        if self.mode == "ro" and not dry_run:
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        version = (version or "").strip()
        match = TRASH_FILE_RE.fullmatch(version)
        if not match or "/" in version or "\\" in version:
            raise ValueError("version must be a backup file name from memory_history.")
        with self.write_lock():
            slug, source_layer, user_managed, _, meta, body, text = self._backup_info(match)
            if name and name.strip() != slug:
                raise ValueError("备份与目标名称不同，请核对原条目。")
            environment_id = meta.get("environment_id", "")
            title = meta.get("title") or extract_title(body, slug)
            description = str(meta.get("description") or "").strip() or title
            restored_verified_at = str(meta.get("verified_at") or "").strip()
            restored_valid_until = str(meta.get("valid_until") or "").strip()
            restored_status = meta.get("status", "active") if user_managed else None
            if user_managed and restored_status not in ("active", "archived"):
                raise ValueError("历史手记状态无效，请先核对备份。")
            rel_path, cur_layer, _ = self._current_entry_path(slug, user_managed=user_managed)
            if rel_path:
                live = self._writable_metadata(self.root / rel_path)
                cur_layer = cur_layer or live.get("layer", "L2")
                if environment_id != live.get("environment_id", ""):
                    raise ValueError("备份与当前条目范围不同，不能直接恢复。")
            target_layer = (layer or "").strip() or cur_layer or source_layer
            if target_layer not in LAYER_DIRS:
                raise ValueError("Pass layer=L0..L4: this version does not record which layer it came from.")
            if target_layer not in self.allowed_layers:
                raise ValueError(f"Layer {target_layer} is not allowed in library '{self.library_id}'.")
            if dry_run:
                preview = {
                    **self._result_metadata(),
                    **environment_scope.scope_info(environment_id),
                    "version": version,
                    "name": slug,
                    "layer": target_layer,
                    "would_replace": rel_path or None,
                    **entry_fields.preserved(meta),
                    "title": title,
                    "chars": len(body),
                    "content": text,
                    "restored": False,
                }
                if restored_verified_at:
                    preview["verified_at"] = restored_verified_at
                if restored_valid_until:
                    preview["valid_until"] = restored_valid_until
                return preview
            if require_l0_approval and (not source_layer or "L0" in (source_layer, cur_layer, target_layer)):
                raise ValueError("涉及 L0 或来源层级未知的历史版本需要人工恢复。")
            if before_restore is not None:
                before_restore(rel_path, user_managed)
            res = self.upsert_entry(
                layer=target_layer,
                name=slug,
                title=title,
                description=description,
                body=body,
                topic_type=str(meta.get("type") or "").strip(),
                user_managed=user_managed,
                verified_at=restored_verified_at,
                valid_until=restored_valid_until,
                _restored_status=restored_status,
                _restored_fields=entry_fields.preserved(meta),
                scope="local" if environment_id else "global",
                _in_batch=True,
            )
            message = f"memory({self.library_id}): restore {res['path']}"
            sync_status = self._maybe_auto_commit(message)
            self._enqueue_async_sync(message)
        res["restored"] = True
        res["restored_from"] = version
        res.pop("related", None)
        res.pop("notice", None)
        res.pop("content_warning", None)
        return self._with_sync_warning(res, sync_status)

    def archive_entry(self, name="", user_managed=False, *, orig_rel="", before_archive=None,
                      expected_updated_at="", _in_batch=False, require_l0_approval=False, _expected_owner=None,
                      _before_mutation=None):
        """Archive a user-managed entry or move a standard topic into archive/."""
        if self.mode == "ro":
            raise ValueError(f"Library '{self.library_id}' is read-only.")
        if user_managed and not self.allow_user_managed:
            raise ValueError(f"Library '{self.library_id}' does not allow user-managed entries.")
        if not user_managed and "L4" not in self.allowed_layers:
            raise ValueError(f"Layer L4 (archive) is not enabled in library '{self.library_id}'.")
        if not orig_rel and before_archive is None and not NAME_RE.fullmatch(name):
            raise ValueError("Invalid entry name.")
        with nullcontext() if _in_batch else self.write_lock():
            if _before_mutation is not None:
                _before_mutation()
            if user_managed:
                target = self._entry_path(f"user-managed/{name}.md", user_managed=True)
                self._current_entry_path(name, user_managed=True)
                if not target.is_file():
                    raise ValueError(f"User-managed entry not found: {name}")
                meta, body = parse_frontmatter(target.read_text(encoding="utf-8"))
                self._check_owner(meta, user_managed=True)
                if require_l0_approval and meta.get("layer") == "L0":
                    raise ValueError("不能通过归档手记绕过 L0 审核，请人工处理。")
                environment_id = meta.get("environment_id", "")
                self._check_expected_updated(expected_updated_at, meta, target)
                sync_git.ensure_no_pending_conflict(self.root, f"user-managed/{name}.md")
                self._backup_to_trash(target, f"archive-user-{name}")
                ts_now = now_iso(file_timestamps(target, meta)[1])
                cre_at = meta.get("created_at") or meta.get("updated_at") or ts_now
                archived_user = format_user_markdown(
                    meta.get("name", name),
                    meta.get("title", extract_title(body, name)),
                    meta.get("description", ""),
                    meta.get("type", LAYER_DEFAULT_TYPE.get(meta.get("layer", "L2"), "feedback")),
                    meta.get("layer", "L2"),
                    "archived",
                    cre_at,
                    ts_now,
                    body.strip(),
                    extras=entry_fields.preserved(meta),
                    verified_at=str(meta.get("verified_at") or "").strip(),
                    valid_until=str(meta.get("valid_until") or "").strip(),
                    environment_id=environment_id,
                )
                atomic_write(target, archived_user)
                rel_out = target.relative_to(self.root).as_posix()
                message = f"memory({self.library_id}): archive {rel_out}"
                sync_status = self._maybe_auto_commit(message)
                self._enqueue_async_sync(message)
                return self._with_sync_warning({
                    **self._result_metadata(),
                    **environment_scope.scope_info(environment_id),
                    "path": rel_out,
                    "status": "archived",
                    "updated_at": ts_now,
                }, sync_status)

            if before_archive is not None:
                overrides = before_archive()
                if isinstance(overrides, dict):
                    if overrides.get("already_archived"):
                        meta = self._writable_metadata(self._entry_path(overrides["orig_rel"]))
                        return {
                            **self._result_metadata(),
                            **environment_scope.scope_info(meta.get("environment_id", "")),
                            "from": overrides["orig_rel"],
                            "to": overrides["orig_rel"],
                            "layer": "L4",
                        }
                    orig_rel = overrides.get("orig_rel", orig_rel)
                    name = overrides.get("slug", name)

            if orig_rel:
                candidate = self._entry_path(orig_rel)
                if not name:
                    name = candidate.stem
            if not NAME_RE.fullmatch(name):
                raise ValueError("Invalid entry name.")
            dest = self._entry_path(f"archive/{name}.md")
            if dest.exists():
                raise ValueError(f"Archive file already exists: archive/{name}.md")
            old_rel, old_layer, _ = self._current_entry_path(name, user_managed=False)
            if not old_rel or (orig_rel and old_rel != orig_rel):
                raise ValueError(f"Active entry not found: {name}")
            if require_l0_approval and old_layer == "L0":
                raise ValueError("不能通过归档绕过 L0 审核，请人工处理。")
            candidate = self.root / old_rel
            raw = candidate.read_text(encoding="utf-8")
            meta, body = parse_frontmatter(raw)
            self._check_owner(meta)
            environment_id = meta.get("environment_id", "")
            if _expected_owner is not None and _expected_owner != environment_id:
                raise ValueError("条目范围已变化，请重新核对再整理。")
            self._check_expected_updated(expected_updated_at, meta, candidate)
            sync_git.ensure_no_pending_conflict(self.root, old_rel)
            cre_at, old_updated, _, _ = file_timestamps(candidate, meta)
            ts_now = now_iso(old_updated)
            title = meta.get("title") or extract_title(body, name)
            fm_desc = meta.get("description") or title
            fm_name = meta.get("name", name)
            fm_type = meta.get("type") if meta.get("type") in VALID_TOPIC_TYPES else "reference"
            archived_raw = format_topic_markdown(
                fm_name,
                fm_desc,
                fm_type,
                cre_at,
                ts_now,
                body,
                title=title,
                extras=entry_fields.preserved(meta),
                verified_at=str(meta.get("verified_at") or "").strip(),
                valid_until=str(meta.get("valid_until") or "").strip(),
                environment_id=environment_id,
            )
            new_rel = f"archive/{name}.md"
            self._backup_to_trash(candidate, f"archive-{name}")
            self._write_topic_and_index(
                dest, new_rel, "L4", title, fm_desc, archived_raw, move_from=old_rel
            )
            message = f"memory({self.library_id}): archive {old_rel} -> {new_rel}"
            sync_status = None
            if not _in_batch:
                sync_status = self._maybe_auto_commit(message)
                self._enqueue_async_sync(message)
            return self._with_sync_warning({
                **self._result_metadata(),
                **environment_scope.scope_info(environment_id),
                "from": old_rel,
                "to": new_rel,
                "layer": "L4",
                "updated_at": ts_now,
            }, sync_status)

    def merge_and_archive(self, keep_rel, source_rel, layer, body, *, keep_version, source_version,
                          expected_owner=None, _before_mutation=None):
        """Validate both draft bases, and roll back a failed second write."""
        if self.mode != "rw" or layer not in self.allowed_layers or "L4" not in self.allowed_layers:
            raise ValueError("This library does not allow merging and archiving these entries.")
        if not (keep_version and source_version):
            raise ValueError("整理需要两个条目的原始版本，请刷新后重试。")
        with self.write_lock():
            if _before_mutation is not None:
                _before_mutation()
            keep = self._entry_path(keep_rel)
            source = self._entry_path(source_rel)
            archive = self._entry_path(f"archive/{source.name}")
            keep_path, keep_layer, _ = self._current_entry_path(keep.stem, user_managed=False)
            src_path, src_layer, _ = self._current_entry_path(source.stem, user_managed=False)
            if (keep_path != keep_rel or src_path != source_rel or keep_layer != layer
                    or {keep_layer, src_layer} & {"L0", "L4"}):
                raise ValueError("仅支持整理当前 L1 至 L3 的主题条目，请刷新后重试。")
            if not keep.is_file() or not source.is_file() or keep.stem == source.stem:
                raise ValueError("The merge entries changed. Refresh the suggestion and try again.")
            if archive.exists():
                raise ValueError(f"Archive file already exists: archive/{source.name}")
            originals = {path: path.read_bytes() for path in (keep, source, self.index_path)}
            keep_meta, _ = parse_frontmatter(originals[keep].decode("utf-8"))
            source_meta, _ = parse_frontmatter(originals[source].decode("utf-8"))
            self._check_owner(keep_meta)
            self._check_owner(source_meta)
            combined = entry_fields.merged_terms(keep_meta, source_meta)
            owner = keep_meta.get("environment_id", "")
            if owner != source_meta.get("environment_id", "") or (expected_owner is not None and owner != expected_owner):
                raise ValueError("不能合并作用范围不同的记忆。")
            self._check_expected_updated(keep_version, keep_meta, keep)
            self._check_expected_updated(source_version, source_meta, source)
            try:
                updated = self.upsert_entry(layer, keep.stem, body=body, expected_updated_at=keep_version,
                                            scope="local" if owner else "global", _in_batch=True,
                                            **combined, _writer="upkeep")
                archived = self.archive_entry(orig_rel=source_rel, expected_updated_at=source_version, _in_batch=True)
            except (OSError, ValueError, RuntimeError):
                for path, original in originals.items():
                    if not path.is_file() or path.read_bytes() != original:
                        atomic_write(path, original)
                archive.unlink(missing_ok=True)
                raise
            message = f"memory({self.library_id}): merge {source_rel} into {keep_rel}"
            sync_status = self._maybe_auto_commit(message)
            self._enqueue_async_sync(message)
            return self._with_sync_warning(updated, sync_status), archived


class WorkspaceStore:
    """Multi-library facade uniting the personal memory root with mounted shared libraries."""

    def __init__(self, primary_root, home=None, async_scheduler=None, *, audit_client=None):
        self.audit_client = audit_client
        self.primary_root = data_root(primary_root).resolve(strict=True)
        self.home = home
        # MCP normally owns one process-local scheduler shared by all mounted
        # libraries.  Tests/embedders may inject one (and then own its lifecycle).
        self.async_scheduler = (
            async_scheduler if async_scheduler is not None else AsyncSyncScheduler()
        )
        self._owns_async_scheduler = async_scheduler is None
        self._config_signature = None
        self._mount_states = {}
        self._stores = {}
        self._descriptors = []
        self._load_errors = {}
        self._config_issues = []
        self._load_stores(force=True)

    def shutdown(self):
        """Stop this workspace's background scheduler during process shutdown."""
        if self._owns_async_scheduler and self.async_scheduler is not None:
            self.async_scheduler.shutdown()

    def set_audit_client(self, client):
        """Keep the negotiated client on active stores and subsequent mount reloads."""
        self.audit_client = client
        for store in self._stores.values():
            store.audit_client = client

    def _load_stores(self, force=False):
        signature = config_signature(home=self.home)
        reuse = not force and signature == self._config_signature and "personal" in self._stores
        if reuse and mount_availability(self._mount_states) == self._mount_states:
            return

        config_issues = []
        descriptors = resolve_libraries(
            primary_root=self.primary_root, home=self.home, issues=config_issues
        )
        mount_states = mount_availability(d["path"] for d in descriptors if d["id"] != "personal")
        stores = {}
        load_errors = {}
        for issue in config_issues:
            issue_id = issue.get("id") or "config"
            diagnostic = issue.get("message") or str(issue)
            previous = load_errors.get(issue_id)
            load_errors[issue_id] = f"{previous}; {diagnostic}" if previous else diagnostic
        for desc in descriptors:
            lib_id = desc["id"]
            old = self._stores.get(lib_id)
            if (reuse and old is not None and old.root == desc["path"]
                    and self._mount_states.get(old.root) == mount_states.get(old.root)):
                stores[lib_id] = old
                continue
            try:
                stores[lib_id] = MemoryStore(
                    desc["path"],
                    library_id=lib_id,
                    label=desc["label"],
                    role=desc["role"],
                    mode=desc["mode"],
                    allowed_layers=desc["layers"],
                    allow_user_managed=desc["allow_user_managed"],
                    sync_config=desc.get("sync"),
                    async_scheduler=self.async_scheduler,
                    audit_client=self.audit_client,
                )
            except (ValueError, OSError) as exc:
                if lib_id == "personal":
                    raise
                # Skip temporarily unavailable mounted libraries instead of crashing MCP startup
                load_errors[lib_id] = str(exc) or exc.__class__.__name__
                continue
        self._descriptors = descriptors
        self._stores = stores
        self._load_errors = load_errors
        self._config_issues = config_issues
        self._config_signature = signature
        self._mount_states = mount_states

    def _target_stores(self, library="personal"):
        self._load_stores()
        sel = (library or "personal").strip()
        if sel in {"*", "all"}:
            return list(self._stores.values())
        if sel not in self._stores:
            known = ", ".join(self._stores.keys())
            diagnostic = self._load_errors.get(sel)
            if diagnostic:
                raise ValueError(f"Library '{sel}' is unavailable: {diagnostic}")
            raise ValueError(f"Unknown library '{sel}'. Available: {known}")
        return [self._stores[sel]]

    def _resolve_single_store(self, library="personal"):
        self._load_stores()
        sel = (library or "personal").strip()
        if sel not in self._stores:
            known = ", ".join(self._stores.keys())
            diagnostic = self._load_errors.get(sel)
            if diagnostic:
                raise ValueError(f"Library '{sel}' is unavailable: {diagnostic}")
            raise ValueError(f"Unknown library '{sel}'. Available: {known}")
        return self._stores[sel]

    @staticmethod
    def _routing_fields(desc, store):
        if not store:
            return {"description": ""}
        fields = library_descriptions(desc)
        if (fields["description"] and store.mode == "rw" and store.role == "shared"
                and store.allowed_layers.intersection({"L1", "L3", "L4"})):
            # Bind an AI choice to the reviewed mount, scope and permissions.
            identity = (store.library_id, str(store.root), store._root_identity,
                        sorted(store.allowed_layers), fields, desc.get("sync"))
            fields["routing_revision"] = sha256(repr(identity).encode()).hexdigest()[:16]
        return fields

    def list_libraries(self, *, compact=False):
        self._load_stores()
        out = []
        represented_issue_ids = set()
        contract = environment_scope.contract(self.primary_root)
        for desc in self._descriptors:
            lib_id = desc["id"]
            store = self._stores.get(lib_id)
            sync_cfg = desc.get("sync")
            error = self._load_errors.get(lib_id, "")
            try:
                entry_count = len(store.collect_entries(include_archived=False)) if store else 0
                async_status = store.async_sync_status() if store and not compact else {}
            except (ValueError, OSError) as exc:
                # A broken mount must not take down the personal environment handshake.
                # Retry on the next inventory request, without persisting a transient failure.
                error = str(exc) or type(exc).__name__
                entry_count, async_status, store = 0, {}, None
            issues = [
                issue
                for issue in self._config_issues
                if issue.get("id") == lib_id
            ]
            if issues:
                represented_issue_ids.add(lib_id)
            out.append(
                {
                    "id": lib_id,
                    "label": desc["label"],
                    **self._routing_fields(desc, store),
                    "role": desc["role"],
                    "mode": desc["mode"],
                    "allowed_layers": list(desc["layers"]),
                    "allow_user_managed": bool(desc["allow_user_managed"]),
                    "path": str(desc["path"]),
                    "available": store is not None,
                    "metadata": entry_fields.settings(store.root) if store and not compact else {},
                    "error": error,
                    "source_library": lib_id,
                    "provenance": desc["role"],
                    "trust": "personal" if desc["role"] == "personal" else "shared",
                    "read_only": desc["mode"] == "ro",
                    "entry_count": entry_count,
                    **(contract if lib_id == "personal" else {}),
                    "async_sync": async_status,
                    "sync_driver": sync_cfg.get("driver") if sync_cfg else "",
                    "issues": issues,
                }
            )
        # Configuration errors and invalid mount entries may not resolve to a descriptor.
        # Keep them visible instead of silently disappearing from library diagnostics.
        for issue in self._config_issues:
            issue_id = issue.get("id") or "config"
            if issue_id in represented_issue_ids:
                continue
            represented_issue_ids.add(issue_id)
            message = issue.get("message") or str(issue)
            out.append(
                {
                    "id": issue_id,
                    "label": issue_id,
                    "role": "configuration",
                    "description": "",
                    "mode": "ro",
                    "allowed_layers": [],
                    "allow_user_managed": False,
                    "path": issue.get("path") or "",
                    "available": False,
                    "error": message,
                    "source_library": issue_id,
                    "provenance": "configuration",
                    "trust": "unknown",
                    "read_only": True,
                    "entry_count": 0,
                    "sync_driver": "",
                    "issues": [issue],
                }
            )
        if compact:
            keys = ("id", "role", "mode", "path", "available", "entry_count", "scope_version",
                    "description", "local_description", "description_error", "allowed_layers", "routing_revision",
                    "current_environment_id", "memory_root", "error", "issues")
            return [{key: row[key] for key in keys if key in row and
                     (key not in ("error", "issues") or row[key]) and
                     (key != "local_description" or (row[key] and row[key] != row["description"]))} for row in out]
        return out

    @staticmethod
    def _per_store(stores, call):
        """Run call on each store; one broken library must not take every library down."""
        results, errors = [], []
        for st in stores:
            try:
                results.append((st, call(st)))
            except (ValueError, OSError) as exc:
                errors.append(f"{st.library_id}: {exc}")
                print(f"unified-memory: skipped library {st.library_id}: {exc}", file=sys.stderr)
        if errors and not results:
            raise ValueError("; ".join(errors))
        return results

    def search(self, query, layer="", include_archived=False, limit=10, library=DEFAULT_SEARCH_LIBRARY, ranker=None,
               *, include_expired=False):
        return self.search_stores(self._target_stores(library or DEFAULT_SEARCH_LIBRARY), query,
                                  layer=layer, include_archived=include_archived, limit=limit,
                                  ranker=ranker, include_expired=include_expired)

    @classmethod
    def search_stores(cls, stores, query, *, layer="", include_archived=False, limit=10, ranker=None,
                      include_expired=False):
        """Search the caller's pinned mount snapshot with a single cross-library ranking policy."""
        capped_limit = max(1, min(int(limit), 50))
        if len(stores) == 1:
            return stores[0].search(
                query, layer=layer, include_archived=include_archived, limit=capped_limit, ranker=ranker,
                include_expired=include_expired,
            )

        merged = []
        snapshots = {}
        for st, (hits, items) in cls._per_store(
            stores,
            lambda st: st._search_candidates(
                query, layer=layer, include_archived=include_archived, limit=capped_limit, ranker=ranker,
                include_expired=include_expired,
            ),
        ):
            snapshots[st.library_id] = (st, items)
            for hit in hits:
                upd_ep = hit.get("_updated_epoch")
                if upd_ep is None:
                    try:
                        dt, _ = parse_timestamp(hit.get("updated_at", ""))
                        upd_ep = dt.timestamp()
                    except ValueError:
                        upd_ep = 0.0
                merged.append((hit, upd_ep))
        merged.sort(
            key=lambda pair: (
                -pair[0].get("score", 0),
                0 if pair[0].get("match") == "recent" or pair[0].get("library") == "personal" else 1,
                -pair[0].get("_legacy_score", 0),
                -pair[1],
                pair[0].get("layer", ""),
                pair[0].get("path", ""),
            )
        )
        # Preserve chronology for recent results while reserving room for one
        # eligible personal result when shared volume would fill the list.
        if capped_limit > 1 and merged and merged[0][0].get("match") == "recent":
            personal = next((i for i, (hit, _) in enumerate(merged)
                             if hit.get("library") == "personal" and not hit.get("expired")), None)
            if personal is not None and personal >= capped_limit:
                merged.insert(capped_limit - 1, merged.pop(personal))
        hits = _task_results(supplemental_results([pair[0] for pair in merged]), capped_limit, query)
        if hits:
            _render_search_snippets(hits, snapshots)
            owner, items = snapshots[hits[0]["library"]]
            if items:
                owner._attach_see_also(hits, items)
        return hits

    def list_entries(self, layer="", include_archived=False, sort="updated", library="personal", limit=0,
                     *, include_expired=False):
        return self.list_stores(self._target_stores(library), layer=layer, include_archived=include_archived,
                                sort=sort, limit=limit, include_expired=include_expired)

    @classmethod
    def list_stores(cls, stores, *, layer="", include_archived=False, sort="updated", limit=0,
                    include_expired=False):
        cap = max(0, int(limit or 0))
        if len(stores) == 1:
            return stores[0].list_entries(
                layer=layer, include_archived=include_archived, sort=sort, limit=cap,
                include_expired=include_expired,
            )

        merged = []
        for st, items in cls._per_store(
            stores, lambda st: st.list_entries(
                layer=layer, include_archived=include_archived, sort=sort, include_expired=include_expired,
            )
        ):
            for item in items:
                try:
                    upd_ep = parse_timestamp(item.get("updated_at", ""))[0].timestamp()
                except ValueError:
                    upd_ep = 0.0
                try:
                    cre_ep = parse_timestamp(item.get("created_at", ""))[0].timestamp()
                except ValueError:
                    cre_ep = 0.0
                merged.append((item, cre_ep, upd_ep))

        if sort == "created":
            merged.sort(key=lambda t: (-t[1], -t[2], 0 if t[0]["library"] == "personal" else 1, t[0]["path"]))
        elif sort == "layer":
            merged.sort(key=lambda t: (t[0]["layer"], -t[2], 0 if t[0]["library"] == "personal" else 1, t[0]["path"]))
        else:
            merged.sort(key=lambda t: (-t[2], 0 if t[0]["library"] == "personal" else 1, t[0]["layer"], t[0]["path"]))
        out = [t[0] for t in merged]
        return out[:cap] if cap else out

    def read_entry(self, rel_path, library="", section="", outline=False, *, full=False, start_line=None, end_line=None):
        self._load_stores()
        target_lib = (library or "").strip()
        effective_path = rel_path
        if not target_lib and ":" in rel_path:
            prefix, rest = rel_path.split(":", 1)
            if prefix in self._stores and rest:
                target_lib = prefix
                effective_path = rest
        store = self._resolve_single_store(target_lib or "personal")
        return store.read_entry(effective_path, section=section, outline=outline,
                                full=full, start_line=start_line, end_line=end_line)

    def read_entries(self, rel_paths, library="", section="", outline=False, *, full=False, start_line=None, end_line=None):
        """Read up to MAX_BATCH_READ Markdown entries across personal or mounted libraries."""
        return _read_batch(self.read_entry, rel_paths, library=library, section=section, outline=outline,
                           full=full, start_line=start_line, end_line=end_line)

    def upsert_entry(self, layer, name, title="", description="", body="", topic_type="", user_managed=False, library="personal",
                     expected_updated_at="", mode="replace", section="", verified_at=None, valid_until=None,
                     require_l0_approval=False, client_name="", scope=None, aliases=None, keywords=None,
                     routing_revision=None):
        store = self._resolve_single_store(library or "personal")

        def check_routing():
            desc = next(d for d in self._descriptors if d["id"] == store.library_id)
            if (not routing_revision or layer not in {"L1", "L3", "L4"} or user_managed
                    or self._config_signature != config_signature(home=self.home)
                    or routing_revision != self._routing_fields(desc, store).get("routing_revision")):
                raise ValueError("自动写入目标或描述已变化，请重新核对 memory_libraries。")

        return store.upsert_entry(
            _before_mutation=check_routing if routing_revision is not None else None,
            layer=layer,
            name=name,
            title=title,
            description=description,
            body=body,
            topic_type=topic_type,
            user_managed=user_managed,
            expected_updated_at=expected_updated_at,
            mode=mode,
            section=section,
            verified_at=verified_at,
            valid_until=valid_until,
            scope=scope,
            require_l0_approval=require_l0_approval,
            client_name=client_name,
            aliases=aliases, keywords=keywords,
        )

    def archive_entry(self, name, user_managed=False, library="personal", *, require_l0_approval=False):
        store = self._resolve_single_store(library or "personal")
        return store.archive_entry(name=name, user_managed=user_managed, require_l0_approval=require_l0_approval)

    def entry_history(self, name, limit=10, library="personal"):
        store = self._resolve_single_store(library or "personal")
        return store.entry_history(name=name, limit=limit)

    def restore_entry(self, version, name="", layer="", dry_run=False, library="personal", *, require_l0_approval=False):
        store = self._resolve_single_store(library or "personal")
        return store.restore_entry(version=version, name=name, layer=layer, dry_run=dry_run,
                                   require_l0_approval=require_l0_approval)

    def lint(self, stale_days=memory_lint.STALE_DAYS, library="personal"):
        stores = self._target_stores(library)
        results = self._per_store(stores, lambda st: st.lint(stale_days=stale_days))
        if len(results) == 1:
            return results[0][1]
        reports = [report for _, report in results]
        merged = []
        for report in reports:
            for item in report["findings"]:
                merged.append(dict(item, library=report["library"]))
        return {
            "libraries": [report["library"] for report in reports],
            "entries": sum(report["entries"] for report in reports),
            "stale_days": stale_days,
            "summary": memory_lint.summarize(merged),
            "findings": merged,
            "reports": reports,
        }


def compact_search_hit(hit):
    """Project only after final ranking/merge: qualified ref is the read address."""
    fields = ("ref", "scope", "trust", "read_only", "layer", "status", "updated_at",
              "chars", "oversized",
              "verified_at", "valid_until", "environment_id", "expired", "stale", "match",
              "matched_phrase", "suggestion", "matched_via", "promoted", "title", "description", "snippet",
              "section", "start_line", "end_line", "see_also")
    result = {key: hit[key] for key in fields if key in hit}
    # An imported description can be an entire document. Keep the full
    # record available via its qualified ref, and signal the partial view.
    description = result.get("description") or ""
    if len(description) > 480:
        result.update(description=description[:479] + "…", description_truncated=True)
    return result


def compact_list_entry(item):
    """Project a list_entries item to its high-signal fields for low-token browsing."""
    fields = ("ref", "scope", "layer", "status", "updated_at",
              "chars", "oversized",
              "verified_at", "valid_until", "environment_id", "expired", "stale", "title", "description")
    return {key: item[key] for key in fields if key in item}
