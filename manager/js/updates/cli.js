import { createView } from '../shared/dom.js';
import { serverMessage } from '../shared/messages.js';
import { t } from './i18n.js';

async function waitForManager(version) {
  for (let attempt = 0; attempt < 40; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 500));
    try {
      const response = await fetch('/cli_update/status', {cache:'no-store', redirect:'error',
        signal:AbortSignal.timeout(2000)});
      if (response.ok && (await response.json()).version === version) return true;
    } catch { /* The manager briefly closes its socket during a restart. */ }
  }
  return false;
}

function bindCli(trigger) {
  const panel = document.getElementById('cli-update-dialog');
  const result = panel.querySelector('#cli-update-result');
  const install = panel.querySelector('#cli-update-install');
  const dirty = () => window.__umemUi.hasDraft?.();
  let view, version, busy;
  function show(message, action = null, hint = '') {
    view = createView();
    result.replaceChildren(view.h('span', null, message, hint && [' ', hint]));
    install.hidden = !action;
    if (action) install.replaceChildren(view.h('span', null, action));
  }
  document.addEventListener('umem:languagechange', () => view?.localize(document.documentElement.lang));
  async function request(apply) {
    if (busy) return;
    if (apply && dirty()) return show(t('draft'));
    busy = true;
    show(apply ? t('apply', version) : t('checkFull'));
    try {
      const body = new URLSearchParams({csrf:trigger.dataset.csrf, action:apply ? 'install' : 'check'});
      if (apply) body.set('version', version);
      const response = await fetch('/cli_update', {method:'POST', body, redirect:'error'});
      const state = await response.json().catch(() => ({}));
      if (!response.ok || !state.latest_version) return show(state.error ? serverMessage(state.error) : t('failed'));
      if (state.restart_version) {
        const target = state.restart_version;
        show(t('restart', target), null, state.warning && serverMessage(state.warning));
        if (!await waitForManager(target)) show(t('disconnected', target));
        else if (dirty()) show(t('keepDraft', target));
        else location.reload();
        return;
      }
      version = state.latest_version;
      if (state.update_available) {
        show(t('version', state.current_version, version), state.can_replace && t('upgrade', version),
          state.can_replace ? t('reloadAfter') : state.reason && serverMessage(state.reason));
      } else if (state.restart_required) show(t('applied', state.current_version), t('reload'));
      else show(t('latest', state.current_version));
    } catch {
      show(apply ? t('failed') : t('checkingFailed'));
    } finally {
      busy = false;
    }
  }
  trigger.addEventListener('click', () => {
    if (!panel.open) panel.showModal();
    request(false);
  });
  install.addEventListener('click', () => request(true));
}

const trigger = document.getElementById('cli-update-check');
if (trigger) bindCli(trigger);
