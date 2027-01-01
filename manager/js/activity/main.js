import { decorateEmpty } from '../shared/illustrations.js';
import { one, all, addIcon } from '../shared/icons.js';
import { mount } from '../shared/page.js';
import { render } from './view.js';
import { activateChart } from './trend.js';

mount(render, (root, data, {signal, refresh}) => {
  if (data.failed) return;
  decorateEmpty(one('.activity-empty', root), 'pulse');
  for (const el of all('[data-mark]', root)) {
    const section = el.matches('section');
    addIcon(section ? one('h3', el) : el, el.dataset.mark, section ? 17 : el.matches('.panel-sign') ? 19 : 16);
  }
  addIcon(one('#trend-heading', root), 'pulse', 19);
  addIcon(one('#usage-heading', root), 'bolt', 19);
  addIcon(one('#layer-usage-heading', root), 'cube', 17);
  addIcon(one('#lint-section h2', root), 'shield', 18);
  addIcon(one('#activity-agents h2', root), 'screen', 18);
  addIcon(one('.lint-urgent:not(#lint-section) h2', root), 'shield', 18);
  for (const chart of all('.daily-trend', root)) activateChart(chart, signal);

  const pages = one('.activity-pages', root);
  const tabs = one('.activity-tabs', root);
  const entries = all('.activity-tab', tabs).map(a => ({a, page:one(a.hash, root)}));
  function activate(hash) {
    const target = document.getElementById(hash.slice(1));
    const active = entries.find(({page}) => target && page.contains(target))?.page || entries[0].page;
    for (const {a, page} of entries) {
      if (active === page) a.setAttribute('aria-current', 'location');
      else a.removeAttribute('aria-current');
      if (page.classList.contains('lint-urgent')) {
        page.classList.toggle('condensed', page !== active);
        if (page === active) pages.prepend(page);
        else if (tabs.previousElementSibling !== page) tabs.before(page);
      } else page.hidden = page !== active;
    }
  }
  root.addEventListener('click', e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const update = e.target.closest('[data-refresh]');
    if (update) {
      e.preventDefault();
      refresh(update.href);
      return;
    }
    const link = e.target.closest('a.activity-tab,a.inspect-list');
    if (!link) return;
    e.preventDefault();
    if (location.hash !== link.hash) history.pushState(null, '', link.hash);
    activate(link.hash);
    if (link.matches('.inspect-list')) one('.activity-tab[aria-current]', tabs).focus({preventScroll:true});
    if (tabs.getBoundingClientRect().top < 60 || link.matches('.inspect-list')) tabs.scrollIntoView({block:'start'});
  }, {signal});
  tabs.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const i = entries.findIndex(({a}) => e.target === a);
    if (i < 0) return;
    const index = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:entries.length-1, ' ':i}[e.key];
    if (index == null) return;
    e.preventDefault();
    const next = entries[(index + entries.length) % entries.length].a;
    next.focus();
    next.click();
  }, {signal});
  window.addEventListener('hashchange', () => activate(location.hash), {signal});
  activate(location.hash);
});
