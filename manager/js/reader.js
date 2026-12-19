// One outline per document. Without scripting the server's in-flow links remain usable.
(() => {
  const { one, all, node, glyph, addIcon, action } = window.__umemUi.controls;
  const reader = one('.wb-reader');
  let trackSection;

  function toolbarOutline(toc, context, head, article) {
    const headings = all('h2[id],h3[id]', article);
    if (!headings.length) return;
    const menu = node('details', 'reading-outline');
    const button = node('summary', 'icon-btn');
    button.title = '跳到正文小节';
    button.setAttribute('aria-label', '目录，共 ' + headings.length + ' 节');
    button.append(glyph('toc', 17), node('span', '', '目录'), glyph('down', 13));
    const entries = node('nav', 'reading-sections');
    entries.setAttribute('aria-label', '正文目录');
    const targets = [one('#detail-title', reader), ...headings];
    const links = targets.map((heading, i) => {
      const label = i ? heading.textContent.trim() || '小节 ' + i : '回到开头';
      const a = node('a', i ? 'doc-toc-link doc-toc-' + heading.localName : '', label);
      a.href = '#' + heading.id;
      entries.append(a);
      return a;
    });
    const caption = one('span', context);
    const count = caption?.textContent;
    let current = -1;
    trackSection = () => {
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
        caption.textContent = current ? links[current].textContent : count;
        caption.title = caption.textContent;
      }
    };
    function revealCurrent() {
      trackSection();
      const a = links[current];
      if (a) entries.scrollTop = Math.max(0, a.offsetTop - (entries.clientHeight - a.offsetHeight) / 2);
    }
    // The menu overlays the document. Keep partially covered links out of
    // the focus order until dismissal, then restore before moving to a heading.
    const content = all('.wb-body > :not(h1,.detail-badges)', reader);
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
    one('.g-book', context)?.remove();
    toc.remove();
    trackSection();
  }

  // A standalone rules page has no reader toolbar and keeps its in-flow navigation.
  function inlineOutline(toc) {
    const links = all('a', toc);
    const button = action('toc', '展开或收起正文目录', '目录 · ' + links.length, 'toc-jump');
    button.append(glyph('down', 14));
    const list = one('.doc-toc-links', toc);
    function toggle(open) {
      button.setAttribute('aria-expanded', String(open));
      list.hidden = !open;
    }
    toggle(links.length <= 5 && window.innerWidth >= 720);
    button.onclick = () => toggle(list.hidden);
    one('.doc-toc-label', toc).replaceWith(button);
  }

  // Skip the second copy in the initial view only if the complete texts match.
  function foldDuplicate(area, article) {
    const brief = one('.inspector-brief', area);
    const first = article?.querySelector(':scope > p');
    const text = brief?.querySelector(':scope > p');
    if (!text || !first || text.textContent.trim() !== first.textContent.trim()) return;
    const previous = first.previousElementSibling;
    if (previous && (previous.previousElementSibling || !previous.matches('h2,h3'))) return;
    const box = node('details', 'brief-repeat');
    const summary = node('summary');
    const label = one('h2', brief);
    one('span', label).textContent = '与正文首段相同';
    summary.append(label, glyph('down', 14));
    box.append(summary, text);
    brief.append(box);
  }

  function formatDocument(area) {
    const props = ['clock', 'source', 'target', 'screen'];
    all('.inspector-grid dt', area).forEach((el, i) => addIcon(el, props[i % 4], 14));
    addIcon(one('#brief-title', area), 'star', 16);
    addIcon(one('#versions-title .block-title', area), 'history');
    addIcon(one('.link-group-label', area), 'link');
    const head = one('.wb-reader-head', area);
    if (head && one('.read-context', head)) return;
    const toc = one('.doc-toc', area);
    const article = one('article.prose', area);
    const sticky = !!(reader && head && article && one('#detail-title', area));
    if (toc && !sticky && !one('.toc-jump', toc)) inlineOutline(toc);
    for (const wrap of all('.table-wrap', area)) {
      if (wrap.scrollWidth > wrap.clientWidth) wrap.tabIndex = 0;
    }
    if (!head || !one('.wb-body h1', area)) return;
    const context = node('div', 'read-context');
    const text = article || one('.markdown-raw', area);
    const chars = text?.textContent?.replace(/\s+/g, '').length;
    if (chars) {
      const raw = text.matches('.markdown-raw');
      context.append(glyph(raw ? 'code' : 'book', 17),
        node('span', '', raw ? '源码' : chars.toLocaleString() + ' 字符'));
      context.title = raw ? 'Markdown 源码' : '正文字符数，不含空白';
    } else {
      const review = one('.review-card,.l0-proposal,.upkeep-item', area);
      context.append(glyph(review ? 'shield' : 'file'), node('span', '', review ? '待处理' : '详情'));
    }
    one('.detail-actions', head).before(context);
    if (sticky) {
      foldDuplicate(area, article);
      if (toc) toolbarOutline(toc, context, head, article);
    }
  }

  for (const name of ['click', 'focusin']) {
    document.addEventListener(name, event => {
      const menu = one('.reading-outline[open]');
      if (menu && !menu.contains(event.target)) menu.open = false;
    });
  }
  if (reader) {
    let frame = 0;
    const follow = () => {
      if (frame || !trackSection) return;
      frame = requestAnimationFrame(() => { frame = 0; trackSection?.(); });
    };
    reader.addEventListener('scroll', follow, {passive: true});
    const observer = new ResizeObserver(follow);
    const update = () => {
      const selected = one('.wb-document', reader);
      if (selected && one('.read-context', selected)) return;
      trackSection = null;
      observer.disconnect();
      if (!selected?.dataset.selected) return;
      formatDocument(selected);
      observer.observe(selected);
      observer.observe(reader);
    };
    new MutationObserver(update).observe(reader, {childList: true});
    update();
    const list = one('.wb-list');
    const renameTrail = () => {
      const title = one('.wb-list-head h1', list);
      if (title) one('.trail-current').textContent = title.textContent;
    };
    new MutationObserver(renameTrail).observe(list, {childList: true});
    renameTrail();
  } else formatDocument(document);
  for (const link of all('.wb-rail-scroll a')) {
    const label = one('span', link)?.textContent;
    if (label && !link.title) link.title = label;
  }
})();
