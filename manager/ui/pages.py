"""Native page boundary. Only JSON values cross from the controller to a view."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
import json


@dataclass(frozen=True)
class Page:
    name: str
    data: dict
    native_header: bool = False

    def snapshot(self):
        return {"page": self.name, "data": self.data}

    def mount(self, token, *, embedded=False):
        # Keep the payload inert even for literal </template>, entities and drafts.
        payload = json.dumps(self.snapshot(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        script = "" if embedded else f'<script type="module" src="/js/{escape(self.name)}/main.js"></script>'
        return (f'<div id="page-root" data-page="{escape(self.name)}" data-csrf="{escape(token)}" translate="no">'
                '<noscript>请启用 JavaScript。 / Please enable JavaScript.</noscript></div>'
                f'<template id="page-state">{escape(payload, quote=False)}</template>'
                f"{script}")


def legacy_header(desktop, heading, badges, meta, cta, toolbar):
    """Fallback for pages that have not yet moved their header to native modules."""
    prefix, actions = ("sheet-head ", "sheet-actions ") if desktop else ("", "")
    return (f'<div class="{prefix}detail-header"><div class="detail-heading-wrap">{badges}'
            f'<h1 class="detail-title" id="detail-title" tabindex="-1">{escape(heading)}</h1>{meta}</div>'
            f'<div class="{actions}detail-actions">{cta} {toolbar}</div></div>')
