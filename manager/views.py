"""Route a local request to its authorized snapshot or native document shell."""

from html import escape

from ui.constants import (
    APP,
    CUR_ATTR,
    LAYERS,
    LAYER_SHORT,
    MAX_BODY_CHARS,
    MAX_DESC_CHARS,
    MAX_TITLE_CHARS,
    ROOT_DIR,
    SKILL_CATS,
    STATES,
    _EMPTY_ENTRY,
)
from ui import assets as ui_assets
from ui.assets import load_style
from unimem.app.editor import EDITORS, editor_state
from unimem.app.sync_service import hub_state
from unimem.app.conflicts import conflict_state
from unimem.app.rules import rules_state
from unimem.app.reader import reader_state
from unimem.app.upkeep_service import daily_state
from unimem.app.review_service import proposals_state
from unimem.app.import_service import inbox_state
from unimem.app.activity_service import activity_state
from ui.pages import Page, state_template
from unimem.app.client_service import clients_page
from ui.quotas import render_quotas_panel

from ui.skills import render_skills_tab
from unimem.app.browse import (
    MemoryFilters, VisibleTopicLinks, filter_and_score, query_plan, top_hit_citations, topic_search_fields,
)
from unimem.app.workspace import library_state
from ui import shell
import environment_scope
import memory_import
from markdown_render import query

DESKTOP = ui_assets.DESKTOP
PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


from unimem.app import vault_service


def configure_ui(*, desktop=False, template=None):
    """Synchronize desktop mode and HTML page template with the controller."""
    global DESKTOP, PAGE_TEMPLATE
    ui_assets.configure_ui(desktop=desktop, template=template)
    DESKTOP = ui_assets.DESKTOP
    PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


def _panel(view, libraries, key, filters, agent_home):
    if view == "vault" and key == "primary" and libraries[key].role == "personal":
        return Page("vault", {**vault_service.panel_state(), "desktop": DESKTOP})
    if view == "upkeep":
        return Page("upkeep", {**daily_state(key, libraries[key], agent_home), "desktop": DESKTOP})
    if view == "l0_review":
        return Page("review", {**proposals_state(key, libraries[key]), "desktop": DESKTOP})
    if view == "conflicts":
        return Page("conflicts", {**conflict_state(key, libraries[key]), "desktop": DESKTOP})
    if view == "sync_hub":
        return Page("sync", {**hub_state(key, libraries, agent_home), "desktop": DESKTOP})
    if view == "activity":
        return Page("activity", activity_state(key, libraries, filters.params(), agent_home))
    if view == "clients":
        return Page("clients", clients_page(key, libraries[key], agent_home))
    return None


MEMORY_HEADINGS = {
    "new": "新建记忆", "edit": "编辑手记", "edit_topic": "编辑记忆", "edit_index": "编辑 MEMORY.md",
    "activity": "读写动态", "quotas": "Agent 用量", "vault": "密钥箱", "clients": "客户端接入",
    "l0_review": "L0 操作约束待确认区", "upkeep": "记忆整理日报", "sync_hub": "共享记忆库与 Git 同步中心",
    "conflicts": "同步冲突对比与合并", "index": "记忆规则与索引", "memory_import": "导入确认",
}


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
    # HTTP rejects unknown routes. Older Python callers may still pass one.
    if view and view not in MEMORY_HEADINGS:
        if data_only:
            return None
        view = ""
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

        else:
            data = library_state(key, library, filters, agent_home)
            heading = "搜索结果" if q else "记忆库"
        page = Page("reader" if reading else "library", {**data, "notice": notice, "error": error})
        if data_only:
            return page.snapshot()
        mount = page.mount(token, embedded=True)
        return shell.WORKBENCH.substitute(
            **shell.frame(libraries, key, "library", heading, filters=filters.params(), agent_home=agent_home,
                          skip="detail-title" if reading else "filter-q"),
            platform="desk" if DESKTOP else "web", mode="wb-reading" if reading else "wb-browse",
            list_url=escape(query(library=key, **filters.params())),
            column="" if reading else mount, selected=escape(data.get("selected", "")), reader=mount if reading else "",
        )
    editing = tab == "memory" and view in EDITORS
    if editing:
        data = editor_state(library, key, filters, view, entry, topic_path, topic_draft=topic_draft,
                            index_draft=index_draft, draft_scope=draft_scope, draft_memory_scope=draft_memory_scope,
                            draft_slug=draft_slug, retry=bool(error))
        editor = Page("editor", {**data, "desktop": DESKTOP, "error": error})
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
    heading = MEMORY_HEADINGS.get(view, "记忆库")
    client = ""
    blocked = data.get("blocked", "") if editing else ""
    if editing:
        if blocked:
            heading = _blocked_heading(blocked)
        reader = editor
        error = ""
    elif view == "quotas":
        reader = render_quotas_panel(key, token)
    elif view == "memory_import":
        client = memory_import.CLIENTS[import_client]
        reader = Page("inbox", inbox_state(library, import_client, topic_path, q, import_draft))
    elif view == "l0_review" and review_preview:
        heading = "修订预览"
        reader = Page("review", {"library": key, "cards": [review_preview], "desktop": DESKTOP, "preview": True})
    elif view == "index":
        link_topics = VisibleTopicLinks(library, topics, filters, current)
        data = rules_state(library, markdown, link_topics, link_params, raw=raw_mode, failed="MEMORY.md" in unreadable)
        reader = Page("rules", {**data, "desktop": DESKTOP})
        if data_only:
            return reader.snapshot()
    else:
        reader = _panel(view, libraries, key, filters, agent_home)
    if view == "vault" and reader is None:
        vault_result = None
        reader = Page("vault", {"denied": True, "desktop": DESKTOP})
    if isinstance(reader, Page):
        reader = reader.mount(token)
        if view == "vault" and vault_result is not None:
            # A one-time response is never part of either reusable snapshot.
            reader += state_template("vault-response", vault_result)
    css = "editing-memory" if editing else "reading-memory" if view == "index" else "settings-view"
    return shell.auxiliary(libraries, key, view, heading, reader or "", error=error, blocked=blocked,
                           css="memory-page" if blocked else "memory-page " + css,
                           notice=notice, client=client, agent_home=agent_home, filters=filters.params(),
                           preview=bool(review_preview))
