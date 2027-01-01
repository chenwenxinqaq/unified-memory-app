import { copyText, message } from '../shared/clipboard.js';

// Electron blocks popups. Review same-origin merge and share targets in
// the current window, and let users inspect external links before copying.
document.addEventListener("click", async event => {
  if (!window.umemDesktop || event.defaultPrevented) return;
  const link = event.target.closest?.('a[target="_blank"][href]');
  if (!link) return;
  event.preventDefault();
  if (link.origin === location.origin) {
    location.assign(link.href);
  } else if (["https:", "http:"].includes(link.protocol) &&
             window.confirm(message('external') + "\n\n" + link.href)) {
    try {
      await copyText(link.href);
    } catch {
      window.alert(message('manual') + "\n\n" + link.href);
    }
  }
});

// Invoker Commands fallback for browsers without native commandForElement support.
if (typeof HTMLButtonElement !== "undefined" && !("commandForElement" in HTMLButtonElement.prototype)) {
  document.addEventListener("click", (event) => {
    const targetEl = event.target instanceof Element ? event.target : null;
    const btn = targetEl ? targetEl.closest("button[commandfor][command]") : null;
    if (!btn) return;
    const dialogId = btn.getAttribute("commandfor");
    const dialog = dialogId ? document.getElementById(dialogId) : null;
    if (!(dialog instanceof HTMLDialogElement)) return;
    const cmd = btn.getAttribute("command");
    if (cmd === "show-modal" && !dialog.open) {
      dialog.showModal();
    } else if (cmd === "close" && dialog.open) {
      dialog.close();
    }
  });
}
