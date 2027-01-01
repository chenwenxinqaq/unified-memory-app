"""The standalone sync job progress screen still has two icons."""

from ui.constants import NAV_ICONS

_PATHS = {"sync": NAV_ICONS["sync"],
    "shield": '<path d="m12 3 8 3v5c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6zM8.5 12l2.5 2.5 4.5-5"/>',
}


def glyph(name, size=18):
    return (f'<svg class="glyph g-{name}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{_PATHS[name]}</svg>')
