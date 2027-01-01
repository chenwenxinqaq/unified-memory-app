// The workbench can change documents without navigating. Each has its own lifetime.
import { createView } from '../shared/dom.js';
import { render as share } from '../share/view.js';
import { render as review } from '../review/view.js';
import { render as upkeep } from '../upkeep/view.js';
import '../review/controller.js';
import { setupShare } from '../share/setup.js';

const views = new Map(Object.entries({share, review, upkeep}));
let active;
function bindContent(article) {
  active?.abort();
  const slot = article?.querySelector('#page-root');
  const payload = article?.querySelector('#page-state');
  if (!slot || !payload) return;
  const {page, data} = JSON.parse(payload.content.textContent);
  const render = views.get(page);
  if (!render || page !== slot.dataset.page) return;
  payload.remove();
  active = new AbortController();
  const {signal} = active;
  const ui = createView();
  slot.replaceChildren(render(data, ui, slot.dataset.csrf));
  document.addEventListener('umem:languagechange', () => ui.localize(document.documentElement.lang), {signal});
  if (page === 'share') setupShare(slot, data, {ui, signal});
  window.__umemUi.bindDialogs(slot);
}
document.addEventListener('umem:document', e => bindContent(e.detail));
bindContent(document.querySelector('.wb-document'));
