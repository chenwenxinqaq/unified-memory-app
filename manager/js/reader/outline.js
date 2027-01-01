import { labels } from '../shared/i18n.js';

const t = labels({
  jump:['跳到正文小节','Jump to a section'], menu:['目录，共 {0} 节','Contents · {0} sections'],
  toc:['目录','Contents'], list:['正文目录','Table of contents'], section:['小节 {0}','Section {0}'],
  top:['回到开头','Back to top'], same:['与正文首段相同','Same as the first paragraph'],
  source:['源码','Source'], sourceHint:['Markdown 源码','Markdown source'],
  count:['{0} 字符','{0} characters'], countHint:['正文字符数，不含空白','Characters excluding whitespace'],
  review:['待处理','Review'], detail:['详情','Details'],
});

// Only collapse an exact leading duplicate, never a partial match.
function foldDuplicate(area, article, {h, glyph}) {
  const brief = area.querySelector('.inspector-brief');
  const first = article.querySelector(':scope > p');
  const text = brief?.querySelector(':scope > p');
  if (!text || !first || text.textContent.trim() !== first.textContent.trim()) return;
  const previous = first.previousElementSibling;
  if (previous && (previous.previousElementSibling || !previous.matches('h2,h3'))) return;
  const label = brief.querySelector('h2');
  label.querySelector('span').replaceWith(h('span', null, t('same')));
  brief.append(h('details', 'brief-repeat', h('summary', null, label, glyph('down',14)), text));
}

export function setupOutline(area, {ui, signal}) {
  const {h, glyph, link} = ui;
  const reader = area.closest('.wb-reader');
  const head = area.querySelector('.wb-reader-head');
  const article = area.querySelector('article.prose');
  const text = article || area.querySelector('.markdown-raw');
  const chars = text?.textContent?.replace(/\s+/g, '').length;
  const raw = text?.matches('.markdown-raw');
  const review = area.querySelector('.review-card,.l0-proposal,.upkeep-item');
  const icon = chars ? raw ? 'code' : 'book' : review ? 'shield' : 'file';
  const count = chars ? raw ? t('source') : t('count', chars.toLocaleString()) : t(review ? 'review' : 'detail');
  const caption = h('span', null, ui.text(count));
  const context = h('div', {class:'read-context', title:chars ? t(raw ? 'sourceHint' : 'countHint') : null},
    glyph(icon,17), caption);
  head.querySelector('.detail-actions').before(context);
  let current = -1;
  const toc = area.querySelector('.doc-toc');
  if (article) foldDuplicate(area, article, ui);
  const headings = toc && article ? [...article.querySelectorAll('h2[id],h3[id]')] : [];
  const targets = [area.querySelector('#detail-title'), ...headings];
  const links = targets.map((heading, i) => link('#' + heading.id,
    i ? heading.textContent.trim() || t('section', i) : t('top'), i ? 'doc-toc-link doc-toc-' + heading.localName : ''));
  const describe = () => {
    caption.textContent = current > 0 ? links[current].textContent : ui.text(count);
    caption.title = caption.textContent;
  };
  document.addEventListener('umem:languagechange', describe, {signal});
  if (!headings.length) return;
  const menu = h('details', 'reading-outline');
  const button = h('summary', {class:'icon-btn', title:t('jump'), 'aria-label':t('menu', headings.length)},
    glyph('toc',17), h('span', null, t('toc')), glyph('down',13));
  const entries = h('nav', {class:'reading-sections','aria-label':t('list')}, links);
  function trackSection() {
    if (!menu.isConnected || !reader.clientHeight) return;
    const edge = head.getBoundingClientRect().bottom + 34;
    let low = 1, high = headings.length;
    while (low <= high) {
      const mid = (low + high) >> 1;
      if (targets[mid].getBoundingClientRect().top <= edge) low = mid + 1;
      else high = mid - 1;
    }
    if (reader.scrollTop > 0 && reader.scrollHeight - reader.clientHeight - reader.scrollTop < 2)
      high = headings.length;
    if (high === current) return;
    links[current]?.removeAttribute('aria-current');
    current = high;
    links[current].setAttribute('aria-current', 'location');
    if (caption) {
      caption.toggleAttribute('data-section-heading', !!current);
      describe();
    }
  }
  function revealCurrent() {
    trackSection();
    const a = links[current];
    if (a) entries.scrollTop = Math.max(0, a.offsetTop - (entries.clientHeight - a.offsetHeight) / 2);
  }
  // The menu overlays the document. Keep partially covered links out of
  // the focus order until dismissal, then restore before moving to a heading.
  const content = area.querySelectorAll('.wb-body > :not(h1,.detail-badges)');
  const cover = hidden => { for (const block of content) block.inert = hidden; };
  menu.addEventListener('toggle', () => {
    cover(menu.open);
    if (menu.open) revealCurrent();
  });
  entries.addEventListener('click', event => {
    const link = event.target.closest('a');
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    menu.open = false;
    cover(false);
    const target = targets[links.indexOf(link)];
    if (target === targets[0]) reader.scrollTop = 0;
    else target.scrollIntoView({block: 'start'});
    if (!target.hasAttribute('tabindex')) target.tabIndex = -1;
    target.focus({preventScroll: true});
    trackSection();
  });
  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.open) {
      event.preventDefault();
      event.stopPropagation();
      menu.open = false;
      button.focus();
      return;
    }
    if (event.altKey || event.metaKey || event.ctrlKey ||
        !['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    if (!menu.open) {
      menu.open = true;
      trackSection();
    }
    const i = links.indexOf(document.activeElement);
    let next = i < 0 ? current : i + (event.key === 'ArrowUp' ? -1 : 1);
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = links.length - 1;
    links[Math.min(links.length-1, Math.max(0, next))].focus();
  });
  menu.append(button, entries);
  context.prepend(menu);
  context.querySelector('.g-book')?.remove();
  toc.remove();
  trackSection();
  const outside = e => { if (menu.open && !menu.contains(e.target)) menu.open = false; };
  for (const name of ['click','focusin']) document.addEventListener(name, outside, {signal});
  let frame;
  const follow = () => {
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; trackSection(); });
  };
  reader.addEventListener('scroll', follow, {passive:true, signal});
  const observer = new ResizeObserver(follow);
  observer.observe(area);
  observer.observe(reader);
  signal.addEventListener('abort', () => { observer.disconnect(); cancelAnimationFrame(frame); }, {once:true});
}
