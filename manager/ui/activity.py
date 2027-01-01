"""Activity data and legacy link helpers still used by the review panel."""

from html import escape
from pathlib import Path

from markdown_render import query
from unimem.app.activity_service import activity_state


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
