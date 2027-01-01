"""Native page boundary. Only JSON values cross from the controller to a view."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
import json

from .assets import asset_prefix


@dataclass(frozen=True)
class Page:
    name: str
    data: dict

    def snapshot(self):
        return {"page": self.name, "data": self.data}

    def mount(self, token, *, embedded=False):
        url = f"{asset_prefix()}/js/{escape(self.name)}/main.js"
        script = "" if embedded else f'<script type="module" src="{url}"></script>'
        return (f'<div id="page-root" data-page="{escape(self.name)}" data-csrf="{escape(token)}" translate="no">'
                '<noscript>请启用 JavaScript。 / Please enable JavaScript.</noscript></div>'
                + state_template("page-state", self.snapshot()) + script)


def state_template(name, data):
    """Keep literal closing tags, HTML entities and drafts inert."""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f'<template id="{escape(name)}">{escape(payload, quote=False)}</template>'
