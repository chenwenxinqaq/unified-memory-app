import { createView } from '../shared/dom.js';
import { labels } from '../shared/i18n.js';
import { markdown, setupMarkdown } from '../shared/markdown.js';

const t = labels({
  metrics:['{0} 字 · 约 {1} tokens','{0} characters · ~{1} tokens'], loading:['正在渲染预览…','Rendering…'],
  empty:['填写正文后可在这里查看预览。','Enter some text to preview it here.'],
  failed:['预览暂时不可用。原文已保留，可以继续编辑。','Preview unavailable. Your draft is safe to edit.'],
  alert:['检测到疑似明文凭据（{0}），保存前请先脱敏或改写为凭据位置说明。',
    'Possible exposed credentials ({0}). Remove them or describe their location before saving.'],
  count:[' 等共 {0} 处',' · {0} findings in total'],
});

export function preview(data, ui) {
  return data.content ? markdown(data.content, ui) : ui.h('p','empty',t('empty'));
}

function warning(data) {
  if (!data?.warnings?.length) return '';
  return lang => {
    const parts = data.warnings.map(w => (lang === 'en' ? w.kind : w.label) + ' (' + w.masked + ')');
    const extra = data.total_warnings - parts.length;
    const count = extra > 0 ? t('count', data.total_warnings)(lang) : '';
    return t('alert', parts.join(lang === 'en' ? ', ' : '、') + count)(lang);
  };
}

// Same estimator as the audit log. Count Unicode code points, including astral symbols.
function measure(text) {
  let chars = 0, cjk = 0;
  for (const ch of text) {
    chars++;
    if (/[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]/u.test(ch)) cjk++;
  }
  return {chars, tokens:cjk + Math.ceil((chars-cjk)/4)};
}

export function bindPreview(form, {ui, signal}) {
  const body = form.querySelector('#body');
  const pane = form.querySelector('#editor-preview');
  const metrics = form.querySelector('#editor-metrics');
  const alert = form.querySelector('#editor-secret-alert');
  const tabs = Array.from(form.querySelectorAll('[data-editor-tab]'));
  const split = tabs.find(tab => tab.dataset.editorTab === 'split');
  let mode = 'write', composing = false, timer, pending, active, last, status;
  let values = measure(body.value);

  function localize() {
    metrics.textContent = ui.text(t('metrics', values.chars, values.tokens));
    metrics.classList.toggle('is-long', values.chars > 6000);
    alert.textContent = ui.text(warning(last));
    alert.hidden = !alert.textContent;
    if (status) pane.textContent = ui.text(t(status));
    active?.ui.localize(document.documentElement.lang);
  }
  document.addEventListener('umem:languagechange', localize, {signal});

  function cancel() {
    clearTimeout(timer);
    pending?.abort();
    pending = null;
    pane.removeAttribute('aria-busy');
  }
  // Only follow the writer. Selecting text in the preview must never move the caret.
  function align() {
    const range = body.scrollHeight - body.clientHeight;
    pane.scrollTop = range > 0 ? body.scrollTop / range * (pane.scrollHeight - pane.clientHeight) : 0;
  }
  async function load() {
    cancel();
    if (mode === 'write' || composing || signal.aborted) return;
    const request = pending = new AbortController();
    const fields = new URLSearchParams();
    for (const name of ['csrf','library','mount_revision','orig_topic','title','description','body']) {
      const field = form.elements.namedItem(name);
      if (field) fields.set(name, field.value);
    }
    pane.setAttribute('aria-busy','true');
    if (!pane.hasChildNodes()) { status = 'loading'; localize(); }
    try {
      const response = await fetch('/preview_markdown', {
        method:'POST', body:fields, credentials:'same-origin', redirect:'error', signal:request.signal,
      });
      if (!response.ok) throw Error('Preview unavailable');
      const data = await response.json();
      if (request !== pending) return;
      active?.controller.abort();
      active = {controller:new AbortController(), ui:createView()};
      const content = preview(data, active.ui);
      pane.replaceChildren(...[content].flat().filter(Boolean));
      setupMarkdown(pane, {ui:active.ui, signal:active.controller.signal});
      status = '';
      values = {chars:data.chars, tokens:data.tokens};
      last = data;
      if (mode === 'split') align();
    } catch {
      if (request !== pending) return;
      active?.controller.abort();
      active = last = null;
      status = 'failed';
    } finally {
      if (request === pending) { cancel(); localize(); }
    }
  }

  function choose(next, focus = true) {
    cancel();
    mode = form.dataset.editorMode = next;
    for (const tab of tabs) {
      const selected = tab.dataset.editorTab === next;
      tab.tabIndex = selected ? 0 : -1;
      tab.setAttribute('aria-selected', String(selected));
    }
    body.hidden = next === 'preview';
    pane.hidden = next === 'write';
    if (next !== 'write') load();
    if (focus && next !== 'preview') body.focus({preventScroll:true});
  }
  function resize() {
    const narrow = form.clientWidth < 820;
    if (narrow && mode === 'split') choose('write', document.activeElement === split || pane.contains(document.activeElement));
    split.hidden = narrow;
  }
  for (const tab of tabs) {
    tab.onclick = () => choose(tab.dataset.editorTab);
    tab.addEventListener('keydown', e => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
      e.preventDefault();
      const visible = tabs.filter(button => !button.hidden);
      const step = e.key === 'ArrowLeft' ? -1 : 1;
      const index = e.key === 'Home' ? 0 : e.key === 'End' ? visible.length-1 :
        (visible.indexOf(tab) + step + visible.length) % visible.length;
      choose(visible[index].dataset.editorTab, false);
      visible[index].focus();
    });
  }
  function edited(event) {
    if (!['body','title','description'].includes(event.target.name)) return;
    if (event.target === body) values = measure(body.value);
    last = null;
    localize();
    cancel();
    if (mode !== 'write' && !event.isComposing && !composing) timer = setTimeout(load, 320);
  }
  form.addEventListener('input', edited);
  form.addEventListener('compositionstart', () => { composing = true; cancel(); });
  form.addEventListener('compositionend', event => { composing = false; edited(event); });
  body.addEventListener('scroll', () => { if (mode === 'split') align(); }, {passive:true});
  body.addEventListener('invalid', () => { if (mode === 'preview') choose('write'); });
  window.addEventListener('pagehide', cancel, {signal});
  window.addEventListener('pageshow', e => { if (e.persisted) { values = measure(body.value); localize(); load(); } }, {signal});
  const observer = new ResizeObserver(resize);
  signal.addEventListener('abort', () => {
    cancel();
    observer.disconnect();
    active?.controller.abort();
  }, {once:true});
  observer.observe(form);
  resize();
  localize();
}
