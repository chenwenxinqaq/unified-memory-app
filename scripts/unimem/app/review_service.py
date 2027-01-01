"""Version-bound L0 review and edit previews. No CSRF tokens or rendered content."""

import difflib
from hashlib import sha256
import json

import environment_scope
from library_actions import mount_revision
import l0_guard
from memory_entries import MAX_DESC_CHARS, MAX_TITLE_CHARS, validate_common_fields
import unimem_engine as engine

SCOPE_CONTRACT_VERSION = 1
_EDIT_FIELDS = ("title", "description", "body")
_ATTRIBUTES = ("environment_id", "valid_until", "verified_at", "layer", "title", "description", "aliases", "keywords")


def review_fields(key, library, filters=None):
    fields = {"library": key, "mount_revision": mount_revision(library),
              "environment_id": environment_scope.current_environment_id()}
    if filters is not None:
        fields["return_review"] = "1"
        fields.update({"return_" + name: value for name, value in filters.items()})
    return fields


def _proposal(library, proposal_id):
    store = library.store
    if store.role != "personal" or "L0" not in store.allowed_layers:
        raise ValueError("当前库未开放 L0 提案审核。")
    item = l0_guard.read_proposal(store.root, proposal_id)
    if not store._proposal_source_allowed(item):
        raise ValueError("当前库未开放提案来源层。")
    return item


def _baseline(store, proposal):
    """Only display the version the proposal was actually based on."""
    rel, layer, _ = store._current_entry_path(proposal["name"], user_managed=False)
    if rel != proposal["base_path"]:
        raise ValueError("原记忆的位置已变化。")
    l0_guard.check_proposal_index(store.root, proposal)
    if not rel:
        return {}
    path = store._entry_path(rel)
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != proposal.get("base_digest"):
        raise ValueError("原记忆的内容已变化。")
    meta, body = engine.parse_frontmatter(raw.decode("utf-8"))
    store._check_owner(meta)
    store._check_expected_updated(proposal.get("base_updated_at"), meta, path)
    return {**meta, "layer": layer, "body": body, "title": meta.get("title") or engine.extract_title(body, path.stem)}


def _body(content, title):
    # Drop only a redundant generated H1. An intentional custom H1 is content.
    first, _, rest = content.strip().partition("\n")
    return rest.strip() if first == f"# {title}" else content.strip()


def _normalized_edit(fields, proposal):
    if not all(key in fields for key in _EDIT_FIELDS):
        raise ValueError("修订缺少标题、摘要或正文，请重新预览。")
    title = fields["title"].strip()
    description = fields["description"].strip()
    if not description:
        raise ValueError("请填写修订后的检索摘要。")
    body = engine.strip_generated_header(fields["body"].replace("\r\n", "\n").replace("\r", "\n"))
    body = _body(body, proposal["title"])
    validate_common_fields("L0", title, description, body, proposal.get("verified_at"), proposal.get("valid_until"))
    return {"title": title, "description": description, "body": body}


def _preview_digest(library, proposal, edit):
    # Revision covers the staged target, base_digest, scope and extended fields.
    payload = {"mount": mount_revision(library), "environment": environment_scope.current_environment_id(),
               "proposal": {**proposal, **edit}}
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def review_proposal(key, library, fields, *, filters=None):
    """Return (preview state, digest) for preview, a store receipt for approve/reject."""
    if key != "primary" or library.is_readonly or library.store.mode != "rw":
        raise ValueError("仅可在可写个人库审核 L0 提案。")
    item = _proposal(library, fields.get("proposal_id", ""))
    revision = fields.get("revision", "")
    if not revision or revision != item["revision"]:
        raise ValueError("该 L0 提案版本已变化，请刷新后重新核对。")
    op = fields.get("op")
    if op == "reject":
        return library.store.reject_l0_proposal(item["id"], revision=revision)
    if op not in {"preview", "approve"}:
        raise ValueError("未知的 L0 审核操作。")
    edit = {}
    if op == "preview" or "preview_digest" in fields or any(k in fields for k in _EDIT_FIELDS):
        edit = _normalized_edit(fields, item)
        digest = _preview_digest(library, item, edit)
        if op == "preview":
            return _proposal_state(key, library, item, filters, edit, digest), digest
        if fields.get("preview_digest") != digest:
            raise ValueError("修订内容与预览不一致，请重新预览差异后再批准。")
        if edit == {"title": item["title"], "description": item["description"],
                    "body": _body(item["body"], item["title"])}:
            # Merely opening a preview must not reassign authorship to the reviewer.
            edit = {}
    return library.store.approve_l0_proposal(item["id"], revision=revision, **edit)


def proposal_state(key, library, proposal_id, *, filters=None):
    return _proposal_state(key, library, _proposal(library, proposal_id), filters)


def _attributes(meta):
    return {key: meta[key] for key in _ATTRIBUTES if key in meta}


def _proposal_state(key, library, item, filters=None, edit=None, digest=""):
    target = {**item, **(edit or {})}
    body = _body(target["body"], target["title"])
    stale = False
    try:
        before = _baseline(library.store, item)
    except (ValueError, OSError):
        if edit:
            raise ValueError("无法核对提案基于的原记忆或索引版本，请重新提议。")
        stale = True
        before = {}
    prior = _body(before.get("body", ""), before.get("title", ""))
    writable = key == "primary" and not library.is_readonly and library.store.mode == "rw"
    state = {
        "id": item["id"], "title": target["title"], "client": item.get("client", ""),
        "action": "create" if not item.get("base_path") else "move" if item.get("migrated_from") else "update",
        "stale": stale, "writable": writable,
    }
    if writable:
        state["fields"] = {**review_fields(key, library, filters), "proposal_id": item["id"],
                           "revision": item["revision"]}
    if not stale:
        state.update(before=_attributes(before), after=_attributes(target),
                     diff=list(difflib.unified_diff(prior.splitlines(), body.splitlines(),
                                                    fromfile="current", tofile="proposal", lineterm="", n=3)))
        if writable:
            state.update(body=body, limits={"title": MAX_TITLE_CHARS, "description": MAX_DESC_CHARS})
        if edit:
            state.update(edit=edit, preview_digest=digest)
    return state


def proposals_state(key, library):
    return {"library": key, "cards": [_proposal_state(key, library, p) for p in library.store.list_l0_proposals()]}
