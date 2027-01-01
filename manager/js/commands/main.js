// Keep only the dialog alive across invocations. A new query invalidates all old options immediately.
import { createView } from '../shared/dom.js';
import { dialog, render } from './view.js';
import { t } from './i18n.js';

function createPalette() {
  const ui = createView();
  const panel = dialog(ui);
  document.body.append(panel);
  const input = panel.querySelector('input');
  const list = panel.querySelector('[role=listbox]');
  const message = panel.querySelector('[role=status]');
  let timer, request, snapshot, status, selected = 0, rows = [];

  function select(index, scroll = true) {
    if (!rows.length) return;
    selected = (index + rows.length) % rows.length;
    rows.forEach((row, i) => {
      row.classList.toggle('is-active', i === selected);
      row.setAttribute('aria-selected', String(i === selected));
    });
    input.setAttribute('aria-activedescendant', rows[selected].id);
    if (scroll) rows[selected].scrollIntoView({block:'nearest'});
  }

  function draw(state, key = 'empty') {
    const previous = rows[selected]?.href;
    list.replaceChildren(...(state ? render(state, createView()).flat(Infinity) : []));
    snapshot = state;
    status = key;
    rows = [...list.querySelectorAll('[role=option]')];
    input.removeAttribute('aria-activedescendant');
    list.setAttribute('aria-busy', String(key === 'loading'));
    message.hidden = rows.length > 0;
    message.textContent = rows.length ? '' : ui.text(t(key));
    select(Math.max(0, rows.findIndex(row => row.href === previous)));
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
  }

  async function search() {
    const library = document.body.dataset.library;
    const params = new URLSearchParams({library, q:input.value});
    const pending = request = new AbortController();
    try {
      const response = await fetch('/api/commands?' + params, {
        headers:{Accept:'application/json'}, signal:pending.signal, cache:'no-store', redirect:'error',
      });
      if (pending.signal.aborted) return;
      if (!response.ok) return draw(null, response.status === 404 ? 'changed' : 'failure');
      const data = await response.json();
      if (pending.signal.aborted) return;
      if (data.library !== library) return draw(null, 'changed');
      draw(data);
    } catch {
      if (!pending.signal.aborted) draw(null, 'failure');
    }
  }

  function schedule() {
    stop();
    draw(null, 'loading');
    timer = setTimeout(search, 120);
  }
  input.addEventListener('input', event => {
    if (event.isComposing) {
      stop();
      draw(null, 'loading');
    } else schedule();
  });
  input.addEventListener('compositionend', schedule);
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      select(selected + (event.key === 'ArrowDown' ? 1 : -1));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      rows[selected]?.click();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      panel.close();
    }
  });
  list.addEventListener('pointermove', event => {
    const index = rows.indexOf(event.target.closest('.cmdk-item'));
    if (index !== -1 && index !== selected) select(index, false);
  });
  panel.addEventListener('click', event => {
    if (event.target === panel || event.target.closest('.cmdk-close,.cmdk-item')) panel.close();
  });
  panel.addEventListener('close', () => {
    if (panel.open) return;
    stop();
    draw(null);
    input.value = '';
  });
  document.addEventListener('umem:languagechange', () => {
    ui.localize(document.documentElement.lang);
    if (panel.open) draw(snapshot, status);
  });
  return {panel, open() {
    if (panel.open) return input.focus();
    stop();
    draw(null, 'loading');
    input.value = '';
    panel.showModal();
    input.focus();
    search();
  }};
}

let palette;
function openPalette() {
  if (document.querySelector('dialog[open]:not(.cmdk-dialog)') || document.body.classList.contains('wb-open')) return;
  palette ??= createPalette();
  palette.open();
}
document.addEventListener('click', event => {
  if (event.target?.closest?.('[data-cmdk-trigger]')) openPalette();
});
// Entry points used by the native desktop menus.
window.__openQuickPalette = openPalette;
window.__toggleQuickPalette = () => palette?.panel.open ? palette.panel.close() : openPalette();
