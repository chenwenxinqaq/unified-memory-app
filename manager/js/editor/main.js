import { mount } from '../shared/page.js';
import { guardDrafts } from '../shared/drafts.js';
import { render } from './view.js';
import { bindToolbar } from './toolbar.js';
import { bindPreview } from './preview.js';
import { t } from './i18n.js';

mount(render, (root, data, context) => {
  const form = root.querySelector('#memory-editor');
  if (!form) return;
  const {ui, signal} = context;
  guardDrafts(root, context);
  bindToolbar(form, ui);
  if (data.mode !== 'edit_index') bindPreview(form, context);
  const jump = form.querySelector('[data-jump-properties]');
  if (jump) jump.onclick = () => {
    const properties = form.querySelector('.writing-properties');
    properties.scrollIntoView({block:'center'});
    properties.querySelector('select, input:not([type=hidden]), summary')?.focus({preventScroll:true});
  };
  const hint = form.querySelector('.unsaved-status');
  const location = form.querySelector('[data-editor-destination]');
  const destination = () => {
    const note = form.elements.namedItem('scope')?.value === 'user';
    location.textContent = '· ' + ui.text(t(note ? 'user' : 'library'));
  };
  function update() {
    destination();
    hint.hidden = !window.__umemUi.hasDraft();
  }
  let timer;
  form.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(update, 300);
  });
  form.addEventListener('change', update);
  signal.addEventListener('abort', () => clearTimeout(timer), {once:true});
  document.addEventListener('umem:languagechange', destination, {signal});
  window.addEventListener('pageshow', event => {
    update();
    if (!event.persisted && document.activeElement?.id === 'detail-title') {
      form.querySelector('[autofocus]')?.focus({preventScroll:true});
    }
  }, {signal});
  update();
});
