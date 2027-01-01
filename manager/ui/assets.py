"""Static asset registry and template/style/script loaders for Unified Memory UI."""

from functools import lru_cache
from hashlib import sha256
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
THEME_STYLES = ("bento.css",)

# Native ES modules are served by exact URL only. Never resolve request paths.
MODULE_NAMES = {
    "activity": ('health', 'i18n', 'main', 'trend', 'usage', 'view'),
    "clients": ('changes', 'components', 'dialog', 'filters', 'i18n', 'main', 'sessions', 'setup-i18n', 'view'),
    "commands": ('i18n', 'main', 'view'),
    "conflicts": ('i18n', 'main', 'view'),
    "editor": ('i18n', 'main', 'preview', 'toolbar', 'view'),
    "inbox": ('i18n', 'main', 'view'),
    "library": ('empty', 'filters', 'i18n', 'list', 'overview', 'reading-position', 'rows', 'view', 'workbench'),
    "progress": ('i18n', 'main', 'notices', 'view'),
    "quotas": ('charts', 'controls', 'format', 'i18n', 'main', 'plans', 'view'),
    "reader": ('actions', 'history', 'inspector', 'main', 'menu', 'outline', 'view'),
    "review": ('actions', 'controller', 'i18n', 'main', 'proposal', 'view'),
    "rules": ('main', 'view'),
    "share": ('i18n', 'setup', 'view'),
    "shared": ('clipboard', 'detail', 'diff', 'dom', 'drafts', 'format', 'forms', 'i18n', 'icons', 'illustrations', 'import', 'layers', 'markdown', 'messages', 'page', 'read-errors', 'receipts', 'reference', 'search', 'signals', 'sync', 'time', 'title'),
    "shell": ('chrome', 'dialogs', 'display', 'i18n', 'language', 'library', 'main', 'mount', 'platform', 'rail', 'submission', 'view'),
    "skills": ('i18n', 'main', 'view'),
    "sync": ('forms', 'i18n', 'main', 'view'),
    "updates": ('cli', 'desktop', 'i18n', 'receipt', 'view'),
    "upkeep": ('i18n', 'main', 'view'),
    "vault": ('i18n', 'main', 'settings', 'view'),
}
MODULES = {
    f"/js/{group}/{name}.js": SCRIPTS_DIR / group / f"{name}.js"
    for group, names in MODULE_NAMES.items() for name in names
}

# Shell entry points load dependencies through native module imports.
def _template(desktop):
    name = "desktop.html" if desktop else "page.html"
    return Template((MANAGER_DIR / name).read_text(encoding="utf-8"))


DESKTOP = False
PAGE_TEMPLATE = _template(False)


def configure_ui(*, desktop=False, template=None):
    """Synchronize desktop mode and HTML page template with the controller."""
    global DESKTOP, PAGE_TEMPLATE
    if template is None and bool(desktop) != DESKTOP:
        template = _template(desktop)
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
                  "transitions.css"))
    # Keep the existing base/component layers and unlayered view rules in their
    # original order *inside* app. Otherwise unlayered rules would outrank theme.
    app = b"\n".join((STYLES_DIR / name).read_bytes() for name in parts)
    themes = b"\n".join((STYLES_DIR / name).read_bytes() for name in THEME_STYLES)
    # Navigation opts in at the document level. Only the animation styles cascade.
    return (b"@layer app, theme;\n@view-transition {navigation:auto}\n"
            b"@layer app {\n" + app + b"\n}\n" + themes)


@lru_cache(maxsize=2)
def _snapshot(desktop):
    """Freeze one complete, public asset set per layout for this process."""
    scripts = {**MODULES, "/appearance.js": SCRIPTS_DIR / "appearance.js"}
    files = {url: (path.read_bytes(), "application/javascript; charset=utf-8") for url, path in scripts.items()}
    files["/style.css"] = (load_style(desktop), "text/css; charset=utf-8")
    # One versioned directory keeps relative imports on the same revision.
    digest = sha256()
    for url, (body, mime) in sorted(files.items()):
        digest.update(f"{url} {mime} {len(body)}\n".encode("ascii"))
        digest.update(body)
    prefix = "/static/" + digest.hexdigest()[:24]
    return prefix, {prefix + url: asset for url, asset in files.items()}


def asset_prefix():
    return _snapshot(DESKTOP)[0]


def static_asset(path):
    return _snapshot(DESKTOP)[1].get(path)
