"""Cross-agent integration cards, memory import inbox, L0 review, and upkeep panels."""

import difflib
from html import escape

from ui.constants import CUR_ATTR, LAYERS, MAX_DESC_CHARS, MAX_TITLE_CHARS
from ui.review_actions import UPKEEP_KIND_LABELS, _render_diff_box, render_l0_review, render_upkeep_panel
from ui.editor import render_layer_radios
import environment_scope
import memory_import
import upkeep
from markdown_render import hidden, query


def render_native_import_button(token, client):
    return f"""
      <form class="intent-secondary" method="post" action="/memory_import">
        {hidden("csrf", token)}{hidden("op", "import")}{hidden("client", client)}
        <button class="btn btn-ghost btn-compact" type="submit">一键导入记忆</button>
      </form>"""


IMPORT_INSTRUCTIONS = {
    "claude-desktop": "可在 Claude Desktop 中复制要保留的记忆或项目说明，或选择已导出的 Markdown 文件。",
    "cursor": "从 Cursor 的记忆管理页复制已保存的记忆，或选择希望导入的 .mdc 规则。",
    "workbuddy": "可在 WorkBuddy「设置 → 记忆与进化」复制要保留的条目，或选择工作空间的 MEMORY.md。",
    "gemini": "选择要保留的记忆文件，或粘贴原文。不会自动扫描 Gemini CLI 会话或 GEMINI.md 指令文件。",
    "deepseek": "选择已有的记忆文件，或粘贴想保留的内容。",
}


def _refresh_review(library, item, body):
    """Require an explicit non-destructive choice if the prior article changed."""
    prior = item["previously_approved"]
    try:
        current = library.read_topic(prior)
        if current.environment_id != environment_scope.current_environment_id():
            current = None
    except (ValueError, OSError):
        current = None
    if current and current.revision == item.get("target_revision"):
        return '<p class="field-hint">原条目仍是上次归层的版本。确认后将用本次内容更新。</p>'
    comparison = ""
    append = ""
    if current:
        diff = difflib.unified_diff(current.body.splitlines(), body.splitlines(), lineterm="",
                                    fromfile="当前条目", tofile="本次导入")
        comparison = _render_diff_box("\n".join(diff))
        append = (
            '<label class="merge-option">'
            f'<input type="radio" name="merge_target" required value="{escape(prior)}">'
            f'<span>保留原文，将本次内容追加到「{escape(current.title)}」</span></label>'
        )
    return (
        '<fieldset class="merge-suggestions"><legend>无法确认原条目未变更，请核对后选择保存方式</legend>'
        f'{comparison}{append}'
        '<label class="merge-option"><input type="radio" name="merge_target" required value=":new:">'
        '<span>另存为本环境的新条目</span></label></fieldset>'
    )


def render_memory_import(token, library, client, selected, q, draft):
    try:
        entries = memory_import.pending(library.root, client)
        item = memory_import.read_candidate(library.root, client, selected) if selected else None
    except (OSError, ValueError) as exc:
        return f'<p class="empty">{escape(str(exc))}</p>'

    form = ""
    if item:
        title = draft.get("title", item["title"])
        description = draft.get("description", item.get("description", ""))
        body = draft.get("body", item["body"])
        origin = " · ".join(part for part in (item["source"], item.get("source_detail"), item["source_date"], item["thread_id"]) if part)
        imported_terms = "".join(
            f"<p>{label} · {escape('、'.join(item[key]))}</p>"
            for key, label in (("aliases", "别名"), ("keywords", "关键词")) if item.get(key)
        )
        similar_html = ""
        selected_merge = draft.get("merge_target", "")
        if item.get("previously_approved"):
            origin += f' · 此前已归入 {item["previously_approved"]}，来源之后有改动'
            similar_html = _refresh_review(library, item, body)
        else:
            try:
                similar = [
                    hit
                    for hit in library.store.similar_entries(f"{title} {description}", exclude_name=item["id"], limit=3)
                    if hit.get("path") and not hit["path"].startswith("user-managed/")
                    and hit.get("environment_id") == environment_scope.current_environment_id()
                ]
            except Exception:
                similar = []
            if similar:
                sim_opts = [
                    f'<label class="merge-option">'
                    f'<input type="radio" name="merge_target" value=""{" checked" if not selected_merge else ""}>'
                    f'<span>作为新条目归层（默认）</span></label>'
                ]
                for hit in similar:
                    h_path = hit["path"]
                    h_href = escape(query(topic=h_path) + "#detail-title")
                    h_layer = escape(hit.get("layer", ""))
                    h_title = escape(hit.get("title") or h_path)
                    checked = " checked" if selected_merge == h_path else ""
                    sim_opts.append(
                        f'<label class="merge-option">'
                        f'<input type="radio" name="merge_target" value="{escape(h_path)}"{checked}>'
                        f'<span>合并追加到已有条目：<a href="{h_href}" target="_blank" rel="noopener">{h_title}</a>'
                        f' <code>{escape(h_path)}</code> ({h_layer})</span></label>'
                    )
                similar_html = (
                    '<fieldset class="merge-suggestions">'
                    '<legend>发现近似已有条目（可直接合并，避免同主题重复建篇）</legend>'
                    f'{"".join(sim_opts)}</fieldset>'
                )
        form = f"""
          <form class="edit-form" method="post" action="/memory_import" data-retry="{int(bool(draft))}">
            {hidden("csrf", token)}{hidden("op", "approve")}{hidden("client", client)}{hidden("import_id", item["id"])}
            {hidden("revision", memory_import.revision(item))}
            <h2>确认并归层</h2>
            <p>{escape(origin)}</p>
            {imported_terms}
            {similar_html}
            <label>标题 <input type="text" name="title" maxlength="{MAX_TITLE_CHARS}" required value="{escape(title)}"></label>
            <label>检索摘要 <input type="text" name="description" maxlength="{MAX_DESC_CHARS}" value="{escape(description)}"></label>
            <label>正文 <textarea name="body" rows="14" required>{escape(body)}</textarea></label>
            {render_layer_radios(draft.get("layer", ""))}
            <button class="btn btn-primary" type="submit">确认归入所选层</button>
          </form>
        """
    search = q.casefold()
    rows = []
    for item in entries:
        searchable = " ".join((item["title"], item["body"], item["thread_id"])).casefold()
        if search and search not in searchable:
            continue
        href = escape(query(view="memory_import", client=client, topic=item["id"], q=q) + "#detail-title")
        label = escape(item["source_date"][:10] or "日期未知")
        current = CUR_ATTR if item["id"] == selected else ""
        rows.append(f'<li><a href="{href}"{current}><span>{escape(item["title"])}</span> <small>{label}</small></a></li>')
    listing = f'<ul class="entry-list">{"".join(rows)}</ul>' if rows else '<p class="empty">没有找到待确认记忆。</p>'
    tabs = "".join(
        f'<a class="pill-tab" href="{escape(query(view="memory_import", client=aid))}"'
        f'{CUR_ATTR if aid == client else ""}>{escape(name)}</a>'
        for aid, name in memory_import.CLIENTS.items()
    )
    automatic = render_native_import_button(token, client) if client in memory_import.AUTOMATIC_CLIENTS else ""
    guidance = IMPORT_INSTRUCTIONS.get(client, "也可选择记忆文件或直接粘贴原文。")
    return f"""
      <section class="import-review">
        <nav class="sort-switch" aria-label="记忆来源">{tabs}</nav>
        <div class="import-workspace">
        {automatic}
        <details {"open" if not automatic and not item else ""}>
          <summary>从文件或文本导入</summary>
          <p class="field-hint">{escape(guidance)}</p>
          <form class="edit-form" method="post" action="/memory_import">
            {hidden("csrf", token)}{hidden("op", "text")}{hidden("client", client)}
            <label>标题 <input type="text" name="title" maxlength="{MAX_TITLE_CHARS}"></label>
            <label hidden data-import-file-picker>选择记忆文件 <input type="file" accept=".md,.mdc,.txt,text/plain,text/markdown" data-import-file></label>
            <p role="status" data-import-file-status></p>
            <label>原文 <textarea name="body" rows="7" maxlength="{memory_import.MAX_TEXT}" required></textarea></label>
            <button class="btn btn-ghost" type="submit">加入待确认</button>
          </form>
        </details>
        {form}
        </div>
        <aside class="import-queue" aria-label="待确认列表">
        <h2>待确认 · {len(entries)} 条</h2>
        <form action="/" method="get">
          {hidden("view", "memory_import")}{hidden("client", client)}
          <label>搜索待确认记忆 <input type="search" name="q" value="{escape(q)}"></label>
          <button class="btn btn-ghost btn-compact" type="submit">搜索</button>
        </form>
        {listing}
        </aside>
      </section>
    """
