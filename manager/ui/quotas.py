"""Mount the Agent usage ES module. The page itself does not read session logs."""

from html import escape

from unimem.app.documents import query

from .assets import asset_prefix


def render_quotas_panel(key: str, token: str) -> str:
    activity = query(library=key, view="activity")
    return f"""
    <section class="quotas-page" id="quotas-root" translate="no"
             data-csrf="{escape(token)}" data-library="{escape(key)}"
             data-activity="{escape(activity)}">
      <p class="quota-load" role="status"><span lang="zh-CN">正在加载用量…</span><span lang="en">Loading usage…</span></p>
      <noscript>请启用 JavaScript 查看用量。 / Enable JavaScript to view usage.</noscript>
    </section>
    <script type="module" src="{asset_prefix()}/js/quotas/main.js"></script>"""
