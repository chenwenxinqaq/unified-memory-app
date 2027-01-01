// Only pixel offsets and the selected row number belong to the browser's history
// entry. No document text, library contents or search terms go into storage.
(() => {
  const list = document.querySelector('.wb-list');
  const reader = document.querySelector('.wb-reader');
  if (!list || !reader) return;

  function column() {
    return list.querySelector('.memory-column-results');
  }
  function spot() {
    const items = column();
    const row = items?.querySelector('[aria-current]');
    const index = row ? Array.from(items.querySelectorAll('.entry-link, .wb-task')).indexOf(row) : -1;
    return {
      left: items?.scrollTop || 0,
      top: reader.scrollTop,
      index,
    };
  }

  let change, ticket = 0;
  function reset() {
    clearTimeout(change);
    ticket++;
  }
  function save() {
    clearTimeout(change);
    if (list.hasAttribute('aria-busy') || reader.hasAttribute('aria-busy')) return;
    try {
      history.replaceState({ ...history.state, readingSpot: spot() }, '');
    } catch { /* Browser history is optional in an embedded preview. */ }
  }
  function track(event) {
    if (event.target !== reader && event.target !== column()) return;
    clearTimeout(change);
    change = setTimeout(save, 240);
  }
  function restore(position, { onlyList = false } = {}) {
    if (!position) return;
    reset();
    const current = ticket;
    // The outline and table controls attach after a partial article swap.
    // Account for their height before scrolling, and ignore stale restores.
    requestAnimationFrame(() => {
      if (current !== ticket) return;
      const items = column();
      if (items && Number.isFinite(position.left)) items.scrollTop = position.left;
      if (!onlyList && Number.isFinite(position.top)) reader.scrollTop = position.top;
    });
  }
  function listAddress(href) {
    const url = new URL(href, location.href);
    for (const key of ['topic','entry','proposal','sync_issue','upkeep']) url.searchParams.delete(key);
    if (!url.searchParams.has('library')) url.searchParams.set('library', 'primary');
    url.searchParams.sort();
    return url.origin + url.pathname + '?' + url.searchParams;
  }
  function backToList(link) {
    // Navigation entries cannot cross origins. Only return to an exact
    // match, never to a different library, editor, filter or external site.
    // pushState was issued from this same filtered list. This also works
    // in browsers without Navigation API support, provided the list remains.
    if (history.state?.fromList && list.querySelector('.memory-column') &&
        listAddress(link.href) === listAddress(list.dataset.listUrl)) {
      history.back();
      return true;
    }
    const nav = window.navigation;
    if (!nav?.currentEntry) return false;
    const previous = nav.entries()[nav.currentEntry.index - 1]?.url;
    if (!previous || listAddress(link.href) !== listAddress(previous)) return false;
    const params = new URL(previous).searchParams;
    if (['topic','entry','proposal','upkeep','sync_issue'].some(k => params.has(k))) return false;
    history.back();
    return true;
  }

  document.addEventListener('scroll', track, {capture:true,passive:true});
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (!link || event.button || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || event.defaultPrevented) return;
    save();
    if (link.matches('.reading-back') && !document.querySelector('.review-card[data-draft]') && backToList(link)) {
      event.preventDefault();
    }
  }, true);
  window.addEventListener('pagehide', reset);
  window.addEventListener('pageshow', event => {
    if (event.persisted) restore(history.state?.readingSpot);
  });
  window.__umemUi.readingPosition = { save, reset, restore, listAddress };
})();
