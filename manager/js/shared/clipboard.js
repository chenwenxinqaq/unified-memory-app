import { labels } from './i18n.js';

const t = labels({
  copied:['已复制','Copied'], failed:['复制失败','Copy failed'],
  external:['外部链接，复制地址后可在浏览器中打开。要复制吗？','Copy this external link to open it in a browser?'],
  manual:['复制失败，请手动复制链接。','Copy failed. Copy the link manually.'],
});
export const message = key => t(key)(document.documentElement.lang);

export async function copyText(value) {
  const text = String(value ?? '');
  try {
    if (await window.umemDesktop?.copyText?.(text)) return;
  } catch { /* Fall back to the browser clipboard. */ }
  if (navigator.clipboard && window.isSecureContext) {
    try { return await navigator.clipboard.writeText(text); } catch { /* Try the local fallback. */ }
  }
  const current = document.activeElement;
  const area = document.createElement('textarea');
  area.readOnly = true;
  area.value = text;
  area.className = 'visually-hidden';
  (current?.closest('dialog[open]') || document.body).append(area);
  try {
    area.select();
    if (!document.execCommand('copy')) throw Error('Copy failed');
  } finally {
    area.remove();
    current?.focus({preventScroll:true});
  }
}

// Preserve the original bound text and icons, including a language change during feedback.
const pending = new Map();
let count = 0;
function show(button, entry) {
  if (!entry.result) return;
  // Override the accessible name temporarily without overwriting localized attributes.
  if (!entry.status) {
    entry.status = document.createElement('span');
    entry.status.id = 'copied-'+(++count);
    entry.status.setAttribute('role','status');
    button.replaceChildren(entry.status);
    button.setAttribute('aria-labelledby', entry.status.id);
  }
  entry.status.textContent = message(entry.result);
}
document.addEventListener('umem:languagechange', () => {
  for (const [button, entry] of pending) show(button, entry);
});
document.addEventListener('click', async event => {
  const button = event.target?.closest?.('button[data-copy-target],button[data-copy-code]');
  if (!button || event.defaultPrevented) return;
  const source = button.dataset.copyTarget ? document.getElementById(button.dataset.copyTarget) :
    button.closest('.code-wrap')?.querySelector('pre code');
  if (!source) return;
  const entry = pending.get(button) || {children:[...button.childNodes], name:button.getAttribute('aria-labelledby')};
  if (entry.busy) return;
  clearTimeout(entry.timer);
  entry.busy = true;
  pending.set(button, entry);
  try {
    await copyText(source.value ?? source.textContent);
    entry.result = 'copied';
  } catch { entry.result = 'failed'; }
  entry.busy = false;
  show(button, entry);
  entry.timer = setTimeout(() => {
    pending.delete(button);
    button.replaceChildren(...entry.children);
    if (entry.name == null) button.removeAttribute('aria-labelledby');
    else button.setAttribute('aria-labelledby', entry.name);
  }, 1500);
});
