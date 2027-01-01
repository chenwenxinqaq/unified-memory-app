"""Personal import queue, visible comparisons, and revision-checked approval."""

import difflib
from pathlib import Path
import re

import entry_fields
import environment_scope
from memory_entries import InvalidEntry, LAYERS, MAX_BODY_CHARS, MAX_DESC_CHARS, MAX_TITLE_CHARS, validate_common_fields
import memory_import
import unimem_engine as engine

SCOPE_CONTRACT_VERSION = 1
IMPORT_PROVENANCE_RE = re.compile(r"^> 来源：.+，原日期 .+$")


def _previous(library, item, body):
    path = item["previously_approved"]
    try:
        current = library.read_topic(path)
    except (ValueError, OSError):
        current = None
    if not current or current.environment_id != environment_scope.current_environment_id():
        return {"changed": True}
    if current.revision == item.get("target_revision"):
        return {"changed": False, "path": path}
    diff = difflib.unified_diff(current.body.splitlines(), body.splitlines(), lineterm="", fromfile="old", tofile="new")
    return {"changed": True, "path": path, "title": current.title, "diff": list(diff)}


def _similar(library, name, title, description):
    try:
        hits = library.store.similar_entries(f"{title} {description}", exclude_name=name, limit=3)
        return [dict(path=hit["path"], title=hit.get("title") or hit["path"], layer=hit.get("layer", ""))
                for hit in hits if hit.get("path") and not hit["path"].startswith("user-managed/")
                and hit.get("environment_id") == environment_scope.current_environment_id()]
    except (ValueError, OSError, RuntimeError):
        return []


def _candidate(library, item, draft):
    review = {k: draft.get(k, item.get(k, "")) for k in ("title", "description", "body")}
    review.update(id=item["id"], revision=memory_import.revision(item), layer=draft.get("layer", ""),
                  retry=bool(draft), merge=draft.get("merge_target", ""),
                  aliases=item.get("aliases", []), keywords=item.get("keywords", []),
                  origin=[item[k] for k in ("source", "source_detail", "source_date", "thread_id") if item.get(k)])
    if item.get("previously_approved"):
        review["prior"] = _previous(library, item, review["body"])
    else:
        review["similar"] = _similar(library, item["id"], review["title"], review["description"])
    return review


def inbox_state(library, client, selected="", q="", draft=None):
    """Do not send unselected bodies, thread IDs, receipts or unrelated environment data."""
    if library.role != "personal" or library.is_readonly or client not in memory_import.CLIENTS:
        return {"error": "导入候选只能归入个人库。"}
    try:
        entries = memory_import.pending(library.root, client)
        item = memory_import.read_candidate(library.root, client, selected) if selected else None
    except (OSError, ValueError) as exc:
        return {"error": str(exc)}
    search = q.casefold()
    rows = [dict(id=r["id"], title=r["title"], date=r["source_date"][:10]) for r in entries
            if not search or search in " ".join((r["title"], r["body"], r["thread_id"])).casefold()]
    return {
        "client": client, "clients": memory_import.CLIENTS, "q": q,
        "automatic": client in memory_import.AUTOMATIC_CLIENTS, "total": len(entries), "rows": rows,
        "candidate": _candidate(library, item, draft or {}) if item else None,
        "limits": dict(title=MAX_TITLE_CHARS, description=MAX_DESC_CHARS, text=memory_import.MAX_TEXT),
        "layers": [key for key in LAYERS if key in library.allowed_layers],
    }


def _strip_import_provenance(body):
    lines = body.rstrip().split("\n")
    while lines and IMPORT_PROVENANCE_RE.match(lines[-1].strip()):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    cleaned = "\n".join(lines)
    return cleaned if cleaned.strip() else body.strip()


def approve_import(library, client, import_id, revision, draft, merge_target=""):
    """File one reviewed candidate into the library, record its receipt, return the topic path."""
    if library.role != "personal" or library.is_readonly:
        raise InvalidEntry("导入候选只能归入个人库。")
    with memory_import.review_lock(library.root, client):
        item = memory_import.read_candidate(library.root, client, import_id)
        if revision != memory_import.revision(item):
            raise InvalidEntry("导入原文已更新，请重新核对。")
        environment_id = environment_scope.current_environment_id()

        def local_target(path):
            target = library.read_topic(path, index)
            if target.environment_id != environment_id:
                raise InvalidEntry("导入候选只能合并或更新当前环境专属的条目。")
            return target

        # Browsers submit textarea content with CRLF line endings.
        normalized_body = _strip_import_provenance(draft["body"].replace("\r\n", "\n").replace("\r", "\n"))
        terms = {k: item[k] for k in entry_fields.LIMITS if k in item}
        unchanged = (draft["title"] == item["title"] and draft["description"] == item.get("description", "")
                     and normalized_body == item["body"].strip())
        writer = "import" if unchanged else "user"
        merge_target = str(merge_target or "").strip()
        original_date = item["source_date"] or "未知"
        session = f'，会话 {item["thread_id"]}' if item["thread_id"] else ""
        provenance = f'> 来源：{item["source"]}，原日期 {original_date}{session}'
        if "environment_id" in item:
            # Separate pasted drafts and files with identical modification times.
            provenance += f'，导入编号 {import_id}'
        _, index = library.read_index(enrich=False)
        prior = item.get("previously_approved")
        separate = merge_target == ":new:"
        if merge_target and not separate:
            if merge_target not in index:
                raise InvalidEntry("所选合并目标已不在索引中，请刷新后重试。")
            current = local_target(merge_target)
            validate_common_fields(
                current.layer,
                current.title,
                current.description,
                normalized_body,
                body_limit=MAX_BODY_CHARS,
            )
            merged_body = current.body
            if provenance not in merged_body.splitlines():
                addition = f"## 导入补充 · {draft['title'] or item['title']}\n\n{normalized_body}\n\n{provenance}"
                merged_body = f"{merged_body.rstrip()}\n\n{addition}"
            saved = library.save_topic(
                current.path,
                current.revision,
                current.layer,
                current.title,
                current.description,
                merged_body,
                entry_type=current.entry_type,
                verified_at=current.verified_at,
                valid_until=current.valid_until,
                body_limit=max(MAX_BODY_CHARS, len(merged_body) + 16),
                **entry_fields.merged_terms(entry_fields.from_entry(current), terms), _writer=writer,
            )
            # This topic now holds multiple sources. The receipt must never
            # authorize replacing it on a subsequent source refresh.
            memory_import.mark_approved(library.root, client, item, saved)
            return saved
        draft = dict(draft, body=normalized_body)
        validate_common_fields(**draft)
        body = f'{draft["body"]}\n\n{provenance}'
        # A separate copy gets a deterministic slug for retries. Only an exact
        # match can recover a completed write with a missing receipt. A provenance
        # line alone may also belong to a later manual edit or merged article.
        slug = Path(prior).stem if prior else item["id"]
        if separate:
            slug = f'{item["id"]}-{revision[:12]}'
        target = f'{engine.LAYER_DIRS[draft["layer"]]}/{slug}.md'
        existing = local_target(target) if target in index else None
        if (existing and existing.body == body.strip() and existing.title == draft["title"]
                and existing.description == (draft["description"].strip() or draft["title"])
                and all(getattr(existing, k) == tuple(v) for k, v in terms.items())):
            saved, saved_revision = target, existing.revision
        elif prior and not separate:
            current = local_target(prior) if prior in index else None
            if not current or item.get("target_revision") != current.revision:
                raise InvalidEntry("原条目已变化或缺少上次归层版本。请核对后选择追加或另存，原内容已保留。")
            saved, saved_revision = library.save_topic(
                prior, current.revision, draft["layer"], draft["title"], draft["description"],
                body, body_limit=MAX_BODY_CHARS + len(provenance) + 2, with_revision=True,
                **terms, _writer=writer,
            )
        else:
            # The same stop can also leave the file without its index line.
            library.discard_unindexed_topic(slug, expected_body=body, expected_layer=draft["layer"])
            # The draft was checked against the normal limit; the source line is added on top of it.
            saved, saved_revision = library.save_topic(
                "", "", draft["layer"], draft["title"], draft["description"], body,
                slug=slug, scope="local", body_limit=MAX_BODY_CHARS + len(provenance) + 2, with_revision=True,
                **terms, _writer=writer,
            )
        memory_import.mark_approved(library.root, client, item, saved, target_revision=saved_revision)
    return saved
