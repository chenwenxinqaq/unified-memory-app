"""Render the same server-owned review target in the inspector and standalone pages."""

import difflib
from hashlib import sha256
from html import escape
import json

import environment_scope
from library_actions import mount_revision
import l0_guard
from markdown_render import hidden, query
from memory_entries import MAX_DESC_CHARS, MAX_TITLE_CHARS, validate_common_fields
from ui.activity import _ref_link
from unimem.app.activity_service import title_map
import unimem_engine as engine
import upkeep


UPKEEP_KIND_LABELS = {
    "merge_duplicate": "合并重复",
    "archive_stale": "归档过期",
    "trim_oversized": "精简超长",
    "rebuild_index": "修复索引",
}
_EDIT_FIELDS = ("title", "description", "body")


def _render_diff_box(diff_text, empty_msg="与当前生效版本无差异。"):
    rows = []
    added = removed = 0
    for index, line in enumerate(diff_text.splitlines()):
        if index < 2 and line.startswith(("+++ ", "--- ")):
            continue
        if line.startswith("@@"):
            if rows:
                rows.append('<div class="diff-line diff-ctx" aria-label="中间有未改动的行">…</div>')
            continue
        elif line.startswith("+"):
            added += 1
            cls = "diff-add"
        elif line.startswith("-"):
            removed += 1
            cls = "diff-del"
        else:
            cls = "diff-ctx"
        rows.append(f'<div class="diff-line {cls}">{escape(line)}</div>')
    if not rows:
        return f'<p class="field-hint">{escape(empty_msg)}</p>'
    summary = " · ".join(label for count, label in ((added, f"新增 {added} 行"), (removed, f"移除 {removed} 行")) if count)
    return (f'<div class="review-diff-label">变更对比<span>{summary}</span></div>'
            f'<div class="diff-view" tabindex="0" aria-label="变更对比">{"".join(rows)}</div>')


def review_fields(token, key, library, return_fields=""):
    mount = return_fields or hidden("mount_revision", mount_revision(library))
    return (hidden("csrf", token) + hidden("library", key) + mount
            + hidden("environment_id", environment_scope.current_environment_id())
            + (hidden("return_review", "1") if return_fields else ""))


def _action(endpoint, fields, op, label, *, primary=False):
    css = "btn-primary" if primary else "btn-ghost"
    return (f'<form method="post" action="/{endpoint}#feedback">{fields}{hidden("op", op)}'
            f'<button type="submit" class="btn {css} btn-compact">{label}</button></form>')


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


def review_proposal(token, key, library, fields, *, return_fields=""):
    """Return (preview HTML, digest) for preview, a store receipt for approve/reject."""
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
            return _proposal_card(token, key, library, item, return_fields, edit, digest), digest
        if fields.get("preview_digest") != digest:
            raise ValueError("修订内容与预览不一致，请重新预览差异后再批准。")
        if edit == {"title": item["title"], "description": item["description"],
                    "body": _body(item["body"], item["title"])}:
            # Merely opening a preview must not reassign authorship to the reviewer.
            edit = {}
    return library.store.approve_l0_proposal(item["id"], revision=revision, **edit)


def _scope(meta):
    owner = meta.get("environment_id")
    return f"仅本机 · {owner}" if owner else "跨环境通用"


def _attributes(before, after):
    fields = (("适用范围", _scope), ("有效期", lambda m: m.get("valid_until") or "长期有效"),
              ("核实日期", lambda m: m.get("verified_at") or "尚未核实"),
              ("层级", lambda m: m.get("layer") or "L0"), ("标题", lambda m: m.get("title", "")),
              ("检索摘要", lambda m: m.get("description", "")),
              ("别名", lambda m: "、".join(m.get("aliases") or ())),
              ("关键词", lambda m: "、".join(m.get("keywords") or ())))
    rows = []
    for label, get in fields:
        old = get(before) if before else ""
        new = get(after)
        if (not old and not new) or (label == "标题" and (not before or old == new)):
            continue
        change = bool(before) and old != new
        value = escape(new or "无")
        if change:
            value = (f'<span class="review-before">{escape(old or "无")}</span> → '
                     f'<strong class="review-after">{value}</strong>')
        css = ' class="changed"' if change else ""
        ui_label = " data-ui-label" if label in {"适用范围", "有效期", "核实日期"} else ""
        rows.append(f"<div{css}><dt>{label}</dt><dd{ui_label}>{value}</dd></div>")
    return '<dl class="review-metadata">' + "".join(rows) + "</dl>"


def render_proposal_card(token, key, library, proposal_id, *, return_fields=""):
    return _proposal_card(token, key, library, _proposal(library, proposal_id), return_fields)


def _proposal_card(token, key, library, item, return_fields="", edit=None, digest=""):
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
    diff = "\n".join(difflib.unified_diff(
        prior.splitlines(), body.splitlines(), fromfile="当前正文", tofile="修订后正文" if edit else "拟生效正文",
        lineterm="", n=3,
    ))
    action = "新增约束" if not item.get("base_path") else ("移至 L0" if item.get("migrated_from") else "更新约束")
    attribution = (item.get("client") or "AI 客户端") + " 提议 · " + action
    if edit:
        attribution += " · 人工修订预览"
    writable = key == "primary" and not library.is_readonly and library.store.mode == "rw"
    actions = editor = ""
    if writable:
        fields = (review_fields(token, key, library, return_fields)
                  + hidden("proposal_id", item["id"]) + hidden("revision", item["revision"]))
        if not stale:
            approved = fields
            if edit:
                approved += hidden("preview_digest", digest) + "".join(hidden(k, v) for k, v in edit.items())
            actions += _action("l0_review", approved, "approve", "批准修订并生效" if edit else "批准生效", primary=True)
            editor = f"""
                <details class="l0-edit-details">
                  <summary>修订后再确认生效</summary>
                  <form class="edit-form" method="post" action="/l0_review#feedback">
                    {fields}{hidden("op", "preview")}
                    <p class="review-notice">再次修改后请先预览。批准只对上方差异生效。</p>
                    <label>标题 <input type="text" name="title" maxlength="{MAX_TITLE_CHARS}" required value="{escape(target["title"])}"></label>
                    <label>检索摘要 <input type="text" name="description" maxlength="{MAX_DESC_CHARS}" required value="{escape(target["description"])}"></label>
                    <label>正文 <textarea name="body" rows="8" required>{escape(body)}</textarea></label>
                    <button class="btn btn-compact" type="submit">预览修订差异</button>
                  </form>
                </details>"""
        actions += _action("l0_review", fields, "reject", "拒绝丢弃")
    content = ('<p class="review-notice">无法核对原记忆或索引版本。请重新提议，或拒绝这份提案。</p>'
               if stale else _attributes(before, target) + _render_diff_box(diff, "正文未改变。"))
    return f"""
      <article class="review-card" id="{escape(item['id'])}">
        <header class="review-head"><p>{escape(attribution)}</p><h2>{escape(target['title'])}</h2></header>
        {content}
        {editor}
        <div class="review-actions">{actions or "当前记忆库为只读挂载，无法处理提案。"}</div>
      </article>"""


def render_suggestion_card(token, key, library, suggestion_id, *, agent_home=None, return_fields=""):
    item = upkeep.suggestion_detail(library.store, suggestion_id, audit_home=agent_home)
    titles = {item[f"{slot}_path"]: item[f"{slot}_title"] for slot in ("target", "secondary")
              if item.get(f"{slot}_title")}
    return suggestion_card(token, key, library, item, titles, return_fields=return_fields)


def suggestion_card(token, key, library, item, titles, *, return_fields=""):
    kind = item["kind"]
    label = UPKEEP_KIND_LABELS.get(kind, kind)
    links = notice = ""
    title, reason = item["title"], item["reason"]
    if kind == "merge_duplicate":
        title = "将来源内容追加到保留篇"
        reason = reason.partition("；")[0] + "。原文将保留在 L4 归档中。"
        links = (f'保留篇 · {_ref_link(item["target_path"], key, titles=titles)}<br>'
                 f'将归档到 L4 的来源篇 · {_ref_link(item["secondary_path"], key, titles=titles)}')
        notice = item.get("merge_note", "")
    elif kind != "rebuild_index":
        links = _ref_link(item["target_path"], key, titles=titles)
    else:
        notice = "将按磁盘上的条目重建当前库索引。"
    actions = ""
    if not library.is_readonly and library.store.mode == "rw":
        fields = (review_fields(token, key, library, return_fields)
                  + hidden("suggestion_id", item["id"]) + hidden("fingerprint", item["fingerprint"]))
        if item.get("can_apply"):
            actions += _action("upkeep", fields, "apply", "应用建议", primary=True)
        elif kind == "rebuild_index":
            notice = "当前挂载未开放全部层级，无法重建全库索引。"
        actions += _action("upkeep", fields, "dismiss", "忽略")
    else:
        notice = "当前记忆库为只读挂载，无法应用或忽略建议。"
    diff = _render_diff_box(item["diff"]) if item.get("diff") else ""
    return f"""
      <article class="review-card" id="{escape(item['id'])}">
        <header class="review-head"><p>{escape(label)}</p><h2>{escape(title)}</h2></header>
        <p class="review-links">{links}</p>
        <p class="review-notice">{escape(reason)}{escape(notice)}</p>
        {diff}
        <div class="review-actions">{actions}</div>
      </article>"""


def render_l0_review(token, key, library):
    proposals = library.store.list_l0_proposals()
    if not proposals:
        return ('<section class="activity-usage"><div class="usage-head"><h2>L0 操作约束待确认区</h2>'
                '<span class="usage-hint">当前没有待确认的 L0 约束修改</span></div></section>')
    cards = "".join(_proposal_card(token, key, library, item) for item in proposals)
    return f'<section class="l0-review-panel">{cards}</section>'


def render_upkeep_panel(token, key, library, agent_home=None):
    try:
        note = upkeep.public_morning_note(library.store, audit_home=agent_home)
        proposals = library.store.list_l0_proposals()
    except (ValueError, OSError, RuntimeError):
        href = escape(query(library=key, view="upkeep"))
        return f'<section class="activity-usage">检查未完成，<a href="{href}">重新检查</a></section>'
    rows = note["suggestions"]
    summary = f"有 {len(rows)} 条整理建议" if rows else "暂无整理建议"
    if proposals:
        href = escape(query(library=key, lens="attention"))
        summary += f'，<a class="review-pending" href="{href}">另有 {len(proposals)} 条 L0 待审批</a>'
    reset = ""
    if note.get("dismissed_count") and not library.is_readonly and library.store.mode == "rw":
        reset = _action("upkeep", review_fields(token, key, library), "reset_dismissed",
                        f'恢复已忽略（{note["dismissed_count"]}）')
    titles = title_map(library.store) if rows else {}
    cards = "".join(suggestion_card(token, key, library, item, titles) for item in rows)
    return (f'<section class="l0-review-panel"><div class="usage-head">'
            f'<span class="usage-hint">{summary}</span>{reset}</div>{cards}</section>')
