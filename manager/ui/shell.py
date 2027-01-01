"""Static document boundaries and inert, local state for browser and desktop."""

from html import escape
from string import Template
from urllib.parse import urlencode

from unimem.app.shell import shell_state
from . import assets
from .pages import Page, state_template

PROGRESS = Template((assets.MANAGER_DIR / "progress.html").read_text(encoding="utf-8"))
WORKBENCH = Template((assets.MANAGER_DIR / "workbench.html").read_text(encoding="utf-8"))


def frame(libraries, key, screen, heading, *, agent_home=None, filters=None, parent=None, skip="detail-title",
          error="", notice="", client="", blocked="", preview=False):
    data = shell_state(libraries, key, screen, desktop=assets.DESKTOP, agent_home=agent_home)
    data.update(filters=filters or {}, parent=parent, skip=skip, error=error, notice=notice, client=client, preview=preview)
    if blocked:
        data["blocked"] = blocked
    return {"assets": assets.asset_prefix(), "shell": state_template("shell-state", data),
            "key": escape(key), "heading": escape(heading)}


def auxiliary(libraries, key, screen, heading, content, *, css, **options):
    return assets.load_template().substitute(**frame(libraries, key, screen, heading, **options),
                                            page_class=css, content=content)


def progress_page(job, library):
    # Never poll the POST redirect's inherited #feedback fragment.
    url = "/sync_progress?" + urlencode({"job": job.identifier})
    action = {"同步": "sync", "验证连接": "test", "挂载共享库": "mount"}.get(job.action, "sync")
    page = Page("progress", {"action": action, "url": url, "library": library, "interactive": job.interactive})
    return PROGRESS.substitute(assets=assets.asset_prefix(), url=escape(url),
                               title=escape("正在" + job.action), content=page.mount(""))
