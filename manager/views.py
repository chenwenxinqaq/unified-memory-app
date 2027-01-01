"""Route a local request to its authorized snapshot or native document shell."""

from html import escape

from ui.constants import _EMPTY_ENTRY
from ui import assets as ui_assets, shell
from ui.pages import Page, state_template
from ui.quotas import render_quotas_panel
from ui.skills import render_skills_tab

import environment_scope
import memory_import
from unimem.app import vault_service
from unimem.app.activity_service import activity_state
from unimem.app.browse import MemoryFilters, VisibleTopicLinks
from unimem.app.client_service import clients_page
from unimem.app.conflicts import conflict_state
from unimem.app.documents import query
from unimem.app.editor import EDITORS, editor_state
from unimem.app.import_service import inbox_state
from unimem.app.reader import reader_state
from unimem.app.review_service import proposals_state
from unimem.app.rules import rules_state
from unimem.app.sync_service import hub_state
from unimem.app.upkeep_service import daily_state
from unimem.app.workspace import library_state

configure_ui = ui_assets.configure_ui


def __getattr__(name):
    """Keep legacy view attributes in sync with direct ui.assets configuration."""
    if name in {"DESKTOP", "PAGE_TEMPLATE"}:
        return getattr(ui_assets, name)
    raise AttributeError(name)


def _panel(view, libraries, key, filters, agent_home):
    if view == "vault" and key == "primary" and libraries[key].role == "personal":
        return Page("vault", {**vault_service.panel_state(), "desktop": ui_assets.DESKTOP})
    if view == "upkeep":
        return Page("upkeep", {**daily_state(key, libraries[key], agent_home), "desktop": ui_assets.DESKTOP})
    if view == "l0_review":
        return Page("review", {**proposals_state(key, libraries[key]), "desktop": ui_assets.DESKTOP})
    if view == "conflicts":
        return Page("conflicts", {**conflict_state(key, libraries[key]), "desktop": ui_assets.DESKTOP})
    if view == "sync_hub":
        return Page("sync", {**hub_state(key, libraries, agent_home), "desktop": ui_assets.DESKTOP})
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
    # Reject direct Python requests before resolving the inbox, a proposal or its preview.
    proposal = review and review[0] == "proposal"
    if (view in {"l0_review", "memory_import"} or proposal) and (key != "primary" or library.role != "personal"):
        if data_only:
            return None
        return render(libraries, key, token, agent_home=agent_home, error="请在个人库打开此页面。")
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
            updater="desktop" if ui_assets.DESKTOP else "cli",
            platform="desk" if ui_assets.DESKTOP else "web", mode="wb-reading" if reading else "wb-browse",
            list_url=escape(query(library=key, **filters.params())),
            column="" if reading else mount, selected=escape(data.get("selected", "")), reader=mount if reading else "",
        )
    editing = tab == "memory" and view in EDITORS
    if data_only and not editing:
        if entry.name or review or (topic_path and view != "memory_import"):
            return None
        if view == "quotas":
            return None  # The usage dashboard has its own /api/quotas contract.

    if tab == "skills" or view == "index":
        unreadable = []
        try:
            markdown, topics = library.read_index(enrich=False, unreadable=unreadable)
        except (ValueError, OSError):
            markdown, topics = "", {}
            unreadable.append("MEMORY.md")
        links = VisibleTopicLinks(library, topics, filters, environment_scope.current_environment_id())
        if tab == "skills":
            return render_skills_tab(
                libraries, key, token, links, q=q, cat=cat, sk_state=sk_state, skill_slug=skill_slug,
                sub_doc=sub_doc, data_only=data_only, raw_mode=raw_mode, notice=notice,
                error=error, agent_home=agent_home,
            )

    heading = MEMORY_HEADINGS.get(view, "记忆库")
    client = ""
    blocked = ""
    if editing:
        data = editor_state(library, key, filters, view, entry, topic_path, topic_draft=topic_draft,
                            index_draft=index_draft, draft_scope=draft_scope, draft_memory_scope=draft_memory_scope,
                            draft_slug=draft_slug, retry=bool(error))
        reader = Page("editor", {**data, "desktop": ui_assets.DESKTOP, "error": error})
        blocked = data.get("blocked", "")
        if blocked:
            heading = _blocked_heading(blocked)
        error = ""
    elif view == "quotas":
        reader = render_quotas_panel(key, token)
    elif view == "memory_import":
        client = memory_import.CLIENTS[import_client]
        reader = Page("inbox", inbox_state(library, import_client, topic_path, q, import_draft))
    elif view == "l0_review" and review_preview:
        heading = "修订预览"
        reader = Page("review", {"library": key, "cards": [review_preview], "desktop": ui_assets.DESKTOP, "preview": True})
    elif view == "index":
        link_params = dict(library=key, **filters.params())
        data = rules_state(library, markdown, links, link_params, raw=raw_mode, failed="MEMORY.md" in unreadable)
        reader = Page("rules", {**data, "desktop": ui_assets.DESKTOP})
    else:
        reader = _panel(view, libraries, key, filters, agent_home)
    if data_only:
        return reader.snapshot() if isinstance(reader, Page) else None
    if view == "vault" and reader is None:
        vault_result = None
        reader = Page("vault", {"denied": True, "desktop": ui_assets.DESKTOP})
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
