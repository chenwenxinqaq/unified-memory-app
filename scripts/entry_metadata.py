"""Read entry frontmatter and evaluate validity and freshness dates."""

from datetime import date, datetime
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import entry_fields

SCOPE_CONTRACT_VERSION = 1
INDEX_LAYER_RE = re.compile(r"^## (L[0-4])(?:\s|$)")
# Accept balanced labels like "[CLI] Release", but never treat a nested
# link in a title as the row's target, or skip past a malformed first link.
INDEX_LINK_RE = re.compile(
    r"^\s*[-*+]\s+\[((?:[^\[\]]|\[[^\[\]]*\](?!\())+)\]\((?:<([^>]+)>|([^\s()]+))\)(?:\s+[—–-]\s+(.+))?$"
)


def parse_index_text(markdown):
    """Parse L0-L4 indexed topics from MEMORY.md text."""
    topics = {}
    layer = ""
    for line in markdown.splitlines():
        if line.startswith("#"):
            heading = INDEX_LAYER_RE.match(line)
            layer = heading[1] if heading else ""
        match = INDEX_LINK_RE.match(line) if layer else None
        if not match:
            continue
        title, named_path, plain_path, description = match.groups()
        try:
            url = urlsplit(named_path or plain_path)
        except ValueError:
            continue
        relative = Path(unquote(url.path))
        if (
            url.scheme
            or url.netloc
            or "\x00" in str(relative)
            or relative.is_absolute()
            or ".." in relative.parts
            or not relative.parts
            or relative.parts[0] == "user-managed"
            or relative.suffix.lower() != ".md"
            or relative == Path("MEMORY.md")
        ):
            continue
        path = relative.as_posix()
        topics.setdefault(path, {"title": title.strip(), "description": (description or "").strip(),
                                 "layer": layer, "path": path})
    return topics


def index_line(title, path, description=""):
    """Encode one Markdown row. Labels cannot introduce another target or line."""
    title = " ".join(title.splitlines()).strip() or path
    description = " ".join(description.splitlines()).strip()
    if not INDEX_LINK_RE.fullmatch(f"- [{title}]({path})") or "](" in title:
        title = title.replace("[", "&#91;").replace("]", "&#93;")
    return f"- [{title}]({path})" + (f" — {description}" if description else "")


def index_target(line):
    match = INDEX_LINK_RE.match(line)
    return (match[2] or match[3]).strip() if match else None


# Only the exact key is supported. Reject near matches instead of silently
# treating a damaged, quoted or misspelled binding as an old global entry.
_SCOPE_KEY = re.compile(r"""^(?:[\ufeff{'"-]\s*)?environment[_\s-]?id\b""", re.IGNORECASE)
_INVALID_OWNER = "!invalid"

STALE_SNAPSHOT_DAYS = 30


def _parse_iso_date(raw):
    text = str(raw or "").strip()
    if text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def is_date_expired(valid_until, today=None):
    """A YYYY-MM-DD validity date is inclusive in the machine's local timezone."""
    text = str(valid_until or "").strip()
    if text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return False
    try:
        until_date = date.fromisoformat(text)
    except ValueError:
        return False
    return until_date < (today or date.today())


def is_snapshot_stale(layer, fields, mtime_epoch=None, today=None, max_age_days=STALE_SNAPSHOT_DAYS):
    """Return True when an L3 project snapshot has not been verified or updated within max_age_days."""
    if layer != "L3":
        return False
    ref_today = today or date.today()
    fields = fields or {}
    candidates = []
    for key in ("verified_at", "updated_at"):
        parsed = _parse_iso_date(fields.get(key))
        if parsed is not None:
            candidates.append(parsed)
    if not candidates and mtime_epoch:
        try:
            candidates.append(datetime.fromtimestamp(float(mtime_epoch)).astimezone().date())
        except (OSError, OverflowError, ValueError, TypeError):
            pass
    if not candidates:
        return False
    freshest = max(candidates)
    return (ref_today - freshest).days > max_age_days


def _ambiguous_opening(line):
    line = line.strip()
    return line == "---" or line.startswith("<<<<<<< ") or _SCOPE_KEY.match(line)


def parse_frontmatter(text):
    """Extract simple YAML/JSON-style key: value frontmatter and remaining body."""
    normalized = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        if _ambiguous_opening(normalized.lstrip().partition("\n")[0]):
            return {"environment_id": _INVALID_OWNER}, normalized
        return {}, normalized
    header, sep, body = normalized[3:].partition("\n---\n")
    if not sep:
        # A torn header must not turn a restricted entry into a legacy global one.
        return {"environment_id": _INVALID_OWNER}, normalized
    fields = {}
    for line in header.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, colon, raw_val = line.partition(":")
        key = key.strip()
        if line.startswith("<<<<<<< ") or (_SCOPE_KEY.match(line.lstrip()) and (not colon or key != "environment_id")):
            fields["environment_id"] = _INVALID_OWNER
            continue
        if key == "_invalid_fields":
            continue
        if key in entry_fields.KEYS:
            entry_fields.decode_into(fields, key, raw_val.strip())
            continue
        if not colon:
            continue
        val = raw_val.strip()
        if val.startswith('"') and val.endswith('"'):
            try:
                val = json.loads(val)
            except json.JSONDecodeError:
                val = _INVALID_OWNER if key == "environment_id" else val[1:-1]
        # Never let display code trimming labels turn " " into a global
        # binding, or " work" into the current environment "work".
        if key == "environment_id" and (key in fields or not val or val != val.strip()):
            val = _INVALID_OWNER
        fields[key] = val
    return fields, body.lstrip("\n")


def indexed_entry_metadata(root, relative_path):
    """Return the resolved file and its frontmatter, or None if it cannot be read."""
    try:
        path = (root / relative_path).resolve()
        if not path.is_relative_to(root) or path.suffix.lower() != ".md" or not path.is_file():
            return None
        with path.open(encoding="utf-8", errors="replace") as entry:
            opening = entry.readline().removeprefix("\ufeff")
            if opening == "---\n":
                frontmatter = [opening]
                for line in entry:
                    frontmatter.append(line)
                    if line == "---\n":
                        fields, _ = parse_frontmatter("".join(frontmatter))
                        return path, fields
                return None
            while opening and not opening.strip():
                opening = entry.readline()
            if _ambiguous_opening(opening):
                return None
        return path, {}
    except (OSError, RuntimeError, ValueError):
        return None
