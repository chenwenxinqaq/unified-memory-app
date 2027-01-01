"""The shared desktop and browser memory workspace. All counts respect the live mount."""
from collections import Counter
from html import escape
import os
from string import Template

from ui.constants import CUR_ATTR, LAYER_SHORT, NAV_ICONS
import agent_quota
from unimem.app import vault_service
import environment_scope
import upkeep
from ui import attention, chrome
from datetime import datetime
from markdown_render import query
from ui.assets import MANAGER_DIR
from ui.editor import library_nav_html
from ui.navigation import _collect_library_health
from unimem.app.signals import environment_label

TEMPLATE = Template((MANAGER_DIR / "workbench.html").read_text(encoding="utf-8"))
WEB_DIALOG = Template('''<dialog class="confirm-dialog" id="cli-update-dialog" aria-labelledby="cli-update-title">
    <h2 id="cli-update-title">检查更新</h2>
    <p class="confirm-dialog-desc" id="cli-update-result" role="status" aria-live="polite"></p>
    <form method="dialog" class="confirm-dialog-actions">
      <button class="btn btn-secondary" type="submit">关闭</button>
      <button class="btn btn-primary" id="cli-update-install" type="button" hidden></button>
    </form>
  </dialog>''')
ICONS = {
    **NAV_ICONS,
    "attention": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
    "hits": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    "new": '<path d="M12 5v14M5 12h14"/>',
    "edit": '<path d="m15 5 4 4M4 20l4-1L21 6l-3-3L5 16z"/>',
    "lookup": '<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
    "brand": '<path d="M3 16l9 5 9-5M3 11.5l9 5 9-5M12 3L3 8l9 5 9-5z"/>',
    "index": '<path d="M5 3h10l4 4v14H5zM14 3v5h5M9 12h6m-6 4h5"/>',
}
LENSES = (("", "全部可用", "library"), ("attention", "待我关注", "attention"), ("hits", "AI 近期命中", "hits"))


def icon(name):
    return ('<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


class Overview:
    def __init__(self, key, library, items, signals, unreadable, *, now=None, agent_home=None):
        self.signals = signals
        self.layers = Counter()
        self.hits = self.attention = self.expired = 0
        self.unreadable = bool(unreadable)
        for item in items:
            if getattr(item, "status", "") == "archived":
                continue
            self.layers[item.layer] += 1
            signal = signals.for_item(item)
            self.hits += bool(signal.hits)
            self.attention += signal.attention
            self.expired += signal.expiration == "已过期"
        self.health = _collect_library_health(key, library)
        self.current = environment_scope.current_environment_id()
        self.now = (now or datetime.now().astimezone()).timestamp()
        self.extra, self.archives, incomplete = attention.collect(
            key, library, self.health, items, signals, agent_home=agent_home)
        self.unreadable |= incomplete
        self.attention += len(self.extra)

    def tasks(self, key, filters):
        return [task for task in self.extra
                if task.library == key and task.visible(filters, self.current, self.now)]


def through_lens(filters, signals, topics, entries):
    if not filters.lens:
        return topics, entries

    def keep(item):
        signal = signals.for_item(item)
        return signal.attention if filters.lens == "attention" else bool(signal.hits)

    return ({path: item for path, item in topics.items() if keep(item)}, [item for item in entries if keep(item)])


def rail(libraries, key, current, *, filters=None, overview=None, section="library", desktop=True, token="", agent_home=None):
    library = libraries[key]
    switch = library_nav_html(libraries, key, compact=True, tab="skills" if section == "skills" else "")
    if not switch:
        switch = f'<div class="wb-only-library" title="{escape(library.label)}">{escape(library.label)}</div>'
    home = escape(query(library=key))
    lens, layer = (filters.lens, filters.layer) if filters else ("", "")
    selected = section == "library"
    rows = []
    for value, text, symbol in LENSES:
        active = selected and lens == value and not layer
        count = ""
        tip = ""
        if overview:
            if value == "attention":
                count = overview.attention or ("!" if overview.unreadable else "")
                if overview.expired:
                    tip = f' title="含 {overview.expired} 条已过期"'
            elif value == "hits":
                count = overview.hits
            else:
                count = sum(overview.layers.values())
        target = query(library=key, lens=value, layout=filters.layout if filters else "")
        rows.append(f'<a class="wb-view wb-{symbol}" href="{escape(target)}"{CUR_ATTR if active else ""}{tip}>'
                    f'{icon(symbol)}<span>{text}</span><small data-count="{symbol}">{count}</small></a>')
    layers = []
    for code, text in LAYER_SHORT.items():
        if code not in library.allowed_layers:
            continue
        target = query(library=key, layer=code, layout=filters.layout if filters else "")
        count = overview.layers[code] if overview else ""
        layers.append(f'<a class="wb-view" href="{escape(target)}"{CUR_ATTR if selected and layer == code else ""}>'
                      f'<b class="wb-tag layer-badge layer-{code}">{code}</b><span>{text}</span><small data-count="{code}">{count}</small></a>')
    links = []
    quota_badge = None if section == "quotas" else agent_quota.sidebar_alert_badge(home=agent_home)
    workspace = [("activity", "读写动态", {"view": "activity"}),
                 ("quotas", "Agent 用量", {"view": "quotas"}),
                 ("skills", "技能", {"tab": "skills"})]
    management = [("clients", "客户端接入", {"view": "clients"}),
                  ("sync_hub", "共享与同步", {"view": "sync_hub"}),
                  ("index", "记忆规则与索引", {"view": "index"})]
    if key == 'primary' and library.role == 'personal' and vault_service.enabled():
        management.insert(1, ('vault', '密钥箱', {'view': 'vault'}))
    for name, text, fields in workspace + management:
        glyph = "sync" if name == "sync_hub" else name
        badge_html = ""
        if name == "quotas" and quota_badge:
            cnt, tone = quota_badge
            badge_html = f'<small class="wb-badge wb-badge-{tone}" title="有 {cnt} 个 Agent 额度触发预警">{cnt}</small>'
        quota_nav = " data-quota-nav" if name == section == "quotas" else ""
        links.append(f'<a href="{escape(query(library=key, **fields))}"{CUR_ATTR if section == name else ""}{quota_nav}>'
                     f'{icon(glyph)}<span>{text}</span>{badge_html}</a>')
    if key == "primary":
        links.append(f'<a href="{escape(query(library=key, view="l0_review"))}"'
                     f'{CUR_ATTR if section == "l0_review" else ""}>{icon("l0_review")}<span>约束审批</span></a>')
    if os.environ.get("UNIFIED_MEMORY_TRIAL_HOME"):
        update = '<span class="preview-label">隔离试用</span>'
    elif os.environ.get("UNIFIED_MEMORY_UI_PREVIEW") == "1":
        update = ('<span class="preview-label" title="使用本机记忆库，保存和确认操作会生效。">'
                  '本地预览</span>')
    elif desktop:
        update = '<div class="rail-version" id="rail-version" hidden></div>'
    else:
        update = f'<button id="cli-update-check" type="button" data-csrf="{escape(token)}">检查更新</button>'
    status = "部分条目读取失败" if overview and overview.unreadable else "引擎可用"
    # Auxiliary pages fetch the scoped overview after the editor is usable.
    # A pending count is distinct from a verified zero.
    clients = f"{overview.signals.active_clients} 端" if overview else "…"
    busy = "" if overview else ' aria-busy="true"'
    locations = ""
    if not desktop:
        locations = (f'<dt>记忆入口</dt><dd><code>{escape(str(library.index))}</code></dd>'
                     f'<dt>统一技能库</dt><dd><code>{escape(str(library.root / "skills"))}</code></dd>')
        if library.allow_user_managed:
            locations += f'<dt>个人手记</dt><dd><code>{escape(str(library.folder))}</code></dd>'
    return f"""
    <div class="wb-brand">
      <a href="{home}" aria-label="Unified Memory">{chrome.BRAND}<strong>Unified Memory</strong></a>
      <button type="button" class="icon-btn rail-close" aria-label="关闭导航">{chrome.glyph("close")}</button>
    </div>
    <div class="wb-switch">{chrome.glyph("collection", 17)}{switch}</div>
    <div class="wb-rail-scroll">
      <nav class="wb-views" aria-label="待处理事项"><h2>记忆库</h2>{"".join(rows)}</nav>
      <nav class="wb-layers" aria-label="记忆分层"><h2>记忆分层</h2>{"".join(layers)}</nav>
      <nav class="wb-tools" aria-label="工作区"><h2>工作区</h2>{"".join(links[:len(workspace)])}</nav>
      <nav class="wb-manage" aria-label="管理"><h2>管理</h2>{"".join(links[len(workspace):])}</nav>
    </div>
    <div class="wb-bottom">
      <div><a href="{escape(query(library=key, view='activity'))}" class="wb-status">{status}</a>{update}</div>
      <details class="wb-context library-pop">
        <summary title="查看环境编号和活跃统计" class="wb-device"{busy}><span>{escape(environment_label(current))}</span> · 7 天活跃 {clients}</summary>
        <div class="library-popover">
          <dl><dt>当前环境编号</dt><dd><code>{escape(current)}</code></dd>{locations}
            <dt id="wb-version-label" hidden>应用版本</dt><dd id="wb-version" hidden></dd>
          </dl>
          <p>活跃客户端按近 7 天使用过本库可见记忆的 AI 客户端去重。命中次数统计成功搜索或读取这条记忆的次数。</p>
        </div>
      </details>
    </div>"""


def result_panel(listing, library, overview, cta, desktop):
    filters = listing.filters
    title = dict((v, t) for v, t, _ in LENSES).get(filters.lens) if filters.lens else "记忆库"
    if filters.layer:
        title = filters.layer + " " + LAYER_SHORT[filters.layer]
    if filters.q:
        title = "搜索结果"
    tasks = overview.tasks(listing.key, filters)
    leading = "".join(t.link(filters) for t in tasks if t.kind != "upkeep")
    trailing = "".join(t.link(filters) for t in tasks if t.kind == "upkeep")
    if overview.unreadable and filters.lens == "attention" and (tasks or listing.results.rows):
        retry = escape(query(library=listing.key, **filters.params()))
        leading = f'<p class="message error" role="alert">检查未完成，<a href="{retry}">重新检查</a></p>' + leading
    count = len(listing.results.rows) + len(tasks)
    if filters.lens == "hits":
        title = "近 7 天命中"
    state = None if count else listing.empty_state(library, overview.unreadable)
    if state and (state.first_run or overview.unreadable):
        cta = ""
    placeholder = "选择一条记忆，查看正文和使用情况"
    if state:
        placeholder = state.detail
    elif not listing.first_item:
        placeholder = "打开左侧待办，核对详情后再处理。"
    header = f'<header class="wb-list-head"><h1>{title}</h1><span aria-live="polite">{count} 条</span>{cta}</header>'
    return header + listing.column(library, desktop=desktop, leading=leading, trailing=trailing, empty_state=state), placeholder


def review_prompt(signal, entry, library, params, edit_href, verify, agent_home):
    notes, actions = [], []
    if signal.needs_review:
        notes.append(f"{escape(signal.source)} 新写入 · 请核对摘要、正文和适用范围。")
        if verify:
            actions.append(verify)
    if signal.expiration == "已过期":
        notes.append("已过期。请更新日期、明确取消期限，或归档这篇记忆。")
        if not library.is_readonly:
            actions.append(f'<a class="btn btn-secondary btn-compact" href="{escape(edit_href)}">处理有效期</a>')
    elif signal.expiration:
        notes.append(escape(signal.expiration) + "，核实不会延长期限。")
    if library.is_readonly:
        notes.append("当前库只读，请联系维护者。")
    if params.get("lens") == "attention" and hasattr(entry, "path"):
        try:
            for row in upkeep.suggestion_summaries(library.store, audit_home=agent_home):
                if row["kind"] == "archive_stale" and row["target_path"] == entry.path:
                    target = escape(query(**params, upkeep=row["id"]))
                    actions.append(f'<a class="btn btn-secondary btn-compact" href="{target}">核对归档建议</a>')
                    break
        except (OSError, ValueError, RuntimeError):
            notes.append("整理检查未完成，请刷新重试。")
    return (f'<aside class="review-prompt"><span>{" ".join(notes)}</span>'
            f'<div class="review-actions">{"".join(actions)}</div></aside>')
