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


def rendered(html, *, lang="zh-CN"):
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
