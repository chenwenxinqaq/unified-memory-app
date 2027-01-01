import { createView } from '../shared/dom.js';
import { notice } from './view.js';

const container = document.getElementById('sync-notices');
const cards = new Map();
const storageKey = 'dismissed-sync-jobs';
const failed = 'submit-error';
let dismissed = [];
try {
  const ids = JSON.parse(sessionStorage.getItem(storageKey));
  if (Array.isArray(ids)) dismissed = ids.filter(id => typeof id === 'string' && id !== failed).slice(-32);
} catch { /* Per-window dismissal still works without storage. */ }

function remove(id) {
  cards.get(id)?.card.remove();
  cards.delete(id);
}

function show(job) {
  const {id} = job;
  if (dismissed.includes(id)) return;
  const previous = cards.get(id);
  const snapshot = JSON.stringify(job);
  if (snapshot === previous?.snapshot) return;
  const ui = createView();
  const card = notice(job, ui);
  card.querySelector('button')?.addEventListener('click', () => {
    if (id !== failed) {
      dismissed = [...dismissed, id].slice(-32);
      try { sessionStorage.setItem(storageKey, JSON.stringify(dismissed)); } catch {}
    }
    remove(id);
  });
  if (previous) previous.card.replaceWith(card);
  else container.prepend(card);
  cards.set(id, {snapshot, card, ui});
}

let timer, poll;
async function watch() {
  clearTimeout(timer);
  poll?.abort();
  if (document.hidden) return;
  poll = new AbortController();
  const {signal} = poll;
  let delay = 8000;
  try {
    const response = await fetch('/sync_jobs', {signal, cache:'no-store', redirect:'error'});
    if (!response.ok) throw Error('Sync status unavailable');
    const jobs = await response.json();
    if (signal.aborted) return;
    const current = new Set(jobs.map(job => job.id));
    for (const id of cards.keys()) if (id !== failed && !current.has(id)) remove(id);
    for (const job of jobs) show(job);
    if (jobs.some(job => job.state === 'running')) delay = 1200;
  } catch {
    if (cards.size) delay = 2000;
  }
  if (!signal.aborted && !document.hidden) timer = setTimeout(watch, delay);
}

async function submit(form, trigger) {
  const body = new URLSearchParams(new FormData(form));
  if (trigger.name) body.append(trigger.name, trigger.value);
  trigger.disabled = true;
  try {
    const response = await fetch(new URL(form.action).pathname, {
      method:'POST', headers:{Accept:'application/json'}, body, keepalive:true, redirect:'error',
    });
    if (response.status === 202) remove(failed);
    else {
      const data = response.headers.get('Content-Type')?.includes('application/json') ? await response.json() : {};
      show({id:failed, state:'rejected', message:data.error});
    }
  } catch {
    show({id:failed, state:'rejected'});
  } finally {
    trigger.disabled = false;
    watch();
  }
}

function intercept(event) {
  const form = event.target;
  if (event.defaultPrevented || form.method !== 'post') return;
  const trigger = event.submitter || form.querySelector('button[type=submit]');
  const action = new URL(form.action);
  if (!trigger || action.origin !== location.origin || !form.checkValidity()) return;
  if (action.pathname === '/sync' || (action.pathname === '/sync_setup' && trigger.value === 'sync')) {
    event.preventDefault();
    if (!trigger.disabled) submit(form, trigger);
  }
}

// Without a status area, let the native form submit to the standalone progress page.
if (container) {
  watch();
  document.addEventListener('visibilitychange', watch);
  window.addEventListener('pageshow', e => { if (e.persisted) watch(); });
  document.addEventListener('umem:languagechange', () => {
    for (const {ui} of cards.values()) ui.localize(document.documentElement.lang);
  });
  document.addEventListener('submit', intercept);
}
