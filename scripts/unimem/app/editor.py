"""Prepare authorized editor inputs and semantic Markdown previews."""

from datetime import datetime
import secrets

import audit_log
import entry_fields
import environment_scope
from library_actions import mount_revision
from memory_entries import LAYERS, MAX_BODY_CHARS, MAX_DESC_CHARS, MAX_TITLE_CHARS
import secret_guard
import unimem_engine as engine

from .browse import MemoryFilters, VisibleTopicLinks
from .documents import document
from .reader import canonical_topic, read_failure

SCOPE_CONTRACT_VERSION = 1

EDITORS = {"new", "edit", "edit_topic", "edit_index"}


def editor_state(library, key, filters, mode, entry, path="", *, topic_draft=None, index_draft=None,
                 draft_scope="", draft_memory_scope="", draft_slug="", retry=False):
    """Nothing editable crosses the boundary until the live item and its mount are checked."""
    data = {"library": key, "label": library.label, "mode": mode, "filters": filters.params(), "retry": retry}
    if mode == "edit_index" and library.allowed_layers != set(LAYERS):
        return {**data, "blocked": "partial"}
    if library.is_readonly:
        return {**data, "blocked": "readonly"}
    fields = {"library": key, "mount_revision": mount_revision(library),
              **{"return_" + k: v for k, v in filters.params().items()}}
    data["limits"] = {"body": MAX_BODY_CHARS, "title": MAX_TITLE_CHARS, "description": MAX_DESC_CHARS}
    if mode == "edit_index":
        try:
            content, revision = index_draft if index_draft is not None else library.read_index_with_revision()
        except (OSError, ValueError):
            return {**data, "blocked": "index"}
        return {**data, "body": content, "path": str(library.index), "fields": {**fields, "revision": revision}}

    shared = library.role == "shared"
    fresh = mode == "new"
    if mode == "edit_topic":
        try:
            _, topics = library.read_index(enrich=False)
            selected = library.read_topic(canonical_topic(library, topics, key, path), topics)
        except (ValueError, OSError) as exc:
            # If an item disappeared, keep only the user's own failed POST, never a new file.
            if topic_draft is None:
                return {**data, "blocked": "topic", "path": path, "reason": read_failure(exc)}
            selected = topic_draft
        target = {"topic": selected.path}
    elif mode == "edit":
        if not entry.name or shared or not library.allow_user_managed:
            return {**data, "blocked": "invalid"}
        selected = entry
        target = {"entry": entry.name}
    elif fresh:
        selected, target = entry, {}
    else:
        return {**data, "blocked": "invalid"}

    owner = selected.environment_id
    current = environment_scope.current_environment_id()
    if not fresh and not environment_scope.matches(owner, role=library.role, current=current):
        valid = environment_scope.valid_id(owner)
        return {**data, "blocked": "foreign", "owner": owner if valid else "", "target": target}

    item = topic_draft or selected
    layer = item.layer if not fresh or topic_draft or entry.title or entry.body else filters.layer or "L1"
    can_choose = fresh and not shared and library.allow_user_managed
    scope = "user" if mode == "edit" or (can_choose and (draft_scope or filters.source) == "user") else "index"
    initial = "local" if fresh or owner else "global"
    memory_scope = draft_memory_scope if draft_memory_scope in ("local", "global") else initial
    fields.update(revision=item.revision, entry_type=item.entry_type if not fresh else "",
                  orig_topic=target.get("topic", ""), name=target.get("entry", ""))
    if not can_choose:
        fields["scope"] = scope
    if can_choose:
        fields["create_id"] = "entry-" + secrets.token_hex(10)
    data.update(fields=fields, allow_notes=can_choose, scope=scope, current=current,
                memory_scope="global" if shared else memory_scope, shared=shared, target=target,
                title=item.title, description=item.description, body=item.body, layer=layer, slug=draft_slug,
                layers=[k for k in LAYERS if k in library.allowed_layers],
                verified_at=item.verified_at, valid_until=item.valid_until,
                aliases=list(item.aliases), keywords=list(item.keywords), terms=entry_fields.settings(library.root)["terms"])
    if mode == "edit":
        _, updated, _ = engine.format_relative_zh(entry.updated_at, now_dt=datetime.now().astimezone())
        data.update(path=f"user-managed/{entry.name}.md", status=entry.status, type=entry.resolved_type(),
                    updated=updated or entry.updated_at)
    elif mode == "edit_topic":
        data.update(path=selected.path, type=item.entry_type)
    return data


def preview_state(library, key, fields):
    body = fields.get("body", "")
    title = fields.get("title", "").strip()
    description = fields.get("description", "").strip()
    try:
        _, topics = library.read_index(enrich=False)
    except (ValueError, OSError):
        topics = {}
    visible = VisibleTopicLinks(library, topics, MemoryFilters(), environment_scope.current_environment_id())
    content = document(body, fields.get("orig_topic") or "MEMORY.md", library.root, visible, {"library": key},
                       skip_h1=title, include_toc=False) if body.strip() else None
    findings = secret_guard.find_secrets(title, description, body)
    return {"content": content, "chars": len(body), "tokens": audit_log.estimate_tokens(body),
            "warnings": findings[:3], "total_warnings": len(findings)}
