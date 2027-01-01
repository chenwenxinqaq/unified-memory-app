"""HTML view facade and page router for the Unified Memory Web & Desktop console.

Domain-specific renderers live under ``manager/ui/``:
- ``ui.constants``: shared layer/skill/limit definitions and nav icons
- ``ui.assets``: modular CSS (``manager/styles/``) and JS (``manager/js/``) loaders
- ``ui.skills``: skill search, documents and client status
- ``ui.navigation``: desktop navigation, status strip and result layout
- ``unimem.app``: sync, conflict, sharing, skills and client snapshots
- ``ui.pages``: JSON page boundary for native ES modules
- ``unimem.app.activity_service``: AI activity feed, usage stats, 7-day trend, lint health, overview
"""

import json
from html import escape

from ui.constants import (
    APP,
    CUR_ATTR,
    LAYERS,
    LAYER_SHORT,
    MAX_BODY_CHARS,
    MAX_DESC_CHARS,
    MAX_TITLE_CHARS,
    NAV_ICONS,
    ROOT_DIR,
    SKILL_CATS,
    STATES,
    _EMPTY_ENTRY,
)
from ui import assets as ui_assets
from ui.assets import load_script, load_style, load_template
from unimem.app.editor import EDITORS, editor_state
from unimem.app.sync_service import hub_state
from unimem.app.conflicts import conflict_state
from unimem.app.rules import rules_state
from unimem.app.reader import reader_state
from unimem.app.upkeep_service import daily_state
from unimem.app.review_service import proposals_state
from unimem.app.import_service import inbox_state
from unimem.app.activity_service import activity_state
from ui.pages import Page, legacy_header
from unimem.app.client_service import clients_page
from ui.quotas import render_quotas_panel

from ui.skills import render_skills_tab
from ui.navigation import (
    library_nav_html,
    _desktop_sidebar_badges,
    desktop_navigation,
    desktop_results,
    desktop_status_strip,
    web_navigation,
)
from unimem.app.browse import (
    MemoryFilters, VisibleTopicLinks, filter_and_score, query_plan, top_hit_citations, topic_search_fields,
)
from unimem.app.workspace import library_state
from ui import workbench
import environment_scope
import memory_import
from markdown_render import query

DESKTOP = ui_assets.DESKTOP
PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


from ui import chrome
from unimem.app import vault_service


def configure_ui(*, desktop=False, template=None):
    """Synchronize desktop mode and HTML page template with the controller."""
    global DESKTOP, PAGE_TEMPLATE
    ui_assets.configure_ui(desktop=desktop, template=template)
    DESKTOP = ui_assets.DESKTOP
    PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


def _panel(view, libraries, key, filters, agent_home):
    if view == "vault" and key == "primary" and libraries[key].role == "personal":
        return Page("vault", {**vault_service.panel_state(), "desktop": DESKTOP}, native_header=True)
    if view == "upkeep":
        return Page("upkeep", {**daily_state(key, libraries[key], agent_home), "desktop": DESKTOP}, native_header=True)
    if view == "l0_review":
        return Page("review", {**proposals_state(key, libraries[key]), "desktop": DESKTOP}, native_header=True)
    if view == "conflicts":
        return Page("conflicts", {**conflict_state(key, libraries[key]), "desktop": DESKTOP}, native_header=True)
    if view == "sync_hub":
        return Page("sync", {**hub_state(key, libraries, agent_home), "desktop": DESKTOP}, native_header=True)
    if view == "activity":
        return Page("activity", activity_state(key, libraries, filters.params(), agent_home))
    if view == "clients":
        return Page("clients", clients_page(key, libraries[key], agent_home))
    return None


def _blocked_heading(reason):
    if reason == "foreign":
        return "这条记忆属于其他环境"
    if reason == "partial":
        return "当前挂载仅开放部分层级，无法编辑全库索引。"
    return "无法编辑条目"


def render(
    libraries,
    key,
    token,
    entry=None,
    topic_draft=None,
    index_draft=None,
    draft_scope="",
    draft_memory_scope="",
    draft_slug="",
    tab="memory",
    q="",
    layer="",
    status="active",
    source="all",
    window="",
    sort_by="",
    env="",
    layout="",
    lens="",
    cat="",
    sk_state="all",
    skill_slug="",
    sub_doc="",
    view="",
    topic_path="",
    review=None,
    review_preview=None,
    raw_mode=False,
    notice="",
    error="",
    agent_home=None,
    import_draft=None,
    import_client="codex",
    vault_result=None,
    data_only=False,
):
    if entry is None:
        entry = _EMPTY_ENTRY
    library = libraries[key]
    filters = MemoryFilters(q, layer, status, source, window, sort_by, env, layout, lens)
    if tab == "memory" and not view:
        reading = bool(topic_path or entry.name or review)
        if reading:
            data = reader_state(libraries, key, filters, entry, topic_path, review, raw_mode, agent_home)
            heading = data.get("title") or {
                "proposal": "审批操作约束", "upkeep": "核对整理建议", "sync_issue": "核对同步状态",
                "restricted": "这条记忆属于其他环境", "error": "无法读取条目",
            }.get(data["kind"], "待我关注")
            overview = None
        else:
            data, overview = library_state(key, library, filters, agent_home)
            heading = "搜索结果" if q else "记忆库"
        page = Page("reader" if reading else "library", {**data, "notice": notice, "error": error})
        if data_only:
            return page.snapshot()
        mount = page.mount(token, embedded=True)
        return workbench.TEMPLATE.substitute(
            app_bar=chrome.header(key, library, filters=filters), mobile_nav=chrome.extras(key),
            platform="desk" if DESKTOP else "web", mode="wb-reading" if reading else "wb-browse",
            key=escape(key), heading=escape(heading), list_url=escape(query(library=key, **filters.params())),
            skip_target="detail-title" if reading else "filter-q",
            rail=workbench.rail(libraries, key, data["current"], filters=filters, overview=overview,
                                desktop=DESKTOP, token=token, agent_home=agent_home),
            column="" if reading else mount, selected=escape(data.get("selected", "")), reader=mount if reading else "",
            web_dialog="" if DESKTOP else workbench.WEB_DIALOG.substitute(),
        )
    editing = tab == "memory" and view in EDITORS
    if editing:
        data = editor_state(library, key, filters, view, entry, topic_path, topic_draft=topic_draft,
                            index_draft=index_draft, draft_scope=draft_scope, draft_memory_scope=draft_memory_scope,
                            draft_slug=draft_slug, retry=bool(error))
        editor = Page("editor", {**data, "desktop": DESKTOP, "error": error}, native_header=True)
        if data_only:
            return editor.snapshot()
    elif data_only and tab != "skills" and view != "index":
        if entry.name or review:
            return None
        if view == "memory_import" and key == "primary":
            return Page("inbox", inbox_state(library, import_client, topic_path, q)).snapshot()
        if topic_path:
            return None
        panel = _panel(view, libraries, key, filters, agent_home)
        return panel.snapshot() if panel else None
    current = environment_scope.current_environment_id()
    unreadable = []
    if tab == "skills" or view == "index":
        try:
            markdown, topics = library.read_index(enrich=False, unreadable=unreadable)
        except (ValueError, OSError):
            markdown, topics = "", {}
            unreadable.append("MEMORY.md")

    if tab == "skills":
        links = VisibleTopicLinks(library, topics, filters, current)
        return render_skills_tab(
            libraries,
            key,
            token,
            links,
            q=q,
            cat=cat,
            sk_state=sk_state,
            skill_slug=skill_slug,
            sub_doc=sub_doc,
            data_only=data_only,
            raw_mode=raw_mode,
            notice=notice,
            error=error,
            agent_home=agent_home,
        )

    link_params = dict(library=key, **filters.params())
    home_link = query(library=key)
    activity_link = query(library=key, view="activity")
    index_link = query(**link_params, view="index") + "#detail-title"
    new_link = query(**link_params, view="new") + "#detail-title"
    detail_badges = detail_submeta = detail_toolbar = reader = ""
    if editing:
        heading = {"new": "新建记忆", "edit": "编辑手记", "edit_topic": "编辑记忆",
                   "edit_index": "编辑 MEMORY.md · 全库原始索引（含所有环境）"}[view]
        if data.get("blocked"):
            heading = _blocked_heading(data["blocked"])
        reader = editor
        error = ""
    elif view == "activity":
        heading = "读写动态"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "quotas":
        heading = "Agent 用量"
        reader = render_quotas_panel(key, token)
    elif view == 'vault':
        heading = '密钥箱'
        reader = _panel(view, libraries, key, filters, agent_home)
        if reader is None:
            vault_result = None
            reader = Page("vault", {"denied": True, "desktop": DESKTOP}, native_header=True)
    elif view == "clients":
        heading = "客户端接入"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "memory_import":
        heading = f"{memory_import.CLIENTS[import_client]} 待确认记忆"
        detail_toolbar = f'<a class="btn btn-ghost btn-compact" href="{escape(query(view="clients"))}">返回客户端接入</a>'
        reader = Page("inbox", inbox_state(library, import_client, topic_path, q, import_draft))
    elif view == "l0_review":
        heading = "修订预览" if review_preview else "L0 操作约束待确认区"
        if review_preview:
            reader = Page("review", {"library": key, "cards": [review_preview], "desktop": DESKTOP,
                                     "preview": True}, native_header=True)
        else:
            reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "upkeep":
        heading = f"记忆整理日报 · {library.label}"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "sync_hub":
        heading = "共享记忆库与 Git 同步中心"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "conflicts":
        heading = f"同步冲突对比与合并 · {library.label}"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "index":
        heading = "记忆规则与索引"
        link_topics = VisibleTopicLinks(library, topics, filters, current)
        data = rules_state(library, markdown, link_topics, link_params, raw=raw_mode, failed="MEMORY.md" in unreadable)
        reader = Page("rules", {**data, "desktop": DESKTOP}, native_header=True)
        if data_only:
            return reader.snapshot()
    else:
        heading = "搜索结果" if q else "记忆库"

    feedback = ""
    if error:
        feedback = f'<p class="message error" id="feedback" role="alert" tabindex="-1">{escape(error)}</p>'
    elif notice:
        feedback = f'<p class="message" id="feedback" role="status" tabindex="-1">{escape(notice)}</p>'
    # The rules view already reports an unreadable index and offers a retry.
    if view == "index":
        unreadable = [name for name in unreadable if name != "MEMORY.md"]
    unreadable_note = ""
    if unreadable:
        names = "、".join(escape(name) for name in unreadable)
        unreadable_note = f'<p class="message error">无法读取这些文件，请检查格式：{names}</p>'

    native_header = isinstance(reader, Page) and reader.native_header
    if isinstance(reader, Page):
        reader = reader.mount(token)
        if view == "vault" and vault_result is not None:
            # Legacy form POST only. Keep its one-time result outside reusable page data.
            result = json.dumps(vault_result, ensure_ascii=False, indent=2, allow_nan=False)
            reader += f'<template id="vault-response">{escape(result, quote=False)}</template>'

    section = {"memory_import": "clients", "conflicts": "sync_hub",
               "edit_index": "index", "upkeep": "activity"}.get(view, view)
    settings = section in {"clients", "sync_hub", "l0_review", "activity", "quotas", "vault"}
    reading = not (settings or editing)
    memory_tab = not settings and section != "index"
    mode_tabs = (
        f'<a class="mode-tab" href="{escape(query(library=key))}"{CUR_ATTR if memory_tab else ""}>记忆库</a>'
        f'<a class="mode-tab" href="{escape(query(library=key, tab="skills"))}">技能</a>'
    )
    new_btn_html = (
        ""
        if library.is_readonly or editing or env == "other"
        else f'<a class="btn wb-compose" data-new-memory href="{escape(new_link)}" aria-label="新建记忆">{workbench.icon("new")}新建</a>'
    )
    topbar_cta = new_btn_html

    selected = "library" if memory_tab else section
    desk_back_href = ""
    desk_back_label = ""
    desk_current_label = ""
    desk_badges = {}
    if DESKTOP:
        if section == "sync_hub":
            selected = "sync"
            topbar_cta = ""
            if view == "conflicts":
                desk_back_href = query(library=key, view="sync_hub")
                desk_back_label = "共享与同步"
                desk_current_label = "同步冲突"
        elif settings:
            detail_badges = detail_submeta = ""
            topbar_cta = ""
            if view == "memory_import":
                detail_toolbar = ""
            if view == "upkeep":
                desk_back_href = activity_link
                desk_back_label = "读写动态"
                desk_current_label = "整理日报"
            if view == "memory_import":
                desk_back_href = query(library=key, view="clients")
                desk_back_label = "客户端接入"
                desk_current_label = heading
        else:
            topbar_cta = new_btn_html if view != "new" else ""
            desk_back_href = query(**link_params)
            desk_back_label = "搜索结果" if q else "记忆库"
            desk_current_label = heading
        if view != "quotas":
            desk_badges = _desktop_sidebar_badges(key, library, agent_home=agent_home)

    page_class = "memory-page"
    if settings:
        page_class += " settings-view"
        topbar_cta = ""
    if reading:
        page_class += " reading-memory"
    if editing and not data.get("blocked"):
        page_class += " editing-memory"
    return load_template().substitute(
        **(
            desktop_navigation(
                key,
                selected,
                back_href=desk_back_href,
                back_label=desk_back_label,
                current_label=desk_current_label,
                badges=desk_badges,
            )
            if DESKTOP
            else {}
        ),
        app_bar=chrome.header(key, library, view or "library",
                              current=heading if editing and data.get("blocked") else ""),
        mobile_nav=chrome.extras(key, view or "library"),
        work_rail=workbench.rail(libraries, key, current, section="library" if memory_tab else section,
                                 desktop=DESKTOP, token=token, agent_home=agent_home),
        web_dialog=workbench.WEB_DIALOG.substitute(),
        active_library=escape(key),
        page_class=page_class,
        detail_header="" if native_header else legacy_header(
            DESKTOP, heading, detail_badges, detail_submeta, topbar_cta, detail_toolbar),
        library=escape(library.label),
        home_link=escape(home_link),
        mode_tabs=mode_tabs,
        library_nav=library_nav_html(libraries, key, compact=not DESKTOP),
        topbar_cta=topbar_cta,
        update_csrf=escape(token),
        index_link=escape(index_link),
        skip_target="detail-title",
        reading_back=(f'<a class="reading-back" href="{escape(query(**link_params))}">'
                      f'← 返回{"搜索结果" if q else "记忆库"}</a>') if reading else "",
        web_navigation=web_navigation(key, section),
        list_controls="",
        index_path=escape(str(library.index)),
        skills_path=escape(str(library.root / "skills")),
        folder=escape(str(library.folder)),
        agent_panel="",
        detail_badges=detail_badges,
        detail_submeta=detail_submeta,
        detail_toolbar=detail_toolbar,
        heading=escape(heading),
        reader=reader,
        editor="",
        confirm_dialog="",
        feedback=feedback,
        list_feedback="",
        unreadable=unreadable_note,
        listing="",
        count=0,
        q=escape(q),
    )
