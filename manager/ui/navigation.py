"""Desktop navigation, library health signals and result layout."""

from html import escape

from ui.constants import CUR_ATTR, NAV_ICONS
from ui.sync_views import render_library_sync_bar
import agent_quota
import vault_view
import l0_guard
from markdown_render import query


def _desktop_sidebar_badges(key, library, agent_home=None):
    """Collect lightweight live counts for persistent sidebar badges."""
    badges = {}
    if library is not None and library.role == "personal":
        try:
            l0_cnt = l0_guard.count_proposals(library.root)
            if l0_cnt:
                badges["l0_review"] = (l0_cnt, "warn")
        except Exception:
            pass
    q_badge = agent_quota.sidebar_alert_badge(home=agent_home)
    if q_badge:
        badges["quotas"] = q_badge
    return badges


def desktop_navigation(key, selected, *, back_href="", back_label="", current_label="", badges=None, home_count=None):
    badges = badges or {}
    routes = [
        ("工作区", "library", "记忆库", {}),
        ("", "activity", "读写动态", {"view": "activity"}),
        ("", "quotas", "Agent 用量", {"view": "quotas"}),
        ("", "skills", "技能", {"tab": "skills"}),
    ]
    if key == "primary":
        routes.insert(2, ("", "sessions", "会话查证", {"view": "sessions"}))
    if key == "primary" and (badges.get("l0_review") or selected == "l0_review"):
        routes.append(("", "l0_review", "L0 待确认", {"view": "l0_review"}))
    routes.extend([
        ("管理", "clients", "客户端接入", {"view": "clients"}),
        ("", "sync", "共享与同步", {"view": "sync_hub"}),
    ])
    if key == 'primary' and vault_view.enabled():
        routes.append(('', 'vault', '密钥箱', {'view': 'vault'}))
    links = []
    section = "记忆库"
    for group, slug, label, params in routes:
        if group:
            links.append(f'<span class="nav-group">{group}</span>')
        if slug == selected:
            section = label
        href = escape(query(library=key, **params))
        icon = (
            f'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f"{NAV_ICONS[slug]}</svg>"
        )
        badge_info = badges.get(slug)
        badge_html = ""
        if badge_info:
            cnt, tone = badge_info
            badge_html = f'<span class="nav-badge nav-badge-{tone}">{cnt}</span>'
        links.append(
            f'<a href="{href}"{CUR_ATTR if slug == selected else ""}>'
            f'<span class="nav-icon reicon" aria-hidden="true">{icon}</span>'
            f'<span class="nav-label">{label}</span>{badge_html}</a>'
        )
    if home_count is not None:
        crumb = f'<strong class="library-title">记忆库</strong><span class="library-count">{home_count} 条</span>'
    elif back_href:
        crumb = (
            f'<a href="{escape(back_href)}">← 返回{escape(back_label or section)}</a>'
            + (f'<b>/</b><span class="desk-crumb-current">{escape(current_label)}</span>' if current_label else "")
        )
    else:
        crumb = f'<span>工作空间</span><b>/</b><span class="desk-crumb-current">{escape(section)}</span>'
    return dict(desktop_nav="".join(links), section_name=section, desktop_crumb=crumb,
                index_current=CUR_ATTR if selected == "index" else "",
                library_key=escape(key), list_title_short="技能" if selected == "skills" else "记忆")


def desktop_results(listing, layers, sources, sort_controls="", label="条目", count=0, clear_href=""):
    layer_bar = f'<nav class="desk-pills" aria-label="快速分层筛选">{"".join(layers)}</nav>' if layers else ""
    source_bar = f'<nav class="desk-sources" aria-label="来源筛选">{sources}</nav>' if sources else ""
    filters = f'<div class="desk-filters">{layer_bar}{source_bar}</div>' if (layer_bar or source_bar) else ""
    reset_btn = f'<a class="btn btn-ghost btn-compact desk-reset-filter" href="{escape(clear_href)}">清除筛选</a>' if clear_href else ""
    return f'''<section class="desk-results"><div class="desk-tools"><div class="desk-tools-title"><h2>{label} · {count}</h2>{reset_btn}</div>
      {sort_controls}</div>{filters}{listing}</section>'''


def web_navigation(key, active=""):
    links = [
        ("读写动态", "activity"),
        ("Agent 用量", "quotas"),
        ("客户端接入", "clients"),
        ("共享与同步", "sync_hub"),
        ("记忆规则与索引", "index"),
    ]
    if key == "primary":
        links.insert(1, ("会话查证", "sessions"))
        links.append(("待确认的约束", "l0_review"))
    if key == 'primary' and vault_view.enabled():
        links.append(('密钥箱', 'vault'))
    return "".join(
        f'<a href="{escape(query(library=key, view=view))}#detail-title"{CUR_ATTR if view == active else ""}>{title}</a>'
        for title, view in links
    )


def _collect_library_health(key, library):
    """Only check actionable sync failures on the home page. Full diagnostics live in Activity."""
    health = {"conflicts": 0, "sync_issue": ""}
    try:
        sync = render_library_sync_bar(library, key, "", tab="")
        health["conflicts"] = len(sync.get("conflicts") or [])
        status = library.async_sync_status() if hasattr(library, "async_sync_status") else {}
        if status.get("status") == "error":
            health["sync_issue"] = "后台同步失败"
        elif status.get("status") == "conflict":
            health["sync_issue"] = "后台同步有冲突"
    except (OSError, ValueError, RuntimeError):
        health["sync_issue"] = "暂时无法检查同步状态"
    return health


def desktop_status_strip(key, library, health=None):
    """Show each issue once, with a link to the next action."""
    health = _collect_library_health(key, library) if health is None else health
    actions = []
    if health.get("conflicts"):
        actions.append((f'{health["conflicts"]} 个同步冲突', query(library=key, view="conflicts")))
    elif health.get("sync_issue"):
        actions.append((health["sync_issue"], query(library=key, view="sync_hub")))
    if health.get("expired"):
        actions.append((f'{health["expired"]} 条已过期', query(library=key, window="expired")))
    if not actions:
        return ""
    links = "".join(f'<a href="{escape(url)}">{escape(label)} →</a>' for label, url in actions)
    return f'<nav class="library-alerts" aria-label="待处理事项">{links}</nav>'
