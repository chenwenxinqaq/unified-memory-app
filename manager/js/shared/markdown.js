import { labels } from './i18n.js';

const t = labels({
  open:['打开 {0}','Open {0}'], openNote:['打开手记 {0}','Open note {0}'],
  openSkill:['打开技能文档 {0}','Open skill document {0}'],
  copy:['复制','Copy'], copied:['已复制','Copied'], failed:['复制失败','Copy failed'],
  nav:['正文目录','Table of contents'], toc:['目录 · {0}','Contents · {0}'],
  toggle:['展开或收起正文目录','Toggle the table of contents'],
});

// External Markdown references are only user-activated links. Keep form actions,
// assets and all other destinations local in the ordinary DOM builder.
function reference({h, link}, label, ref, local) {
  if (local) return link(local[0], label);
  if (/^https?:\/\/[^\s\\]+$/.test(ref)) {
    try {
      const url = new URL(ref);
      if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) {
        const a = h('a', {target:'_blank', rel:'noopener noreferrer'}, label + ' ↗');
        a.setAttribute('href', url.href);
        return a;
      }
    } catch { /* Malformed destinations remain text. */ }
  }
  return h('span', {class:'local-ref', title:ref}, label);
}

function inline(tokens, ui) {
  const {h, link} = ui;
  return tokens.map(token => {
    if (typeof token === 'string') return token;
    const [kind, text, target, local] = token;
    if (kind === 'code') {
      const code = h('code', 'inline-code', text);
      return target ? link(target[0], code, 'inline-code-link', {title:t(target[1], target[2])}) : code;
    }
    if (kind === 'strong') return h('strong', null, text);
    if (kind === 'link') return reference(ui, text, target, local);
    return text;
  });
}

function block([kind, content, extra], ui) {
  const {h, button} = ui;
  const format = tokens => inline(tokens, ui);
  switch (kind) {
    case 'fence':
      return h('div', 'code-wrap', h('div', 'code-bar', h('span', 'code-lang', content),
        button(t('copy'), 'code-copy', {type:'button', 'data-copy-code':true})),
      h('pre', 'code-block', h('code', null, extra)));
    case 'table': {
      const row = (cells, tag) => h('tr', null, cells.map(cell => h(tag, null, format(cell))));
      return h('div', 'table-wrap', h('table', null, h('thead', null, row(content, 'th')),
        h('tbody', null, extra.map(r => row(r,'td')))));
    }
    case 'quote': return h('blockquote', null, h('p', null, format(content)));
    case 'ul': case 'ol': return h(kind, null, content.map(item => h('li', null, format(item))));
    case 'p': case 'h2': case 'h3': case 'h4':
      return h(kind, {id:extra || null}, format(content));
    default: return null;
  }
}

export function markdown(doc, ui, {outlineAfter = false} = {}) {
  const {h, button, glyph, link} = ui;
  if (doc.raw != null) return h('pre', 'markdown-raw', doc.raw);
  const toc = doc.headings || [];
  const outline = !!toc.length && h('nav', {class:'doc-toc', 'aria-label':t('nav')},
    button([glyph('toc'), t('toc', toc.length), glyph('down',14)], 'toc-jump',
      {type:'button', 'aria-label':t('toggle'), 'aria-expanded':'true'}),
    h('div', 'doc-toc-links', toc.map(([tag, id, title]) => link('#' + id, title, 'doc-toc-link doc-toc-' + tag))));
  const article = h('article', 'prose', doc.blocks.map(item => block(item, ui)));
  return outlineAfter ? [article, outline] : [outline, article];
}

export function setupMarkdown(root, {ui, signal}) {
  for (const toc of root.querySelectorAll('.doc-toc')) {
    const button = toc.querySelector('.toc-jump');
    const list = toc.querySelector('.doc-toc-links');
    if (!button || !list) continue;
    function toggle(open) {
      button.setAttribute('aria-expanded', String(open));
      list.hidden = !open;
    }
    toggle(list.childElementCount <= 5 && window.innerWidth >= 720);
    button.onclick = () => toggle(list.hidden);
  }
  for (const wrap of root.querySelectorAll('.table-wrap')) {
    wrap.tabIndex = wrap.scrollWidth > wrap.clientWidth ? 0 : -1;
  }
  for (const copy of root.querySelectorAll('[data-copy-code]')) {
    let timer, result;
    const reset = () => { copy.textContent = ui.text(t(result || 'copy')); };
    document.addEventListener('umem:languagechange', reset, {signal});
    copy.onclick = async e => {
      e.stopPropagation();
      if (copy.disabled) return;
      copy.disabled = true;
      const code = copy.closest('.code-wrap').querySelector('pre code');
      try {
        await window.__umemUi.copyText(code.textContent);
        result = 'copied';
      } catch { result = 'failed'; }
      copy.disabled = false;
      clearTimeout(timer);
      reset();
      timer = setTimeout(() => { result = ''; reset(); }, 1400);
    };
  }
}
