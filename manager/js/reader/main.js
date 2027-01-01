// The list and initial document share one inert bootstrap. Capture the CSRF
// token before either view consumes it. A JSON response never supplies a token.
import { createView } from '../shared/dom.js';
import { readPage } from '../shared/page.js';
import { setupMarkdown } from '../shared/markdown.js';
import { bindDialogs } from './menu.js';
import { setupShare } from '../share/setup.js';
import { setupHistory } from './history.js';
import { setupOutline } from './outline.js';
import { render, title } from './view.js';

const csrf = document.querySelector('#page-root')?.dataset.csrf;
let active;

function build({page, data}) {
  if (!csrf || page !== 'reader' || data.library !== document.body.dataset.library || !data.selected) {
    throw Error('Wrong document');
  }
  const ui = createView();
  const article = ui.h('article', {class:'wb-document', 'data-selected':data.selected, translate:'no'},
    render(data, ui, csrf));
  function install(target) {
    active?.abort();
    active = new AbortController();
    const context = {ui, signal:active.signal};
    target.replaceWith(article);
    document.addEventListener('umem:languagechange', () => ui.localize(document.documentElement.lang), {signal:active.signal});
    if (data.share) setupShare(article, data.share, context);
    setupOutline(article, context);
    setupMarkdown(article, context);
    setupHistory(article, data, context);
    bindDialogs(article, context.signal);
  }
  return {article, install, title:title(data)};
}

export function initialDocument() {
  const current = document.querySelector('.wb-document');
  const payload = current.querySelector('#page-state');
  if (!payload) return;
  const page = build(JSON.parse(payload.content.textContent));
  page.install(current);
  return page.title;
}
export function clearDocument(current) {
  active?.abort();
  const blank = current.cloneNode(false);
  blank.dataset.selected = '';
  current.replaceWith(blank);
}
export async function loadDocument(url, signal) {
  const snapshot = await readPage(url, signal);
  if (signal.aborted) throw new DOMException('Aborted','AbortError');
  return build(snapshot);
}
