"""Shared, server-rendered navigation and display controls (web and Electron)."""

from html import escape

from markdown_render import query
from ui.constants import NAV_ICONS, LAYER_SHORT

_PATHS = {
    **NAV_ICONS,
    "sidebar": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>',
    "close": '<path d="m6 6 12 12M6 18 18 6"/>',
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "arrow": '<path d="m10 6 6 6-6 6"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.75"/><path d="m16 16 5 5"/>',
    "theme": '<path d="M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
    "auto": '<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 21h8m-4 0v-4"/>',
    "preferences": '<path d="M3 7h3m5 0h10M3 17h10m5 0h3"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
    "more": '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="4"/>',
    "expand": '<path d="M9 4H4v5m11-5h5v5m0 6v5h-5M4 15v5h5"/>',
    "shrink": '<path d="M4 9h5V4m6 0v5h5m-5 11v-5h5M4 15h5v5"/>',
    "return": '<path d="M20 12H4m6-7-7 7 7 7"/>',
    "collection": '<path d="m3 7 9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5"/>',
    "keyboard": '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.01m4 0h.01m4 0h.01m4 0h.01M6 12h.01m4 0h.01m4 0h.01m4 0h.01M8 15h8"/>',
    "review": '<path d="M5 4h14v16H5zM9 9h6M9 13l2 2 4-4"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-13 5h1m4 0h1"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "copy": '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V3H4v12h1"/>',
    "download": '<path d="M4 16v4h16v-4M12 3v12m-5-5 5 5 5-5"/>',
    "file": '<path d="M5 3h9l5 5v13H5zM14 3v5h5M9 12h6m-6 4h5"/>',
    "plus": '<path d="M4 12h16M12 4v16"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "cloud": '<path d="M7 18h10a5 5 0 1 0-1-10A6 6 0 0 0 4.5 10 4.3 4.3 0 0 0 7 18Z"/>',
    "folder": '<path d="M3 7a3 3 0 0 1 3-3h4l2 3h7a2 2 0 0 1 2 2v8a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3z"/>',
    "list": '<path d="M4 6h.2M4 12h.2M4 18h.2M9 6h11M9 12h11M9 18h11"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    "shield": '<path d="m12 3 8 3v5c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6zM8.5 12l2.5 2.5 4.5-5"/>',
    "bolt": '<path d="M13 2 4 14h7l-1 8 10-12h-8Z"/>',
    "branch": '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M6 9v6m12-6c0 6-10 2-12 6"/>',
    "tag": '<path d="M4 4h9l8 8-9 9-8-8z"/><circle cx="9" cy="9" r="1"/>',
    "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r=".75"/>',
    "send": '<path d="m3 11 18-8-7 18-3-8-8-2zm8 2 10-10"/>',
}


def glyph(name, size=18):
    return (f'<svg class="glyph g-{name}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{_PATHS[name]}</svg>')


BRAND = """<svg class="symbol" width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
<path d="M2.1 21.7 16.2 29a4 4 0 0 0 3.6 0l14.1-7.3v3.9a2 2 0 0 1-1.1 1.8l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7a2 2 0 0 1-1.1-1.8Z" fill="#768cef"/>
<path d="M2.1 14.3 16.2 21.6a4 4 0 0 0 3.6 0l14.1-7.3v3.9a2 2 0 0 1-1.1 1.8l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7a2 2 0 0 1-1.1-1.8Z" fill="#a8bafb"/>
<path d="M16.2 1.9a4 4 0 0 1 3.6 0l13 6.7c1.5.8 1.5 2.7 0 3.5l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7c-1.5-.8-1.5-2.7 0-3.5Z" fill="#f1f4ff"/>
<path d="M17.9 1.46a4 4 0 0 1 1.9.44l13 6.7c1.5.8 1.5 2.7 0 3.5l-13 6.7a4 4 0 0 1-1.9.43Z" fill="#cdd8ff"/></svg>"""

_NAMES = {
    "vault": "密钥箱",
    "library": "记忆库", "activity": "读写动态", "quotas": "Agent 用量", "skills": "技能",
    "skill": "技能文档", "clients": "客户端接入", "memory_import": "导入确认",
    "sync_hub": "共享与同步", "conflicts": "冲突处理", "index": "记忆规则与索引",
    "l0_review": "约束审批", "upkeep": "整理日报", "edit_index": "编辑索引",
    "edit": "编辑记忆", "edit_topic": "编辑记忆", "new": "新建记忆",
}
_PARENTS = {"skill": "skills", "memory_import": "clients", "upkeep": "activity",
            "conflicts": "sync_hub", "edit_index": "index", "new": "library",
            "edit": "library", "edit_topic": "library", "l0_review": "library"}


def header(key, library, screen="library", *, filters=None, parent_href="", current=""):
    section = _PARENTS.get(screen, screen)
    title = current or _NAMES.get(screen, "记忆库")
    if filters is not None and screen == "library":
        if filters.q:
            title = "搜索结果"
        elif filters.layer in LAYER_SHORT:
            title = LAYER_SHORT[filters.layer]
        elif filters.lens:
            title = {"attention": "待我关注", "hits": "AI 近期命中"}.get(filters.lens, title)
    crumbs = [f'<a class="trail-library" href="{escape(query(library=key))}">{escape(library.label)}</a>']
    if screen in _PARENTS:
        opts = {"tab": "skills"} if section == 'skills' else {} if section == "library" else {"view": section}
        target = parent_href or query(library=key, **opts)
        crumbs.append(f'<a class="trail-parent" href="{escape(target)}">{_NAMES[section]}</a>')
    crumbs.append(f'<span class="trail-current">{escape(title)}</span>')
    trail = glyph("arrow", 14).join(crumbs)
    quick = f'''<button class="omnibox" type="button" data-cmdk-trigger aria-label="搜索与跳转 ⌘ K" aria-keyshortcuts="Meta+k Control+k">
      {glyph("search", 16)}<span>搜索与跳转</span><kbd>⌘ K</kbd></button>'''
    return f"""<header class="app-bar" data-screen="{escape(screen)}">
      <div class="bar-origin">
        <button class="icon-btn nav-trigger" type="button" aria-expanded="true" aria-controls="wb-rail"
                title="切换导航栏" aria-label="切换导航栏">{glyph("sidebar")}{glyph("menu", 20)}</button>
        <nav class="trail" aria-label="当前位置">{trail}</nav>
      </div>
      <div class="bar-tools">{quick}
        <button class="icon-btn theme-switch" type="button" aria-label="切换深浅色" title="切换深浅色">
          {glyph("theme")}{glyph("sun")}</button>
        <button class="icon-btn view-options" type="button" aria-label="显示与快捷键" title="显示与快捷键"
                aria-haspopup="dialog" aria-controls="display-dialog">{glyph("preferences")}</button>
      </div>
    </header>"""


def extras(key, screen="library"):
    section = _PARENTS.get(screen, screen)
    dock = []
    for slug, label, opts in (("library", "记忆", {}), ("activity", "动态", {"view": "activity"}),
                              ("quotas", "用量", {"view": "quotas"}), ("skills", "技能", {"tab": "skills"})):
        state = ' aria-current="page"' if slug == section else ""
        dock.append(f'<a href="{escape(query(library=key, **opts))}"{state}>{glyph(slug, 20)}<span>{label}</span></a>')
    state = ' aria-current="page"' if section in {"clients", "sync_hub", "index", "vault"} else ""
    dock.append(f'<button type="button" aria-controls="wb-rail" aria-expanded="false"{state}>{glyph("more", 20)}<span>更多</span></button>')
    return f"""<button class="wb-scrim" type="button" aria-label="收起导航" tabindex="-1"></button>
    <nav class="portable-nav" aria-label="常用页面">{''.join(dock)}</nav>
    <dialog id="display-dialog" class="display-dialog" aria-labelledby="display-title">
      <div class="display-head"><h2 id="display-title">显示与快捷键</h2>
        <form method="dialog"><button class="icon-btn" aria-label="关闭">{glyph("close")}</button></form></div>
      <fieldset><legend>界面语言 · Language</legend><div class="setting-pills">
        <button type="button" data-language-choice="zh-CN" lang="zh-CN">简体中文</button>
        <button type="button" data-language-choice="en" lang="en">English</button>
        <button type="button" data-language-choice="auto">跟随系统</button>
      </div></fieldset>
      <fieldset><legend>界面主题</legend><div class="setting-pills">
        <button type="button" data-theme-choice="classic">{glyph("sidebar")}经典</button>
        <button type="button" data-theme-choice="bento">{glyph("grid")}Bento</button>
      </div></fieldset>
      <fieldset><legend>明暗模式</legend><div class="setting-pills">
        <button type="button" data-tone-choice="auto">{glyph("auto")}自动</button>
        <button type="button" data-tone-choice="light">{glyph("sun")}浅色</button>
        <button type="button" data-tone-choice="dark">{glyph("theme")}深色</button>
      </div></fieldset>
      <fieldset><legend>列表间距</legend><div class="setting-pills">
        <button type="button" data-density-choice="regular">标准</button>
        <button type="button" data-density-choice="dense">紧凑</button>
      </div></fieldset>
      <label class="motion-choice"><input type="checkbox" name="reduce-animation">减少动态效果</label>
      <h3>快捷键</h3>
      <dl class="shortcut-list">
        <div><dt>搜索与跳转</dt><dd><kbd>⌘</kbd><kbd>K</kbd></dd></div>
        <div><dt>切换记忆（宽屏列表）</dt><dd><kbd>↑</kbd><kbd>↓</kbd></dd></div>
        <div><dt>保存编辑</dt><dd><kbd>⌘</kbd><kbd>S</kbd></dd></div>
        <div><dt>关闭菜单或对话框</dt><dd><kbd>Esc</kbd></dd></div>
      </dl>
      <p>显示偏好只保存在当前浏览器或桌面窗口。</p>
    </dialog>"""
