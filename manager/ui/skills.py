"""Skills still use the common Web and desktop shell during the migration."""

from html import escape

import environment_scope
from markdown_render import query
from unimem.app.skills_service import skills_state
from ui import assets, workbench, chrome
from ui.constants import CUR_ATTR
from ui.navigation import library_nav_html
from ui.navigation import _desktop_sidebar_badges, desktop_navigation, web_navigation
from ui.pages import Page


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
    data_only=False,
):
    library = libraries[key]
    data = skills_state(library, key, topics, q=q, cat=cat, sk_state=sk_state, skill_slug=skill_slug,
                        sub_doc=sub_doc, raw_mode=raw_mode, agent_home=agent_home)
    page = Page("skills", {**data, "desktop": assets.DESKTOP, "notice": notice, "error": error})
    if data_only:
        return page.snapshot()
    link_base = data["params"]
    home = query(library=key, tab="skills")
    heading = data.get("title") or ("无法读取技能文档" if skill_slug else "技能中心")
    desktop = assets.DESKTOP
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
        detail_header="",
        heading=escape(heading),
        reader=page.mount(token),
        editor="",
        confirm_dialog="",
        feedback="",
        list_feedback="",
        unreadable="",
        listing="",
        count=len(data.get("rows", [])),
        q=escape(q),
    )
