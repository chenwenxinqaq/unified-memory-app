import { setTitle } from '../shared/title.js';
import { createView } from '../shared/dom.js';
import { render, screenTitle, sheet } from './view.js';
import { t } from './i18n.js';

// Navigation belongs to the document. Page modules can replace their own root
// without touching the library switch, window controls or live update notices.
const payload = document.getElementById('shell-state');
const data = JSON.parse(payload.content.textContent);
const csrf = document.querySelector('#page-root, #quotas-root')?.dataset.csrf;
const ui = createView();
if (!['library','skill'].includes(data.screen)) {
  setTitle(screenTitle(data));
}
const nodes = tree => tree.flat(Infinity).filter(Boolean);
payload.replaceWith(...nodes(render(data, ui, csrf)));
const start = document.getElementById('sheet-start');
if (start) {
  const header = nodes(sheet(data, ui));
  for (const item of header) item.setAttribute('translate','no');
  start.replaceWith(...header);
}
function localize() {
  ui.localize(document.documentElement.lang);
  document.querySelector('.wb-list')?.setAttribute('aria-label', ui.text(t('filter')));
  document.getElementById('sync-notices')?.setAttribute('aria-label', ui.text(t('syncStatus')));
}
localize();
document.addEventListener('umem:languagechange', localize);
