"""Memory/index editor forms, detail metadata, cards, links, and version history views."""

from datetime import datetime
from html import escape
from pathlib import Path
import re
import secrets

from ui.constants import (
    CUR_ATTR,
    LAYER_SHORT,
    LAYERS,
    MAX_BODY_CHARS,
    MAX_DESC_CHARS,
    MAX_TITLE_CHARS,
    SKILL_CATS,
)
import environment_scope
import unimem_engine as engine
from markdown_render import hidden, query


def topic_read_error(library, topic_path, exc):
    """Return a user-facing diagnosis without exposing local filesystem paths."""
    display_path = topic_path or "（空）"
    reason = str(exc)
    if reason == "条目不在索引中。":
        return (
            f'当前记忆库「{library.label}」的索引中没有条目「{display_path}」。'
            "该链接可能来自其他记忆库，或索引已更新；请切换到包含它的记忆库，"
            "或返回当前库概览。"
        )
    if reason == "找不到对应的记忆 Markdown 文件。":
        return (
            f'当前记忆库「{library.label}」的索引包含「{display_path}」，'
            "但对应 Markdown 文件不存在；请刷新索引或从列表重新打开。"
        )
    if reason == "条目路径无效。":
        return f'条目路径「{display_path}」无效，请从当前记忆库列表重新打开。'
    if isinstance(exc, OSError):
        return (
            f'无法读取当前记忆库「{library.label}」中的「{display_path}」对应文件，'
            "请检查索引与记忆目录是否一致。"
        )
    return f'无法读取当前记忆库「{library.label}」中的「{display_path}」，请检查条目格式。'


def render_layer_radios(selected_layer, allowed_layers=None):
    allowed = LAYERS if allowed_layers is None else allowed_layers
    if selected_layer not in allowed:
        selected_layer = next((k for k in LAYERS if k in allowed), "")
    pills = []
    for lk, (lname, _, _) in LAYERS.items():
        if lk not in allowed:
            continue
        rid = f"layer-opt-{lk}"
        checked = " checked" if lk == selected_layer else ""
        pills.append(
            f'<span class="radio-pill">'
            f'<input type="radio" id="{rid}" name="layer" value="{lk}"{checked} required>'
            f'<label for="{rid}"><span class="layer-badge layer-{lk}">{lk}</span> {escape(lname)}</label>'
            f"</span>"
        )
    return (
        f'<fieldset class="choice-fieldset">'
        f"<legend>类别</legend>"
        f'<div class="radio-cards">{"".join(pills)}</div>'
        f"</fieldset>"
    )


def _radio_group(name, legend, options, selected, hint=""):
    pills = []
    for value, label in options:
        rid = f"{name}-opt-{value}"
        checked = " checked" if value == selected else ""
        pills.append(
            f'<span class="radio-pill">'
            f'<input type="radio" id="{rid}" name="{name}" value="{value}"{checked}>'
            f'<label for="{rid}">{escape(label)}</label>'
            f"</span>"
        )
    described_by = f' aria-describedby="{name}-hint"' if hint else ""
    help_text = f'<span class="field-hint" id="{name}-hint">{hint}</span>' if hint else ""
    return (
        f'<fieldset class="choice-fieldset"{described_by}>'
        f"<legend>{escape(legend)}</legend>"
        f'<div class="radio-cards">{"".join(pills)}</div>'
        f"{help_text}</fieldset>"
    )


def render_scope_radios(selected_scope):
    return _radio_group("scope", "存储位置", [("index", "主知识库"), ("user", "个人手记")], selected_scope)


def _environment_radios(is_new, environment_id, memory_scope, shared):
    if shared:
        return (
            '<label class="field-hint"><input type="checkbox" name="memory_scope" value="global" required>'
            ' 已确认这条记忆适用于共享库的其他环境</label>'
        )
    selected = memory_scope if memory_scope in {"local", "global"} else (
        "local" if is_new or environment_id else "global"
    )
    return _radio_group(
        "memory_scope", "适用环境",
        [("local", "仅当前环境"), ("global", "跨环境通用")],
        selected,
    )


def _editor_actions(library_key, library_label, submit_text, cancel_link, *, scope="index"):
    label = library_label or ("个人记忆库" if library_key == "primary" else library_key)
    destination = "个人手记" if scope == "user" else "知识库"
    return f"""
          <div class="editor-bar">
            <span class="editor-location">保存到 <strong>{escape(label)}</strong>
              <span data-editor-destination>· {destination}</span></span>
            <div class="editor-actions">
              <a class="btn btn-ghost" href="{escape(cancel_link)}">取消</a>
              <button class="btn btn-primary" type="submit" form="memory-editor"
                      aria-keyshortcuts="Meta+s Control+s" title="保存 (⌘S / Ctrl+S)">{submit_text}</button>
            </div>
          </div>"""


def render_scope_badge(environment_id, *, role="personal"):
    """Mark environment-specific entries without cluttering ordinary rows."""
    if not environment_id:
        return ""
    local = environment_scope.matches(environment_id, role=role)
    label = "本环境" if local else "其他环境 · 只读"
    style = "meta-chip" if local else "meta-chip meta-chip-warn"
    return f'<span class="{style}" title="环境编号 {escape(environment_id)}">{label}</span>'


def render_memory_editor_html(
    *,
    mode,
    scope,
    token,
    library_key,
    layer,
    title,
    description,
    body,
    cancel_link,
    slug="",
    orig_topic="",
    entry_name="",
    revision="",
    entry_type="",
    verified_at="",
    valid_until="",
    terms_enabled=False,
    aliases=(),
    keywords=(),
    file_meta_note="",
    environment_id="",
    memory_scope=None,
    shared=False,
    allowed_layers=None,
    return_fields="",
    library_label="",
    has_error=False,
):
    """Render unified accessible Markdown editor for indexed topics and user-managed notes."""
    is_new = mode == "new"
    if not is_new and (not environment_scope.is_visible(environment_id) or (shared and environment_id)):
        return (
            f'<p class="field-hint">此条记忆属于其他环境 <code>{escape(environment_id)}</code>，仅可查看。</p>'
            f'<a class="btn btn-ghost" href="{escape(cancel_link)}">返回详情</a>'
        )
    scope_html = (
        render_scope_radios(scope)
        if is_new and not shared
        else hidden("scope", "index" if shared else scope)
    )
    slug_field_html = ""
    if is_new:
        slug_field_html = f"""
          <div class="field">
            <label for="slug">文件标识（可选）</label>
            <input id="slug" name="slug" type="text" value="{escape(slug)}" maxlength="90"
                   autocorrect="off" autocapitalize="none" spellcheck="false"
                   placeholder="weekly-report-export">
          </div>"""

    title_field = (
        f'<div class="field">'
        f'<label for="title">标题 <span class="required">必填</span></label>'
        f'<input id="title" name="title" type="text" value="{escape(title)}" maxlength="{MAX_TITLE_CHARS}" '
        f'placeholder="例如：每周报告的导出方法" required{" autofocus" if is_new and not has_error else ""}>'
        f"</div>"
    )
    adv_open = " open" if (has_error or slug or valid_until or (is_new and scope == "user")) else ""
    env_note = "" if shared else f"""
              <span class="field-hint">当前环境编号 <code>{escape(environment_scope.current_environment_id())}</code></span>"""
    scope_note = "" if shared else (
        '<p class="field-hint" id="memory_scope-hint">适用环境决定 AI 在哪里能用这条记忆。'
        '文件仍按库设置同步，跨环境通用不会自动分享给团队。</p>'
    )
    extras = "摘要、日期与文件设置" if is_new else "摘要、核实日期与有效期"
    term_fields = ""
    if terms_enabled or aliases or keywords:
        extras += "、检索词"
        term_fields = '<div class="form-row-two">'
        for key, label, values, hint in (("aliases", "别名", aliases, "5 条，每条 48 字"),
                                          ("keywords", "关键词", keywords, "8 条，每条 24 字")):
            text = escape("\n".join(values))
            disabled = "" if terms_enabled else " disabled"
            term_fields += (
                f'<div class="field"><label for="{key}">{label}（每行一条）</label>'
                f'<textarea id="{key}" name="{key}" rows="3" placeholder="最多 {hint}"{disabled}>{text}</textarea></div>'
            )
        term_fields += "</div>"
        if not terms_enabled:
            term_fields += '<p class="field-hint">此库的检索词为只读，保存时保留现有值。</p>'
    advanced_fields = f"""
          <details class="editor-advanced"{adv_open}>
            <summary>{extras}</summary>
            <div class="editor-advanced-body">
              <div class="field">
                <label for="description">一句话检索摘要（可选）</label>
                <input id="description" name="description" type="text" value="{escape(description)}" maxlength="{MAX_DESC_CHARS}"
                       placeholder="写明核心结论与触发场景，方便自己和 AI 快速找到">
              </div>
              {scope_html if is_new else ""}
              {slug_field_html}
              <div class="form-row-two">
                <div class="field">
                  <label for="verified_at">核实日期（可选）</label>
                  <input id="verified_at" name="verified_at" type="date" value="{escape(verified_at)}">
                </div>
                <div class="field">
                  <label for="valid_until">有效期至（可选）</label>
                  <input id="valid_until" name="valid_until" type="date" value="{escape(valid_until)}">
                </div>
              </div>
              {term_fields}
              {env_note}
            </div>
          </details>"""

    submit_txt = (
        "保存新记忆"
        if is_new
        else ("保存记忆并同步索引" if scope == "index" else "保存个人手记")
    )
    hidden_inputs = (
        hidden("csrf", token)
        + hidden("library", library_key)
        + return_fields
        + hidden("orig_topic", orig_topic)
        + hidden("name", entry_name)
        + hidden("revision", revision)
        + hidden("entry_type", entry_type)
        + hidden("create_id", f"entry-{secrets.token_hex(10)}")
        + ("" if is_new else scope_html)
    )
    footer_meta = f'<div class="file-info">{file_meta_note}</div>' if file_meta_note else ""

    return f"""
      <div class="editor-wrap">
        <form class="edit-form" id="memory-editor" method="post" action="/save#feedback"
              data-retry="{int(has_error)}" aria-labelledby="detail-title">
          {hidden_inputs}
          {_editor_actions(library_key, library_label, submit_txt, cancel_link, scope=scope)}
          <section class="writing-page" aria-label="记忆内容">
          {title_field}
          <div class="field">
            <div class="editor-field-head">
              <label for="body">正文 <span class="required">必填 · 支持 Markdown</span></label>
              <div class="editor-tools">
                <span id="editor-metrics" class="editor-metrics" aria-live="polite"></span>
                <div class="editor-tabs" role="tablist" aria-label="编辑器视图">
                  <button type="button" class="editor-tab" role="tab" aria-selected="true" data-editor-tab="write" aria-controls="body">编辑</button>
                  <button type="button" class="editor-tab" role="tab" aria-selected="false" data-editor-tab="preview" aria-controls="editor-preview">预览</button>
                  <button type="button" class="editor-tab" role="tab" aria-selected="false" data-editor-tab="split"
                          aria-controls="body editor-preview" title="左侧编辑，右侧实时预览" hidden>分栏</button>
                </div>
              </div>
            </div>
            <div id="editor-secret-alert" class="editor-secret-alert" role="alert" hidden></div>
            <textarea class="auto-grow-textarea" id="body" name="body" rows="6" maxlength="{MAX_BODY_CHARS}"
                      placeholder="写下希望下次还能用到的内容…" required>{escape(body)}</textarea>
            <div id="editor-preview" class="editor-preview" role="region" aria-label="正文预览" tabindex="0" hidden></div>
          </div>
          </section>
          <aside class="writing-properties" aria-labelledby="properties-title">
            <h2 id="properties-title">记忆属性</h2>
          <div class="editor-options">
            {render_layer_radios(layer if layer in LAYERS else "L1", allowed_layers)}
            {_environment_radios(is_new, environment_id, memory_scope, shared)}
            {scope_note}
          </div>
          {advanced_fields}
          </aside>
        </form>
        {footer_meta}
      </div>"""


def render_index_editor_html(token, library_key, markdown_text, revision, cancel_link, index_path, *,
                             return_fields="", library_label="", has_error=False):
    """Render direct Markdown editor for MEMORY.md (§0 rules + L0-L4 index)."""
    hidden_inputs = (
        hidden("csrf", token)
        + hidden("library", library_key)
        + return_fields
        + hidden("revision", revision)
    )
    return f"""
      <div class="editor-wrap">
        <form class="edit-form" id="memory-editor" method="post" action="/save_index#feedback"
              data-retry="{int(has_error)}" aria-labelledby="detail-title">
          {hidden_inputs}
          {_editor_actions(library_key, library_label, "保存 MEMORY.md", cancel_link)}
          <div class="field writing-page index-page">
            <label for="index-body">MEMORY.md 全文（Markdown） <span class="required">必填</span></label>
            <textarea class="auto-grow-textarea" id="index-body" name="body" rows="24" maxlength="{MAX_BODY_CHARS}"
                      required{" autofocus" if not has_error else ""}>{escape(markdown_text)}</textarea>
          </div>
        </form>
        <div class="file-info"><code>{escape(str(index_path))}</code></div>
      </div>"""


def render_delete_dialog_html(token, library_key, scope, target_id, display_path, revision, *, return_fields=""):
    """Render native modal <dialog> for confirming destructive memory deletion."""
    hidden_inputs = (
        hidden("csrf", token)
        + hidden("library", library_key)
        + return_fields
        + hidden("scope", scope)
        + hidden("target", target_id)
        + hidden("revision", revision)
    )
    note = (
        "将从主知识库目录与 MEMORY.md 索引中同步移除"
        if scope == "index"
        else "将从个人手记目录 user-managed/ 中移除"
    )
    return f"""
      <dialog class="confirm-dialog" id="delete-dialog" aria-labelledby="delete-dialog-title" closedby="any">
        <h2 id="delete-dialog-title">确认删除这条记忆？</h2>
        <p class="confirm-dialog-desc">{escape(note)} <code>{escape(display_path)}</code></p>
        <div class="confirm-dialog-actions">
          <button class="btn btn-secondary" type="button" commandfor="delete-dialog" command="close" autofocus>取消</button>
          <form method="post" action="/delete#feedback">
            {hidden_inputs}
            <button class="btn btn-danger" type="submit">确认删除</button>
          </form>
        </div>
      </dialog>"""


def render_card_time_html(created_at, updated_at, sort_by, now_dt):
    """Render concise relative timestamp badge for sidebar cards."""
    if not updated_at and not created_at:
        return ""
    newly = engine.is_newly_created(created_at, updated_at)
    if sort_by == "created":
        ts_val = created_at or updated_at
        mode = "new"
        suffix = "写入"
    else:
        ts_val = updated_at or created_at
        mode = "new" if newly else "upd"
        suffix = "写入" if newly else "更新"

    rel_txt, _, iso_attr = engine.format_relative_zh(ts_val, now_dt=now_dt)
    try:
        dt_val, _ = engine.parse_timestamp(ts_val)
        is_fresh = (now_dt - dt_val).total_seconds() <= 86400
    except ValueError:
        is_fresh = False
    cls = "entry-time entry-time-fresh" if is_fresh else "entry-time"
    return (
        f'<time class="{cls}" datetime="{escape(iso_attr)}" '
        f'data-ts="{escape(iso_attr)}" data-mode="{mode}">{escape(rel_txt)}{suffix}</time>'
    )


VERSION_REASONS = {"update": "编辑前备份", "layer-change": "换层前备份", "archive": "归档前备份"}


def render_topic_versions_html(token, library_key, slug, versions, readonly, *, return_fields=""):
    """List previous versions of one entry, with a restore button per version.

    The agent tools memory_history / memory_restore read the same backups, so
    people and agents recover an entry the same way.
    """
    if not versions:
        return ""
    rows = []
    for row in versions:
        saved = str(row.get("saved_at") or "").replace("T", " ")
        reason = VERSION_REASONS.get(row.get("reason"), "备份")
        chars = row.get("chars") or 0
        ver = str(row.get("version") or "")
        diff_btn = (
            f'<button class="btn btn-ghost btn-compact" type="button" data-version-diff '
            f'data-library="{escape(library_key)}" data-version="{escape(ver)}">对比差异</button>'
        )
        action = ""
        if not readonly:
            action = f"""
              <form method="post" action="/restore_version#feedback" aria-label="恢复 {escape(saved)} 的版本">
                {hidden("csrf", token)}{hidden("library", library_key)}
                {return_fields}{hidden("version", ver)}{hidden("slug", slug)}
                <button class="btn btn-ghost btn-compact" type="submit">恢复此版本</button>
              </form>"""
        rows.append(
            f'<li class="intent-row">'
            f'<div class="version-row-head">'
            f'<span class="version-when">{escape(saved)}</span>'
            f'<span class="meta-chip">{escape(reason)}</span>'
            f'<span class="version-size">{chars} 字</span>'
            f'<div class="version-actions intent-actions">{diff_btn}{action}</div>'
            f'</div>'
            f'<div class="version-diff-slot" hidden></div>'
            f'</li>'
        )
    return f"""
      <section class="detail-block" aria-labelledby="versions-title">
        <details class="detail-collapse">
          <summary id="versions-title"><span class="block-title">历史版本（{len(versions)}）</span><span class="detail-collapse-hint">展开对比差异或一键恢复 ▾</span></summary>
          <ul class="version-list">{"".join(rows)}</ul>
        </details>
      </section>"""


def render_topic_links_html(library_key, links, backlinks, *, filters=None):
    """Render outgoing references and incoming backlinks for one memory entry."""
    if not links and not backlinks:
        return ""

    def _pill_list(items):
        pills = []
        for item in items:
            raw_ref = str(item.get("ref") or "").strip()
            if not raw_ref:
                continue
            ref_lib, sep, rel_path = raw_ref.partition(":") if ":" in raw_ref else ("", "", raw_ref)
            target_lib = ("primary" if ref_lib == "personal" else ref_lib) if sep and ref_lib else library_key
            params = filters if filters and target_lib == library_key else {}
            if rel_path.startswith("user-managed/") and rel_path.endswith(".md"):
                href = query(library=target_lib, **params, entry=Path(rel_path).stem) + "#detail-title"
            else:
                href = query(library=target_lib, **params, topic=rel_path) + "#detail-title"
            display_path = rel_path if target_lib == library_key else raw_ref
            pills.append(
                f'<a class="link-pill" href="{escape(href)}" title="{escape(display_path)}">'
                f'<span class="link-pill-title">{escape(item.get("title") or display_path)}</span>'
                f'<code>{escape(display_path)}</code></a>'
            )
        return "".join(pills)

    blocks = []
    if links:
        blocks.append(
            f'<div class="link-group"><span class="link-group-label">引用了 ({len(links)})</span>'
            f'<div class="link-pills">{_pill_list(links)}</div></div>'
        )
    if backlinks:
        blocks.append(
            f'<div class="link-group incoming"><span class="link-group-label">被引用 ({len(backlinks)})</span>'
            f'<div class="link-pills">{_pill_list(backlinks)}</div></div>'
        )
    return f"""
      <section class="detail-block" aria-labelledby="links-title">
        <h2 class="block-title" id="links-title">关联记忆</h2>
        <div class="link-groups">{"".join(blocks)}</div>
      </section>"""


def render_detail_timestamps_html(path_str, created_at, updated_at, now_dt, status_note=""):
    """Render semantic <time> metadata line showing both update and creation times."""
    parts = [f"<code>{escape(path_str)}</code>"]
    if status_note:
        parts.append(f"<span>{escape(status_note)}</span>")
    if updated_at or created_at:
        newly = engine.is_newly_created(created_at, updated_at)
        upd_rel, upd_full, upd_iso = engine.format_relative_zh(updated_at or created_at, now_dt=now_dt)
        if newly:
            parts.append(
                f'<span class="detail-time-item"><strong>写入时间：</strong>'
                f'<time datetime="{escape(upd_iso)}" data-ts="{escape(upd_iso)}" data-mode="bare">{escape(upd_rel)}</time>'
                f"（{escape(upd_full)}）</span>"
            )
        else:
            cre_rel, cre_full, cre_iso = engine.format_relative_zh(created_at, now_dt=now_dt)
            parts.append(
                f'<span class="detail-time-item"><strong>最近更新：</strong>'
                f'<time datetime="{escape(upd_iso)}" data-ts="{escape(upd_iso)}" data-mode="bare">{escape(upd_rel)}</time>'
                f"（{escape(upd_full)}）</span>"
            )
            parts.append(
                f'<span class="detail-time-item"><strong>首次写入：</strong>'
                f'<time datetime="{escape(cre_iso)}" data-ts="{escape(cre_iso)}" data-mode="bare">{escape(cre_rel)}</time>'
                f"（{escape(cre_full)}）</span>"
            )
    return f'<p class="detail-path">{" · ".join(parts)}</p>'


_SNIPPET_INLINE_RE = re.compile(r"(`[^`]+`)|(\*\*[^*]+\*\*)")


def _highlight_raw(raw_text, highlight_terms=()):
    """Escape raw text and wrap matching terms in <mark> without corrupting HTML entities."""
    if not raw_text:
        return ""
    terms = [t for t in (highlight_terms or ()) if len(t) >= 2]
    if not terms:
        return escape(raw_text)
    pattern = re.compile("|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True)), re.IGNORECASE)
    parts = []
    last = 0
    for m in pattern.finditer(raw_text):
        parts.append(escape(raw_text[last : m.start()]))
        parts.append(f'<mark class="search-mark">{escape(m.group(0))}</mark>')
        last = m.end()
    parts.append(escape(raw_text[last:]))
    return "".join(parts)


def format_card_snippet(text, highlight_terms=()):
    """Render card descriptions cleanly without raw Markdown backticks/asterisks, highlighting search hits."""
    if not text:
        return ""
    parts = []
    last = 0
    for m in _SNIPPET_INLINE_RE.finditer(text):
        parts.append(_highlight_raw(text[last : m.start()], highlight_terms))
        code_tok, bold_tok = m.groups()
        if code_tok:
            inner = _highlight_raw(code_tok[1:-1], highlight_terms)
            parts.append(f'<code class="snippet-code">{inner}</code>')
        else:
            inner = _highlight_raw(bold_tok[2:-2], highlight_terms)
            parts.append(f"<strong>{inner}</strong>")
        last = m.end()
    parts.append(_highlight_raw(text[last:], highlight_terms))
    return "".join(parts)


def entry_link(item, href, is_user, selected, sort_by="updated", now_dt=None, highlight_terms=(), *, role="personal"):
    now_dt = now_dt or datetime.now().astimezone()
    current = CUR_ATTR if selected else ""
    badge = (f'<span class="layer-badge layer-{item.layer}" title="{item.layer} · {escape(LAYERS[item.layer][0])}">'
             f'{LAYER_SHORT[item.layer]}</span>')
    user_tag = '<span class="entry-tag-user">手记</span>' if is_user else ""
    expired = (
        bool(getattr(item, "valid_until", ""))
        and item.layer != "L4"
        and engine.is_date_expired(item.valid_until, today=now_dt.date())
    )
    expired_tag = '<span class="entry-tag-expired">已过期</span>' if expired else ""
    time_html = render_card_time_html(item.created_at, item.updated_at, sort_by, now_dt)
    title_html = _highlight_raw(item.title, highlight_terms)
    summary = (
        f'<p class="entry-desc">{format_card_snippet(item.description, highlight_terms)}</p>'
        if item.description
        else ""
    )
    return f"""
      <li><a class="entry-link" href="{escape(href)}#detail-title"{current}>
        <div class="entry-card-head">
          {badge}
          <strong class="entry-title">{title_html}</strong>
          {user_tag}
          {render_scope_badge(getattr(item, "environment_id", ""), role=role)}
          {expired_tag}
          {time_html}
        </div>
        {summary}
      </a></li>"""


def skill_entry_link(sk, href, selected, highlight_terms=()):
    current = CUR_ATTR if selected else ""
    cat_label, badge_layer, _ = SKILL_CATS.get(sk["category"], ("通用", "L2", ""))
    from ui.chrome import glyph
    enabled = sk["enabled"]
    status = "已启用" if enabled else "已停用"
    mode = "on" if enabled else "off"
    title_html = _highlight_raw(sk["name"], highlight_terms)
    snippet = format_card_snippet(sk["description"], highlight_terms) if sk["description"] else "暂无说明"
    # A stable visual identity, independent of search order or how many rows are displayed.
    icon_names = ("branch", "skills", "folder", "tag", "file", "target", "bolt", "calendar", "review", "cloud")
    code = sum((i+1) * ord(ch) for i, ch in enumerate(sk["folder"]))
    icon = "collection" if sk["category"] == "infra" else icon_names[code % len(icon_names)]
    for word, symbol in (("calendar", "calendar"), ("code", "branch"), ("design", "skills"),
                         ("diagram", "grid"), ("review", "review"), ("writing", "file"),
                         ("memory", "collection"), ("lark-", "send"), ("drive", "cloud")):
        if word in sk["folder"]:
            icon = symbol
            break
    agents = sk.get("agents", {})
    attached = sum(state in {"linked", "managed_copy"} for state in agents.values())
    mounts = f'<span class="skill-mount">{glyph("clients", 14)} 挂载 {attached}/{len(agents)}</span>' if agents else ""
    return f"""
      <li><a class="entry-link" href="{escape(href)}#detail-title"{current}>
        <div class="entry-card-head">
          <span class="skill-sign color-{code % 6}">{glyph(icon,21)}</span>
          <strong class="entry-title">{title_html}</strong>
          <span class="skill-state {mode}">{status}</span>
        </div>
        <p class="entry-desc">{snippet}</p>
        <div class="skill-foot"><span class="layer-badge layer-{badge_layer}">{escape(cat_label)}</span>
          {mounts}{glyph("arrow",15)}</div>
      </a></li>"""


def library_nav_html(libraries, current_key, *, tab="", compact=False):
    if len(libraries) <= 1:
        return ""
    def label(library):
        name = escape(library.label)
        role = ""
        if library.role == "shared":
            role = " · 只读" if library.is_readonly else " · 共写"
        if not compact:
            return name + role
        suffix = f"<small>{role}</small>" if role else ""
        return f'<span title="{name}">{name}</span>{suffix}'

    links = []
    for key, library in libraries.items():
        current = CUR_ATTR if key == current_key else ""
        links.append(
            f'<li><a href="{escape(query(library=key, tab=tab))}"{current}>{label(library)}</a></li>'
        )
    nav = f'<nav aria-label="切换记忆库"><ul class="lib-pills">{"".join(links)}</ul></nav>'
    if not compact:
        return nav
    active = libraries[current_key]
    return (
        '<details class="library-pop library-switch">'
        f'<summary title="切换记忆库">{label(active)}⌄</summary>'
        f'<div class="library-popover">{nav}</div></details>'
    )
