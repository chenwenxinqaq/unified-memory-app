// Apply display copy only. Server views, deferred controls and pane swaps share
// the same catalog. Keep the original text on the node, never in storage/HTML.
(() => {
  const ui = window.__umemUi;
  const html = document.documentElement;
  const key = 'umem-ui-language';
  const choices = [...document.querySelectorAll('[data-language-choice]')];
  const valid = value => choices.some(b => b.dataset.languageChoice === value);
  const catalogs = { en: ui.english };
  const attributes = ['aria-label', 'aria-description', 'placeholder', 'title', 'data-label'];
  const originals = new WeakMap();
  let choice = 'zh-CN';
  try {
    const saved = localStorage.getItem(key);
    if (valid(saved)) choice = saved;
  } catch { /* Use the original UI when storage is unavailable. */ }

  // Only direct text children of these controls contain interface copy. In
  // particular, headings, links and spans in a document are not UI labels.
  const labels = [
    '.app-bar:not([data-screen=skill]) ~ main .detail-header h1',
    '.wb-document:not([data-selected^="topic:"]):not([data-selected^="entry:"]) #detail-title',
    '.client-setup :is(h2,h3,p,small,strong,span), .client-combination, .client-sandbox, .defaults-copy :is(strong,p,span), .client-custom',
    '.skip, button, .btn, summary, legend, label, .required, .field-hint, .field-label',
    '.wb-rail-scroll h2, .wb-rail-scroll a > span, .wb-bottom dt, .wb-bottom p, .preview-label, .wb-status, .wb-device',
    '.library-switch small, .wb-only-library, .library-switch span, .trail a, .trail-current',
    '.omnibox span, .portable-nav span, .display-dialog :is(h2,h3,dt,p), .local-paths div',
    '.wb-list-head :is(h1,span), .memory-group h2, .memory-notes > *, .memory-column-controls :is(a,b,small)',
    '.library-empty a, .library-empty > *, .wb-placeholder, .wb-starters :is(h2,p,strong,small), .scope-explanation',
    '.wb-task span, .reading-back, .back-location, .read-context span, .reading-outline summary span',
    '.detail-actions span, .action-menu-item, .layer-badge, .meta-chip, .detail-time-item strong, time[data-ts]',
    '.inspector-grid :is(dt,dd,small), #body-title, #brief-title, #brief-title span, .review-prompt span',
    '.block-title, .link-group-label, .detail-collapse-hint, .version-diff-meta, .version-size, .doc-toc-label, .toc-jump span',
    '.confirm-dialog :is(h2,p), .confirm-dialog label span, #share-dialog :is(h2,p,label span)',
    '#share-target-layer option, select[name=layer] option, select[name=memory_scope] option, select[name=scope] option, select[name=mode] option',
    '.editor-location, [data-editor-destination], .editor-metrics, .unsaved-status, #properties-title, .md-hint, .editor-preview',
    '.cmdk-group, .cmdk-empty, .cmdk-foot, .cmdk-expired, .cmdk-item[data-kind=item] .meta-chip, .cmdk-item[data-kind=action] :is(span,.cmdk-item-sub)',
    '.skills-collection .empty, .skill-connections li, .skill-filter a, .skills-collection h2, .skill-category a, .skill-state, .skill-mount, .skill-connections h2, .detail-path',
    '.review-diff-label, .review-diff-label span, .review-notice, .review-head p, .review-metadata dt, .review-metadata [data-ui-label] > *',
    '.activity-panel :is(h2,h3,h4,dt,th,td,small), .activity-tab, .trend-legend, .trend-col span, .trend-selection',
    '.usage-hint a, .usage-stat > span, .activity-origin > span, .pipeline-strip span, .recent-stats, .metric-note, .usage-rank, .usage-count, .usage-hint, .act-meta, .lint-more summary',
    '.chip-warn, .chip-ok, .state-choice span, .chip-off, .chip-on, .filter-empty, .status-pill, .mode-card-badge, .ops-callout :is(p,strong,h2), summary span',
    '.layer-check-chip span, .checkbox-row span, .check-chips span, .hub-section-title, .hub-card-path, .hub-form option, .hub-inline-form option, .sync-hub :is(p,h2,small), .conflict-subhead',
    '.quotas-page :is(h2,h3,p,dt,th,small,option,strong,span,a), .quota-kpi > *, .quota-inline-bar b, .quota-dim, .quota-detail-meta, .qr-status',
    '#session-evidence :is(h2,legend,li,small), .ev-consent strong, .ev-notes p, .ev-caveat, .ev-field > span, .ev-badge, .ev-help, .ev-foot, .ev-hit-meta span, .ev-hit-time span',
    '#ev-intro, #ev-agent-help, #ev-storage, #ev-access, #ev-scope-summary, #ev-empty-text, #ev-order, #ev-coverage',
    '#ev-role option, #ev-source option, #ev-project option[value="*"], .ev-turn-meta strong, #ev-feedback, #ev-warnings',
    '.import-review :is(h2,.empty), [data-import-file-status], .file-info > span, .index-scope, .review-pending',
    '.update-banner-title, .update-banner-highlight, .update-banner-detail, #feedback, .update-banner :is(p,strong,span), .rail-version, [data-ui-label]',
  ].join(',');
  const content = [
    '[translate=no], [data-section-heading], .prose, .markdown-raw, .diff-line, pre, code, kbd, svg, script, style, noscript',
    '.entry-title, .entry-desc, .doc-toc-link, .link-pill-title, .ev-snippet, .ev-hit-project, .ev-project-name',
    '.cmdk-item[data-kind=item] .cmdk-item-sub, .review-head h2, .inspector-brief p, .editor-preview > *',
  ].join(',');
  const libraryNames = '.wb-only-library,.library-switch span,.trail-library,.editor-location strong,.hub-card[data-access=personal] .hub-card-head strong';
  const translate = text => catalogs[html.lang]?.(text) ?? text;
  ui.translate = translate;
  function sourceOf(node, name, current) {
    const previous = originals.get(node)?.get(name);
    return previous?.translated === current ? previous.source : current;
  }
  ui.sourceLabel = el => sourceOf(el.firstChild, '', el.firstChild?.textContent ?? el.textContent);
  ui.sourceAttribute = (el, name) => sourceOf(el, name, el?.getAttribute(name));

  function localize(node, name, current) {
    const source = sourceOf(node, name, current);
    const trimmed = source.trim();
    if (!/[\u3400-\u9fff]/.test(trimmed)) return;
    const translated = source.replace(trimmed, () => translate(trimmed));
    if (translated === current) return;
    if (!originals.has(node)) originals.set(node, new Map());
    originals.get(node).set(name, {source, translated});
    if (name) node.setAttribute(name, translated);
    else node.data = translated;
  }

  function element(el) {
    const library = el.matches(libraryNames);
    for (const name of attributes) {
      const value = el.getAttribute(name);
      if (!value || (library && value !== '统一本地记忆' && !originals.get(el)?.has(name))) continue;
      if (name === 'title' && el.matches('a:not(.btn,.wb-view,.wb-rail-scroll a)')) continue;
      if (name === 'title' && el.id === 'ev-project' && el.value !== '*') continue;
      localize(el, name, value);
    }
    if (!library && !el.matches(labels)) return;
    for (const child of el.childNodes) {
      if (child.nodeType !== Node.TEXT_NODE) continue;
      if (library && child.data.trim() !== '统一本地记忆' && !originals.has(child)) continue;
      localize(child, '', child.data);
    }
  }

  function apply(root) {
    // The copy control is the only UI inside rendered Markdown.
    for (const button of root.querySelectorAll('button[data-copy-code]')) element(button);
    if (root.closest(content)) return;
    element(root);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, {
      acceptNode: el => el.matches(content) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
    });
    while (walker.nextNode()) element(walker.currentNode);
  }

  // Mutate text and accessibility labels in place, preserving focus, listeners,
  // selection, drafts and undo history. Observe new UI only while translating.
  const observer = new MutationObserver(records => {
    const parents = new Set();
    for (const record of records) {
      if (!record.target.isConnected) continue;
      if (record.type === 'attributes') parents.add(record.target);
      else for (const child of record.addedNodes) {
        if (child.nodeType === Node.ELEMENT_NODE) apply(child);
        if (child.nodeType === Node.TEXT_NODE) parents.add(record.target);
      }
    }
    for (const parent of parents) {
      if (parent.matches('button[data-copy-code]') || !parent.closest(content)) element(parent);
    }
  });

  // Keep document and skill titles verbatim, including titles matching UI labels.
  const screen = document.querySelector('.app-bar')?.dataset.screen;
  let titleSource = document.title;
  const updateTitle = () => {
    if (screen === 'skill' || (document.body.classList.contains('wb-reading') &&
        document.querySelector('.wb-document:is([data-selected^="topic:"],[data-selected^="entry:"])'))) {
      document.title = titleSource;
      return;
    }
    const [heading, ...tail] = titleSource.split(' · ');
    if (tail.length === 2 && tail[0] === '统一本地记忆' && !screen?.startsWith('edit')) tail[0] = translate(tail[0]);
    document.title = [translate(heading), ...tail].join(' · ');
  };
  ui.setTitle = title => {
    titleSource = title;
    updateTitle();
  };
  let hasTranslated = false;
  function setLanguage(value) {
    observer.disconnect();
    choice = valid(value) ? value : 'zh-CN';
    html.lang = window.umemLanguage(choice);
    for (const button of choices) button.setAttribute('aria-pressed', String(button.dataset.languageChoice === choice));
    if (catalogs[html.lang] || hasTranslated) apply(document.body);
    hasTranslated = !!catalogs[html.lang];
    updateTitle();
    if (catalogs[html.lang]) observer.observe(document.body, {subtree:true, childList:true, attributes:true, attributeFilter:attributes});
  }
  for (const button of choices) button.addEventListener('click', () => {
    setLanguage(button.dataset.languageChoice);
    window.saveUmemAppearance(key, choice);
  });
  window.addEventListener('storage', e => {
    if (e.key === key || e.key === null) setLanguage(e.newValue);
  });
  window.addEventListener('languagechange', () => { if (choice === 'auto') setLanguage(choice); });
  if (choices.length) setLanguage(choice);
})();
