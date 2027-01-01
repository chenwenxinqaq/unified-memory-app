// Quick command palette (Cmd/Ctrl+K) across all mounted libraries and actions.
(() => {
  const { currentLibraryKey } = window.__umemUi;

  let paletteDialog = null;
  let paletteInput = null;
  let paletteList = null;
  let paletteEmpty = null;
  let paletteItems = [];
  let paletteIndex = 0;
  let paletteSeq = 0;
  let paletteTimer = 0;

  function clearPalette(message = "正在搜索…") {
    window.clearTimeout(paletteTimer);
    ++paletteSeq;
    paletteInput.removeAttribute("aria-activedescendant");
    paletteList.replaceChildren();
    paletteItems = [];
    paletteIndex = 0;
    paletteEmpty.textContent = message;
    paletteEmpty.hidden = false;
  }

  function ensurePalette() {
    if (paletteDialog) return paletteDialog;
    const dialog = document.createElement("dialog");
    dialog.className = "cmdk-dialog";
    dialog.setAttribute("aria-label", "快速跳转与搜索");

    const head = document.createElement("div");
    head.className = "cmdk-head";
    const input = document.createElement("input");
    input.type = "search";
    input.className = "cmdk-input";
    input.placeholder = "搜索所有记忆库、标题、关键词，或输入操作名称…";
    input.setAttribute("aria-label", "快速搜索");
    const escHint = document.createElement("kbd");
    escHint.className = "cmdk-kbd";
    escHint.textContent = "ESC";
    const close = document.createElement("button");
    close.type = "button";
    close.className = "cmdk-close";
    close.setAttribute("aria-label","Esc 关闭搜索");
    close.append(escHint);
    close.onclick = closePalette;
    head.append(input, close);
    input.setAttribute("role","combobox");
    input.setAttribute("aria-autocomplete","list");
    input.setAttribute("aria-expanded","true");
    input.setAttribute("aria-controls","quick-results");

    const list = document.createElement("div");
    list.className = "cmdk-list";
    list.id="quick-results";
    list.setAttribute("aria-label","搜索结果");
    list.setAttribute("role", "listbox");

    const empty = document.createElement("p");
    empty.className = "cmdk-empty";
    empty.hidden = true;
    empty.textContent = "没有匹配的记忆或操作。";

    const foot = document.createElement("div");
    foot.className = "cmdk-foot";
    foot.textContent = "↑↓ 选择 · Enter 打开 · Esc 关闭";

    dialog.append(head, list, empty, foot);
    document.body.appendChild(dialog);

    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) closePalette();
    });
    input.addEventListener("input", () => {
      // Invalidate the previous items before debounce so Enter can't open a stale hit.
      clearPalette();
      paletteTimer = window.setTimeout(() => fetchPalette(input.value), 120);
    });
    input.addEventListener("keydown", (event) => {
      if (event.isComposing) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        movePalette(1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        movePalette(-1);
      } else if (event.key === "Enter") {
        const active = paletteItems[paletteIndex];
        if (active && active.href) {
          event.preventDefault();
          closePalette();
          window.location.href = active.href;
        }
      } else if (event.key === "Escape") {
        event.preventDefault();
        closePalette();
      }
    });

    paletteDialog = dialog;
    paletteInput = input;
    paletteList = list;
    paletteEmpty = empty;
    return dialog;
  }

  function setPaletteActive(index) {
    const rows = paletteList ? paletteList.querySelectorAll(".cmdk-item") : [];
    if (!rows.length) {
      paletteIndex = 0;
      return;
    }
    paletteIndex = ((index % rows.length) + rows.length) % rows.length;
    rows.forEach((row, idx) => {
      const active = idx === paletteIndex;
      row.classList.toggle("is-active", active);
      row.setAttribute("aria-selected", active ? "true" : "false");
      if (active) paletteInput.setAttribute("aria-activedescendant",row.id);
      if (active) row.scrollIntoView({ block: "nearest" });
    });
  }

  function movePalette(delta) {
    setPaletteActive(paletteIndex + delta);
  }

  function renderPalette(data) {
    paletteList.textContent = "";
    paletteItems = [];

    const appendSection = (label, entries, kind) => {
      if (!entries || !entries.length) return;
      const heading = document.createElement("div");
      heading.className = "cmdk-group";
      heading.textContent = label;
      paletteList.appendChild(heading);

      for (const entry of entries) {
        const idx = paletteItems.length;
        paletteItems.push(entry);
        const link = document.createElement("a");
        link.className = "cmdk-item";
        link.id = "quick-result-"+idx;
        link.tabIndex = -1;
        link.dataset.kind = kind;
        link.href = entry.href;
        link.setAttribute("role", "option");

        const main = document.createElement("div");
        main.className = "cmdk-item-main";

        const top = document.createElement("div");
        top.className = "cmdk-item-title";
        if (kind === "item" && entry.layer) {
          const badge = document.createElement("span");
          badge.className = `cmdk-layer layer-${entry.layer}`;
          badge.textContent = entry.layer;
          top.appendChild(badge);
        }
        const titleText = document.createElement("span");
        titleText.textContent = entry.title || entry.ref || "";
        top.appendChild(titleText);
        if (kind === "item" && entry.expired) {
          const exp = document.createElement("span");
          exp.className = "cmdk-expired";
          exp.textContent = "已过期";
          top.appendChild(exp);
        }
        if (kind === "item" && entry.fuzzy) {
          const hint = document.createElement("span");
          hint.className = "meta-chip";
          hint.textContent = "可能相关";
          top.appendChild(hint);
        }
        main.appendChild(top);

        const sub = entry.description || entry.subtitle || "";
        if (sub) {
          const desc = document.createElement("div");
          desc.className = "cmdk-item-sub";
          desc.textContent = sub;
          main.appendChild(desc);
        }
        link.appendChild(main);

        if (kind === "item" && entry.library) {
          const meta = document.createElement("span");
          meta.className = "cmdk-item-meta";
          meta.textContent = entry.library;
          link.appendChild(meta);
        } else if (kind === "action" && entry.shortcut) {
          const kbd = document.createElement("kbd");
          kbd.className = "cmdk-kbd";
          kbd.textContent = entry.shortcut;
          link.appendChild(kbd);
        }

        link.addEventListener("mouseenter", () => setPaletteActive(idx));
        paletteList.appendChild(link);
      }
    };

    if (data.query) {
      appendSection("记忆条目", data.items, "item");
      appendSection("快捷操作", data.actions, "action");
    } else {
      appendSection("最近更新", data.items, "item");
      appendSection("快捷操作", data.actions, "action");
    }

    paletteEmpty.textContent = "没有匹配的记忆或操作。";
    paletteEmpty.hidden = paletteItems.length > 0;
    setPaletteActive(0);
  }

  async function fetchPalette(q) {
    const seq = ++paletteSeq;
    try {
      const english = document.documentElement.lang === "en";
      const url = `/quick_search?library=${encodeURIComponent(currentLibraryKey())}&q=${encodeURIComponent(q || "")}${english ? "&all_actions=1" : ""}`;
      const response = await fetch(url, { cache: "no-store" });
      if (seq !== paletteSeq) return;
      if (!response.ok) {
        clearPalette(response.status === 404 ? "记忆库已变化，请刷新后重新选择。" : "搜索失败，请重试。");
        return;
      }
      const data = await response.json();
      if (seq !== paletteSeq) return;
      if (english && data.query) {
        const term = data.query.toLowerCase();
        data.actions = data.actions.filter(action =>
          [action.title, action.subtitle].some(text => window.__umemUi.translate(text).toLowerCase().includes(term)));
      }
      renderPalette(data);
    } catch {
      if (seq === paletteSeq) clearPalette("搜索失败，请重试。");
    }
  }

  function openPalette() {
    if(document.querySelector("dialog[open]:not(.cmdk-dialog)")||document.body.classList.contains("wb-open"))return;
    const dialog = ensurePalette();
    if (!dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    }
    paletteInput.value = "";
    clearPalette();
    paletteInput.focus();
    fetchPalette("");
  }

  function closePalette() {
    if (!paletteDialog) return;
    clearPalette();
    if (typeof paletteDialog.close === "function" && paletteDialog.open) {
      paletteDialog.close();
    } else {
      paletteDialog.removeAttribute("open");
    }
  }

  window.__openQuickPalette = openPalette;

  document.addEventListener("click", event => {
    if (event.target.closest("[data-cmdk-trigger]")) openPalette();
  });

  window.__toggleQuickPalette = () => {
    if (paletteDialog && paletteDialog.open) closePalette();
    else openPalette();
  };
})();
