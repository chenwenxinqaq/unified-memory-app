import * as controls from '../shared/icons.js';
// Shared platform helpers, live relative timestamps, and global keyboard shortcuts.
(() => {
  const isElectronMac = Boolean(
    window.umemDesktop && typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || "")
  );
  if (isElectronMac) {
    document.documentElement.classList.add("electron-mac");
  }

  function currentLibraryKey() {
    // The server knows the active library even on a failed POST without a query.
    if (document.body.dataset.library) return document.body.dataset.library;
    const params = new URLSearchParams(window.location.search);
    return params.get("library") || "primary";
  }

  async function copyText(text) {
    const str = String(text ?? "");
    if (window.umemDesktop && typeof window.umemDesktop.copyText === "function") {
      const ok = await window.umemDesktop.copyText(str);
      if (ok) return;
    }
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(str);
        return;
      } catch {
        // Fall through to execCommand fallback if Clipboard API permission is denied.
      }
    }
    const area = document.createElement("textarea");
    area.value = str;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    if (!copied) {
      throw new Error("clipboard copy failed");
    }
  }

  // The server omits this link for read-only libraries and active editors.
  // Reuse its exact target (including library and filters) for both shortcuts.
  function newMemory() {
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

  // Small locally drawn provider marks used by the clients list and usage dashboard.
  const agentSymbols = {
    codex:'M4 7a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4Z M8 9l3 3-3 3m5 0h3',
    antigravity:'M3 18C9 17 9 5 12 5s3 12 9 13M9 14q3 4 6 0',
    claude:'M12 3v18M3 12h18M4 7l16 10M7 4l10 16M4 17 20 7M7 20 17 4',
    'claude-desktop':'M3 4h18v13H3zM8 21h8m-4-4v4m0-14v7m-3-5 6 3m-6 0 6-3',
    deepseek:'M3 10q9 0 12 4 2-7 7-7l-2 5 2 3h-4C11 24 4 16 3 10ZM8 13h.5',
    cursor:'m12 2 9 5-9 15L3 17V7zM3 7h18m-18 0 9 7v8',
    gemini:'M12 2c0 5 5 10 10 10-5 0-10 5-10 10 0-5-5-10-10-10C7 12 12 7 12 2Z',
    workbuddy:'M2 6l5 13 5-9 5 9 5-13M9 5h6',
  };
  // At tablet widths the navigation, list and reader share the window.
  const docked = matchMedia('(min-width: 600px)');
  window.__umemUi = { controls, docked, currentLibraryKey, copyText, isElectronMac, newMemory, focusSearch, agentSymbols };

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
})();
