"""AI activity dashboard, usage metrics, 7-day trend chart, lint health, and overview feed."""

from datetime import datetime
from html import escape
from pathlib import Path
import time

from ui.signals import ranked_hits
from ui.chrome import glyph
from ui.constants import LAYERS, LAYER_SHORT
import audit_log
import environment_scope
from library_actions import mount_revision
import unimem_engine as engine
from markdown_render import hidden, query


def _ago_zh(epoch, now=None):
    now = now or time.time()
    diff = max(0, int(now - epoch))
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{diff // 60} 分钟前"
    if diff < 86400:
        return f"{diff // 3600} 小时前"
    return f"{diff // 86400} 天前"


def _load_title_map(root, *, store=None, visible_layers=None):
    """Build a best-effort path -> human title lookup so activity panels avoid raw file slugs."""
    titles = {}
    if store is None and not root:
        return titles
    try:
        if store is None:
            store = engine.MemoryStore(root)
        for item in store.list_entries(include_archived=True, include_expired=True):
            if item.get("path") and item.get("title"):
                titles[item["path"]] = item["title"]
            if visible_layers is not None and item.get("path") and item.get("layer") in LAYERS:
                visible_layers[(store.library_id, item["path"])] = item["layer"]
    except Exception:
        pass
    return titles


def _memory_href(key, filters, **target):
    """Keep the current memory list while replacing the selected item or facet."""
    return query(**{**(filters or {}), "library": key, **target})


def _ref_link(ref, key, event_library="", titles=None, *, filters=None):
    """Return an HTML link for 'library:path' (or bare path) refs.

    Bare paths historically mean the personal library.  The activity dashboard
    is global, though, so it must use the audit event's library instead of the
    currently selected navigation library when one is available.
    """
    ref = str(ref or "")
    lib, _, path = ref.partition(":") if ":" in ref else ("", "", ref)
    if not path:
        return escape(ref)
    selected_library = lib or str(event_library or "").strip() or key
    if selected_library == "personal":
        selected_library = "primary"
    same_library = selected_library == key
    target = {"entry": Path(path).stem} if path.startswith("user-managed/") and path.endswith(".md") else {"topic": path}
    href = _memory_href(selected_library, filters if same_library else None, **target) + "#detail-title"
    label = (titles or {}).get(ref) if lib else None
    if same_library and not label:
        label = (titles or {}).get(path)
    if label:
        prefix = f"{lib} · " if lib and lib != "personal" else ""
        return f'<a href="{escape(href)}" title="{escape(ref)}">{escape(prefix + label)}</a>'
    return f'<a href="{escape(href)}">{escape(ref)}</a>'


_TOOL_LABELS = {"memory_search": "搜索", "memory_read": "读取", "memory_list": "列表", "memory_upsert": "写入",
                "memory_archive": "归档", "memory_libraries": "库列表", "memory_history": "历史版本",
                "memory_lint": "体检", "memory_restore": "恢复版本"}


def _layer_table(by_layer):
    """The denominator covers only searches that recorded promotion information."""
    rows = []
    for layer, label in LAYER_SHORT.items():
        counts = by_layer[layer]
        ratio = f'{counts["promoted"]}/{counts["tracked"]}' if counts["tracked"] else "—"
        rows.append(
            f'<tr><td>{layer} {label}</td><td>{counts["returned"]}</td><td>{ratio}</td>'
            f'<td>{counts["opened"]}</td><td>{counts["upserts"]}</td></tr>'
        )
    return f"""
          <div>
            <div class="usage-head"><h3 id="layer-usage-heading">当前库近 7 天分层用量</h3></div>
            <table class="usage-table" aria-labelledby="layer-usage-heading">
              <thead><tr><th>分层</th><th>检索返回</th><th>分层提升</th><th>主动读取</th><th>新增或更新</th></tr></thead>
              <tbody>{"".join(rows)}</tbody>
            </table>
            <p class="act-meta">按当前库可见条目计次。分层提升显示排名提前的条数 / 有排名记录的返回条数，— 表示无记录。
            主动读取含大纲和小节，不代表实际采纳。写入不含待审提案。</p>
            <p class="act-meta">按库名和路径匹配，同名路径复用可能混计。每次最多统计日志中的 {audit_log.MAX_AUDIT_REFS} 条引用，旧日志只能按目录估计。</p>
          </div>"""


def _usage_section(today, week, *, key="primary"):
    """Context-cost block on the activity page: tokens returned to AI clients and how much was read."""
    by_layer = week.get("by_layer")
    if not (week.get("tokens_total") or week.get("searches") or week.get("session_injections")) and not any(
            any(row.values()) for row in (by_layer or {}).values()):
        return ""
    rate = week.get("read_rate")
    stats = (
        ("今日返回", f'{today.get("tokens_total", 0):,}', "token"),
        ("近 7 天返回", f'{week.get("tokens_total", 0):,}', "token"),
        ("结果被读取", "—" if rate is None else f"{rate * 100:.0f}%",
         f'{week.get("results_read", 0)}/{week.get("results_returned", 0)} 条'),
        ("搜了没读", f'{week.get("searches_without_read", 0)}', f'/ {week.get("searches", 0)} 次搜索'),
    )
    stat_html = "".join(
        f'<div class="usage-stat"><span>{escape(label)}</span>'
        f'<strong>{escape(value)}<small>{escape(unit)}</small></strong></div>'
        for label, value, unit in stats
    )
    tools = sorted((week.get("by_tool") or {}).items(), key=lambda kv: -kv[1]["tokens"])
    tool_rows = "".join(
        f'<tr><td>{escape(_TOOL_LABELS.get(tool, tool))}</td><td>{item["calls"]}</td>'
        f'<td>{item["tokens"]:,}</td><td>{item["avg_tokens"]:,}</td></tr>'
        for tool, item in tools
    )
    if week.get("session_injections"):
        avg = round(week["session_injection_tokens"] / week["session_injections"])
        tool_rows += (f'<tr><td>会话及轮次注入</td><td>{week["session_injections"]}</td>'
                      f'<td>{week["session_injection_tokens"]:,}</td><td>{avg:,}</td></tr>')
    tool_html = (
        '<table class="usage-table"><thead><tr><th>工具</th><th>次数</th><th>token</th><th>平均</th></tr></thead>'
        f'<tbody>{tool_rows}</tbody></table>'
        if tool_rows else '<p class="act-meta">还没有带大小的记录：重启客户端后的新调用才会记录 token。</p>'
    )
    ranks = list((week.get("read_ranks") or {}).items())
    top = max((count for _, count in ranks), default=0)
    rank_html = "".join(
        f'<li><span class="usage-rank">第 {escape(rank)} 条</span>'
        f'<progress class="usage-bar" max="100" value="{max(4, round(count * 100 / top))}">{count}</progress>'
        f'<span class="usage-count">{count} 次</span></li>'
        for rank, count in ranks
    ) if top else ""
    rank_html = (f'<ul class="usage-ranks" role="list">{rank_html}</ul>' if rank_html
                 else '<p class="act-meta">近 7 天没有读取过搜索结果。</p>')
    note = ("token 为估算值：中文 1 字约 1 token，其他约 4 字符 1 token。"
            "「被读取」指同一客户端在下一次搜索前、30 分钟内读了这条结果。")
    quotas_href = escape(query(library=key, view="quotas"))
    return f"""
        <section class="activity-usage" aria-labelledby="usage-heading">
          <div class="usage-head"><h2 id="usage-heading">上下文用量</h2>
            <span class="usage-hint" title="{escape(note)}">估算 ⓘ · <a href="{quotas_href}">查看 Agent 套餐额度 →</a></span></div>
          <div class="usage-stats">{stat_html}</div>
          {_layer_table(by_layer) if by_layer else ""}
          <div class="usage-cols">
            <div><h4>近 7 天按工具</h4>{tool_html}</div>
            <div><h4>AI 读的结果排在第几条</h4>
              {rank_html}</div>
          </div>
        </section>"""


_LINT_CHECK_LABELS = {
    "secret-leak": "包含疑似明文凭据",
    "expired-entry": "有效期已过，待复核",
    "duplicate-frontmatter": "正文里混进了 frontmatter",
    "index-missing": "不在索引里",
    "index-orphan": "索引指向了不存在的文件",
    "missing-description": "缺摘要",
    "missing-date": "缺验证日期",
    "stale-snapshot": "快照太久没更新",
    "oversized": "条目过长",
    "duplicate-topic": "疑似同主题重复",
}


def _daily_trend_section(daily, pipeline=None, *, legacy=False, embedded=False):
    """Render a compact 7-day read/write trend chart so users can spot write-pipeline drops."""
    if not daily:
        return ""
    peak = max((max(d.get("reads", 0), d.get("writes", 0)) for d in daily), default=0)
    total_writes = sum(d.get("writes", 0) for d in daily)
    total_reads = sum(d.get("reads", 0) for d in daily)
    cols = []
    for day in daily:
        reads = day.get("reads", 0)
        writes = day.get("writes", 0)
        nudges = day.get("nudges", 0)
        checkpoints = day.get("checkpoints", 0)
        r_step = max(1, min(10, round(reads * 10 / peak))) if peak and reads else 0
        w_step = max(1, min(10, round(writes * 10 / peak))) if peak and writes else 0
        tip = (
            f'{day.get("iso_date", day.get("date", ""))}：查询 {reads} 次 · 写入 {writes} 次 · '
            f'阶段提醒 {checkpoints} 次 · 沉淀提醒 {nudges} 次'
        )
        cols.append(
            f'<div class="trend-col" title="{escape(tip)}" data-reads="{int(reads)}" data-writes="{int(writes)}">'
            f'<div class="trend-bars">'
            f'<span class="trend-bar trend-bar-read trend-h{r_step}"></span>'
            f'<span class="trend-bar trend-bar-write trend-h{w_step}"></span>'
            f"</div>"
            f'<span class="trend-counts"><span>{reads}查</span><span>{writes}写</span></span>'
            f'<span class="trend-day">{escape(day.get("date", ""))}</span>'
            f"</div>"
        )
    pipeline_html = ""
    if isinstance(pipeline, dict) and (pipeline.get("writes") or pipeline.get("nudges") or pipeline.get("checkpoints")):
        pills = []
        if pipeline.get("writes"):
            append_cnt = pipeline.get("append_writes", 0)
            pills.append(f'<span>增量追加 <strong>{append_cnt}/{pipeline["writes"]}</strong></span>')
        if pipeline.get("checkpoints"):
            pills.append(f'<span>阶段提醒 <strong>{pipeline["checkpoints"]}</strong> 次</span>')
        if pipeline.get("nudges"):
            rate = pipeline.get("nudge_conversion_rate")
            rate_txt = "—" if rate is None else f"{rate * 100:.0f}%"
            pills.append(
                f'<span>提醒转化 <strong>{rate_txt}</strong> ({pipeline.get("nudge_conversions", 0)}/{pipeline["nudges"]})</span>'
            )
        if pipeline.get("write_p95_ms") is not None:
            p95 = pipeline["write_p95_ms"]
            slow_cnt = pipeline.get("slow_writes", 0)
            slow_note = f' · <em class="act-err">{slow_cnt} 次慢写</em>' if slow_cnt else ""
            pills.append(f'<span>写入 P95 <strong>{p95} ms</strong>{slow_note}</span>')
        if pills:
            pipeline_html = f'<div class="pipeline-strip">{"".join(pills)}</div>'
    if embedded:
        return f'<div class="daily-trend">{"".join(cols)}</div>'
    heading_id = "legacy-trend-heading" if legacy else "trend-heading"
    heading = "旧版记录 · 未标环境" if legacy else "近 7 天读写趋势"
    return (
        f'<section class="activity-usage" aria-labelledby="{heading_id}">'
        f'<div class="usage-head"><h2 id="{heading_id}">{heading}</h2>'
        f'<span class="usage-hint">共查 {total_reads} 次 · 共写 {total_writes} 次 '
        '<span class="trend-legend"><i class="trend-dot trend-dot-read"></i>查询 '
        '<i class="trend-dot trend-dot-write"></i>写入</span></span></div>'
        f'<div class="daily-trend">{"".join(cols)}</div>{pipeline_html}</section>'
    )


def _legacy_section(legacy, *, expanded):
    """Local historical totals, kept separate from attributed activity and live references."""
    if not legacy:
        return ""
    days = legacy["daily"]
    reads, writes = (sum(day[k] for day in days) for k in ("reads", "writes"))
    tokens = (f'其中 {legacy["measured"]:,} 次调用记录了用量，约 {legacy["tokens"]:,} token。'
              if legacy["measured"] else "")
    detail = (
        '<p class="act-meta">近 7 天本地日志中没有环境编号的成功调用。'
        f'仅展示汇总，不计入当前环境的命中、来源或待核实提醒。{tokens}</p>'
    )
    chart = _daily_trend_section(days, legacy=True, embedded=not expanded)
    if expanded:
        return f'<div class="activity-legacy">{chart}{detail}</div>'
    return (f'<details class="activity-legacy"><summary>旧版记录 · 未标环境 · 共查 {reads} 次 · 共写 {writes} 次</summary>'
            f'{chart}{detail}</details>')


def _lint_edit_href(ref, key, filters=None):
    if ref.startswith("user-managed/") and ref.endswith(".md"):
        return _memory_href(key, filters, entry=Path(ref).stem, view="edit") + "#detail-title"
    if any(ref.startswith(f"{folder}/") for folder in engine.LAYER_DIRS.values()):
        return _memory_href(key, filters, topic=ref, view="edit_topic") + "#detail-title"
    return ""


def _lint_section(key, root, token="", readonly=False, return_view="", return_meta=False, titles=None,
                  *, store=None, filters=None, library=None):
    """Library health: the problems a curation pass should fix, worst first."""
    if store is None and not root:
        return ("", False) if return_meta else ""
    try:
        if store is None:
            store = engine.MemoryStore(root)
        report = store.lint()
    except Exception:
        return ("", False) if return_meta else ""
    findings = report.get("findings") or []
    if not findings:
        empty_html = (
            '<section id="lint-section" class="activity-usage"><div class="usage-head"><h2>记忆库体检</h2>'
            f'<span class="usage-hint chip-ok">✓ {report.get("entries", 0)} 条记忆全部健康</span></div></section>'
        )
        return (empty_html, False) if return_meta else empty_html
    titles = titles if titles is not None else _load_title_map(root, store=store)
    readonly = readonly or store.mode == "ro"
    return_fields = "".join(hidden("return_" + k, v) for k, v in (filters or {}).items())
    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order.get(f["severity"], 3), f["ref"]))
    counts = report.get("summary", {}).get("by_severity", {})
    urgent = bool(counts.get("error") or counts.get("warning"))
    chips = " · ".join(
        f"{label} {counts[sev]}"
        for sev, label in (("error", "需要修"), ("warning", "该看一眼"), ("info", "可以优化"))
        if counts.get(sev)
    )
    has_index_issue = any(f["check"] in {"index-missing", "index-orphan"} for f in findings)
    rebuild_btn = ""
    if has_index_issue and token and not readonly:
        rebuild_btn = (
            '<form class="inline-form" action="/rebuild_index#feedback" method="post">'
            f'{hidden("csrf", token)}{hidden("library", key)}{hidden("return_view", return_view)}{return_fields}'
            '<button class="btn btn-secondary btn-compact" type="submit">一键重建索引</button></form>'
        )

    def _render_finding(item):
        cls = "act-err" if item["severity"] == "error" else ("chip-warn" if item["severity"] == "warning" else "act-meta")
        label = _LINT_CHECK_LABELS.get(item["check"], item["check"])
        ref = item["ref"]
        actions = []
        is_topic_ref = any(ref.startswith(f"{folder}/") for folder in engine.LAYER_DIRS.values())
        if (
            token
            and not readonly
            and is_topic_ref
            and library is not None
            and item["check"] in {"missing-date", "stale-snapshot"}
        ):
            try:
                topic = library.read_topic(ref)
            except (ValueError, OSError):
                topic = None
            if topic and topic.revision and not engine.is_date_expired(topic.valid_until):
                actions.append(
                    f'<form class="inline-form" action="/verify_topic#feedback" method="post">'
                    f'{hidden("csrf", token)}{hidden("library", key)}{hidden("revision", topic.revision)}'
                    f'{hidden("environment_id", environment_scope.current_environment_id())}'
                    f'{hidden("mount_revision", mount_revision(library))}'
                    f'{hidden("topic", ref)}{hidden("return_view", return_view)}{return_fields}'
                    '<button class="btn btn-ghost btn-compact" type="submit">今日核实</button></form>'
                )
        edit_href = "" if readonly else _lint_edit_href(ref, key, filters)
        if edit_href and item["check"] not in {"index-orphan"}:
            btn_label = "立即处理" if item["severity"] == "error" else "去编辑"
            actions.append(f'<a class="btn btn-ghost btn-compact" href="{escape(edit_href)}">{btn_label}</a>')
        action_html = f'<span class="lint-actions intent-actions">{"".join(actions)}</span>' if actions else ""
        return (
            f'<li class="intent-row"><div class="lint-row-head"><span>{_ref_link(ref, key, titles=titles, filters=filters)} '
            f'<span class="{cls}">{escape(label)}</span></span>{action_html}</div>'
            f'<span class="act-meta">{escape(item["detail"])} → {escape(item["hint"])}</span></li>'
        )

    rows = [_render_finding(item) for item in findings[:8]]
    more = ""
    if len(findings) > 8:
        extra_rows = "".join(_render_finding(item) for item in findings[8:])
        more = (
            f'<details class="lint-more"><summary>其余 {len(findings) - 8} 条体检项</summary>'
            f'<ul class="lint-list" role="list">{extra_rows}</ul></details>'
        )
    section_cls = "activity-usage lint-urgent" if urgent else "activity-usage"
    upkeep_link = (
        f'<a class="btn btn-ghost btn-compact" href="{escape(query(library=key, view="upkeep"))}">整理日报 →</a>'
        if not readonly
        else ""
    )
    html_out = (
        f'<section id="lint-section" class="{section_cls}"><div class="usage-head"><h2>记忆库体检</h2>'
        f'<span class="usage-hint">{escape(chips)} {rebuild_btn} {upkeep_link}</span></div>'
        f'<ul class="lint-list" role="list">{"".join(rows)}</ul>{more}</section>'
    )
    return (html_out, urgent) if return_meta else html_out


def _recent_activity(summary, key, titles, libraries, filters, *, show_empty=True):
    """Resolve global events through the corresponding live mount, once per referenced library."""
    maps = {key: titles}
    libraries = libraries or {}
    now = summary["now"]

    def link(event):
        ref = str(event.get("ref") or "")
        owner = audit_log._ref_library(event, ref)
        selected = "primary" if owner == "personal" else owner
        path = ref.split(":", 1)[-1]
        if selected not in maps:
            library = libraries.get(selected)
            if not library or library.store.library_id != owner:
                return ""
            maps[selected] = _load_title_map(library.root, store=library.store)
        title = maps[selected].get(path)
        if not title:
            # Unmounted, deleted, or out-of-scope entries have no safe destination.
            # Never substitute a raw path or a same-name title from another library.
            return ""
        if selected in libraries and (selected != key or "hits" in event):
            title = f"{libraries[selected].label} · {title}"
        return _ref_link(path, selected, titles={path: title}, filters=filters if selected == key else None)

    def meta(event):
        client = str(event.get("client") or "未知客户端")
        return f'{escape(client)} · {escape(_ago_zh(event["t"], now))}'

    writes = []
    for event in summary["recent_writes"]:
        target = link(event)
        if target:
            status = "已归档 · " if event.get("tool") == "memory_archive" else ""
            writes.append(f'<li>{target}<span class="act-meta">{status}{meta(event)}</span></li>')
    queries = [
        f'<li><span>{escape(str(q["query"]))}</span><span class="act-meta">'
        f'{escape(str(q.get("hits", 0)))} 条 · {meta(q)}</span></li>'
        for q in summary["recent_queries"][:6]
    ]
    hits = [
        f'<li>{target}<span class="act-meta" title="近 7 天，每次成功搜索或读取对同一条记忆只计一次">{h["hits"]} 次命中</span></li>'
        for h in summary["top_hits"] if (target := link(h))
    ]
    sections = []
    for heading, rows, mark in (("最近写入", writes[:6], "file"), ("最近查询", queries, "search"),
                                ("近 7 天高频命中", hits, "target")):
        if rows:
            sections.append(f'<section data-mark="{mark}"><h3>{heading}</h3><ul role="list">{"".join(rows)}</ul></section>')
    if not sections:
        return '<p class="activity-empty">近 7 天暂无可显示的读写记录。</p>' if show_empty else ""
    return f'<div class="activity-cols">{"".join(sections)}</div>'


def _today_cards(summary):
    """Use only attributed counters. Unknown token totals are distinct from a measured zero."""
    today = summary.get("usage_today") or {}
    amount = today.get("tokens_total")
    chips = []
    for field, label in (("checkpoints_today", "阶段提醒"), ("nudges_today", "沉淀提醒")):
        if summary.get(field):
            chips.append(f'<span>{label} {summary[field]} 次</span>')
    errors = sum(c.get("errors_today", 0) for c in summary.get("clients", []))
    if errors:
        chips.append(f'<span class="act-err">今日失败调用 {errors} 次</span>')
    legacy = summary.get("legacy")
    scope = "当前环境 · 全部记忆库" if legacy else "本机全部记忆库"
    cards = (
        ("今日查询", summary["reads_today"], "次", "search", 0),
        ("今日写入", summary["writes_today"], "次", "file", 1),
        ("空结果搜索", summary.get("empty_searches_today", 0), "次", "target", 3),
        ("今日返回", amount if amount or today.get("by_tool") else None, "token 估算", "bolt", 2),
    )
    tiles = []
    for name, count, unit, icon, color in cards:
        number = "—" if count is None else f"{count:,}"
        tiles.append(
            f'<div class="day-total color-{color}"><dt><span class="panel-sign">{glyph(icon, 19)}</span>'
            f'{name}</dt><dd>{number}<small>{unit}</small></dd></div>'
        )
    return (f'<div class="activity-origin"><span>{glyph("auto", 16)}{scope}</span>{"".join(chips)}'
            '<span class="metric-note">只统计成功读写，待审提案不计入写入。</span></div>'
            f'<dl class="day-totals">{"".join(tiles)}</dl>')


def render_activity_panel(key, agent_home=None, root=None, token="", readonly=False, return_view="",
                          *, store=None, filters=None, libraries=None):
    """First-screen dashboard: what AI clients searched/read/wrote locally (from the audit log)."""
    visible_layers = {}
    # A fallback MemoryStore has no mount policy and is personal-only.
    scoped = (getattr(store, "library_id", "personal") == ("personal" if key == "primary" else key))
    titles = _load_title_map(root, store=store, visible_layers=visible_layers if scoped else None)
    try:
        summary = audit_log.summarize(home=agent_home, visible_layers=visible_layers, include_legacy=True,
                                      environment_id=environment_scope.current_environment_id())
        summary = dict(summary, top_hits=ranked_hits(libraries or {}, summary["now"], home=agent_home))
    except Exception:
        return '<p class="activity-empty" role="alert">暂时无法统计读写动态，请刷新重试。</p>'
    now = summary["now"]
    seen = {c["client"]: c for c in summary["clients"]}

    is_skill_only = False
    try:
        import activation_policy

        is_skill_only = activation_policy.skill_only()
    except Exception:
        pass

    client_rows = []
    configured = []
    try:
        from unimem.app import control

        for aid, spec in control.agent_specs(home=agent_home).items():
            info = control.inspect_agent(aid, spec)
            if info["state"] in {"managed", "partial", "drifted"}:
                configured.append(info)
    except Exception:
        configured = []
    names_done = set()
    for info in configured:
        name = info["name"]
        names_done.add(name)
        hooks = info["components"].get("hooks")
        auto = ""
        if hooks is not None:
            if is_skill_only:
                auto = (
                    '<span class="meta-chip">仅 skill 模式</span>'
                    if hooks["state"] == "managed"
                    else '<span class="chip-warn">! 自动 Hooks 待同步</span>'
                )
            else:
                auto = (
                    '<span class="chip-ok">✓ 自动读写已就绪</span>'
                    if hooks["state"] == "managed"
                    else '<span class="chip-warn">! 仅工具就绪，自动读写未接管</span>'
                )
        elif "instructions" in info["components"]:
            auto = (
                '<span class="chip-ok">✓ 规则已注入</span>'
                if info["components"]["instructions"]["state"] == "managed"
                else '<span class="chip-warn">! 规则未就绪</span>'
            )
        c = seen.get(name)
        if c:
            act = (
                f'最近调用 {escape(_ago_zh(c["last_t"], now))} · 今日查 {c["reads_today"]} / 写 {c["writes_today"]}'
                + (f' · <span class="act-err">{c["errors_today"]} 次失败</span>' if c["errors_today"] else "")
            )
        elif is_skill_only:
            act = '<span class="act-meta">按需触发，近 7 天暂无调用</span>'
        else:
            act = '<span class="act-meta">近 7 天暂无调用（如刚配置请重启该客户端）</span>'
        client_rows.append(f'<li><strong>{escape(name)}</strong> {auto}<span class="act-meta">{act}</span></li>')
    for name, c in seen.items():
        if name not in names_done:
            client_rows.append(
                f'<li><strong>{escape(name)}</strong><span class="act-meta">最近调用 {escape(_ago_zh(c["last_t"], now))}'
                f' · 今日查 {c["reads_today"]} / 写 {c["writes_today"]}</span></li>'
            )

    recent_cols = _recent_activity(summary, key, titles if scoped else {}, libraries, filters, show_empty=False)
    usage_week = summary.get("usage_7d") or {}
    usage_section = _usage_section(summary.get("usage_today") or {}, usage_week, key=key)
    days = summary.get("daily") or []
    legacy = summary.get("legacy")
    has_activity = any(d["reads"] or d["writes"] for d in days)
    trend_section = _daily_trend_section(days, pipeline=usage_week.get("write_pipeline")) if has_activity or any(
        d["checkpoints"] or d["nudges"] for d in days) else ""
    legacy_section = _legacy_section(legacy, expanded=not has_activity)
    if not has_activity and not recent_cols and not summary["recent_writes"]:
        href = escape(query(library=key, view="activity"))
        prompt = ("请重启正在使用的 AI 客户端或重连 MCP。下次读写记忆后，刷新即可查看。"
                  if legacy else "AI 客户端或 CLI 搜索、读取或写入记忆后，刷新即可查看。")
        recent_cols = (f'<div class="activity-empty"><strong>当前环境近 7 个自然日暂无成功读写</strong>'
                       f'<p>{prompt} <a href="{href}">刷新动态</a></p></div>')
    lint_section, lint_urgent = _lint_section(
        key, root, token=token, readonly=readonly, return_view=return_view, return_meta=True, titles=titles,
        store=store, filters=filters, library=(libraries or {}).get(key),
    )
    l0_banner = ""
    if root and key == "primary" and not readonly:
        try:
            l0_proposals = store.list_l0_proposals() if store else []
        except (OSError, ValueError, RuntimeError):
            l0_banner = '<p>审批检查未完成，请刷新后重试。</p>'
            l0_proposals = []
        if l0_proposals:
            l0_href = escape(query(library=key, view="l0_review"))
            names = "、".join(escape(p.get("title") or p["name"]) for p in l0_proposals[:3])
            l0_banner = (
                '<section class="activity-usage lint-urgent" aria-label="约束审批提醒">'
                '<div class="usage-head"><h2>L0 约束待确认</h2>'
                f'<span class="usage-hint">{len(l0_proposals)} 条 AI 提议尚未生效 '
                f'<a class="btn btn-primary btn-compact" href="{l0_href}">立即核对 Diff →</a></span></div>'
                f'<p class="act-meta">待审条目：{names}</p></section>'
            )
    # The standalone page already supplies its own title.
    title = "" if return_view == "activity" else "<h2>AI 读写动态</h2>"
    stats = ["当前环境 · 全部记忆库" if legacy else "本机全部记忆库", f'今日查询 {summary["reads_today"]} 次', f'今日写入 {summary["writes_today"]} 次']
    for field, label in (("empty_searches_today", "空结果搜索"), ("checkpoints_today", "阶段提醒"), ("nudges_today", "沉淀提醒")):
        if summary.get(field):
            stats.append(f"{label} {summary[field]} 次")
    clients_section = (
        '<section class="activity-usage" id="activity-agents"><div class="usage-head"><h2>客户端调用状态</h2>'
        f'<a class="btn btn-ghost btn-compact" href="{escape(query(library=key, view="clients"))}">管理客户端 →</a></div>'
        f'<ul class="activity-clients" role="list">{"".join(client_rows) or "<li class=act-meta>尚无已接入客户端</li>"}</ul></section>'
    )
    top_alerts = f"{l0_banner}{lint_section}" if lint_urgent else l0_banner
    tail_lint = "" if lint_urgent else lint_section

    return f"""
      <section class="activity-panel" aria-label="AI 读写动态">
        <div class="recent-panel-title">
          {title}
          <span class="recent-stats" title="按本机 MCP 和 CLI 成功读写统计，待审提案不计入写入。下方列表仅显示当前可访问的记忆。">{escape(" · ".join(stats))}</span>
        </div>
        {_today_cards(summary)}
        {top_alerts}
        <div class="activity-pages">
          <div id="activity-overview">
            {trend_section}
            {recent_cols}
            {legacy_section}
          </div>
          {usage_section}
          {tail_lint}
          {clients_section}
        </div>
      </section>"""


def render_overview(topics, entries, key, root=None, token="", readonly=False, *, store=None, filters=None, include_activity=True, libraries=None):
    """Render Recent Work timeline + L0-L4 overview dashboard when no topic is selected."""
    now_dt = datetime.now().astimezone()
    now_ep = now_dt.timestamp()
    layer_counts = {lk: 0 for lk in LAYERS}
    recent_pool = []

    for t in topics.values():
        if t.layer in layer_counts:
            layer_counts[t.layer] += 1
        if t.layer != "L4":
            recent_pool.append(("index", t))
    for e in entries:
        if e.status == "active" and e.layer in layer_counts:
            layer_counts[e.layer] += 1
            recent_pool.append(("user", e))

    recent_pool.sort(key=lambda pair: (-pair[1].updated_epoch, -pair[1].created_epoch, pair[1].title.casefold()))
    today_cnt = sum(1 for _, it in recent_pool if now_ep - it.updated_epoch <= 86400)
    week_cnt = sum(1 for _, it in recent_pool if now_ep - it.updated_epoch <= 7 * 86400)

    recent_items_html = []
    for kind, it in recent_pool[:8]:
        target = {"topic": it.path} if kind == "index" else {"entry": it.name}
        href = _memory_href(key, filters, **target) + "#detail-title"
        newly = engine.is_newly_created(it.created_at, it.updated_at)
        act_badge = (
            '<span class="act-badge act-new">新写入</span>'
            if newly
            else '<span class="act-badge act-upd">已更新</span>'
        )
        upd_rel, upd_full, upd_iso = engine.format_relative_zh(it.updated_at or it.created_at, now_dt=now_dt)
        if newly:
            time_meta = (
                f'<span class="recent-time-meta">'
                f'<time datetime="{escape(upd_iso)}" data-ts="{escape(upd_iso)}" data-mode="new">{escape(upd_rel)}写入</time>'
                f'<span>· {escape(upd_full)}</span>'
                f"</span>"
            )
        else:
            _, cre_full, _ = engine.format_relative_zh(it.created_at, now_dt=now_dt)
            cre_short = cre_full.split(" ")[0]
            time_meta = (
                f'<span class="recent-time-meta">'
                f'<time datetime="{escape(upd_iso)}" data-ts="{escape(upd_iso)}" data-mode="upd">{escape(upd_rel)}更新</time>'
                f'<span>· 始于 {escape(cre_short)}</span>'
                f"</span>"
            )
        desc_line = f'<p class="recent-desc">{escape(it.description)}</p>' if it.description else ""
        recent_items_html.append(
            f"""
          <li class="recent-item">
            <a class="recent-link" href="{escape(href)}">
              <div class="recent-row-top">
                <span class="layer-badge layer-{it.layer}">{it.layer}</span>
                {act_badge}
                <strong class="recent-title">{escape(it.title)}</strong>
                {time_meta}
              </div>
              {desc_line}
            </a>
          </li>"""
        )

    recent_more_href = _memory_href(key, filters, window="7d")
    recent_panel = f"""
      <section class="recent-panel" aria-labelledby="recent-work-heading">
        <div class="recent-panel-head">
          <div class="recent-panel-title">
            <h2 id="recent-work-heading">最近工作动态</h2>
            <span class="recent-stats">今日活跃 {today_cnt} 条 · 近 7 天活跃 {week_cnt} 条</span>
          </div>
          <a class="btn btn-secondary btn-compact" href="{escape(recent_more_href)}">筛选近 7 天全部 →</a>
        </div>
        <ul class="recent-list" role="list">{"".join(recent_items_html)}</ul>
      </section>"""

    cards = []
    for lk, (lname, _, _) in LAYERS.items():
        href = _memory_href(key, filters, layer=lk)
        cards.append(
            f"""
          <a class="overview-card" href="{escape(href)}">
            <div class="overview-card-top">
              <span class="layer-badge layer-{lk}">{lk} · {escape(lname)}</span>
              <span class="overview-num">{layer_counts[lk]}</span>
            </div>
          </a>"""
        )

    return f"""
      {render_activity_panel(key, root=root, token=token, readonly=readonly, store=store, filters=filters, libraries=libraries) if include_activity else ""}
      {recent_panel}
      <div class="overview-grid">{"".join(cards)}</div>"""
