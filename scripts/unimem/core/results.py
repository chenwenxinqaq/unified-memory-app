"""Search snippets and compact projections of already-visible memory entries."""

import secret_guard
from memory_query import literal_query_position

from unimem.core.markdown import FENCE_RE, SECTION_HEADING_RE

SCOPE_CONTRACT_VERSION = 1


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
