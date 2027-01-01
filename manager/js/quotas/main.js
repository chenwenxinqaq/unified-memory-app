// One GET for first paint. Each write returns the same snapshot, so the page
// never rescans to redraw and never needs to navigate to apply a setting.
import { format } from './format.js';
import { mount, updateBadge } from './view.js';
import { node } from './controls.js';

const root = document.getElementById('quotas-root');
const { csrf, library } = root.dataset;
let fmt = format(document.documentElement.lang);
let state, view, busy, live, failure;
let pollTimer, agyTimer, agyRequest, agyDue = 0, agyLabel = 'agyPoll';
let lastRead = Date.now(), suspended = false;
const pending = new Map();

async function request(path, fields) {
  const options = {headers: {Accept: 'application/json'}};
  if (fields) {
    fields.set('csrf', csrf);
    fields.set('library', library);
    options.method = 'POST';
    options.body = fields;
  }
  const response = await fetch(path, options);
  if (!response.ok) throw new Error('Usage request returned ' + response.status);
  const data = await response.json();
  const snapshot = fields ? data.state : data;
  if (!snapshot?.config || !snapshot.options || !Array.isArray(snapshot.providers)) {
    throw new Error('Invalid usage response');
  }
  return { snapshot, refresh: data.refresh };
}

function status() {
  if (!view) return;
  const { t } = fmt;
  const { live: hint, refresh, ranges, caption, agy } = view.controls;
  const queued = pending.get('range');
  const poll = fmt.poll(state.config.poll_interval_sec);
  hint.textContent = queued ? t('queued', fmt.range(Number(queued.fields.get('lookback_days'))))
    : busy?.action === 'range' ? t('switching', fmt.range(Number(busy.fields.get('lookback_days'))))
    : live ? live(fmt) : state.config.enabled ? poll : '';
  if (!refresh) return;
  const scanning = busy?.action === 'refresh' || busy?.action === 'range';
  refresh.disabled = scanning;
  caption.textContent = t(scanning ? 'scanning' : 'refresh');
  if (busy?.action === 'range') ranges.setAttribute('aria-busy', 'true');
  else ranges.removeAttribute('aria-busy');
  if (agy.isConnected) {
    const item = state.providers.find(p => p.provider === 'antigravity');
    agy.textContent = t(agyRequest ? 'agyQuery' : agyLabel);
    agy.title = fmt.notice(item).hint || t('agyAccount');
  }
}

function render(next) {
  if (state?.config.enabled && !next.config.enabled) {
    // Another tab can disable usage while this one is writing or refreshing.
    pending.clear();
    live = null;
  }
  if (!view || state.config.enabled !== next.config.enabled) {
    view?.destroy();
    view = mount(root, next);
  }
  if (state?.mode !== next.mode) {
    agyRequest = null;
    agyDue = 0;
    agyLabel = 'agyPoll';
  }
  state = next;
  view.draw(state, fmt);
  updateBadge(state.alert_badge, fmt);
  status();
}

function showLoader() {
  const message = node('p', 'quota-load', fmt.t(failure ? 'failed' : 'loading'));
  message.setAttribute('role', 'status');
  if (failure) {
    const retry = node('button', 'btn btn-secondary btn-compact', fmt.t('retry'));
    retry.type = 'button';
    retry.onclick = load;
    message.append(retry);
  }
  root.replaceChildren(message);
}

async function load() {
  failure = false;
  showLoader();
  try {
    const { snapshot } = await request('/api/quotas');
    render(snapshot);
    lastRead = Date.now();
    schedule();
  } catch {
    view?.destroy();
    view = state = null;
    failure = true;
    showLoader();
  }
}

// Serialize local writes and coalesce rapid range changes. A slow optional AGY
// lookup must neither block these actions nor roll back a newer selection.
async function enqueue(action, path, fields) {
  if (busy) {
    if (action === 'auto') return;
    if (action === 'disable') pending.clear();
    pending.delete(action);
    pending.set(action, {path, fields});
    status();
    return;
  }
  busy = { action, fields };
  if (action !== 'reconcile') live = null;
  clearTimeout(pollTimer);
  clearTimeout(agyTimer);
  status();
  try {
    const { snapshot, refresh } = await request(path, fields);
    if (action === 'refresh') {
      live = f => refresh.parsed ? f.t('scanned', refresh.parsed)
        : f.t('unchanged', f.poll(snapshot.config.poll_interval_sec));
    } else if (action === 'save' || action === 'enable') live = f => f.t('saved');
    else if (action === 'clear') live = f => f.t('cleared');
    // A fresh local snapshot also observes a cache cleared in another tab.
    // Keep the short "busy" hint while another lookup is still running.
    const account = snapshot.providers.find(p => p.provider === 'antigravity');
    if (action === 'clear' || (agyLabel !== 'agyBusy' && account?.notice.status === 'waiting')) {
      agyLabel = 'agyPoll';
    }
    const close = view.controls.settings?.open && (action === 'save' || action === 'clear');
    render(snapshot);
    if (close && snapshot.config.enabled) view.controls.dismiss();
    if (action === 'refresh') refreshAgy(true);
  } catch {
    const key = {range:'rangeFailed', refresh:'scanFailed', auto:'scanFailed', clear:'clearFailed'}[action] || 'saveFailed';
    if (action === 'reconcile') agyLabel = 'agyFailed';
    else live = f => f.t(key);
  } finally {
    busy = null;
    lastRead = Date.now();
    const next = pending.entries().next().value;
    if (next) {
      pending.delete(next[0]);
      enqueue(next[0], next[1].path, next[1].fields);
    } else {
      status();
      schedule();
    }
  }
}

const visible = () => !suspended && document.visibilityState === 'visible';
const canQuery = () => visible() && document.hasFocus() && state?.mode === 'local_with_agy';

async function refreshAgy(manual) {
  if (agyRequest || !canQuery()) return;
  const ticket = { basis: state };
  agyRequest = ticket;
  status();
  let delay = 900;
  try {
    const fields = new URLSearchParams({manual: manual ? '1' : '0'});
    const { snapshot, refresh } = await request('/api/quotas/agy', fields);
    if (ticket !== agyRequest) return;
    delay = refresh.retry_after || delay;
    const item = snapshot.providers.find(p => p.provider === 'antigravity');
    if (refresh.status === 'busy') agyLabel = 'agyBusy';
    else if (refresh.status === 'cleared') agyLabel = 'agyPoll';
    else if (refresh.status === 'failed' || item?.notice.hint) agyLabel = item?.quota ? 'agyOld' : 'agyFailed';
    else agyLabel = manual && refresh.status === 'cached' ? 'agyRecent' : 'agyPoll';
    if (!busy && state === ticket.basis) {
      render(snapshot);
    } else {
      // A local request was sent while AGY was working. Its response can be
      // older than either read, even if the date range has not changed.
      await enqueue('reconcile', '/api/quotas?scan=0');
    }
  } catch {
    if (ticket === agyRequest) agyLabel = 'agyFailed';
  } finally {
    if (ticket === agyRequest) {
      agyDue = Date.now() + delay * 1000;
      agyRequest = null;
      status();
      schedule();
    }
  }
}

function schedule() {
  clearTimeout(pollTimer);
  clearTimeout(agyTimer);
  if (!visible() || busy || !state?.config.enabled) return;
  const interval = state.config.poll_interval_sec;
  if (interval > 0) {
    pollTimer = setTimeout(() => {
      if (visible()) enqueue('auto', '/api/quotas/refresh', new URLSearchParams({auto:'1'}));
    }, Math.max(0, lastRead + interval * 1000 - Date.now()));
  }
  if (!agyRequest && canQuery()) {
    agyTimer = setTimeout(() => refreshAgy(false), Math.max(0, agyDue - Date.now()));
  }
}

root.addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target;
  enqueue(form.dataset.operation, form.getAttribute('action'), new URLSearchParams(new FormData(form)));
});
document.addEventListener('umem:languagechange', () => {
  fmt = format(document.documentElement.lang);
  if (state) render(state);
  else showLoader();
});
document.addEventListener('visibilitychange', schedule);
window.addEventListener('focus', schedule);
window.addEventListener('blur', schedule);
window.addEventListener('pagehide', () => { suspended = true; schedule(); });
window.addEventListener('pageshow', () => { suspended = false; schedule(); });
load();
