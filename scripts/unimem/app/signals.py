"""Request-local, read-only activity for the visible entries of one memory library."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import chain

import audit_log
import entry_fields
import environment_scope
import unimem_engine as engine


SCOPE_CONTRACT_VERSION = 1


def environment_label(environment_id):
    """Abbreviate an existing id for display. Never mint an identity or guess a hostname."""
    if not environment_scope.valid_id(environment_id):
        return ""
    if len(environment_id) <= 15:
        return environment_id
    return f"{environment_id[:8]}…{environment_id[-2:]}"


@dataclass(frozen=True)
class ItemSignals:
    hits: int = 0
    clients: str = ""
    source: str = "暂无记录"
    needs_review: bool = False
    expiration: str = ""
    label: str = ""
    expires_in: int = None
    source_kind: str = "none"

    def summary(self):
        return {"hits": self.hits, "clients": self.clients.split("、") if self.clients else [],
                "review": self.needs_review, "expiry": self.expires_in,
                "label": "" if self.hits or self.needs_review or self.expiration else self.label}

    @property
    def attention(self):
        return self.needs_review or bool(self.expiration)


def _date(value):
    try:
        return date.fromisoformat(engine.normalize_iso_date(value))
    except ValueError:
        return None


def _time(value):
    if value:
        try:
            dt, has_clock = engine.parse_timestamp(value)
            if has_clock:
                return dt.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _path(item):
    return item.path if hasattr(item, "path") else f"user-managed/{item.name}.md"


def _mount_items(library):
    try:
        yield from library.read_index()[1].values()
    except (OSError, ValueError):
        pass
    if library.allow_user_managed:
        try:
            yield from library.list()[0]
        except (OSError, ValueError):
            pass


def _events(home, start, end, current):
    # Older entries may still have a recorded source. Only use the last
    # seven days for hits, active clients and new review reminders.
    try:
        events = audit_log.read_events(home=home)
    except (OSError, ValueError, TypeError, AttributeError):
        return
    for event in events:
        if not isinstance(event, dict) or event.get("ok") is not True:
            continue
        when = event.get("t")
        if type(when) not in (int, float) or not 0 < when <= end:
            continue
        if event.get("environment_id") != current:
            continue
        origin, tool = event.get("source"), event.get("tool")
        if origin == "manager" and tool == "verify":
            yield when, "", event
            continue
        if origin not in ("cli", "mcp") or not isinstance(tool, str):
            continue
        client = ""
        if origin == "mcp" and isinstance(event.get("client"), str):
            client = audit_log.canonical_known_client(event["client"])
        if tool in audit_log.WRITE_TOOLS:
            if event.get("action") == "pending_approval" or event.get("pending_approval"):
                continue
        elif not client or when < start or tool not in ("memory_search", "memory_read"):
            continue
        yield when, client, event


def _references(event, owner, visible):
    refs = event.get("refs")
    layers = event.get("ref_layers")
    seen = set()
    primary = (event["ref"],) if event.get("ref") else ()
    for pos, ref in enumerate(chain(primary, refs if isinstance(refs, list) else ())):
        if not isinstance(ref, str) or audit_log._ref_library(event, ref) != owner:
            continue
        path = ref.split(":", 1)[-1]
        if path in seen or path not in visible:
            continue
        # A note may have moved to another layer since this request.
        if isinstance(layers, list) and pos < len(layers) and layers[pos] and layers[pos] != visible[path].layer:
            continue
        seen.add(path)
        yield path


def _is_current_write(item, timestamp, event):
    if event.get("content_digest"):
        fields = getattr(item, "search_fields", ())
        description = fields[1] if fields else getattr(item, "file_description", "") or item.description
        body = fields[2] if fields else getattr(item, "body", "")
        return event["content_digest"] == entry_fields.content_digest(
            item.title, description, body, entry_fields.from_entry(item))
    # The audit event is emitted after the write. Match only a clock timestamp
    # within the call, allowing for millisecond log rounding and legacy seconds.
    updated = _time(item.updated_at)
    ms = event.get("ms")
    duration = ms / 1000 if isinstance(ms, (float, int)) and 0 <= ms <= 60000 else 0
    return updated is not None and -0.001 <= timestamp - updated <= duration + 1


class WorkspaceSignals:
    """Join one audit snapshot to the current mount, independent of list filters.

    Pass the page's enriched topics and notes as items to avoid a second scan.
    A bare legacy reference belongs to the personal library. A CLI process may
    inherit an AI client's environment, so it never proves AI activity.
    """

    def __init__(self, library, key, current, now, *, home=None, items=None, events=None):
        self.environment_id = current
        self.environment_label = environment_label(current)
        self._rows = {}
        self.active_clients = 0
        owner = "personal" if key == "primary" else key
        if library.library_id != owner or not self.environment_label:
            return
        visible = {}
        for item in (_mount_items(library) if items is None else items):
            # Bare index rows have no binding until their backing file is read.
            if hasattr(item, "search_fields") and not item.search_fields and not item.updated_at:
                continue
            if (item.layer in library.allowed_layers
                    and (hasattr(item, "path") or library.allow_user_managed)
                    and environment_scope.matches(item.environment_id, role=library.role, current=current)):
                visible[_path(item)] = item
        if not visible:
            return

        end = now.timestamp()
        start = end - 7 * 86400
        hits = defaultdict(Counter)
        writes = {}
        verifications = {}
        active = set()
        for when, client, event in (_events(home, start, end, current) if events is None else events):
            for path in _references(event, owner, visible):
                item = visible[path]
                # A removed entry's path can later be reused by a different memory.
                if when + 0.001 < (getattr(item, "created_epoch", 0) or _time(item.created_at) or 0):
                    continue
                if client and when >= start:
                    active.add(client)
                if event["tool"] == "verify":
                    if path not in verifications or when >= verifications[path][0]:
                        verifications[path] = (when, event.get("verified_digest"))
                elif event["tool"] in audit_log.WRITE_TOOLS:
                    if event.get("content_changed") is False:
                        continue
                    if path not in writes or when >= writes[path][0]:
                        writes[path] = (when, client, event)
                else:
                    hits[path][client] += 1
        self.active_clients = len(active)
        for path, item in visible.items():
            row = self._summarize(item, hits.get(path, Counter()), writes.get(path), now, start, verifications.get(path))
            self._rows[path] = (item.layer, item.environment_id, item.updated_at, row)

    @staticmethod
    def _summarize(item, counts, write, now, start, verification=None):
        live = item.layer != "L4" and getattr(item, "status", "active") == "active"
        expiration = ""
        days = None
        if live and item.valid_until and (until := _date(item.valid_until)):
            days = (until - now.date()).days
            if days < 0:
                expiration = "已过期"
            elif days <= 7:
                expiration = f"{days} 天后到期" if days else "今天到期"

        declared = entry_fields.AUTHORS.get(getattr(item, "updated_by", ""))
        source_kind = "declared" if declared else "none"
        source = f"{declared} · 文件声明" if declared else "暂无记录"
        review = False
        if write:
            when, client, event = write
            if _is_current_write(item, when, event):
                local = client or event["source"].upper()
                source_kind = "unverified" if declared and declared != local else "client"
                source = f"{declared} · 未核对" if source_kind == "unverified" else local
                if live and client and when >= start and event["tool"] == "memory_upsert":
                    if event.get("content_digest"):
                        expected = entry_fields.verification_digest(
                            event["content_digest"], item.environment_id, item.valid_until, item.layer)
                        review = not (item.verified_at and verification and verification[0] >= when
                                      and verification[1] == expected)
                    else:
                        # Compatibility for legacy records without a content fingerprint.
                        verified = _date(item.verified_at)
                        written = now.fromtimestamp(when, tz=now.tzinfo).date()
                        review = verified is None or verified < written
            elif declared and event.get("content_digest"):
                source_kind = "unverified"
                source = f"{declared} · 未核对"

        clients = "、".join(name for name, _ in counts.most_common())
        total = sum(counts.values())
        label = expiration
        if not label and review:
            label = "AI 新写入 · 待核实"
        if not label and total:
            who = clients if len(counts) == 1 else f"{len(counts)} 个客户端"
            label = f"{who} 命中 {total} 次"
        return ItemSignals(total, clients, source, review, expiration, label, days if expiration else None, source_kind)

    def hit_counts(self):
        return {path: row.hits for path, (_, _, _, row) in self._rows.items() if row.hits}

    def for_item(self, item):
        """Decline attribution for stale snapshots and other-environment inspection views."""
        row = self._rows.get(_path(item))
        if row and row[:3] == (item.layer, item.environment_id, item.updated_at):
            return row[3]
        return ItemSignals()


def ranked_hits(libraries, epoch, *, home=None, limit=5):
    """Rank after scope and path checks, sharing one event stream across mounts."""
    from datetime import datetime

    now = datetime.fromtimestamp(epoch).astimezone()
    current = environment_scope.current_environment_id()
    events = list(_events(home, epoch - 7 * 86400, epoch, current))
    if not events:
        return []
    rows = []
    for key, library in libraries.items():
        signals = WorkspaceSignals(library, key, current, now, events=events)
        rows.extend(dict(library=library.library_id, ref=path, hits=count)
                    for path, count in signals.hit_counts().items())
    return sorted(rows, key=lambda r: (-r["hits"], r["library"], r["ref"]))[:limit]
