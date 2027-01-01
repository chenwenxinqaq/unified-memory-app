"""HTML view facade and page router for the Unified Memory Web & Desktop console.

Domain-specific renderers live under ``manager/ui/``:
- ``ui.constants``: shared layer/skill/limit definitions and nav icons
- ``ui.assets``: modular CSS (``manager/styles/``) and JS (``manager/js/``) loaders
- ``ui.skills``: skill search, documents and client status
- ``ui.navigation``: desktop navigation, status strip and result layout
- ``ui.editor``: memory/index forms, detail metadata, entry cards, links, version history
- ``ui.sync_views``: Git sync status bar, Sync Hub, conflict diff/merge, share dialog
- ``ui.pages``: JSON page boundary for native ES modules
- ``ui.activity``: AI activity feed, usage stats, 7-day trend, lint health, overview
"""

from datetime import datetime
from itertools import chain
from html import escape
from pathlib import Path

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
from ui.editor import (
    VERSION_REASONS,
    entry_link,
    library_nav_html,
    render_card_time_html,
    render_delete_dialog_html,
    render_detail_timestamps_html,
    render_index_editor_html,
    render_layer_radios,
    render_memory_editor_html,
    render_scope_radios,
    render_topic_links_html,
    render_topic_versions_html,
    skill_entry_link,
    topic_read_error,
)
from ui.sync_views import (
    display_remote_url,
    render_conflicts_view_html,
    render_layer_checkboxes,
    render_share_dialog_html,
    render_sync_hub_html,
)
from ui.review_actions import render_l0_review, render_upkeep_panel
from unimem.app.import_service import inbox_state
from ui.activity import activity_state, _ref_link
from ui.pages import Page
from unimem.app.client_service import clients_page
from ui.quotas import render_quotas_panel

from ui.skills import filter_skills, render_skills_overview, render_skills_tab
from ui.navigation import (
    _collect_library_health,
    _desktop_sidebar_badges,
    desktop_navigation,
    desktop_results,
    desktop_status_strip,
    web_navigation,
)
from browse import (
    MemoryFilters, MemoryResults, VisibleTopicLinks, filter_and_score, query_plan, top_hit_citations, topic_search_fields,
)
from ui.listing import Listing
from ui import workbench
from unimem.app.signals import WorkspaceSignals
from ui.inspector import render_content, render_inspector
import entry_fields
import environment_scope
import memory_import
import unimem_engine as engine
from library_actions import mount_revision
from markdown_render import hidden, query, render_markdown_html

DESKTOP = ui_assets.DESKTOP
PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


from ui import chrome
import vault_view


def configure_ui(*, desktop=False, template=None):
    """Synchronize desktop mode and HTML page template with the controller."""
    global DESKTOP, PAGE_TEMPLATE
    ui_assets.configure_ui(desktop=desktop, template=template)
    DESKTOP = ui_assets.DESKTOP
    PAGE_TEMPLATE = ui_assets.PAGE_TEMPLATE


def _panel(view, libraries, key, filters, agent_home):
    if view == "activity":
        return Page("activity", activity_state(key, libraries, filters.params(), agent_home))
    if view == "clients":
        return Page("clients", clients_page(key, libraries[key], agent_home))
    return None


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
    if data_only:
        if tab != "memory" or entry.name or review:
            return None
        if view == "memory_import" and key == "primary":
            return Page("inbox", inbox_state(library, import_client, topic_path, q)).snapshot()
        if topic_path:
            return None
        panel = _panel(view, libraries, key, filters, agent_home)
        return panel.snapshot() if panel else None
    current = environment_scope.current_environment_id()
    home = tab == "memory" and not (view or topic_path or entry.name or review)
    # The Web reader replaces the list just as the desktop reader does.
    # Resolve its actual links lazily instead of rescoring an invisible sidebar.
    show_list = home
    try:
        entries, unreadable = library.list() if show_list else ([], [])
    except (ValueError, OSError):
        entries, unreadable = [], ["user-managed/"]
    try:
        markdown, topics = library.read_index(enrich=show_list or (tab == "skills" and not DESKTOP), unreadable=unreadable)
    except (ValueError, OSError):
        markdown, topics = "", {}
        unreadable.append("MEMORY.md")

    requested_topic_path = topic_path
    if topic_path and view != "memory_import":
        # Tolerate library-qualified refs belonging to the active library (e.g. team-mymem:methods/foo.md).
        ref_lib, sep, rel_part = topic_path.partition(":") if ":" in topic_path else ("", "", "")
        if sep and ((ref_lib == key) or (key == "primary" and ref_lib == "personal")):
            topic_path = rel_part
        try:
            topic_path = library._canonical_topic_path(topic_path, topics)
        except ValueError:
            # Keep the original value for a diagnostic error page.  A topic
            # from another library must not be silently redirected.
            pass

    if tab == "skills":
        links = VisibleTopicLinks(library, topics, filters, current) if DESKTOP else {
            p: t for p, t in topics.items() if filters.accepts(t, library, current)
        }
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
            raw_mode=raw_mode,
            notice=notice,
            error=error,
            agent_home=agent_home,
        )

    now_dt = datetime.now().astimezone()

    link_params = dict(library=key, **filters.params())
    return_fields = "".join(hidden("return_" + k, v) for k, v in filters.params().items())
    return_fields += hidden("mount_revision", mount_revision(library))
    listing = overview = None
    if show_list:
        available = MemoryFilters()
        items = [item for item in chain(topics.values(), entries) if available.accepts(item, library, current)]
        signals = WorkspaceSignals(library, key, current, now_dt, home=agent_home, items=items)
        overview = workbench.Overview(key, library, items, signals, unreadable, now=now_dt, agent_home=agent_home)
        entries = [note for note in entries if filters.accepts(note, library, current)]
        visible = {p: t for p, t in topics.items() if filters.accepts(t, library, current)}
        candidates, entries = workbench.through_lens(filters, signals, visible, entries)
        results = MemoryResults(library, candidates, entries, filters, now_dt, signals=signals)
        listing = Listing(key, filters, results, current, now_dt, topic_path, entry.name, signals=signals)
    else:
        visible = {}
    link_topics = visible if show_list else VisibleTopicLinks(library, topics, filters, current)

    home_link = query(library=key)
    activity_link = query(library=key, view="activity")
    index_link = query(**link_params, view="index") + "#detail-title"
    new_link = query(**link_params, view="new") + "#detail-title"
    restricted = library.allowed_layers != set(LAYERS)
    # Direct links can outlive an environment change. Require a deliberate switch
    # to the read-only view before displaying another environment's content.
    selected_entry = entry if entry.name and view != "edit_topic" else None
    selection_error = None
    if topic_path and view in {"", "edit_topic"} and not selected_entry:
        try:
            selected_entry = library.read_topic(topic_path, topics)
        except (OSError, ValueError) as exc:
            selection_error = exc
    owner = selected_entry.environment_id if selected_entry else ""
    foreign = not environment_scope.matches(owner, role=library.role, current=current)
    scope_chip = (f'<span class="meta-chip">其他环境 · 只读 · {escape(owner)}</span>' if foreign else "")
    editor_options = dict(terms_enabled=entry_fields.settings(library.root)["terms"],
                          memory_scope=draft_memory_scope, shared=library.role == "shared",
                          library_label=library.label, has_error=bool(error),
                          return_fields=return_fields, environment_id=owner, allowed_layers=library.allowed_layers)

    attributes = ""
    detail_badges = ""
    detail_submeta = ""
    detail_toolbar = ""
    reader = ""
    editor_html = ""
    confirm_dialog_html = ""

    if foreign and (not environment_scope.valid_id(owner) or env != "other" or view in {"edit", "edit_topic"}):
        heading = "这条记忆属于其他环境"
        if environment_scope.valid_id(owner):
            target = {"entry": entry.name} if entry.name else {"topic": topic_path}
            href = query(library=key, **filters.params(env="other"), **target)
            reader = f'<a class="btn btn-ghost" href="{escape(href)}">只读查看环境 {escape(owner)} 的记忆</a>'
        else:
            error = "环境字段损坏，请在原始文件中核对适用范围。"
    elif review:
        from ui.review_actions import render_proposal_card, render_suggestion_card

        kind, item_id = review
        heading = {"proposal": "审批操作约束", "upkeep": "核对整理建议", "sync_issue": "核对同步状态"}[kind]
        try:
            if kind == "proposal":
                reader = render_proposal_card(token, key, library, item_id, return_fields=return_fields)
            elif kind == "upkeep":
                reader = render_suggestion_card(token, key, library, item_id, return_fields=return_fields,
                                                agent_home=agent_home)
            else:
                health = _collect_library_health(key, library)
                route = "conflicts" if health["conflicts"] else "sync_hub"
                text = (f'{health["conflicts"]} 个文件有冲突' if health["conflicts"]
                        else health["sync_issue"] or "同步状态已更新")
                href = escape(query(**link_params, view=route))
                reader = f'<p>{escape(text)}</p><a class="btn btn-secondary" href="{href}">查看同步详情</a>'
        except (OSError, ValueError, RuntimeError):
            error = "此项已处理、已变化或当前环境不可用，请刷新清单。"
            reader = f'<a href="{escape(query(**link_params))}">刷新待我关注</a>'
    elif view == "edit_index" and restricted:
        heading = "当前挂载仅开放部分层级，无法编辑全库索引。"
    elif view in {"new", "edit", "edit_topic", "edit_index"} and library.is_readonly:
        heading = f"{library.label}（只读共享库）"
        detail_badges = '<div class="detail-badges"><span class="meta-chip">只读共享库</span></div>'
        error = error or f"当前库「{library.label}」为只读挂载，不支持在页面中新建或编辑。"
        reader = f'<a href="{escape(home_link)}">返回记忆库</a>'
    elif view == "new":
        heading = "新建记忆"
        default_scope = draft_scope or ("user" if source == "user" else "index")
        default_layer = (
            topic_draft.layer
            if topic_draft
            else (entry.layer if entry.title or entry.body else (layer or "L1"))
        )
        editor_html = render_memory_editor_html(
            **editor_options,
            mode="new",
            scope=default_scope,
            token=token,
            library_key=key,
            layer=default_layer,
            title=topic_draft.title if topic_draft else entry.title,
            description=topic_draft.description if topic_draft else entry.description,
            body=topic_draft.body if topic_draft else entry.body,
            aliases=(topic_draft or entry).aliases, keywords=(topic_draft or entry).keywords,
            verified_at=topic_draft.verified_at if topic_draft else entry.verified_at,
            valid_until=topic_draft.valid_until if topic_draft else entry.valid_until,
            slug=draft_slug,
            cancel_link=query(**link_params),
        )
    elif view == "edit" and entry.name:
        heading = f"编辑手记 · {entry.title or entry.name}"
        detail_submeta = f'<p class="detail-path"><code>user-managed/{escape(entry.name)}.md</code></p>'
        _, upd_full, _ = engine.format_relative_zh(entry.updated_at, now_dt=now_dt)
        meta_note = (
            f"<span>当前状态：{STATES[entry.status]} · 类型：{escape(entry.resolved_type())} · "
            f"上次修改：{escape(upd_full or entry.updated_at)}</span>"
            f"<code>user-managed/{escape(entry.name)}.md</code>"
        )
        editor_html = render_memory_editor_html(
            **editor_options,
            mode="edit",
            scope="user",
            token=token,
            library_key=key,
            layer=entry.layer,
            title=entry.title,
            description=entry.description,
            body=entry.body,
            entry_name=entry.name,
            revision=entry.revision,
            entry_type=entry.entry_type,
            aliases=entry.aliases, keywords=entry.keywords,
            verified_at=entry.verified_at,
            valid_until=entry.valid_until,
            cancel_link=query(**link_params, entry=entry.name) + "#detail-title",
            file_meta_note=meta_note,
        )
    elif view == "edit_topic" and (topic_draft or topic_path):
        try:
            if selection_error and topic_draft is None:
                raise selection_error
            t_entry = topic_draft if topic_draft is not None else selected_entry
            heading = f"编辑记忆 · {t_entry.title}"
            lname = LAYERS.get(t_entry.layer, ("记忆", "reference", ""))[0]
            detail_badges = (
                f'<div class="detail-badges">'
                f'<span class="layer-badge layer-{t_entry.layer}">{t_entry.layer} · {escape(lname)}</span>'
                f"</div>"
            )
            detail_submeta = f'<p class="detail-path"><code>{escape(t_entry.path)}</code></p>'
            meta_note = (
                f"<span>类型：{escape(t_entry.entry_type)} · 保存时将自动同步更新 MEMORY.md</span>"
                f"<code>{escape(t_entry.path)}</code>"
            )
            editor_html = render_memory_editor_html(
                **editor_options,
                mode="edit_topic",
                scope="index",
                token=token,
                library_key=key,
                layer=t_entry.layer,
                title=t_entry.title,
                description=t_entry.description,
                body=t_entry.body,
                orig_topic=t_entry.path,
                revision=t_entry.revision,
                entry_type=t_entry.entry_type,
                aliases=t_entry.aliases, keywords=t_entry.keywords,
                verified_at=t_entry.verified_at,
                valid_until=t_entry.valid_until,
                cancel_link=query(**link_params, topic=t_entry.path) + "#detail-title",
                file_meta_note=meta_note,
            )
        except (ValueError, OSError) as exc:
            heading = "无法编辑条目"
            error = error or topic_read_error(
                library,
                requested_topic_path or topic_path,
                exc,
            )
            detail_toolbar = (
                f'<a class="btn btn-ghost btn-compact" href="{escape(home_link)}">'
                "返回当前库概览</a>"
            )
    elif view == "edit_index":
        heading = "编辑 MEMORY.md · 全库原始索引（含所有环境）"
        detail_submeta = f'<p class="detail-path"><code>{escape(str(library.index))}</code></p>'
        try:
            idx_text, idx_rev = index_draft if index_draft is not None else library.read_index_with_revision()
            editor_html = render_index_editor_html(
                token=token,
                library_key=key,
                markdown_text=idx_text,
                library_label=library.label, has_error=bool(error),
                revision=idx_rev,
                cancel_link=query(**link_params, view="index") + "#detail-title",
                index_path=library.index, return_fields=return_fields,
            )
        except OSError:
            error = error or "无法读取 MEMORY.md。"
    elif entry.name and entry.revision:
        heading = entry.title
        lname = LAYERS[entry.layer][0]
        status_chip = f'<span class="meta-chip">{STATES[entry.status]}</span>' if entry.status != "active" else ""
        detail_badges = (
            f'<div class="detail-badges">'
            f'<span class="layer-badge layer-{entry.layer}">{entry.layer} · {escape(lname)}</span>'
            f'<span class="meta-chip">个人手记</span>'
            f"{scope_chip}{status_chip}"
            f"</div>"
        )
        detail_submeta = render_detail_timestamps_html(
            f"user-managed/{entry.name}.md",
            entry.created_at,
            entry.updated_at,
            now_dt,
        )
        edit_href = query(**link_params, entry=entry.name, view="edit") + "#detail-title"
        toggle_href = query(**link_params, entry=entry.name, raw="" if raw_mode else "1") + "#detail-title"
        toggle_label = "阅读视图" if raw_mode else "查看源码"
        act, act_label = ("archive", "归档") if entry.status == "active" else ("restore", "恢复")
        signal = WorkspaceSignals(library, key, current, now_dt, home=agent_home, items=[entry]).for_item(entry)
        verify_note = ""
        if (not foreign and not library.is_readonly and entry.status == "active" and entry.layer != "L4"
                and signal.expiration != "已过期"):
            verify_note = f"""
              <form action="/verify_note#feedback" method="post" aria-label="标记手记为今日已核实">
                {hidden("csrf", token)}{hidden("name", entry.name)}{hidden("revision", entry.revision)}
                {hidden("library", key)}{return_fields}{hidden("environment_id", current)}
                {hidden("return_review", "1") if lens == "attention" else ""}
                <button class="btn btn-secondary btn-compact" type="submit">今日核实</button>
              </form>"""
        detail_toolbar = f"""
          <a class="btn wb-compose btn-compact" href="{escape(edit_href)}">{workbench.icon("edit")}编辑手记</a>
          {verify_note if not signal.needs_review else ""}
          <button class="btn btn-secondary btn-compact" type="button" data-copy-target="copy-markdown-source" aria-label="复制正文">复制</button>
          <details class="action-menu" data-safe-menu>
            <summary class="btn btn-secondary btn-compact"><span>更多</span><span class="reicon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span></summary>
            <div class="action-menu-pop">
              <a class="action-menu-item" href="{escape(toggle_href)}">{toggle_label}</a>
              <form action="/{act}#feedback" method="post" aria-label="{act_label}当前条目">
                {hidden("csrf", token)}{hidden("name", entry.name)}{hidden("revision", entry.revision)}
                {hidden("library", key)}{return_fields}
                <button class="action-menu-item" type="submit">{act_label}</button>
              </form>
              <button class="action-menu-item action-menu-danger" type="button" commandfor="delete-dialog" command="show-modal">删除</button>
            </div>
          </details>"""
        confirm_dialog_html = render_delete_dialog_html(
            token=token,
            library_key=key,
            scope="user",
            target_id=entry.name, return_fields=return_fields,
            display_path=f"user-managed/{entry.name}.md",
            revision=entry.revision,
        )
        if foreign or library.is_readonly:
            confirm_dialog_html = ""
            detail_toolbar = f'<a class="btn btn-secondary btn-compact" href="{escape(toggle_href)}">{toggle_label}</a>'
        attributes = render_inspector(entry, signal, library=library, key=key, token=token,
                                      return_fields=return_fields, raw_mode=raw_mode)
        if signal.attention and not foreign:
            attributes = workbench.review_prompt(signal, entry, library, link_params, edit_href,
                                                 verify_note, agent_home) + attributes
        body_html = (
            f'<pre class="markdown-raw">{escape(entry.markdown())}</pre>'
            if raw_mode
            else render_markdown_html(
                entry.body,
                f"user-managed/{entry.name}.md",
                library.root,
                link_topics,
                link_params,
                skip_h1=entry.title,
            )
        )
        copy_source = f'<textarea id="copy-markdown-source" hidden readonly>{escape(entry.body)}</textarea>'
        reader = render_content(entry, body_html, raw_mode=raw_mode) + copy_source
    elif view == "activity":
        heading = "读写动态"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "quotas":
        heading = "Agent 用量"
        reader = render_quotas_panel(key, token)
    elif view == 'vault':
        heading = '密钥箱'
        reader = vault_view.render_panel(token, key, result=vault_result)
    elif view == "clients":
        heading = "客户端接入"
        reader = _panel(view, libraries, key, filters, agent_home)
    elif view == "memory_import":
        heading = f"{memory_import.CLIENTS[import_client]} 待确认记忆"
        detail_toolbar = f'<a class="btn btn-ghost btn-compact" href="{escape(query(view="clients"))}">返回客户端接入</a>'
        reader = Page("inbox", inbox_state(library, import_client, topic_path, q, import_draft))
    elif view == "l0_review":
        heading = "L0 操作约束待确认区"
        detail_toolbar = f'<a class="btn btn-ghost btn-compact" href="{escape(home_link)}">返回记忆库</a>'
        reader = render_l0_review(token, key, library)
    elif view == "upkeep":
        heading = f"记忆整理日报 · {library.label}"
        detail_toolbar = f'<a class="btn btn-ghost btn-compact" href="{escape(activity_link)}">返回读写动态</a>'
        reader = render_upkeep_panel(token, key, library, agent_home=agent_home)
    elif view == "sync_hub":
        heading = "共享记忆库与 Git 同步中心"
        detail_toolbar = f'<a class="btn btn-ghost btn-compact" href="{escape(home_link)}">返回记忆库</a>'
        reader = render_sync_hub_html(token, key, libraries, agent_home=agent_home) + vault_view.render_settings(token, key)
    elif view == "conflicts":
        heading = f"同步冲突对比与合并 · {library.label}"
        detail_toolbar = (
            f'<a class="btn btn-ghost btn-compact" href="{escape(query(library=key, view="sync_hub"))}#detail-title">共享与同步</a>'
            f'<a class="btn btn-ghost btn-compact" href="{escape(home_link)}">返回记忆库</a>'
        )
        reader = render_conflicts_view_html(token, key, library)
    elif view == "index":
        heading = "记忆规则与索引"
        index_scope = "全库原始索引（含所有环境）"
        if restricted:
            index_scope = "挂载范围内的适用索引"
            markdown = library.store.read_entry("MEMORY.md", full=True)["content"]
        detail_submeta = (
            f'<p class="index-scope">MEMORY.md · {index_scope}</p>'
            f'<p class="detail-path"><code>{escape(str(library.index))}</code></p>'
        )
        edit_idx_href = query(**link_params, view="edit_index") + "#detail-title"
        toggle_href = query(**link_params, view="index", raw="" if raw_mode else "1") + "#detail-title"
        edit_idx_btn = (
            ""
            if library.is_readonly or restricted
            else f'<a class="btn btn-primary btn-compact" href="{escape(edit_idx_href)}">编辑 MEMORY.md</a>'
        )
        detail_toolbar = (
            f'{edit_idx_btn}'
            f'<a class="btn btn-secondary btn-compact" href="{escape(toggle_href)}">'
            f'{"阅读视图" if raw_mode else "查看源码"}</a>'
        )
        reader = (
            f'<pre class="markdown-raw">{escape(markdown)}</pre>'
            if raw_mode
            else render_markdown_html(markdown, "MEMORY.md", library.root, link_topics, link_params, skip_h1="")
        )
    elif topic_path:
        try:
            if selection_error:
                raise selection_error
            if not selected_entry:
                raise ValueError("无法核实该条目的适用环境。")
            t_entry = selected_entry
            detail = t_entry.markdown
            heading = t_entry.title
            lname = LAYERS[t_entry.layer][0]
            detail_badges = (
                f'<div class="detail-badges">'
                f'<span class="layer-badge layer-{t_entry.layer}">{t_entry.layer} · {escape(lname)}</span>'
                f"{scope_chip}"
                f"</div>"
            )
            detail_submeta = render_detail_timestamps_html(
                t_entry.path,
                t_entry.created_at,
                t_entry.updated_at,
                now_dt,
            )
            edit_topic_href = query(**link_params, topic=t_entry.path, view="edit_topic") + "#detail-title"
            toggle_href = query(**link_params, topic=t_entry.path, raw="" if raw_mode else "1") + "#detail-title"
            signal = WorkspaceSignals(library, key, current, now_dt, home=agent_home, items=[t_entry]).for_item(t_entry)
            if library.is_readonly or foreign:
                detail_toolbar = (
                    '<button class="btn btn-secondary btn-compact" type="button" data-copy-target="copy-markdown-source" aria-label="复制正文">复制</button>'
                    f'<a class="btn btn-secondary btn-compact" href="{escape(toggle_href)}">'
                    f'{"阅读视图" if raw_mode else "查看源码"}</a>'
                )
            else:
                verify_btn = ""
                if t_entry.layer != "L4" and signal.expiration != "已过期":
                    verify_btn = f"""
                      <form action="/verify_topic#feedback" method="post" aria-label="标记当前记忆为今日已核实">
                        {hidden("csrf", token)}{hidden("library", key)}
                        {hidden("environment_id", current)}{hidden("return_review", "1") if lens == "attention" else ""}
                        {return_fields}{hidden("topic", t_entry.path)}{hidden("revision", t_entry.revision)}
                        <button class="btn btn-secondary btn-compact" type="submit">今日核实</button>
                      </form>"""
                archive_btn = ""
                if t_entry.layer != "L4" and "L4" in library.allowed_layers:
                    archive_btn = f"""
                      <form action="/archive_topic#feedback" method="post" aria-label="归档当前记忆到 L4">
                        {hidden("csrf", token)}{hidden("library", key)}
                        {return_fields}{hidden("topic", t_entry.path)}{hidden("revision", t_entry.revision)}
                        <button class="action-menu-item" type="submit">归档至 L4</button>
                      </form>"""
                writable_shared = [
                    (lk, lib)
                    for lk, lib in libraries.items()
                    if lib.role == "shared" and not lib.is_readonly
                ]
                share_btn = ""
                share_dialog = ""
                if library.role == "personal" and writable_shared and not t_entry.environment_id:
                    share_btn = '<button class="btn btn-secondary btn-compact" type="button" commandfor="share-dialog" command="show-modal" aria-label="分享到共享库">分享</button>'
                    share_dialog = render_share_dialog_html(token, key, t_entry, writable_shared)
                detail_toolbar = f"""
                  <a class="btn wb-compose btn-compact" href="{escape(edit_topic_href)}" aria-label="编辑记忆">{workbench.icon("edit")}编辑</a>
                  {verify_btn if not signal.needs_review else ""}
                  {share_btn}
                  <button class="btn btn-secondary btn-compact" type="button" data-copy-target="copy-markdown-source" aria-label="复制正文">复制</button>
                  <details class="action-menu" data-safe-menu>
                    <summary class="btn btn-secondary btn-compact"><span>更多</span><span class="reicon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span></summary>
                    <div class="action-menu-pop">
                      <a class="action-menu-item" href="{escape(toggle_href)}">{"阅读视图" if raw_mode else "查看源码"}</a>
                      {archive_btn}
                      <button class="action-menu-item action-menu-danger" type="button" commandfor="delete-dialog" command="show-modal">删除</button>
                    </div>
                  </details>"""
                confirm_dialog_html = render_delete_dialog_html(
                    token=token,
                    library_key=key,
                    scope="index",
                    target_id=t_entry.path, return_fields=return_fields,
                    display_path=t_entry.path,
                    revision=t_entry.revision,
                ) + share_dialog
            attributes = render_inspector(t_entry, signal, library=library, key=key, token=token,
                                          return_fields=return_fields, raw_mode=raw_mode)
            if signal.attention and not foreign:
                callout = workbench.review_prompt(signal, t_entry, library, link_params, edit_topic_href,
                                                 "" if library.is_readonly else verify_btn, agent_home)
                attributes = callout + attributes
            body_html = (
                f'<pre class="markdown-raw">{escape(detail)}</pre>'
                if raw_mode
                else render_markdown_html(
                    detail,
                    t_entry.path,
                    library.root,
                    link_topics,
                    link_params,
                    skip_h1=t_entry.title,
                )
            )
            slug = Path(t_entry.path).stem
            links, backlinks = ([], []) if foreign else library.topic_links(t_entry.path, detail)
            copy_source = f'<textarea id="copy-markdown-source" hidden readonly>{escape(detail)}</textarea>'
            reader = (
                render_content(t_entry, body_html, raw_mode=raw_mode)
                + render_topic_links_html(key, links, backlinks, filters=filters.params())
                + render_topic_versions_html(token, key, slug, [] if foreign else library.topic_versions(slug),
                                             library.is_readonly, return_fields=return_fields + hidden("revision", t_entry.revision))
                + copy_source
            )
        except (ValueError, OSError) as exc:
            heading = "无法读取条目"
            error = error or topic_read_error(
                library,
                requested_topic_path or topic_path,
                exc,
            )
            detail_toolbar = (
                f'<a class="btn btn-ghost btn-compact" href="{escape(home_link)}">'
                "返回当前库概览</a>"
            )
    else:
        heading = "搜索结果" if q else "记忆库"

    feedback = ""
    if error:
        feedback = f'<p class="message error" id="feedback" role="alert" tabindex="-1">{escape(error)}</p>'
    elif notice:
        feedback = f'<p class="message" id="feedback" role="status" tabindex="-1">{escape(notice)}</p>'
    unreadable_note = ""
    if unreadable:
        names = "、".join(escape(name) for name in unreadable)
        unreadable_note = f'<p class="message error">无法读取这些文件，请检查格式：{names}</p>'

    if isinstance(reader, Page):
        reader = reader.mount(token)
    elif editor_html or view == "conflicts":
        reader += '<script type="module" src="/js/shared/legacy-forms.js"></script>'

    section = {"memory_import": "clients", "conflicts": "sync_hub",
               "edit_index": "index", "upkeep": "activity"}.get(view, view)
    settings = section in {"clients", "sync_hub", "l0_review", "activity", "quotas", "vault"}
    reading = not (home or settings or editor_html)
    memory_tab = not settings and section != "index"
    mode_tabs = (
        f'<a class="mode-tab" href="{escape(query(library=key))}"{CUR_ATTR if memory_tab else ""}>记忆库</a>'
        f'<a class="mode-tab" href="{escape(query(library=key, tab="skills"))}">技能</a>'
    )
    new_btn_html = (
        ""
        if library.is_readonly or editor_html or env == "other"
        else f'<a class="btn wb-compose" data-new-memory href="{escape(new_link)}" aria-label="新建记忆">{workbench.icon("new")}新建</a>'
    )
    topbar_cta = new_btn_html

    # Serve a complete result list or a single authorized document. Wide clients
    # compose the two panes without rescoring the corpus on every arrow press.
    if home or (reading and not view):
        selected_id = ("entry:" + entry.name if entry.name else "topic:" + topic_path) if not home else ""
        column, placeholder = workbench.result_panel(listing, library, overview, new_btn_html, DESKTOP) if home else ("", "")
        if review:
            selected_id = ":".join(review)
        return workbench.TEMPLATE.substitute(
            app_bar=chrome.header(key, library, filters=filters), mobile_nav=chrome.extras(key),
            platform="desk" if DESKTOP else "web", mode="wb-browse" if home else "wb-reading",
            key=escape(key), heading=escape(heading), list_url=escape(query(**link_params)),
            skip_target="filter-q" if home else "detail-title", back_label="搜索结果" if q else ("待我关注" if lens == "attention" else "记忆库"),
            rail=workbench.rail(libraries, key, current, filters=filters, overview=overview, desktop=DESKTOP, token=token, agent_home=agent_home),
            column=column, placeholder=placeholder,
            list_feedback=(feedback + unreadable_note) if home else "", feedback="" if home else feedback,
            badges=detail_badges, toolbar=detail_toolbar, attributes=attributes, reader=reader,
            metadata=(f'<details class="wb-metadata"><summary>文件与时间</summary>{detail_submeta}</details>'
                      if detail_submeta else ""),
            selected=escape(selected_id), dialogs=confirm_dialog_html, web_dialog="" if DESKTOP else workbench.WEB_DIALOG.substitute(),
        )

    selected = "library" if memory_tab else section
    desk_back_href = ""
    desk_back_label = ""
    desk_current_label = ""
    desk_badges = {}
    if DESKTOP:
        if section == "sync_hub":
            selected = "sync"
            topbar_cta = ""
            if view == "sync_hub":
                detail_toolbar = ""
            if view == "conflicts":
                desk_back_href = query(library=key, view="sync_hub")
                desk_back_label = "共享与同步"
                desk_current_label = "同步冲突"
        elif settings:
            detail_badges = detail_submeta = ""
            topbar_cta = ""
            if view in {"upkeep", "l0_review", "memory_import"}:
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

    page_class = "library-home" if home else "memory-page"
    if settings:
        page_class += " settings-view"
        topbar_cta = ""
    if reading:
        page_class += " reading-memory"
    if editor_html:
        page_class += " editing-memory"
    count = len(listing.results.rows) if listing else 0
    return load_template().substitute(
        **(
            desktop_navigation(
                key,
                selected,
                back_href=desk_back_href,
                back_label=desk_back_label,
                current_label=desk_current_label,
                badges=desk_badges,
                home_count=count if home else None,
            )
            if DESKTOP
            else {}
        ),
        app_bar=chrome.header(key, library, view or "library"),
        mobile_nav=chrome.extras(key, view or "library"),
        work_rail=workbench.rail(libraries, key, current, section="library" if memory_tab else section,
                                 desktop=DESKTOP, token=token, agent_home=agent_home),
        web_dialog=workbench.WEB_DIALOG.substitute(),
        active_library=escape(key),
        page_class=page_class,
        library=escape(library.label),
        home_link=escape(home_link),
        mode_tabs=mode_tabs,
        library_nav=library_nav_html(libraries, key, compact=not DESKTOP),
        topbar_cta=topbar_cta,
        update_csrf=escape(token),
        index_link=escape(index_link),
        skip_target="filter-q" if home else "detail-title",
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
        editor=editor_html,
        confirm_dialog=confirm_dialog_html,
        feedback="" if home and not DESKTOP else feedback,
        list_feedback=feedback if home and not DESKTOP else "",
        unreadable=unreadable_note,
        listing=listing.html if listing else "",
        count=len(listing.results.rows) if listing else 0,
        q=escape(q),
    )
