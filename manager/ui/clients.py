"""Cross-agent integration cards, memory import inbox, L0 review, and upkeep panels."""

from itertools import combinations
import difflib
import json
import os
import client_components as profiles
from html import escape
import time

from ui.constants import CUR_ATTR, LAYERS, MAX_DESC_CHARS, MAX_TITLE_CHARS
from ui.review_actions import UPKEEP_KIND_LABELS, _render_diff_box, render_l0_review, render_upkeep_panel
from ui.editor import render_layer_radios
from ui.sync_views import render_library_sync_bar
from library_actions import mount_revision
import environment_scope
import audit_log
import memory_import
import session_access
import upkeep
from markdown_render import hidden, query


def format_comp_chip(label, state, suffix=""):
    text = f"{label}{suffix}"
    sep = " " if text and text[-1].isascii() and text[-1].isalnum() else ""
    if state == "off":
        return f'<span class="chip-off">{escape(label)} · 已关闭</span>'
    if state == "managed":
        return f'<span class="chip-ok">✓ {escape(text)}</span>'
    if state in {"drifted", "modified", "conflict", "symlink"}:
        return f'<span class="chip-warn">! {escape(text)}{sep}待检查</span>'
    lbl_sep = " " if label and label[-1].isascii() and label[-1].isalnum() else ""
    return f'<span class="chip-off">○ {escape(label)}{lbl_sep}未配</span>'


def can_batch_connect(info):
    return (info.get("detected") and info["state"] == "unmanaged" and not info.get("issues")
            and not info.get("enrolled") and not info.get("blocked"))


def _recent_clients(home):
    try:
        events = audit_log.read_events(since=time.time() - 7 * 86400, home=home)
        tools = audit_log.READ_TOOLS | audit_log.WRITE_TOOLS
        return {e["client"] for e in events
                if e.get("source") == "mcp" and e.get("ok") and e.get("tool") in tools and e.get("client")}
    except (AttributeError, OSError, TypeError, ValueError):
        # Older or damaged logs must not prevent access to connection settings.
        return set()


def _render_session_search_card(token, key, tab, agent_home):
    """Compact configurable session_search card inside Clients (defaults to cross-project)."""
    try:
        st = session_access.status(agent_home)
    except session_access.SessionError as exc:
        return (
            '<section class="ops-callout ops-callout-warn" id="session-search-settings" aria-label="历史会话回查">'
            f'<div class="activation-head"><strong>历史会话回查</strong><span class="act-meta">{escape(str(exc))}</span></div>'
            '</section>'
        )
    mode = st["mode"]
    rev = st["revision"]
    selected_sources = set(st["sources"])
    rules = [g for g in st["projects"] if g["project"] != session_access.ALL]
    exact = bool(rules) and mode == "project"
    follow = st["follow_connected"]
    current = st["current_environment"]
    status_note = ""
    if not current:
        status_note = "设置来自其他环境。请明确选择本机范围。"
    elif mode != "off" and not exact and not st["allow_mcp"]:
        status_note = "全局检索仅 CLI 可用。切换到任一检索范围将启用 MCP。"
    elif mode != "off" and follow and not selected_sources:
        status_note = "暂无已接入的来源。接入客户端或手动选择来源后才能检索。"
    notice = f'<p class="act-meta">{status_note}</p>' if status_note else ""
    if rules:
        notice += '<p class="act-meta">切换全局范围会替换指定目录的独立授权。</p>'
    rule_rows = []
    for rule in rules:
        names = " · ".join(session_access.SOURCES[k] for k in rule["sources"])
        permission = "MCP + CLI" if rule["allow_mcp"] else "仅 CLI"
        state = "" if rule["active"] else "<span data-ui-label>未生效</span>"
        rule_rows.append(f'<li><code>{escape(rule["project"])}</code> {names} '
                         f'<span data-ui-label>{permission}</span> {state}</li>')
    directory_list = ""
    if rule_rows:
        directory_list = ('<div class="session-directories"><strong>指定目录</strong>'
                          f'<ul>{"".join(rule_rows)}</ul></div>')
    exclusions = "\n".join(st.get("exclusions", ()))
    index_info = st.get("index") or {}
    mode_specs = (
        ("all", "跨所有项目", "Agent 可跨项目检索已选客户端的历史对话，无需手动添加目录。"),
        ("project", "仅当前项目", "只允许检索 Agent 当前工作目录内的历史对话，不跨项目。"),
        ("off", "关闭回查", "停用 session_search 与 session_read，不向 Agent 暴露会话检索工具。"),
    )
    cards = []
    for val, title, desc in mode_specs:
        active = current and mode == val and not exact
        cli_only = active and val != "off" and not st["allow_mcp"]
        cls = "mode-card is-active" if active else "mode-card"
        badge = ("默认生效" if st.get("default") and val == "all" else "当前生效") if active else "点击切换"
        if cli_only:
            badge = "启用 MCP"
        elif active and val != "off" and not st["enabled"]:
            badge = "等待接入"
        cards.append(f"""
              <form method="post" action="/agent#session-search-settings">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("target", "all")}{hidden("op", "session-search")}
                {hidden("session_mode", val)}{hidden("session_revision", rev)}
                <button class="{cls}" type="submit" aria-pressed="{"true" if active else "false"}"{" disabled" if active and not cli_only else ""}>
                  <div class="mode-card-top">
                    <strong>{title}</strong>
                    <span class="mode-card-badge">{badge}</span>
                  </div>
                  <p>{desc}</p>
                </button>
              </form>""")
    source_boxes = "".join(
        f'<label class="session-src-chip"><input type="checkbox" name="source_{k}" value="1"'
        f'{" checked" if k in selected_sources else ""}><span>{escape(label)}</span></label>'
        for k, label in session_access.SOURCES.items()
    )
    idx_meta = ""
    if mode == "all" and st["enabled"] and selected_sources and current:
        if index_info.get("files"):
            idx_text = f'已索引 {index_info["projects"]} 个项目 · {index_info["files"]} 份会话'
        else:
            idx_text = "首次跨项目搜索时自动按需建立本地索引"
        idx_meta = f"""
              <form class="session-index-row" method="post" action="/agent#session-search-settings">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("target", "all")}{hidden("op", "session-index")}
                <span class="act-meta">{escape(idx_text)}</span>
                <button class="btn btn-ghost btn-compact" type="submit">更新索引</button>
              </form>"""
    source_mode = ""
    excluded_field = ""
    if not exact:
        enrolled = selected_sources if follow else session_access.connected_sources(agent_home)
        connected = " · ".join(label for k, label in session_access.SOURCES.items() if k in enrolled)
        source_mode = f"""
                <div class="session-source-mode" role="group" aria-label="来源设置">
                  <label><input type="radio" name="session_sources" value="connected"{" checked" if follow else ""}>
                    <span data-ui-label>跟随已接入客户端</span></label>
                  <label><input type="radio" name="session_sources" value="manual"{" checked" if not follow else ""}>
                    <span data-ui-label>手动选择</span></label>
                </div>
                <span class="act-meta session-connected">{escape(connected) or "暂无已接入的来源"}</span>"""
        excluded_field = f"""
                <label class="session-excl-field">
                  <span>排除目录 <small>可选，每行一个绝对路径（含子目录）</small></span>
                  <textarea name="session_excluded" rows="2" maxlength="262144" spellcheck="false" placeholder="/Users/name/private-project">{escape(exclusions)}</textarea>
                </label>"""
    form = ""
    if current and (not exact or (len(rules) == 1 and rules[0]["active"])):
        form = f"""
              <form class="session-advanced-form" method="post" action="/agent#session-search-settings">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("target", "all")}{hidden("op", "session-search")}
                {hidden("session_mode", mode)}{hidden("session_revision", rev)}{hidden("session_advanced", "1")}
                {source_mode}
                <div class="session-src-grid" role="group" aria-label="允许检索的客户端来源">{source_boxes}</div>
                {excluded_field}
                <div class="session-advanced-actions">
                  <button class="btn btn-secondary btn-compact" type="submit">{"保存来源" if exact else "保存来源与排除项"}</button>
                </div>
              </form>"""
    elif exact:
        form = '<p class="act-meta">请用 CLI 逐个修改指定目录的授权。</p>'
    return f"""
          <section class="ops-callout ops-callout-info" id="session-search-settings" aria-label="历史会话回查">
            <div class="activation-head">
              <strong>历史会话回查</strong>
              <span class="act-meta">供 Agent 通过 MCP（session_search / session_read）按需核对本机历史对话，不影响普通记忆检索</span>
            </div>
            {notice}
            <div class="mode-cards mode-cards-3">{"".join(cards)}</div>
            <details class="stray-files session-advanced">
              <summary>{"指定目录与来源" if exact else "来源、排除目录与索引"}</summary>
              {directory_list}{form}{idx_meta}
            </details>
          </section>"""


def render_agent_panel(token, key, tab="", agent_home=None, library=None, flat=False):
    """Render compact collapsible ops bar (sync + agent summary) with expandable client cards."""
    sync_meta = render_library_sync_bar(library, key, token, tab=tab) if library is not None else None
    try:
        import memoryctl
        import activation_policy

        specs = memoryctl.agent_specs(home=agent_home)
        agents = {aid: memoryctl.inspect_agent(aid, spec) for aid, spec in specs.items()}
        paused = activation_policy.skill_only()
        removable = 0
        defaults_error = ""
        try:
            defaults = memoryctl.client_defaults(agent_home)
        except (ValueError, OSError) as exc:
            defaults_error = f"全局配置读取失败，请检查 client-defaults.json。{exc}"
            defaults = {"selection": [], "revision": ""}
        projected = {aid: profiles.project(defaults["selection"], info["supported"]) for aid, info in agents.items()}
        selectable = [aid for aid, info in agents.items() if can_batch_connect(info) and projected[aid]]
        revisions = {}
        batch = len(selectable) > 1
        priority_cards = []
        uninstalled_cards = []
        managed_count = 0
        drifted_count = 0
        recent = _recent_clients(agent_home) if flat else set()
        for aid, info in agents.items():
            state = info["state"]
            detected = bool(info.get("detected"))
            pending_count = 0
            if aid in memory_import.CLIENTS and key == "primary" and library is not None:
                try:
                    pending_count = len(memory_import.pending(library.root, aid))
                except (OSError, ValueError):
                    pending_count = 0
            name = f'<strong>{escape(info["name"])}</strong>'
            if state == "managed":
                managed_count += 1
                sort_rank = 2
                pill_cls = "status-pill status-pill-managed"
                pill_txt = "已配置"
                if flat:
                    if info["name"] in recent:
                        pill_txt += " · 近 7 天有调用"
                    else:
                        pill_cls = "status-pill"
                        pill_txt += " · 近 7 天未见成功调用"
                btn_html = f"""
                  <form class="intent-secondary" method="post" action="/agent#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    {hidden("target", aid)}{hidden("op", "connect")}
                    <button class="btn btn-ghost btn-compact" type="submit">重新配置</button>
                  </form>
                  <form class="intent-secondary" method="post" action="/agent#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    {hidden("target", aid)}{hidden("op", "disconnect")}
                    <button class="btn btn-danger-ghost btn-compact" type="submit">断开</button>
                  </form>"""
            elif state in {"drifted", "partial"}:
                drifted_count += 1
                sort_rank = 0
                pill_cls = "status-pill status-pill-drifted"
                pill_txt = "配置待检查"
                btn_html = f"""
                  <form method="post" action="/agent#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    {hidden("target", aid)}{hidden("op", "connect")}
                    <button class="btn btn-warn btn-compact" type="submit">更新配置</button>
                  </form>
                  <form class="intent-secondary" method="post" action="/agent#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    {hidden("target", aid)}{hidden("op", "disconnect")}
                    <button class="btn btn-danger-ghost btn-compact" type="submit">断开</button>
                  </form>"""
            else:
                sort_rank = 1 if detected else 3
                pill_cls = "status-pill"
                pill_txt = "未接入"
                if detected:
                    pill_cls = "status-pill status-pill-detected"
                    pill_txt = "本机已安装 · 未接入"
                if batch and aid in selectable:
                    # Keep per-client actions separate from the batch form.
                    # A single, visible checkbox owns each submitted client id.
                    name = (
                        f'<label class="checkbox-row"><input type="checkbox" form="connect-selected" '
                        f'name="include_{escape(aid)}" value="1" checked>{name}</label>'
                    )
                btn_html = f"""
                  <form method="post" action="/agent#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    {hidden("target", aid)}{hidden("op", "connect")}
                    <button class="btn btn-primary btn-compact" type="submit">接入</button>
                  </form>"""

            if aid in memory_import.CLIENTS and key == "primary":
                inbox_link = escape(query(view="memory_import", client=aid) + "#detail-title")
                label = "导入记忆"
                if aid in memory_import.AUTOMATIC_CLIENTS:
                    btn_html += render_native_import_button(token, aid)
                    label = f"待确认记忆 ({pending_count})" if pending_count else "待确认记忆"
                elif pending_count:
                    label = f"导入记忆 ({pending_count})"
                sec_cls = "" if pending_count else " intent-secondary"
                btn_html += f'<a class="btn btn-ghost btn-compact{sec_cls}" href="{inbox_link}">{label}</a>'
            comp = info["components"]
            sk_comp = comp.get("skill", {})
            sk_suffix = f" ({sk_comp.get('linked', 0)}/{sk_comp.get('total', 0)})" if "total" in sk_comp else ""
            hooks_chip = ""
            if "hooks" in comp:
                hooks_state = comp["hooks"]["state"]
                if activation_policy.skill_only():
                    if hooks_state == "managed":
                        hooks_chip = '<span class="chip-ok">✓ 自动记忆 Hooks 已关闭</span>'
                    elif hooks_state in {"drifted", "modified", "conflict", "symlink"}:
                        hooks_chip = '<span class="chip-warn">! 自动记忆 Hooks 待关闭</span>'
                    else:
                        hooks_chip = '<span class="chip-off">○ 自动记忆 Hooks 未配</span>'
                else:
                    hooks_chip = format_comp_chip("自动读写 Hooks", hooks_state)
            hooks = [k for k in info["selection"] if k in profiles.HOOKS]
            removable += bool(hooks)
            label = ""
            if info["enrolled"]:
                applied = {"mcp": "MCP", "instructions": "指令", "skill": "Skills"}
                parts = [value for k, value in applied.items() if k in info["selection"]]
                if "hooks" in comp:
                    parts.append(("Hook 已暂停" if paused else f"{len(hooks)} 项 Hook") if hooks else "无 Hook")
                if "quiet" in info["selection"]:
                    parts.append("静默复盘")
                label = f'<span class="client-combination">{escape(" · ".join(parts))}</span>'
                if projected[aid] and info["selection"] != projected[aid]:
                    label += '<span class="client-custom">与全局不同</span>'
            elif can_batch_connect(info) and not projected[aid] and not defaults_error:
                label = '<span class="client-combination">全局配置不适用，请单独接入</span>'
            available = [k for k in info["supported"] if k not in profiles.BASE]
            plans = {",".join(keys): profiles.event_plan(aid, keys, paused)
                     for n in range(len(available) + 1) for keys in combinations(available, n)}
            editor = {"plans": plans, "defaults": projected[aid],
                "resumeEvents": list(profiles.event_plan(aid, info["selection"])),
                "supported": info["supported"], "selection": info["selection"], "current": info["observed_events"],
                "enrolled": info["enrolled"], "paused": paused, "blocked": info.get("blocked", False),
                "events": profiles.EVENTS.get(aid, {}),
                "revision": "" if info.get("blocked") else memoryctl.client_revision(aid, specs[aid]),
                "paths": {k: str(v["path"]) for k, v in comp.items()},
            }
            revisions[aid] = editor["revision"]
            metadata = escape(json.dumps(editor, ensure_ascii=False, separators=(",", ":")))
            chips = "".join(
                [
                    format_comp_chip("指令规则", comp["instructions"]["state"]) if "instructions" in comp else "",
                    hooks_chip,
                    format_comp_chip("MCP 服务", comp["mcp"]["state"]),
                    format_comp_chip("Skills", sk_comp["state"], sk_suffix) if sk_comp else "",
                ]
            )
            issue_html = (
                f'<p class="agent-issue">{escape("；".join(info["issues"]))}</p>'
                if info["issues"]
                else ""
            )
            card_html = f"""
            <li class="agent-item intent-row" data-agent="{escape(aid)}" data-setup="{metadata}" data-state="{escape(state)}" data-pending="{pending_count}">
              <div class="agent-info">
                <div class="agent-name-row">
                  {name}
                  <span class="{pill_cls}">{pill_txt}</span>
                </div>
                {label}
                <details class="stray-files"><summary>配置详情</summary>
                  <div class="check-chips">{chips}</div>
                </details>
                {issue_html}
              </div>
              <div class="agent-btns{" intent-actions" if state == "managed" and not pending_count else ""}">{btn_html}</div>
            </li>"""
            if sort_rank < 3:
                priority_cards.append((sort_rank, card_html))
            else:
                uninstalled_cards.append(card_html)

        priority_cards.sort(key=lambda pair: pair[0])
        active_cards_html = "".join(html for _, html in priority_cards)

        rebuild_btn = ""
        if not flat and library is not None and not library.is_readonly:
            rebuild_btn = f"""
              <form method="post" action="/rebuild_index#feedback">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("mount_revision", mount_revision(library))}
                <button class="btn btn-secondary btn-compact" type="submit">重建索引</button>
              </form>"""

        # Imports are filed into the primary library, so only its receipts can clear the list.
        stray_root = library.root if library is not None and key == "primary" else None
        stray_list = memoryctl.scan_stray_agent_memories(home=agent_home, root=stray_root)
        stray_alert = ""
        if stray_list:
            stray_items = "".join(f"<li><code>{escape(p)}</code></li>" for p in stray_list[:20])
            extra_note = f"<li>… 另有 {len(stray_list) - 20} 个文件</li>" if len(stray_list) > 20 else ""
            stray_actions = ""
            if key == "primary":
                claude_inbox = escape(query(view="memory_import", client="claude") + "#detail-title")
                stray_actions = f"""
              <div class="ops-callout-actions">
                <form method="post" action="/memory_import">
                  {hidden("csrf", token)}{hidden("op", "import")}{hidden("client", "claude")}
                  <button class="btn btn-warn btn-compact" type="submit">一键导入散落记忆</button>
                </form>
                <a class="btn btn-ghost btn-compact" href="{claude_inbox}">查看待确认队列 →</a>
              </div>"""
            stray_alert = f"""
          <section class="ops-callout ops-callout-warn" aria-label="发现散落原生记忆">
            <div class="ops-callout-head">
              <div>
                <strong>发现 {len(stray_list)} 份未归集的 Claude Code 散落记忆</strong>
              </div>
              {stray_actions}
            </div>
            <details class="stray-files">
              <summary>查看文件路径（{len(stray_list)}）</summary>
              <ul>{stray_items}{extra_note}</ul>
            </details>
          </section>"""

        names = dict(mcp="MCP 服务", instructions="指令规则", skill="同步 Skills", start="启动摘要 / 检索",
                     prompt="技能推荐", checkpoint="任务中提醒", stop="回合复盘")
        if "quiet" in defaults["selection"]:
            names["stop"] = "回合复盘 · AGY 静默"
        summary = [names[k] for k in defaults["selection"] if k != "quiet"]
        if not set(defaults["selection"]).intersection(profiles.HOOKS):
            summary.append("无 Hook")
        elif paused:
            summary.append("Hook 已暂停")
        tags = "".join(f'<span>{escape(value)}</span>' for value in summary)
        revision_fields = "".join(hidden("revision_" + aid, revisions[aid]) for aid in selectable)
        default_data = escape(json.dumps({**defaults, "supported": list(profiles.ORDER)}))
        actions = ""
        if selectable:
            if not batch:
                revision_fields += hidden("include_" + selectable[0], "1")
            actions = f"""
              <button type="button" class="btn btn-ghost btn-compact" data-batch-editor aria-label="接入所选客户端">逐个预览</button>
              <button type="submit" class="btn btn-primary btn-compact">一键接入</button>"""
        scope = (f"{len(selectable)} 个客户端已安装，尚未接入。只接入勾选项，跳过不支持的组件。" if batch else
                 "仅接入下方已安装且未接入的客户端，跳过不支持的组件。" if selectable else
                 "暂无可一键接入的客户端。已接入的客户端可单独调整。")
        detected_banner = f"""
          <form id="{'connect-selected' if batch else 'client-defaults'}" class="client-defaults"
                data-defaults="{default_data}" method="post" action="/agent#feedback" aria-label="全局接入配置">
            {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
            {hidden("target", "selected")}{hidden("op", "apply-defaults")}
            {hidden("defaults_revision", defaults["revision"])}{revision_fields}
            <div class="defaults-copy">
              <strong>全局配置</strong>
              <div class="defaults-tags">{tags}</div>
              <p>{escape(defaults_error or scope)}</p>
            </div>
            <div class="defaults-actions">
              <button type="button" class="btn btn-secondary btn-compact" data-edit-defaults{" disabled" if defaults_error else ""}>编辑全局配置</button>
              {actions}
            </div>
          </form>"""
        agent_chip = '<span class="chip-off">尚未配置客户端</span>'
        if managed_count or drifted_count:
            agent_chip = f'<span class="meta-chip">已配置 {managed_count} 个客户端</span>'
            if drifted_count:
                agent_chip += f'<span class="chip-warn">{drifted_count} 个配置待检查</span>'
        sync_chips = sync_meta["chips"] if sync_meta else ""
        sync_actions = sync_meta["actions"] if sync_meta else ""
        conflict_banner = ""
        if sync_meta and sync_meta["conflicts"]:
            c_href = query(library=key, view="conflicts") + "#detail-title"
            conflict_banner = (
                f'<p class="agent-issue">发现 {len(sync_meta["conflicts"])} 个同步冲突副本，处理后方可推送。'
                f'<a href="{escape(c_href)}">进入可视化对比合并 →</a></p>'
            )

        current_mode = activation_policy.activation_mode()
        is_auto = current_mode == "automatic"
        auto_card_cls = "mode-card is-active" if is_auto else "mode-card"
        skill_card_cls = "mode-card is-active" if not is_auto else "mode-card"
        activation_html = f"""
          <section class="ops-callout ops-callout-info" aria-label="统一记忆启用方式">
            <div class="activation-head">
              <strong>统一记忆启用方式</strong>
              <span class="act-meta">作用于本机所有已接入客户端，切换后请重启客户端或新建会话</span>
            </div>
            <div class="mode-cards">
              <form method="post" action="/agent#feedback">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("target", "all")}{hidden("op", "activation")}{hidden("activation_mode", "automatic")}
                <button class="{auto_card_cls}" type="submit" aria-pressed="{"true" if is_auto else "false"}"{" disabled" if is_auto else ""}>
                  <div class="mode-card-top">
                    <strong>自动记忆</strong>
                    <span class="mode-card-badge">{"当前生效" if is_auto else "点击切换"}</span>
                  </div>
                  <p>对话中按需查找历史记忆，保存可复用的重要结论。</p>
                </button>
              </form>
              <form method="post" action="/agent#feedback">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                {hidden("target", "all")}{hidden("op", "activation")}{hidden("activation_mode", "skill-only")}
                <button class="{skill_card_cls}" type="submit" aria-pressed="{"false" if is_auto else "true"}"{" disabled" if not is_auto else ""}>
                  <div class="mode-card-top">
                    <strong>仅 skill 模式</strong>
                    <span class="mode-card-badge">{"当前生效" if not is_auto else "点击切换"}</span>
                  </div>
                  <p>仅在你明确要求或手动调用 unified-memory 技能时使用记忆。</p>
                </button>
              </form>
            </div>
          </section>"""
        session_html = (
            _render_session_search_card(token, key, tab, agent_home)
            if key == "primary" and (library is None or library.role == "personal")
            else ""
        )
        quick_off = '<button type="button" class="btn btn-secondary btn-compact" data-remove-hooks>批量关闭 Hook</button>' if removable else ""
        sandbox = ('<div class="client-sandbox">隔离试用 · 保存只会修改示例客户端，不影响日用配置。</div>'
                   if os.environ.get("UNIFIED_MEMORY_TRIAL_HOME") else "")
        actions_html = f"""
                <div class="agents-global-actions" role="group" aria-label="客户端管理操作">
                  {quick_off}{rebuild_btn}
                  <form method="post" action="/doctor#feedback">
                    {hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}
                    <button class="btn btn-secondary btn-compact" type="submit">检查并修复记忆库和接入配置</button>
                  </form>
                </div>"""
        uninstalled_html = ""
        if uninstalled_cards:
            open_attr = " open" if not active_cards_html else ""
            uninstalled_html = f"""
          <details class="clients-uninstalled"{open_attr}>
            <summary><span>本机未检测到的其他客户端（{len(uninstalled_cards)}）</span><span class="detail-collapse-hint">手动接入</span></summary>
            <ul class="agents-cards" aria-label="未检测到的客户端">{"".join(uninstalled_cards)}</ul>
          </details>"""
        clients_html = (
            (f'<ul class="agents-cards" aria-label="跨 Agent 统一接入控制">{active_cards_html}</ul>' if active_cards_html else "")
            + uninstalled_html
        )
        if flat:
            return f"""
        <div class="ops-flat">
          {sandbox}
          <div class="agents-ribbon-top">
            <div class="check-chips">{sync_chips}{agent_chip}</div>
            {actions_html}
          </div>
          {conflict_banner}
          {detected_banner}
          {clients_html}
          {activation_html}
          {session_html}
          {stray_alert}
        </div>"""
        return f"""
        <div class="ops-strip">
          <div class="ops-strip-top">
            <div class="ops-strip-left">
              <div class="check-chips">{sync_chips}{agent_chip}</div>
            </div>
            <div class="ops-strip-right">
              {sync_actions}
            </div>
          </div>
          {conflict_banner}
          <details class="ops-drawer">
            <summary class="ops-drawer-summary">
              <span>客户端接入</span>
              <span class="ops-drawer-hint">管理</span>
            </summary>
            <div class="ops-drawer-body">
              <div class="agents-ribbon-top">{actions_html}</div>
              {detected_banner}
              {clients_html}
              {activation_html}
              {session_html}
              {stray_alert}
            </div>
          </details>
        </div>"""
    except OSError:
        return (
            '<div class="agents-ribbon">'
            '<p class="agents-subtitle">当前进程受沙盒限制，无法直接检测客户端目录。请在本地终端运行 <code>umem web</code> 来管理客户端接入。</p>'
            "</div>"
        )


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
