import { createView } from '../shared/dom.js';
import { banner, rail, render } from './view.js';

function bindDesktop(api) {
  const panel = document.getElementById('app-update-banner');
  const badge = document.getElementById('rail-version');
  const version = document.getElementById('wb-version');
  const label = document.getElementById('wb-version-label');
  const key = 'umem_update_snooze';
  let state, ui, recent, timer, snoozed;
  try { snoozed = sessionStorage.getItem(key); } catch {}
  function snooze(value) {
    snoozed = value;
    try {
      if (value) sessionStorage.setItem(key, value);
      else sessionStorage.removeItem(key);
    } catch { /* Keep this window's choice even when storage is disabled. */ }
  }

  function show(next) {
    if (!next || typeof next !== 'object') return;
    state = next;
    const focused = document.activeElement;
    const inRail = badge?.contains(focused);
    const inBanner = panel?.contains(focused);
    ui = createView();
    if (version && label) {
      version.textContent = state.currentVersion ? 'v'+state.currentVersion : '';
      version.hidden = label.hidden = !state.currentVersion;
    }
    if (badge) {
      badge.replaceChildren(rail(state, ui, recent));
      badge.hidden = false;
    }
    if (panel) {
      const model = banner(state, snoozed);
      panel.setAttribute('translate','no');
      panel.className = 'update-banner' + (model?.variant ? ' is-'+model.variant : '');
      panel.replaceChildren(...(model ? render(model, ui) : []));
      panel.hidden = !model;
    }
    if (inRail || inBanner) {
      const options = [...(inRail ? badge : panel).querySelectorAll('button:enabled')];
      const target = options.find(el => el.dataset.update === focused.dataset.update) ||
        options[0] || badge?.querySelector('button:enabled');
      target?.focus({preventScroll:true});
    }
  }

  // The bridge pushes snapshots as well as resolving commands. A late response
  // must never replace a newer download, verification or install event.
  let revision = 0;
  async function invoke(action) {
    const start = ++revision;
    if (action === 'later') {
      snooze((state.status === 'ready' ? 'ready:' : 'avail:') + state.latestVersion);
      show(state);
      return;
    }
    if (action === 'retry') action = state.latestVersion && state.canAutoInstall ? 'download' : 'check';
    if (['check','download','release'].includes(action)) snooze('');
    try {
      let reply;
      switch (action) {
        case 'initial': reply = await api.getUpdateState(); break;
        case 'check': reply = await api.checkForUpdates(); break;
        case 'install': reply = await api.installUpdate(); break;
        case 'download': reply = await api.downloadUpdate(); break;
        case 'cancel': reply = await api.cancelDownload(); break;
        case 'release': case 'notes': await api.openReleasePage(state.releaseUrl); return;
        case 'log': await api.openUpdateLog(); return;
        case 'skip': reply = await api.skipUpdate(state.latestTag || state.latestVersion); break;
        case 'dismiss': reply = await api.dismissNotice(); break;
        default: return;
      }
      if (start === revision) show(reply);
      if (action === 'check' && reply?.status === 'up-to-date' && state?.status === 'up-to-date') {
        recent = true;
        show(state);
        clearTimeout(timer);
        timer = setTimeout(() => { recent = false; show(state); }, 4500);
      }
    } catch {
      if (start === revision && !['release','log','notes'].includes(action)) {
        show({...state, status:'error', error:''});
      }
    }
  }
  function click(event) {
    const action = event.target.closest('button[data-update]')?.dataset.update;
    if (action) invoke(action);
  }
  panel?.addEventListener('click', click);
  badge?.addEventListener('click', click);
  document.addEventListener('umem:languagechange', () => ui?.localize(document.documentElement.lang));
  api.onUpdateState(next => {
    revision++;
    show(next);
  });
  invoke('initial');
}

if (window.umemDesktop) bindDesktop(window.umemDesktop);
