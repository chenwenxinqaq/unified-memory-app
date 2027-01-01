"""Skill search, document navigation and client attachment status."""

from html import escape
from pathlib import Path

from ui import assets, workbench, chrome
import environment_scope
from ui.clients import render_agent_panel
from ui.constants import CUR_ATTR, SKILL_CATS
from ui.editor import library_nav_html, skill_entry_link
from ui.navigation import _desktop_sidebar_badges, desktop_navigation, web_navigation
from ui.listing import search_box

import unimem_engine as engine
import skills_hub
from markdown_render import hidden, query, render_markdown_html


def discover_skills(library, key):
    """Only the personal library is linked to local client configurations."""
    from unimem.features.clients.state import skill_category

    personal = key == "primary"
    return [
        {
            **item,
            "folder": item["slug"],
            "path": item["source_path"],
            "category": skill_category(item["slug"]),
        }
        for item in skills_hub.discover_library_skills(library.root, "personal" if personal else key, trust="personal" if personal else "shared")
    ]


def _skills_and_clients(library, key, agent_home):
    from unimem.app import control

    if key != "primary":
        return discover_skills(library, key), {}
    try:
        matrix = control.inspect_skills_matrix(home=agent_home)
    except OSError:
        return discover_skills(library, key), {}
    specs = {aid: spec for aid, spec in control.agent_specs(home=agent_home).items() if "skills_dir" in spec}
    return matrix, specs


def _matches_state(skill, state):
    return state == "all" or skill["enabled"] == (state == "enabled")


def filter_skills(skills_matrix, q, cat, sk_state):
    """Filter unified skills by category, enabled state, and search query."""
    raw_terms, subtokens = engine.build_query_features(q)
    out = []
    for sk in skills_matrix:
        if (cat and sk["category"] != cat) or not _matches_state(sk, sk_state):
            continue
        score = 1
        if q.strip():
            try:
                body = (Path(sk["path"]) / "SKILL.md").read_text(encoding="utf-8", errors="replace")
            except OSError:
                # A skill can disappear between discovery and indexing the list.
                body = ""
            score, _ = engine.score_fields(
                raw_terms, subtokens, sk["folder"].casefold(), sk["name"].casefold(),
                sk["description"].casefold(), body.casefold(), task_query=False,
            )
            if not score:
                continue
        out.append((score, sk))
    if raw_terms:
        out.sort(key=lambda r: (-r[0], r[1]["name"].casefold()))
    return [sk for _, sk in out]


def _skill_list(skills_matrix, params, skill_slug, sk_state):
    """Rank once, then count what each filter would show with the others applied."""
    q, cat = params["q"], params["cat"]
    results = filter_skills(skills_matrix, q, "", "all")
    in_state = [sk for sk in results if _matches_state(sk, sk_state)]
    in_cat = [sk for sk in results if not cat or sk["category"] == cat]
    terms = [term for term in q.split() if len(term) >= 2]
    rows = [
        skill_entry_link(
            sk, query(**params, skill=sk["folder"]), sk["folder"] == skill_slug,
            highlight_terms=terms,
        )
        for sk in in_cat if _matches_state(sk, sk_state)
    ]
    if rows:
        listing = f'<ul class="entry-list" role="list">{"".join(rows)}</ul>'
    elif skills_matrix:
        listing = '<p class="empty">没有匹配的技能，试试清空搜索或切换分类。</p>'
    else:
        listing = '<p class="empty">当前记忆库还没有技能。</p>'

    enabled = sum(sk["enabled"] for sk in in_cat)
    states = [("all", "全部", len(in_cat)), ("enabled", "已启用", enabled),
              ("disabled", "已停用", len(in_cat) - enabled)]
    state_tabs = []
    for state, label, count in states:
        href = query(**{**params, "sk_state": "" if state == "all" else state})
        state_tabs.append(
            f'<a class="seg-link" href="{escape(href)}"{CUR_ATTR if sk_state == state else ""}>'
            f'{label} ({count})</a>'
        )
    return listing, len(rows), "".join(state_tabs), in_state


def render_skills_overview(skills_matrix, key, *, q="", sk_state="all", cat="", desktop=False):
    """One set of category tiles. Counts already reflect the search and state filters."""
    cards = []
    for ck, label, name in (("", "全部", "grid"), ("infra", "核心/基建", "collection"), ("general", "通用辅助", "skills")):
        count = sum(not ck or sk["category"] == ck for sk in skills_matrix)
        href = query(library=key, tab="skills", q=q, cat=ck, sk_state="" if sk_state == "all" else sk_state)
        current = CUR_ATTR if ck == cat else ""
        counter = "pill-count" if desktop else "overview-num"
        cards.append(
            f'<a class="overview-card" href="{escape(href)}"{current}>'
            f'{chrome.glyph(name)}{escape(label)} <span class="{counter}">{count}</span></a>'
        )
    return f'<div class="overview-grid">{"".join(cards)}</div>'


def _skill_badges(skill):
    label, layer, _ = SKILL_CATS.get(skill["category"], ("通用", "L2", ""))
    mode, status = ("on", "已启用") if skill.get("enabled") else ("off", "已停用")
    return (f'<div class="detail-badges"><span class="layer-badge layer-{layer}">{escape(label)}</span>'
            f'<span class="skill-state {mode}">{status}</span></div>')


def _skill_connections(skill, specs, key):
    if not specs:
        return ""
    chips = []
    connected = 0
    for aid, spec in specs.items():
        name = escape(spec["name"])
        state = skill["agents"].get(aid, "absent")
        if state in {"linked", "managed_copy"}:
            connected += 1
        if state == "linked":
            text = f"✓ {name} 已挂载"
        elif state == "managed_copy":
            text = f"✓ {name} 托管副本"
        elif state == "linked_other":
            text = f"! {name} 已链接其他来源"
        elif state == "broken_link":
            text = f"! {name} 链接失效"
        elif state == "standalone":
            text = f"! {name} 独立副本"
        else:
            text = f"○ {name} 未挂载"
        if not skill.get("enabled_by_client", {}).get(aid, True):
            text += " · 已停用"
        tone = "success" if text.startswith("✓") else "warning" if text.startswith("!") else "absent"
        chips.append(f'<li class="attachment-{tone}">{text}</li>')
    href = escape(query(library=key, view="clients"))
    return (f'<aside class="skill-connections"><h2>{chrome.glyph("clients")}客户端挂载'
            f'<span>{connected} / {len(specs)}</span></h2><ul>{"".join(chips)}</ul>'
            f'<a class="btn btn-secondary" href="{href}">管理客户端 {chrome.glyph("arrow", 14)}</a></aside>')


def _skill_document(library, topics, params, slug, sub_doc, raw_mode):
    doc = sub_doc or "SKILL.md"
    hub = library.root / "skills"
    resources = skills_hub.resource_catalog(hub).get(slug, [])
    roots = [(hub / name).resolve() for name in resources]
    path = skills_hub._safe_resolve_within(hub / slug / doc, library.root)
    if not path or not any(path.is_relative_to(base) for base in [(hub / slug).resolve(), *roots]):
        raise ValueError("Invalid skill document")
    content = library.read_markdown(path)
    if raw_mode:
        return f'<pre class="markdown-raw">{escape(content)}</pre>'
    return render_markdown_html(
        content, f"skills/{slug}/{doc}", library.root, topics, {**params, "skill": slug}
    )


def _skill_toggle(token, params, folder, enabled, sub_doc="", raw_mode=False):
    if params["library"] != "primary":
        return ""
    label = "停用此技能" if enabled else ("全部启用" if folder == "all" else "启用此技能")
    style = "btn-danger-ghost" if enabled else ("btn-secondary" if folder == "all" else "btn-primary")
    fields = dict(csrf=token, **params, folder=folder, op="disable" if enabled else "enable",
                  doc=sub_doc, raw="1" if raw_mode else "")
    return (
        '<form method="post" action="/skill#feedback">'
        + "".join(hidden(name, value) for name, value in fields.items() if value)
        + f'<button class="btn {style} btn-compact" type="submit">{label}</button></form>'
    )


def render_skills_tab(
    libraries,
    key,
    token,
    topics,
    q="",
    cat="",
    sk_state="all",
    skill_slug="",
    sub_doc="",
    raw_mode=False,
    notice="",
    error="",
    agent_home=None,
):
    library = libraries[key]
    skills_matrix, specs = _skills_and_clients(library, key, agent_home)
    en_cnt = sum(s["enabled"] for s in skills_matrix)
    link_base = dict(library=key, tab="skills", q=q, cat=cat, sk_state="" if sk_state == "all" else sk_state)
    home = query(library=key, tab="skills")
    filtered = bool(q or cat or sk_state != "all")
    desktop = assets.DESKTOP

    count = 0

    detail_badges = detail_submeta = detail_toolbar = reader = ""
    if key != "primary":
        detail_submeta = '<p class="detail-path">此处仅浏览当前库的技能。请在个人库管理本机启用状态。</p>'
    if skill_slug:
        sk = next((s for s in skills_matrix if s["folder"] == skill_slug), None)
        if sub_doc and sk:
            main_href = query(**link_base, skill=skill_slug)
            detail_toolbar = f'<a class="btn btn-secondary btn-compact" href="{escape(main_href)}#detail-title">返回 SKILL.md</a>'
        try:
            if not sk:
                raise FileNotFoundError(skill_slug)
            body = _skill_document(library, topics, link_base, skill_slug, sub_doc, raw_mode)
        except (ValueError, OSError):
            heading = "无法读取技能文档"
            error = error or ("找不到请求的技能 Markdown 文件。" if sk else "当前记忆库中找不到此技能。")
        else:
            heading = sk["name"] if not sub_doc else f"{sk['name']} · {Path(sub_doc).name}"
            detail_badges = _skill_badges(sk)
            detail_submeta += f'<p class="detail-path"><code>skills/{escape(skill_slug)}/{escape(sub_doc or "SKILL.md")}</code></p>'
            raw_href = query(**link_base, skill=skill_slug, doc=sub_doc, raw="" if raw_mode else "1") + "#detail-title"
            detail_toolbar += (
                f'<a class="btn btn-ghost btn-compact" href="{escape(raw_href)}">{"阅读视图" if raw_mode else "查看源码"}</a>'
                + _skill_toggle(token, link_base, skill_slug, sk["enabled"], sub_doc, raw_mode)
            )
            if sk["description"] and not sub_doc:
                reader = f'<div class="doc-summary-banner">{escape(sk["description"])}</div>'
            connections = _skill_connections(sk, specs, key)
            reader = f'<div class="skill-document"><div class="skill-guide">{reader}{body}</div>{connections}</div>'
    else:
        heading = "技能中心"
        listing, count, source_tabs, in_state = _skill_list(skills_matrix, link_base, skill_slug, sk_state)
        if not filtered and en_cnt < len(skills_matrix):
            detail_toolbar = _skill_toggle(token, link_base, "all", False)
        reset = f'<a class="clear-skills" href="{escape(home)}">清除筛选</a>' if filtered else ""
        overview = render_skills_overview(in_state, key, q=q, sk_state=sk_state, cat=cat, desktop=desktop)
        search = search_box(link_base, q, "技能", desktop=desktop)
        reader = f"""
          <section class="skills-collection" aria-label="技能浏览">
            <div class="skill-filter">{search}
              <nav class="skill-states" aria-label="技能状态">{source_tabs}</nav>
            </div>
            <div class="skill-category">
              <nav aria-label="技能类别">{overview}</nav>
              <div class="result-count"><h2>技能 · {count}</h2>{reset}</div>
            </div>
            {listing}
          </section>"""

    if key == "primary":
        detail_submeta += '<p class="detail-path">启用状态仅保存在本机。自定义技能不自动提交，请自行用 Git 管理源码和资源。</p>'
    if skill_slug:
        back = escape(query(**link_base))
        detail_toolbar = f'<a class="btn btn-secondary btn-compact skill-back" href="{back}">{chrome.glyph("return", 15)}技能列表</a>' + detail_toolbar
    feedback = ""
    if error:
        feedback = f'<p class="message error" id="feedback" role="alert" tabindex="-1">{escape(error)}</p>'
    elif notice:
        feedback = f'<p class="message" id="feedback" role="status" tabindex="-1">{escape(notice)}</p>'

    mode_tabs = "" if desktop else (
        f'<a class="mode-tab" href="{escape(query(library=key))}">记忆库</a>'
        f'<a class="mode-tab" href="{escape(query(**link_base))}"{CUR_ATTR}>技能</a>'
    )
    navigation = desktop_navigation(
        key, "skills", back_href=query(**link_base) if skill_slug else "",
        back_label="技能", current_label=heading if skill_slug else "",
        badges=_desktop_sidebar_badges(key, library),
    ) if desktop else {}

    return assets.load_template().substitute(
        **navigation,
        app_bar=chrome.header(key, library, "skill" if skill_slug else "skills",
                              parent_href=query(**link_base)),
        mobile_nav=chrome.extras(key, "skills"),
        work_rail=workbench.rail(libraries, key, environment_scope.current_environment_id(), section="skills",
                                 desktop=desktop, token=token),
        web_dialog=workbench.WEB_DIALOG.substitute(),
        active_library=escape(key),
        page_class="skills-page",
        library=escape(library.label),
        home_link=escape(home),
        mode_tabs=mode_tabs,
        library_nav=library_nav_html(libraries, key, tab="skills", compact=not desktop),
        topbar_cta="",
        update_csrf=escape(token),
        skip_target="detail-title" if skill_slug else "filter-q",
        reading_back="",
        index_link=escape(query(library=key, view="index")),
        web_navigation=web_navigation(key),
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
        unreadable="",
        listing="",
        count=count,
        q=escape(q),
    )
