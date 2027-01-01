"""Render the real native module in UI contract tests without shipping a JS runtime."""

from functools import lru_cache
from html import unescape
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


@lru_cache(maxsize=1)
def node_command():
    node = shutil.which("node")
    if node:
        version = subprocess.check_output([node, "-p", "process.versions.node"], text=True)
        major, minor, *_ = map(int, version.split("."))
        if (major, minor) >= (22, 7):
            return [node]
        if (major, minor) >= (20, 10) or (major == 18 and minor >= 19):
            return [node, "--experimental-default-type=module"]
    raise unittest.SkipTest("native view contract requires Node with ES modules")


def view(page, data, csrf="tok", *, part="render", lang="zh-CN"):
    payload = dict(page=page, data=data, csrf=csrf, part=part, lang=lang)
    result = subprocess.run([*node_command(), str(Path(__file__).with_suffix(".mjs"))],
                            input=json.dumps(payload), text=True, capture_output=True, timeout=15)
    if result.returncode:
        raise AssertionError(result.stderr[:1500])
    return result.stdout


def state(html):
    return json.loads(unescape(re.search(r'<template id="page-state">(.*?)</template>', html, re.S)[1]))


def shell_state(html):
    return json.loads(unescape(re.search(r'<template id="shell-state">(.*?)</template>', html, re.S)[1]))


def framed(html, *, lang="zh-CN"):
    if '<template id="shell-state">' not in html:
        return html
    csrf = re.search(r'data-csrf="([^"]*)"', html)
    data = shell_state(html)
    chrome = view("shell", data, unescape(csrf[1]) if csrf else "", lang=lang)
    html = re.sub(r'<template id="shell-state">.*?</template>', lambda _: chrome, html, count=1, flags=re.S)
    slot = '<template id="sheet-start"></template>'
    if slot in html:
        html = html.replace(slot, view("shell", data, part="sheet", lang=lang))
    return html


def rendered(html, *, lang="zh-CN"):
    html = framed(html, lang=lang)
    if '<template id="page-state">' not in html:
        return html
    data = state(html)
    csrf = unescape(re.search(r'id="page-root"[^>]*data-csrf="([^"]*)"', html)[1])
    body = view(data["page"], data["data"], csrf, lang=lang)
    if data["page"] == "library":
        blank = view("library", data["data"], csrf, part="placeholder", lang=lang)
        html = html.replace('<div class="wb-placeholder"></div>', blank)
    return re.sub(r'<div id="page-root".*?</template>', lambda _: body, html, count=1, flags=re.S)


def reference_link(ref, key, event_library="", titles=None, *, filters=None):
    from unimem.app.activity_service import reference
    row = reference(ref, key, event_library, titles)
    return view("activity", dict(row=row, library=key, filters=filters or {}), part="reference")


def selected(html, name):
    select = re.search(fr'<select [^>]*name="{re.escape(name)}"[^>]*>(.*?)</select>', html, re.S)
    return re.findall(r'<option value="([^"]*)" selected', select[1]) if select else []


def entry_card(library, item, terms=()):
    """Render a single real workspace row, with no interaction with the user's event log."""
    from datetime import datetime
    from types import SimpleNamespace
    import environment_scope
    from unimem.app.signals import WorkspaceSignals
    from unimem.app.workspace import _row
    current = environment_scope.current_environment_id()
    now = datetime.now().astimezone()
    results = SimpleNamespace(role=library.role, matched_via={})
    signals = WorkspaceSignals(library, "primary", current, now, items=[item], events=[])
    row = _row("index" if hasattr(item, "path") else "user", item, results, signals, current, now, "updated")
    return view("library", dict(library="primary", groups=[dict(rows=[row])], cited=[], terms=list(terms),
                                filters={}), part="groups")
