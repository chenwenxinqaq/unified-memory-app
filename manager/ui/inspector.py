"""Reading pane for a selected memory and its applicability."""

from html import escape

import environment_scope
from markdown_render import hidden
from memory_entries import TopicEntry


def scope_target(item, library, key):
    """Return the only permitted quick change, or None for review-only items."""
    if (not isinstance(item, TopicEntry) or not item.revision or not item.path
            or key != "primary" or library.role != "personal" or library.is_readonly
            or item.layer not in {"L1", "L2", "L3"} or item.layer not in library.allowed_layers
            or not environment_scope.is_visible(item.environment_id)):
        return None
    return "global" if item.environment_id else "local"


def _scope(item, library, key, token, return_fields, raw_mode):
    if not environment_scope.matches(item.environment_id, role=library.role):
        return f'其他环境 · 只读<small>{escape(item.environment_id)}</small>'
    label = "仅本环境" if item.environment_id else "跨环境通用"
    target = scope_target(item, library, key)
    if not target:
        if item.layer == "L4":
            return label + "<small>历史归档</small>"
        if library.role == "shared":
            return label + ("<small>共享库 · 只读</small>" if library.is_readonly else "<small>共享库 · 共写</small>")
        if item.layer == "L0" and not library.is_readonly:
            return label + "<small>操作约束需打开编辑，核对全文后修改范围</small>"
        return label + (f'<small>{escape(item.environment_id)}</small>' if item.environment_id else "")

    current = environment_scope.current_environment_id()
    if target == "global":
        destination = "跨环境通用"
        note = "同步后，其他环境的 AI 也能使用这条记忆。请确认全文在其他环境同样适用。"
        if environment_scope.has_local_hints(item.title, item.description, item.body):
            note = "内容可能包含本机路径或地址。" + note
    else:
        destination = "仅本环境"
        note = "同步后，其他环境的 AI 将不再使用这条记忆。文件仍可随记忆库同步。"
    return f"""
      <button type="button" class="inspector-scope" commandfor="scope-dialog" command="show-modal"
              aria-haspopup="dialog" aria-label="适用范围：{label}，切换范围">{label}</button>
      <dialog class="confirm-dialog" id="scope-dialog" aria-labelledby="scope-title" closedby="any">
        <h2 id="scope-title">改为{destination}？</h2>
        <p>《{escape(item.title)}》<br>当前环境 <code>{escape(current)}</code></p>
        <p class="confirm-dialog-desc">{note}</p>
        <div class="confirm-dialog-actions">
          <button class="btn btn-secondary" type="button" commandfor="scope-dialog" command="close" autofocus>取消</button>
          <form method="post" action="/change_scope#feedback" class="scope-confirm">
            {hidden("csrf", token)}{hidden("library", key)}{return_fields}
            {hidden("topic", item.path)}{hidden("revision", item.revision)}
            {hidden("environment_id", current)}{hidden("raw", "1") if raw_mode else ""}
            <button type="submit" class="btn btn-primary" name="memory_scope" value="{target}">确认改为{destination}</button>
          </form>
        </div>
      </dialog>"""


def render_inspector(item, signal, *, library, key, token, return_fields, raw_mode=False):
    """Use the same per-entry usage and freshness snapshot as the results list."""
    verified = escape(item.verified_at) if item.verified_at else "尚未核实"
    if signal.needs_review and item.verified_at:
        verified += "<small>新内容待核实</small>"
    if item.valid_until:
        status = signal.expiration or "有效至"
        verified += f'<small>{escape(status)} <time>{escape(item.valid_until)}</time></small>'
    usage = f"{signal.hits} 次"
    if signal.clients:
        usage += f'<small>{escape(signal.clients)}</small>'
    if not environment_scope.matches(item.environment_id, role=library.role):
        usage = "未统计"
    terms = "".join(f"<div><dt>{label}</dt><dd>{escape('、'.join(values))}</dd></div>"
                    for label, values in (("别名", item.aliases), ("关键词", item.keywords)) if values)
    if terms:
        terms = (f'<details class="wb-metadata"><summary>检索词 · 仅用于查找</summary>'
                 f'<dl class="review-metadata">{terms}</dl></details>')
    scope = _scope(item, library, key, token, return_fields, raw_mode)
    review = ' class="inspector-review"' if signal.attention else ""
    return f"""
      <div class="inspector-properties">
        <dl class="inspector-grid" aria-label="记忆属性">
          <div><dt>核实日期</dt><dd{review}>{verified}</dd></div>
          <div><dt>写入来源</dt><dd>{escape(signal.source or "来源未知")}</dd></div>
          <div><dt>AI 近 7 天命中</dt><dd>{usage}</dd></div>
          <div><dt>适用范围</dt><dd>{scope}</dd></div>
        </dl>{terms}
      </div>"""


def render_content(item, body_html, *, raw_mode=False):
    """body_html is trusted HTML from the Markdown renderer or an escaped pre."""
    brief = escape(item.description) if item.description else "暂无检索摘要"
    title = "Markdown 源码" if raw_mode else "完整正文"
    return f"""
      <section class="inspector-brief" aria-labelledby="brief-title">
        <h2 id="brief-title">检索摘要 <span>AI 先读这段</span></h2>
        <p>{brief}</p>
      </section>
      <section class="inspector-full" aria-labelledby="body-title">
        <h2 id="body-title">{title}</h2>
        {body_html}
      </section>"""
