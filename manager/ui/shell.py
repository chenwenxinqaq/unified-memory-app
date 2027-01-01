"""Static document boundaries and inert, local state for browser and desktop."""

from html import escape
from string import Template

from unimem.app.shell import shell_state
from . import assets
from .pages import state_template

WORKBENCH = Template((assets.MANAGER_DIR / "workbench.html").read_text(encoding="utf-8"))


def frame(libraries, key, screen, heading, *, agent_home=None, filters=None, parent=None, skip="detail-title",
          error="", notice="", client="", blocked=""):
    data = shell_state(libraries, key, screen, desktop=assets.DESKTOP, agent_home=agent_home)
    data.update(filters=filters or {}, parent=parent, skip=skip, error=error, notice=notice, client=client)
    if blocked:
        data["blocked"] = blocked
    return {"shell": state_template("shell-state", data), "key": escape(key), "heading": escape(heading)}


def auxiliary(libraries, key, screen, heading, content, *, css, **options):
    return assets.load_template().substitute(**frame(libraries, key, screen, heading, **options),
                                            page_class=css, content=content)
