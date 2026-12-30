"""Static asset registry and template/style/script loaders for Unified Memory UI."""

from pathlib import Path
from string import Template

MANAGER_DIR = Path(__file__).resolve().parent.parent
STYLES_DIR = MANAGER_DIR / "styles"
SCRIPTS_DIR = MANAGER_DIR / "js"

# Ordered CSS modules: tokens & base -> layout -> components -> prose -> domain views.
STYLE_PARTS = (
    "tokens.css",
    "layout.css",
    "components.css",
    "prose.css",
    "views.css",
    "feed.css",
    "sync.css",
    "usage.css",
    "palette.css",
    "library.css",
    "editor-focus.css",
)
DESKTOP_STYLE = "desktop.css"

# Ordered JS feature modules: shared platform helpers must load first.
SCRIPT_PARTS = (
    "platform.js",
    "chrome.js",
    "library.js",
    "dialogs.js",
    "editor.js",
    "preview.js",
    "palette.js",
    "sync.js",
    "updater.js",
    "review.js",
    "panels.js",
    "reader.js",
    "writing.js",
    "catalog.js",
    "client-setup.js",
    "activity.js",
    "sharing.js",
    "illustrations.js",
    "motion.js",
    "plans.js",
    "quota.js",
    "sessions.js",
    "reading-position.js",
    "workbench.js",
    "en.js",
    "language.js",
)

DESKTOP = False
PAGE_TEMPLATE = Template((MANAGER_DIR / "page.html").read_text(encoding="utf-8"))


def configure_ui(*, desktop=False, template=None):
    """Synchronize desktop mode and HTML page template with the controller."""
    global DESKTOP, PAGE_TEMPLATE
    DESKTOP = bool(desktop)
    if template is not None:
        PAGE_TEMPLATE = template


def load_template():
    return PAGE_TEMPLATE


def load_style(desktop=None):
    is_desktop = DESKTOP if desktop is None else bool(desktop)
    parts = list(STYLE_PARTS)
    if is_desktop:
        parts.append(DESKTOP_STYLE)
    parts.extend(("workbench.css", "memory-list.css", "inspector.css", "review.css", "quotas.css", "motion.css", "plans.css"))
    parts.extend(("chrome.css", "documents.css", "panels.css", "catalog.css", "clients.css",
                  "activity.css", "sharing.css", "approvals.css", "illustrations.css", "forms.css",
                  "sessions.css", "transitions.css"))
    return b"\n".join((STYLES_DIR / name).read_bytes() for name in parts)


def load_script():
    return b"\n".join((SCRIPTS_DIR / name).read_bytes() for name in SCRIPT_PARTS)
