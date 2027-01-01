import { createView } from './dom.js';
import { labels } from './i18n.js';

const t = labels({
  failed:['页面加载失败，请重试。','Unable to load the page. Please retry.'],
  retry:['重试','Retry'],
});

// Bootstrap and refresh consume the same shape. Only issue local JSON requests.
export async function readPage(url = location.href, signal) {
  const target = new URL(url, location.href);
  if (target.origin !== location.origin || target.pathname !== '/') throw new Error('Expected local page');
  const response = await fetch('/api/page' + target.search, {
    headers:{Accept:'application/json'}, signal, cache:'no-store', redirect:'error',
  });
  if (!response.ok) throw new Error('Page request returned ' + response.status);
  return response.json();
}

export function mount(render, setup) {
  const slot = document.getElementById('page-root');
  const payload = document.getElementById('page-state');
  const {csrf, page} = slot.dataset;
  let active, request, notice, warning;
  function show(snapshot) {
    if (snapshot.page !== page) throw new Error('Unexpected page');
    const ui = createView();
    const tree = render(snapshot.data, ui, csrf);
    active?.abort();
    active = new AbortController();
    const signal = active.signal;
    warning = notice = null;
    slot.replaceChildren(...[tree].flat(Infinity).filter(v => v != null && typeof v !== 'boolean'));
    document.addEventListener('umem:languagechange', () => ui.localize(document.documentElement.lang), {signal});
    const replace = data => {
      if (signal.aborted) return;
      request?.abort();
      show({page, data});
    };
    setup?.(slot, snapshot.data, {signal, ui, refresh, replace});
    const target = document.getElementById(location.hash.slice(1));
    if (target && slot.contains(target)) target.scrollIntoView({block:'start'});
  }
  async function refresh(url = location.href) {
    request?.abort();
    const latest = request = new AbortController();
    slot.setAttribute('aria-busy','true');
    try {
      const snapshot = await readPage(url, latest.signal);
      if (latest === request) show(snapshot);
    } catch (error) {
      if (latest === request && error.name !== 'AbortError') failed(url);
    } finally {
      if (latest === request) slot.removeAttribute('aria-busy');
    }
  }
  function failed(url) {
    warning = createView();
    const {h, button} = warning;
    const retry = button(t('retry'), 'btn btn-secondary', {type:'button'});
    retry.onclick = () => refresh(url);
    notice?.remove();
    notice = h('p', {role:'alert', class:'message error'}, t('failed'), ' ', retry);
    slot.prepend(notice);
  }
  document.addEventListener('umem:languagechange', () => warning?.localize(document.documentElement.lang));
  if (payload) {
    const data = JSON.parse(payload.content.textContent);
    payload.remove();
    show(data);
  } else refresh();
}
