import { docked as wide } from '../shell/platform.js';
import { readPage } from '../shared/page.js';
import { t } from './i18n.js';

const rail = document.querySelector('.wb-rail');
let current;

function draw() {
  const status = rail.querySelector('.wb-status');
  const device = rail.querySelector('.wb-device');
  if (!device || !current) return;
  const lang = document.documentElement.lang;
  const text = (key, ...args) => t(key, ...args)(lang);
  device.setAttribute('translate','no');
  device.removeAttribute('aria-busy');
  device.replaceChildren(device.querySelector('span'), ' · ',
    current.failed ? text('pending') : text(current.clients === 1 ? 'single' : 'clients', current.clients));
  if (current.failed) return;
  const {layers, hits, attention, expired, incomplete} = current;
  status.setAttribute('translate','no');
  status.textContent = text(incomplete ? 'incomplete' : 'status');
  const counts = {library:Object.values(layers).reduce((n, value) => n + value, 0),
    attention:attention || (incomplete ? '!' : ''), hits};
  for (const el of rail.querySelectorAll('[data-count]')) {
    const key = el.dataset.count;
    el.textContent = counts[key] ?? layers[key] ?? 0;
    if (key === 'attention') {
      if (expired) el.closest('a').title = text('expiredCount', expired);
      else el.closest('a').removeAttribute('title');
    }
  }
}

export function updateStatus(data) {
  if (data.library !== document.body.dataset.library) throw Error('Wrong library');
  current = data;
  draw();
}

export function unavailableStatus() {
  current = {failed:true};
  draw();
}

document.addEventListener('umem:languagechange', draw);

// Auxiliary screens only need counts. Skip ranking and list bodies altogether.
if (rail?.dataset.summaryUrl) {
  let loading = false;
  const controller = new AbortController();
  const {signal} = controller;
  async function loadOverview() {
    if (loading || !rail.getClientRects().length) return;
    loading = true;
    try {
      const {page, data} = await readPage(rail.dataset.summaryUrl, signal);
      if (page !== 'overview') throw Error('Wrong summary');
      updateStatus(data);
      controller.abort();
    } catch {
      unavailableStatus();
    } finally {
      loading = false;
    }
  }
  rail.addEventListener('railshown', loadOverview, {signal});
  wide.addEventListener('change', loadOverview, {signal});
  window.addEventListener('online', loadOverview, {signal});
  loadOverview();
}
