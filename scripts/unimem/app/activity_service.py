"""Activity snapshot for the active environment. Never return raw audit events."""

from pathlib import PurePosixPath

import activation_policy
import audit_log
import environment_scope
from library_actions import mount_revision
import unimem_engine as engine
from unimem.app import control
from unimem.app.signals import ranked_hits

SCOPE_CONTRACT_VERSION = 1


def title_map(store, visible_layers=None):
    """Read through the live store so mount and environment visibility still apply."""
    titles = {}
    try:
        for item in store.list_entries(include_archived=True, include_expired=True):
            path = item.get("path")
            if path and item.get("title"):
                titles[path] = item["title"]
            if path and visible_layers is not None and item.get("layer") in engine.LAYER_DIRS:
                visible_layers[(store.library_id, path)] = item["layer"]
    except (OSError, ValueError, RuntimeError):
        return {}
    return titles


def destination(path):
    if path.startswith("user-managed/") and path.endswith(".md"):
        return {"entry": PurePosixPath(path).stem}
    return {"topic": path}


def reference(ref, key, event_library="", titles=None):
    """Resolve a qualified path without reusing a title across library boundaries."""
    owner, sep, path = ref.partition(":")
    if not sep:
        owner, path = "", ref
    selected = owner or event_library or key
    if selected == "personal":
        selected = "primary"
    names = titles or {}
    title = (names.get(ref) if owner else "") or (names.get(path) if selected == key else "")
    if title and owner and owner != "personal":
        title = f"{owner} · {title}"
    return dict(library=selected, path=path, title=title or ref, target=destination(path))


def recent_activity(summary, key, titles, libraries):
    """Resolve each reference strictly against its own mounted library."""
    maps = {key: titles}

    def target(event):
        ref = str(event.get("ref") or "")
        owner = audit_log._ref_library(event, ref)
        selected = "primary" if owner == "personal" else owner
        path = ref.split(":", 1)[-1]
        library = libraries.get(selected)
        if not library or library.store.library_id != owner:
            return None
        if selected not in maps:
            maps[selected] = title_map(library.store)
        title = maps[selected].get(path)
        if not title:
            return None
        if selected != key or "hits" in event:
            title = f"{library.label} · {title}"
        return reference(path, selected, titles={path: title})

    def meta(event):
        return {"client": str(event.get("client") or ""), "age": max(0, int(summary["now"] - event["t"]))}

    writes = [dict(item, **meta(row), archived=row.get("tool") == "memory_archive")
              for row in summary["recent_writes"] if (item := target(row))]
    queries = [dict(meta(row), query=str(row["query"]), hits=row.get("hits", 0))
               for row in summary["recent_queries"][:6]]
    hits = [dict(item, hits=row["hits"]) for row in summary["top_hits"] if (item := target(row))]
    return {"writes": writes[:6], "queries": queries, "hits": hits}


def health(library, titles):
    try:
        report = library.store.lint(include_evidence=True)
    except (ValueError, OSError, RuntimeError):
        return {"failed": True}
    writable = not library.is_readonly
    priority = {"error": 0, "warning": 1, "info": 2}
    rows = []
    rebuild = False
    for item in sorted(report["findings"], key=lambda r: (priority.get(r["severity"], 3), r["ref"])):
        path, check = item["ref"], item["check"]
        row = {name: item[name] for name in ("severity", "check", "detail", "hint")}
        target = destination(path)
        row.update(path=path, title=titles.get(path, path), target=target, evidence=item.get("evidence", {}))
        if writable and check in {"index-missing", "index-orphan"}:
            rebuild = True
        if writable and check != "index-orphan":
            if "entry" in target:
                row["edit"] = "edit"
            elif any(path.startswith(folder + "/") for folder in engine.LAYER_DIRS.values()):
                row["edit"] = "edit_topic"
                if check in {"missing-date", "stale-snapshot"}:
                    try:
                        topic = library.read_topic(path)
                    except (ValueError, OSError):
                        topic = None
                    if topic and topic.revision and not engine.is_date_expired(topic.valid_until):
                        row["verify"] = dict(revision=topic.revision, mount_revision=mount_revision(library),
                                             environment_id=environment_scope.current_environment_id(), topic=path)
        rows.append(row)
    return dict(rows=rows, entries=report["entries"], rebuild=rebuild, upkeep=writable,
                counts=report["summary"]["by_severity"])


def _clients(summary, home):
    recent = {c["client"]: c for c in summary["clients"]}
    rows = []
    configured = []
    try:
        for aid, spec in control.agent_specs(home=home).items():
            info = control.inspect_agent(aid, spec)
            if info["state"] in {"managed", "partial", "drifted"}:
                configured.append(info)
    except (ValueError, RuntimeError, OSError):
        configured = []
    for info in configured:
        status = ""
        for component in ("hooks", "instructions"):
            if component in info["components"]:
                ready = info["components"][component]["state"] == "managed"
                status = component + ("_ready" if ready else "_pending")
                break
        name = info["name"]
        rows.append(dict(name=name, status=status, activity=recent.pop(name, None)))
    rows.extend(dict(name=name, status="", activity=c) for name, c in recent.items())
    return rows


def _proposals(key, library):
    if key != "primary" or library.is_readonly:
        return None
    try:
        proposals = library.store.list_l0_proposals()
    except (ValueError, RuntimeError, OSError):
        return {"failed": True}
    return dict(count=len(proposals), titles=[p.get("title") or p["name"] for p in proposals[:3]])


def activity_state(key, libraries, filters, home=None):
    library = libraries[key]
    visible = {}
    titles = title_map(library.store, visible)
    try:
        summary = audit_log.summarize(home=home, visible_layers=visible, include_legacy=True,
                                      environment_id=environment_scope.current_environment_id())
        summary["top_hits"] = ranked_hits(libraries, summary["now"], home=home)
        recent = recent_activity(summary, key, titles, libraries)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RuntimeError):
        return {"library": key, "failed": True}

    today = summary["usage_today"]
    week = summary["usage_7d"]
    totals = {k: summary[k] for k in ("reads_today", "writes_today", "empty_searches_today",
                                     "checkpoints_today", "nudges_today")}
    totals["errors"] = sum(c["errors_today"] for c in summary["clients"])
    totals["tokens"] = today["tokens_total"] if today["by_tool"] else None
    return dict(library=key, filters=filters, now=summary["now"], recent=recent, today=totals,
                days=summary["daily"], legacy=summary.get("legacy"), ref_limit=audit_log.MAX_AUDIT_REFS,
                week={k: week[k] for k in ("by_layer", "by_tool", "tokens_total", "read_rate", "results_read",
                                           "results_returned", "read_ranks", "searches_without_read", "searches",
                                           "session_injections", "session_injection_tokens", "write_pipeline")},
                clients=_clients(summary, home), skill_only=activation_policy.skill_only(),
                health=health(library, titles), proposals=_proposals(key, library))
