"""One authorized document from one live mount. Do not run search or build a second list."""

from datetime import datetime
from pathlib import Path

import entry_fields
import environment_scope
from library_actions import mount_revision
from memory_entries import TopicEntry
import unimem_engine as engine
import upkeep
from .activity_service import reference
from .browse import VisibleTopicLinks
from .documents import document
from .review_service import proposal_state
from .sharing import share_state
from .signals import WorkspaceSignals
from .sync_status import library_health
from .upkeep_service import suggestion_state

SCOPE_CONTRACT_VERSION = 1


def scope_target(item, library, key):
    """Return the only permitted quick change, or None for review-only items."""
    if (not isinstance(item, TopicEntry) or not item.revision or not item.path
            or key != "primary" or library.role != "personal" or library.is_readonly
            or item.layer not in {"L1", "L2", "L3"} or item.layer not in library.allowed_layers
            or not environment_scope.is_visible(item.environment_id)):
        return None
    return "global" if item.environment_id else "local"


def scope_info(item, library, key):
    if not environment_scope.matches(item.environment_id, role=library.role):
        return {"mode": "foreign"}
    target = scope_target(item, library, key)
    if target:
        hints = target == "global" and environment_scope.has_local_hints(item.title, item.description, item.body)
        return {"mode": "change", "target": target, "local_hints": bool(hints)}
    if item.layer == "L4":
        return {"mode": "archive"}
    if library.role == "shared":
        return {"mode": "readonly" if library.is_readonly else "shared"}
    if item.layer == "L0" and not library.is_readonly:
        return {"mode": "constraint"}
    return {"mode": "fixed"}


def related_entries(key, items):
    rows = []
    for item in items:
        ref = str(item.get("ref") or "").strip()
        if not ref:
            continue
        row = reference(ref, key)
        if row["library"] != key:
            row["path"] = ref
        row["title"] = item.get("title") or row["path"]
        rows.append(row)
    return rows


def versions_state(versions):
    return [{key: row.get(key) for key in ("version", "saved_at", "reason", "chars")} for row in versions]


def dates(item):
    def stamp(value, key):
        try:
            dt, timed = engine.parse_timestamp(value)
        except ValueError:
            return {"at": value or "", "key": key, "label": value or ""}
        return {"key": key, "at": dt.isoformat(timespec="seconds") if timed else dt.date().isoformat(),
                "label": dt.strftime("%Y-%m-%d %H:%M" if timed else "%Y-%m-%d")}

    created, updated = item.created_at, item.updated_at
    if not (created or updated):
        return []
    if not created or not updated or engine.is_newly_created(created, updated):
        return [stamp(updated or created, "written")]
    return [stamp(updated, "updated"), stamp(created, "created")]


def properties(item, signal, library, key):
    author = getattr(item, "updated_by", "")
    source = entry_fields.AUTHORS.get(author) if signal.source_kind in ("declared", "unverified") else signal.source
    return {"owner": item.environment_id, "scope": scope_info(item, library, key),
            "verified": item.verified_at, "until": item.valid_until, "source": source,
            "source_kind": signal.source_kind,
            "signal": signal.summary(), "attention": signal.attention,
            "aliases": list(item.aliases), "keywords": list(item.keywords)}


def _actions(data, item, library, key, signal):
    if library.is_readonly or data["foreign"]:
        return
    user = data["note"]
    data["writable"] = True
    data["fields"] = {
        "library": key, "mount_revision": mount_revision(library), "revision": item.revision,
        **{"return_" + k: v for k, v in data["filters"].items()},
    }
    data["verify"] = (item.layer != "L4" and signal.expiration != "已过期" and not data["archived"])
    if user:
        data["archive"] = "restore" if data["archived"] else "archive"
    elif item.layer != "L4" and "L4" in library.allowed_layers:
        data["archive"] = "archive_topic"


def _review(data, kind, item_id, library, agent_home):
    key, filters = data["library"], data["filters"]
    if kind == "proposal":
        data["card"] = proposal_state(key, library, item_id, filters=filters)
    elif kind == "upkeep":
        data["card"] = suggestion_state(key, library, item_id, agent_home=agent_home, filters=filters)
    else:
        data["health"] = library_health(key, library)
    return {**data, "kind": kind}


def canonical_topic(library, topics, key, path):
    owner, sep, rel = path.partition(":")
    if sep and (owner == key or (key == "primary" and owner == "personal")):
        path = rel
    return library._canonical_topic_path(path, topics)


def read_failure(exc):
    if isinstance(exc, FileNotFoundError):
        return "missing"
    if isinstance(exc, OSError):
        return "unreadable"
    return {"条目不在索引中。": "absent", "找不到对应的记忆 Markdown 文件。": "missing",
            "条目路径无效。": "invalid"}.get(str(exc), "format")


def reader_state(libraries, key, filters, entry, topic_path, review, raw, agent_home=None):
    library = libraries[key]
    current = environment_scope.current_environment_id()
    data = {"library": key, "current": current, "filters": filters.params(), "raw": raw}
    if review:
        kind, item_id = review
        data["selected"] = kind + ":" + item_id
        try:
            return _review(data, kind, item_id, library, agent_home)
        except (ValueError, OSError, RuntimeError):
            return {**data, "kind": "unavailable"}
    note = bool(entry.name)
    target = {"entry": entry.name} if note else {"topic": topic_path}
    data.update(selected="entry:" + entry.name if note else "topic:" + topic_path, target=target)
    try:
        _, topics = library.read_index(enrich=False)
    except (ValueError, OSError):
        topics = {}
    try:
        item = entry if note else library.read_topic(canonical_topic(library, topics, key, topic_path), topics)
        foreign = not environment_scope.matches(item.environment_id, role=library.role, current=current)
        if foreign and (filters.env != "other" or not environment_scope.valid_id(item.environment_id)):
            owner = item.environment_id if environment_scope.valid_id(item.environment_id) else ""
            return {**data, "kind": "restricted", "owner": owner}
        if not note:
            data["target"] = {"topic": item.path}
        visible = VisibleTopicLinks(library, topics, filters, current)
        now = datetime.now().astimezone()
        signal = WorkspaceSignals(library, key, current, now, home=agent_home, items=[item]).for_item(item)
        detail = item.body if note else item.markdown
        path = "user-managed/" + item.name + ".md" if note else item.path
        content = ({"raw": item.markdown() if note else detail} if raw else
                   document(detail, path, library.root, visible, {"library": key, **data["filters"]}, skip_h1=item.title))
        state = {**data, **properties(item, signal, library, key), "kind": "memory",
                 "title": item.title, "description": item.description, "layer": item.layer, "path": path,
                 "note": note, "archived": note and item.status != "active", "dates": dates(item),
                 "foreign": foreign, "content": content, "copy": detail}
        _actions(state, item, library, key, signal)
        if not note and not foreign:
            links, backlinks = library.topic_links(path, detail)
            slug = Path(path).stem
            state.update(slug=slug, links=related_entries(key, links), backlinks=related_entries(key, backlinks),
                         versions=versions_state(library.topic_versions(slug)), share=share_state(libraries, key, item))
            if filters.lens == "attention" and signal.attention:
                try:
                    for row in upkeep.suggestion_summaries(library.store, audit_home=agent_home):
                        if row["kind"] == "archive_stale" and row["target_path"] == path:
                            state["suggestion"] = row["id"]
                            break
                except (OSError, ValueError, RuntimeError):
                    state["check_failed"] = True
        return state
    except (ValueError, OSError) as exc:
        return {**data, "kind": "error", "reason": read_failure(exc), "label": library.label}
