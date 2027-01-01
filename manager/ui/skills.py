"""Skills use the same shell and JSON boundary as the other screens."""

from unimem.app.skills_service import skills_state
from . import assets
from .pages import Page
from .shell import auxiliary


def render_skills_tab(libraries, key, token, topics, q="", cat="", sk_state="all", skill_slug="", sub_doc="",
                      raw_mode=False, notice="", error="", agent_home=None, data_only=False):
    data = skills_state(libraries[key], key, topics, q=q, cat=cat, sk_state=sk_state, skill_slug=skill_slug,
                        sub_doc=sub_doc, raw_mode=raw_mode, agent_home=agent_home)
    page = Page("skills", {**data, "desktop": assets.DESKTOP, "notice": notice, "error": error})
    if data_only:
        return page.snapshot()
    heading = data.get("title") or ("无法读取技能文档" if skill_slug else "技能中心")
    return auxiliary(libraries, key, "skill" if skill_slug else "skills", heading, page.mount(token),
                     css="skills-page", agent_home=agent_home, parent=data["params"] if skill_slug else None,
                     skip="detail-title" if skill_slug else "filter-q")
