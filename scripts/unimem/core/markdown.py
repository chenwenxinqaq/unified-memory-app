"""Markdown section editing, line windows and bounded outlines."""

import re

import audit_log
from entry_metadata import parse_frontmatter

SCOPE_CONTRACT_VERSION = 1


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


def overview_metadata(text, meta=None):
    """Use the same visible document for the line count and bounded author summary."""
    fields = {"total_lines": len(text.splitlines())}
    summary = meta.get("description", "").strip() if meta else ""
    if summary:
        fields["summary"] = summary[:OUTLINE_PREVIEW_CHARS]
    return fields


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
