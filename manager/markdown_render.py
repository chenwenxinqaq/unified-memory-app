"""Compatibility HTML output for older console callers. Native views consume documents directly."""

from html import escape
from pathlib import Path
import sys

SCOPE_CONTRACT_VERSION = 1
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "scripts"))

from unimem.app.documents import (  # noqa: E402
    INLINE_TOKEN_RE, HEADING_RE, ORDERED_ITEM_RE, UNORDERED_ITEM_RE, TABLE_SEP_RE,
    document, resolve_link, inline_tokens, query, split_table_row,
)


def hidden(name, value):
    return f'<input type="hidden" name="{escape(name)}" value="{escape(value)}">'


def _tooltip(link):
    return {"openSkill": "打开技能文档 ", "open": "打开 ", "openNote": "打开手记 "}[link[1]] + link[2]


def _resolve_internal_md_url(ref_text, base_rel_dir, root, topics, link_params):
    link = resolve_link(ref_text, base_rel_dir, root, topics, link_params)
    return (link[0], _tooltip(link)) if link else ("", "")


def _token(token):
    if isinstance(token, str):
        return escape(token)
    tag, text, *rest = token
    text = escape(text)
    if tag == "strong":
        return f"<strong>{text}</strong>"
    link = rest[-1]
    if tag == "code":
        inner = f'<code class="inline-code">{text}</code>'
        if not link:
            return inner
        return f'<a class="inline-code-link" href="{escape(link[0])}" title="{escape(_tooltip(link))}">{inner}</a>'
    if link:
        return f'<a href="{escape(link[0])}">{text}</a>'
    href = escape(rest[0])
    if href.startswith(("https://", "http://")):
        return f'<a href="{href}" target="_blank" rel="noopener noreferrer">{text} ↗</a>'
    return f'<span class="local-ref" title="{href}">{text}</span>'


def _inline(tokens):
    return "".join(map(_token, tokens))


def format_inline_md(text, base_rel_dir, root, topics, link_params):
    return _inline(inline_tokens(text, lambda ref: resolve_link(ref, base_rel_dir, root, topics, link_params)))


def render_md_link(label, href, base_rel_dir, root, topics, link_params):
    return _token(["link", label, href, resolve_link(href, base_rel_dir, root, topics, link_params)])


def _block(tag, body, extra=None):
    if tag == "fence":
        return (f'<div class="code-wrap"><div class="code-bar"><span class="code-lang">{escape(body)}</span>'
                '<button type="button" class="code-copy" data-copy-code>复制</button></div>'
                f'<pre class="code-block"><code>{escape(extra)}</code></pre></div>')
    if tag == "table":
        def row(cells, cell="td"):
            values = "".join(f"<{cell}>{_inline(c)}</{cell}>" for c in cells)
            return f"<tr>{values}</tr>"
        return (f'<div class="table-wrap"><table><thead>{row(body, "th")}</thead>'
                f'<tbody>{"".join(map(row, extra))}</tbody></table></div>')
    if tag == "quote":
        return f"<blockquote><p>{_inline(body)}</p></blockquote>"
    if tag in ("ul", "ol"):
        items = "".join(f"<li>{_inline(v)}</li>" for v in body)
        return f"<{tag}>{items}</{tag}>"
    attr = f' id="{extra}"' if extra else ""
    return f"<{tag}{attr}>{_inline(body)}</{tag}>"


def render_markdown_html(md_text, rel_doc_path, root, topics, link_params, skip_h1="", include_toc=True):
    doc = document(md_text, rel_doc_path, root, topics, link_params, skip_h1, include_toc)
    toc = ""
    if doc["headings"]:
        items = "".join(f'<a class="doc-toc-link doc-toc-{tag}" href="#{anchor}">{escape(title)}</a>'
                        for tag, anchor, title in doc["headings"])
        toc = ('<nav class="doc-toc" aria-label="正文目录"><span class="doc-toc-label">目录</span>'
               f'<div class="doc-toc-links">{items}</div></nav>')
    return f'{toc}<article class="prose">{"".join(_block(*block) for block in doc["blocks"])}</article>'
