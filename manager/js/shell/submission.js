// Native POST redirects own their buttons. Async handlers manage their own pending state.
const pending = new Set();
document.addEventListener('submit', event => {
  const form = event.target;
  if (event.defaultPrevented || form.method !== 'post') return;
  const trigger = event.submitter || form.querySelector('button[type=submit]');
  if (!trigger || trigger.disabled) return;
  requestAnimationFrame(() => {
    if (!event.defaultPrevented && trigger.isConnected && !trigger.disabled) {
      pending.add(trigger);
      trigger.disabled = true;
    }
  });
});
window.addEventListener('pageshow', event => {
  if (!event.persisted) return;
  for (const trigger of pending) trigger.disabled = false;
  pending.clear();
});
