import { decorateEmpty } from '../shared/illustrations.js';
import { mount } from '../shared/page.js';
import { guardDrafts } from '../shared/drafts.js';
import { render } from './view.js';
import { t } from './i18n.js';

function compare(card, {ui, signal}) {
  const columns = card.querySelector('.conflict-columns');
  const panes = columns.querySelectorAll('.conflict-pre');
  const toggle = card.querySelector('[aria-expanded]');
  const bind = card.querySelector('[aria-pressed]');
  const label = toggle.querySelector('span');
  let connected = true;
  let leader = null;
  const update = () => { label.textContent = ui.text(t(columns.hidden ? 'compare' : 'hide')); };
  function expand(visible) {
    columns.hidden = bind.hidden = !visible;
    toggle.setAttribute('aria-expanded', String(visible));
    update();
  }
  document.addEventListener('umem:languagechange', update, {signal});
  toggle.onclick = () => expand(columns.hidden);
  expand(innerWidth > 850);
  bind.onclick = () => {
    connected = !connected;
    bind.setAttribute('aria-pressed', String(connected));
  };
  for (const [index, pane] of panes.entries()) {
    const select = () => { leader = pane; };
    for (const name of ['pointerdown','wheel','keydown','focus']) pane.addEventListener(name, select, {passive:true});
    pane.addEventListener('scroll', () => {
      if (!connected || (leader && leader !== pane)) return;
      leader = pane;
      const target = panes[1-index];
      const fraction = pane.scrollTop / (pane.scrollHeight - pane.clientHeight || 1);
      target.scrollTop = fraction * (target.scrollHeight - target.clientHeight);
    }, {passive:true});
  }
}

mount(render, (root, data, ctx) => {
  decorateEmpty(root.querySelector('.empty-state-card'), 'check');
  for (const card of root.querySelectorAll('.conflict-card')) compare(card, ctx);
  // A quick decision must not silently discard a manual merge on another card.
  guardDrafts(root, ctx, '.conflict-card form[method=post]');
});
