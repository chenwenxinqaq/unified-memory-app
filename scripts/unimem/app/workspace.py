"""The same mount-scoped memory column and summary back the initial view and live search."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from itertools import chain

import environment_scope
from memory_entries import LAYERS
import unimem_engine as engine
from unimem.app import attention, sync_status
from unimem.app.browse import MemoryFilters, MemoryResults
from unimem.app.signals import WorkspaceSignals, environment_label

SCOPE_CONTRACT_VERSION = 1
GROUPS = ("L0", "L3", "L1", "L2", "L4")


@dataclass(frozen=True)
class Starter:
    layer: str
    title: str
    example: str
    body: str


# Keep titles blank in the editor. Examples are not facts to save as memories.
STARTERS = {
    "method": Starter("L1", "记一条可复用方法", "例如，导出周报前怎样核对数据",
                      "## 适用条件\n\n\n## 操作步骤\n\n1. \n\n## 验证结果\n\n"),
    "project": Starter("L3", "记录项目当前状态", "例如，产品发布前还需确认哪些事项",
                       "## 当前进展\n\n\n## 依据与确认日期\n\n\n## 下一步\n\n"),
}


class Overview:
    def __init__(self, key, library, items, signals, unreadable, *, now=None, agent_home=None):
        self.signals = signals
        self.layers = Counter()
        self.hits = self.attention = self.expired = 0
        self.unreadable = bool(unreadable)
        for item in items:
            if getattr(item, "status", "") == "archived":
                continue
            self.layers[item.layer] += 1
            signal = signals.for_item(item)
            self.hits += bool(signal.hits)
            self.attention += signal.attention
            self.expired += signal.expiration == "已过期"
        self.health = sync_status.library_health(key, library)
        self.current = environment_scope.current_environment_id()
        self.now = (now or datetime.now().astimezone()).timestamp()
        self.extra, self.archives, incomplete = attention.collect(
            key, library, self.health, items, signals, agent_home=agent_home)
        self.unreadable |= incomplete
        self.attention += len(self.extra)

    def tasks(self, key, filters):
        return [task for task in self.extra
                if task.library == key and task.visible(filters, self.current, self.now)]


def through_lens(filters, signals, topics, entries):
    if not filters.lens:
        return topics, entries

    def keep(item):
        signal = signals.for_item(item)
        return signal.attention if filters.lens == "attention" else bool(signal.hits)

    return ({path: item for path, item in topics.items() if keep(item)}, [item for item in entries if keep(item)])


def _read(key, library, agent_home, current, now):
    try:
        entries, unreadable = library.list()
    except (ValueError, OSError):
        entries, unreadable = [], ["user-managed/"]
    try:
        _, topics = library.read_index(enrich=True, unreadable=unreadable)
    except (ValueError, OSError):
        topics = {}
        unreadable.append("MEMORY.md")
    available = MemoryFilters()
    items = [item for item in chain(topics.values(), entries) if available.accepts(item, library, current)]
    signals = WorkspaceSignals(library, key, current, now, home=agent_home, items=items)
    overview = Overview(key, library, items, signals, unreadable, now=now, agent_home=agent_home)
    return overview, entries, topics, unreadable


def _summary(key, overview):
    return {"library": key, "current": overview.current, "layers": dict(overview.layers),
            "attention": overview.attention, "hits": overview.hits, "expired": overview.expired,
            "incomplete": overview.unreadable, "clients": overview.signals.active_clients}


def summary_state(key, library, agent_home=None):
    """Avoid scoring and transferring results for a background navigation update."""
    current = environment_scope.current_environment_id()
    overview, _, _, _ = _read(key, library, agent_home, current, datetime.now().astimezone())
    return _summary(key, overview)


def _stamp(item, sort, now):
    created = sort == "created" or engine.is_newly_created(item.created_at, item.updated_at)
    value = (item.created_at if sort == "created" else item.updated_at) or item.updated_at or item.created_at
    if not value:
        return None
    try:
        dt, time = engine.parse_timestamp(value)
        iso = dt.isoformat(timespec="seconds") if time else dt.date().isoformat()
        return {"at": iso, "created": created, "fresh": (now - dt).total_seconds() <= 86400}
    except ValueError:
        return {"at": value, "created": created, "fresh": False}


def _row(kind, item, results, signals, current, now, order):
    user = kind == "user"
    owner = item.environment_id
    signal = signals.for_item(item)
    return {
        "target": {"entry": item.name} if user else {"topic": item.path},
        "title": item.title, "description": item.description or "", "layer": item.layer,
        "owner": owner, "local": results.role == "personal" and bool(owner) and owner == current,
        "device": environment_label(owner) if owner else "",
        "via": results.matched_via.get(id(item), ""), "date": _stamp(item, order, now),
        "signal": signal.summary(),
    }


def column_state(key, library, filters, results, signals, current, now, *, tasks=(), incomplete=False):
    """Return only fields used by this column. Never include bodies or candidate scores."""
    groups = {}
    grouped = filters.layout == "layer" or (not filters.layout and not filters.q and filters.order != "hits")
    if grouped:
        groups = {code: [] for code in GROUPS}
    else:
        groups[""] = []
    for _, kind, item in results.rows:
        groups[item.layer if grouped else ""].append(_row(kind, item, results, signals, current, now, filters.order))
    first = next((group[0] for group in groups.values() if group), None)
    first_cites = first and results.rows[0][1] == "index" and first["target"].get("topic") == results.rows[0][2].path
    allowed = [layer for layer in LAYERS if layer in getattr(library, "allowed_layers", LAYERS)]
    local = library.role == "personal"
    data = {
        "library": key, "current": current, "filters": filters.params(), "order": filters.order,
        "groups": [{"layer": layer, "rows": rows} for layer, rows in groups.items() if rows],
        "terms": list(results.terms), "fuzzy": results.fuzzy_only and not results.matched_via,
        "cited": [{"topic": row.path, "title": row.title} for row in results.cited],
        "first_cites": bool(first_cites),
        "layers": {layer: results.layers[layer] for layer in [""] + allowed},
        "windows": {w: results.windows[w] for w in ("", "7d", "expired") if w != "expired"
                    or results.windows[w] or filters.window == w},
        "sources": {s: results.sources[s] for s in ("all", "index", "user", "archived")}
        if local or results.notes or results.archived or filters.source != "all" or filters.status != "active" else {},
        "scopes": [s for s in ("", "local", "global", "other") if s != "local" or local or filters.env == s],
        "tasks": [task.snapshot() for task in tasks], "total": len(results.rows) + len(tasks),
        "incomplete": incomplete, "personal": local, "archived": bool(results.archived),
        "can_create": not library.is_readonly and filters.env != "other",
    }
    if not data["total"] and data["can_create"]:
        data["starters"] = {name: item.layer for name, item in STARTERS.items() if item.layer in allowed}
    return data


def library_state(key, library, filters, agent_home=None):
    now = datetime.now().astimezone()
    current = environment_scope.current_environment_id()
    overview, entries, topics, unreadable = _read(key, library, agent_home, current, now)
    visible = {p: t for p, t in topics.items() if filters.accepts(t, library, current)}
    entries = [note for note in entries if filters.accepts(note, library, current)]
    candidates, entries = through_lens(filters, overview.signals, visible, entries)
    results = MemoryResults(library, candidates, entries, filters, now, signals=overview.signals)
    data = column_state(key, library, filters, results, overview.signals, current, now,
                        tasks=overview.tasks(key, filters), incomplete=overview.unreadable)
    data.update(overview=_summary(key, overview), unreadable=unreadable)
    return data, overview
