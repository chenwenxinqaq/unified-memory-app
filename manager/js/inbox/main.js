import { decorateEmpty } from '../shared/illustrations.js';
import { addIcon, glyph } from '../shared/icons.js';
import { mount } from '../shared/page.js';
import { guardDrafts } from '../shared/drafts.js';
import { render } from './view.js';
import { t } from './i18n.js';

function filePicker(input, {ui, signal}) {
  const form = input.form;
  const status = form.querySelector('[data-import-file-status]');
  const title = form.elements.namedItem('title');
  const body = form.elements.namedItem('body');
  const submit = form.querySelector('[type=submit]');
  let message, latest = 0, loading = false;
  function say(key) {
    message = t(key);
    status.textContent = ui.text(message);
  }
  document.addEventListener('umem:languagechange', () => {
    if (message) status.textContent = ui.text(message);
  }, {signal});
  form.closest('.import-review').addEventListener('submit', e => {
    if (loading) e.preventDefault();
  }, {signal, capture:true});
  input.addEventListener('change', async () => {
    const request = ++latest;
    const [file] = input.files;
    const current = body.value;
    message = null;
    status.textContent = '';
    loading = submit.disabled = false;
    if (!file) return;
    if (!/\.(md|mdc|txt)$/i.test(file.name) || file.size > body.maxLength * 4) {
      input.value = '';
      return say('format');
    }
    if (current && !confirm(ui.text(t('overwrite')))) {
      input.value = '';
      return;
    }
    loading = submit.disabled = true;
    let reading = true;
    try {
      const bytes = await file.arrayBuffer();
      reading = false;
      if (signal.aborted || request !== latest) return;
      if (form.inert || body.value !== current) return say('edited');
      const text = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
      if (text.length > body.maxLength || !text.trim() || text.includes('\0')) return say('invalid');
      const heading = /^(?:---\r?\n[\s\S]*?\r?\n---\r?\n\s*)?#{1,6}\s+\S/.test(text)
        || /^---\r?\n[\s\S]*?^title\s*:\s*\S/m.test(text);
      if (!title.value.trim() && !heading) title.value = file.name.replace(/\.[^.]+$/, '').slice(0,title.maxLength);
      body.value = text;
      say('loaded');
    } catch {
      if (request === latest && !signal.aborted) say(reading ? 'failed' : 'encoding');
    } finally {
      if (request === latest) {
        loading = submit.disabled = false;
        input.value = '';
      }
    }
  }, {signal});
}

mount(render, (root, data, context) => {
  if (data.error) return;
  decorateEmpty(root.querySelector('.import-queue > .empty'), 'folder');
  filePicker(root.querySelector('[data-import-file]'), context);
  guardDrafts(root, context);
  addIcon(root.querySelector('.import-workspace summary'), 'upload', 18);
  addIcon(root.querySelector('.import-queue h2'), 'folder', 18);
  addIcon(root.querySelector('.confirm-import h2'), 'check', 18);
  for (const a of root.querySelectorAll('.import-queue li a')) a.append(glyph('arrow',15));
});
