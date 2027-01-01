import { decorateEmpty } from '../shared/illustrations.js';
import { createView } from '../shared/dom.js';
import { readPage } from '../shared/page.js';
import { updateTimes } from '../shared/time.js';
import { render, placeholder } from './view.js';
import { updateStatus } from './overview.js';
import { address } from './filters.js';
import { t } from './i18n.js';

let localize;
document.addEventListener('umem:languagechange', () => localize?.());
setInterval(() => { if (!document.hidden) updateTimes(); }, 60000);

function build({page, data}) {
  if (page !== 'library' || data.library !== document.body.dataset.library ||
      data.overview.library !== data.library) throw Error('Wrong library');
  const ui = createView();
  const list = ui.h('section', {class:'wb-list', 'data-list-url':address(data)}, render(data, ui));
  const blank = placeholder(data, ui);
  const field = list.querySelector('#filter-q');
  function install(target, input) {
    updateStatus(data.overview);
    const empty = list.querySelector('.library-empty');
    if (empty) {
      const icon = list.querySelector('.wb-starters') ? 'plus' : field?.value ? 'search' : 'check';
      decorateEmpty(blank, icon);
      decorateEmpty(empty, icon);
    }
    if (input) field.replaceWith(input);
    target.replaceChildren(...list.childNodes);
    target.dataset.listUrl = list.dataset.listUrl;
    target.setAttribute('translate', 'no');
    blank.setAttribute('translate','no');
    document.querySelector('.wb-placeholder').replaceWith(blank);
    localize = () => {
      ui.localize(document.documentElement.lang);
      if (input) {
        input.placeholder = field.placeholder;
        input.setAttribute('aria-label', field.getAttribute('aria-label'));
      }
      const trail = document.querySelector('.trail-current');
      const label = target.querySelector('.wb-list-head h1');
      if (trail && label) trail.textContent = label.textContent;
    };
    localize();
  }
  return {list, install, title:t(data.filters.q ? 'results' : 'library')};
}

export function initialList(list) {
  const payload = list.querySelector('#page-state');
  if (!payload) return;
  const page = build(JSON.parse(payload.content.textContent));
  page.install(list);
  return page.title;
}
export async function loadList(url, signal) {
  const snapshot = await readPage(url, signal);
  if (signal.aborted) throw new DOMException('Aborted','AbortError');
  return build(snapshot);
}
