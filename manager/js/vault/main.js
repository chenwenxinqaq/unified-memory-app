import { mount } from '../shared/page.js';
import { render } from './view.js';
import { t } from './i18n.js';

// A receipt is never part of the reusable GET snapshot, history or app state.
function reveal(slot, text) {
  const receipt = slot.querySelector('#vault-receipt');
  receipt.querySelector('pre').textContent = text;
  receipt.hidden = false;
  receipt.focus();
}

function setup(slot, data, {ui, signal, replace}) {
  if (data.denied) return;
  const receipt = slot.querySelector('#vault-receipt');
  const progress = slot.querySelector('#vault-progress');
  const refresh = slot.querySelector('#vault-refresh');
  const failed = slot.querySelector('#vault-failed');
  const uncertain = slot.querySelector('#vault-uncertain');
  const action = slot.querySelector('#vault-action');
  const forms = [...slot.querySelectorAll('form')];
  const clear = () => {
    receipt.querySelector('pre').textContent = '';
    receipt.hidden = true;
  };
  const fields = () => {
    if (!action) return;
    for (const name of ['id', 'title', 'entry_ref', 'value']) {
      const input = action.form.elements.namedItem(name);
      const active = name === 'id' ? action.value !== 'list' : action.value === 'put';
      input.closest('.field-group').hidden = input.disabled = !active;
      input.required = active && ['id','value'].includes(name);
      if (!active && name === 'value') input.value = '';
    }
  };
  const forget = () => {
    for (const el of slot.querySelectorAll('input[type=password], textarea')) el.value = '';
    clear();
  };
  action?.addEventListener('change', fields, {signal});
  fields();
  receipt.querySelector('button').addEventListener('click', () => {
    clear();
    slot.querySelector('#detail-title').focus();
  }, {signal});
  const legacy = document.getElementById('vault-response');
  if (legacy) {
    reveal(slot, legacy.content.textContent);
    legacy.remove();
  }

  let request;
  function lock(value) {
    progress.hidden = !value;
    for (const form of forms) {
      form.inert = value;
      form.setAttribute('aria-busy', String(value));
    }
  }
  window.addEventListener('pagehide', () => {
    request?.abort();
    forget();
  }, {signal});
  window.addEventListener('pageshow', e => {
    if (e.persisted) {
      forget();
      fields();
    }
  }, {signal});
  slot.addEventListener('submit', async event => {
    event.preventDefault();
    if (request) return;
    const form = event.target;
    if (form === action?.form && action.value === 'delete' &&
        !confirm(ui.text(t('remove', form.elements.namedItem('id').value)))) return;
    const body = new URLSearchParams(new FormData(form));
    forget();
    failed.hidden = refresh.hidden = uncertain.hidden = true;
    lock(true);
    const controller = request = new AbortController();
    const timer = setTimeout(() => controller.abort(), 180000);
    try {
      const response = await fetch('/vault', {method:'POST', body, headers:{Accept:'application/json'},
        signal:controller.signal, cache:'no-store', redirect:'error'});
      if (signal.aborted || controller.signal.aborted) throw Error();
      if (!response.ok) {
        const message = [403,409,503].includes(response.status) ? refresh : failed;
        message.hidden = false;
        message.focus();
        return;
      }
      const reply = await response.json();
      if (signal.aborted || controller.signal.aborted || !reply.state || !Object.hasOwn(reply, 'result')) throw Error();
      replace({...reply.state, desktop:data.desktop});
      reveal(slot, JSON.stringify(reply.result, null, 2));
    } catch {
      if (signal.aborted) return;
      uncertain.hidden = false;
      uncertain.focus();
    } finally {
      clearTimeout(timer);
      request = null;
      lock(false);
    }
  }, {signal});
}

mount(render, setup);
