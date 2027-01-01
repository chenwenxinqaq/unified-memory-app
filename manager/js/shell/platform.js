// Keep the desktop bridge limited to commands used by the native menus.
export const docked = matchMedia('(min-width: 600px)');
window.__umemUi = { newMemory, focusSearch };

const isElectronMac = Boolean(
  window.umemDesktop && typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || "")
);
if (isElectronMac) {
  document.documentElement.classList.add("electron-mac");
}

// The server omits this link for read-only libraries and active editors.
// Reuse its exact target (including library and filters) for both shortcuts.
function newMemory() {
  if (document.querySelector('dialog[open]') || document.body.classList.contains('wb-open')) return false;
  const link = document.querySelector("a[data-new-memory]");
  if (!link) return false;
  link.click();
  return true;
}
// Called by the native Find menu only. Hidden list inputs must not
// swallow the shortcut in reading mode or on standalone tools.
function focusSearch() {
  const modal = document.querySelector("dialog[open]");
  const candidates = (modal || document).querySelectorAll('input[type="search"], .cmdk-input');
  const field = Array.from(candidates).find(input =>
    !input.disabled && !input.closest("[inert]") && input.getClientRects().length);
  if (field) {
    field.focus();
    field.select();
  } else if (!modal) {
    window.__openQuickPalette?.();
  }
}

document.addEventListener("keydown", (event) => {
  if (event.isComposing || event.defaultPrevented || document.body.classList.contains("wb-open")) return;
  if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "s") {
    const form = document.getElementById("memory-editor") || event.target?.closest?.(".edit-form textarea")?.form;
    if (!form || document.querySelector("dialog[open]")) return;
    event.preventDefault();
    const save = document.querySelector('.editor-actions button[form="memory-editor"]');
    if (!event.repeat && !save?.disabled) form.requestSubmit(save || undefined);
    return;
  }
  if (event.key === "Escape") {
    for (const menu of document.querySelectorAll("details.action-menu[open]")) {
      menu.removeAttribute("open");
    }
  }
  if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "k") {
    event.preventDefault();
    window.__toggleQuickPalette?.();
    return;
  }
  if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "n") {
    const tag = (event.target && event.target.tagName) ? event.target.tagName.toLowerCase() : "";
    if (document.querySelector("dialog[open]")) return;
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    event.preventDefault();
    newMemory();
  }
});
