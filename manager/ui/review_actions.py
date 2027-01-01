"""Legacy suggestions in the inspector and standalone pages."""

from html import escape

import environment_scope
from library_actions import mount_revision
from markdown_render import hidden, query
from ui.activity import _ref_link
from unimem.app.activity_service import title_map
import upkeep


UPKEEP_KIND_LABELS = {
    "merge_duplicate": "合并重复",
    "archive_stale": "归档过期",
    "trim_oversized": "精简超长",
    "rebuild_index": "修复索引",
}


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
