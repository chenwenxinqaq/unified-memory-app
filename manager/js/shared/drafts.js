import { serverMessage } from './messages.js';
import { labels } from './i18n.js';

const t = labels({
  discard:['本页还有其他未保存的修改。仅提交当前表单并放弃其他修改吗？',
    'Other forms have unsaved changes. Submit this form and discard those edits?'],
  saving:['正在保存…','Saving…'],
  uncertain:['未能确认保存结果，草稿仍在本页。请先核对记忆库，避免重复写入。',
    'Could not confirm the save. Your draft is still here. Check the library before submitting again.'],
});

// Snapshot defaults from detached copies. Restored values and even input made
// before the controller started are edits. Nothing is persisted in the browser.
export function guardDrafts(root, {ui, signal}, selector = 'form.edit-form[method=post]') {
  const forms = Array.from(root.querySelectorAll(selector)).filter(f => !f.closest('.review-card'));
  if (!forms.length) return;
  const snapshot = form => JSON.stringify([...new FormData(form)]);
  const initial = new Map(forms.map(form => {
    const defaults = form.cloneNode(true);
    defaults.reset();
    return [form, snapshot(defaults)];
  }));
  const changed = form => form.dataset.retry === '1' || snapshot(form) !== initial.get(form);
  const feedback = document.getElementById('feedback') || ui.h('p', {id:'feedback', tabindex:-1, hidden:true});
  const placeFeedback = form => (form.closest('[data-feedback-anchor]') || form).before(feedback);
  if (!feedback.isConnected) placeFeedback(forms[0]);
  const app = window.__umemUi;
  const previous = app.hasDraft;
  let pending = false, submitted = false, save, label, status;
  const dirty = () => !submitted && (pending || forms.some(changed));
  const hasDraft = app.hasDraft = () => dirty() || !!previous?.();
  signal?.addEventListener('abort', () => {
    if (app.hasDraft === hasDraft) app.hasDraft = previous;
  }, {once:true});
  window.addEventListener('beforeunload', e => {
    if (!dirty()) return;
    e.preventDefault();
    e.returnValue = true;
  }, {signal});

  function setPending(value) {
    pending = value;
    for (const form of forms) form.inert = value;
    if (!save) return;
    save.disabled = value;
    if (value) {
      label = Array.from(save.childNodes);
      save.textContent = ui.text(t('saving'));
    } else if (label) {
      save.replaceChildren(...label);
      label = null;
    }
  }

  // Keep the exact draft in place until a positive receipt. No automatic retry.
  async function submit(e) {
    if (e.defaultPrevented) return;
    e.preventDefault();
    if (pending || submitted) return;
    const form = e.currentTarget;
    if (forms.some(other => other !== form && changed(other)) && !confirm(ui.text(t('discard')))) return;
    save = e.submitter || Array.from(form.elements).find(el => el.type === 'submit');
    const body = new URLSearchParams(new FormData(form));
    if (form.id !== 'memory-editor') placeFeedback(form);
    setPending(true);
    feedback.hidden = true;
    status = t('uncertain');
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 30000);
    try {
      const response = await fetch(form.action, {
        method:'POST', body, headers:{Accept:'application/json'}, redirect:'error', signal:request.signal,
      });
      const json = response.headers.get('Content-Type')?.includes('application/json');
      const receipt = json ? await response.json() : {error:await response.text()};
      if (signal?.aborted) return;
      if (response.ok && typeof receipt.location === 'string' && receipt.location.startsWith('/?')) {
        submitted = true;
        location.assign(receipt.location);
        return;
      }
      if (typeof receipt.error === 'string' && receipt.error) status = serverMessage(receipt.error);
    } catch {
      submitted = false;
    } finally {
      clearTimeout(timeout);
      if (!submitted) setPending(false);
    }
    if (signal?.aborted) return;
    feedback.setAttribute('translate', 'no');
    feedback.setAttribute('role', 'alert');
    feedback.className = 'message error';
    feedback.textContent = ui.text(status);
    feedback.hidden = false;
    feedback.focus();
    feedback.scrollIntoView({block:'center'});
  }
  document.addEventListener('umem:languagechange', () => {
    if (pending && save) save.textContent = ui.text(t('saving'));
    if (status && !feedback.hidden) feedback.textContent = ui.text(status);
  }, {signal});
  for (const form of forms) {
    form.addEventListener('submit', submit, {signal});
    form.addEventListener('invalid', e => {
      const advanced = e.target.closest('details');
      if (advanced) advanced.open = true;
    }, {capture:true, signal});
  }
  window.addEventListener('pageshow', e => {
    submitted = false;
    if (e.persisted) setPending(false);
  }, {signal});
}
