// The workbench can change documents without navigating. Each has its own lifetime.
import { createView } from '../shared/dom.js';
import { render as share } from '../share/view.js';
import { render as review } from '../review/view.js';
import '../review/controller.js';
import { setupShare } from '../share/setup.js';

let active;
function bindContent(article) {
  active?.abort();
  const slot = article?.querySelector('#page-root');
  const payload = article?.querySelector('#page-state');
  if (!slot || !payload) return;
  const {page, data} = JSON.parse(payload.content.textContent);
  if (!['share', 'review'].includes(page) || page !== slot.dataset.page) return;
  const render = page === 'share' ? share : review;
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
