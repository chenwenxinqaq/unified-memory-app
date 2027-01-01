// The server owns visibility, ranking and write controls. Only swap panes from the same library.
(() => {
  const rail = document.querySelector(".wb-rail");
  if (!rail) return;
  const { body } = document;
  const wide = window.__umemUi.docked;
  const reader = document.querySelector(".wb-reader");
  const list = document.querySelector(".wb-list");
  // Small screens expose the list and the reader as separate views.
  function syncLandmark() {
    if (!list) return;
    if (!wide.matches && body.classList.contains('wb-browse')) list.setAttribute('role', 'main');
    else list.removeAttribute('role');
  }
  syncLandmark();
  wide.addEventListener('change', syncLandmark);
  const links = () => [...list.querySelectorAll(".memory-column-results :is(.entry-link,.wb-task)")];
  const selected = () => list.querySelector(".memory-column-results [aria-current]");
  const identity = href => {
    const params = new URL(href, location.href).searchParams;
    const key = ["topic", "entry", "proposal", "upkeep", "sync_issue"].find(k => params.has(k));
    return key ? key + ":" + params.get(key) : "";
  };
  async function load(url, signal) {
    const response = await fetch(url, { signal, cache: "no-store", redirect: "error" });
    if (!response.ok) throw Error("Memory view unavailable");
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (!page.body.matches(".workbench") || page.body.dataset.library !== body.dataset.library) {
      throw Error("Library changed");
    }
    return page;
  }

  function updateStatus(page) {
    for (const target of rail.querySelectorAll("[data-count]")) {
      const count = page.querySelector('[data-count="' + target.dataset.count + '"]');
      if (count) {
        target.textContent = count.textContent;
        target.closest("a").title = count.closest("a").title;
      }
    }
    for (const selector of [".wb-status", ".wb-device"]) {
      rail.querySelector(selector).replaceWith(page.querySelector(selector));
    }
  }

  function unavailableStatus() {
    const device = rail.querySelector(".wb-device");
    if (!device) return;
    device.removeAttribute("aria-busy");
    device.replaceChildren(device.querySelector("span"), " · 活跃统计未加载");
  }

  if (!list) {
    // Web editors can start with a hidden rail. Load once when it actually appears.
    let loading = false;
    async function loadOverview() {
      if (loading || !rail.dataset.summaryUrl || !rail.getClientRects().length) return;
      loading = true;
      try {
        updateStatus(await load(rail.dataset.summaryUrl));
        rail.removeEventListener("railshown", loadOverview);
        wide.removeEventListener("change", loadOverview);
        window.removeEventListener("online", loadOverview);
      } catch {
        unavailableStatus();
      } finally {
        loading = false;
      }
    }
    rail.addEventListener("railshown", loadOverview);
    wide.addEventListener("change", loadOverview);
    window.addEventListener("online", loadOverview);
    loadOverview();
    return;
  }

  // Keep the live Electron notice (and its handlers) across partial page swaps.
  // The active toolbar stays at the window edge, even in list-only mode.
  const banner = document.getElementById("app-update-banner");
  function positionBanner() {
    if (!window.umemDesktop || !banner) return;
    if (!wide.matches && body.classList.contains("wb-browse")) {
      list.querySelector(".wb-list-head")?.after(banner);
    } else if (documentPane().dataset.selected) {
      documentPane().querySelector(".wb-reader-head").after(banner);
    } else {
      reader.prepend(banner);
    }
  }

  let detailRequest, searchRequest, typing, active = null;
  const position = window.__umemUi.readingPosition;
  let listTitle = document.title;
  // Keep the list in the document on narrow displays, but never reuse another
  // library's results, a read-only remote view, or an approval with a draft.
  function listMatches(href) {
    return position.listAddress(href) === position.listAddress(list.dataset.listUrl) &&
      !list.querySelector(".memory-remote");
  }
  function reading(open) {
    body.classList.toggle("wb-reading", open);
    body.classList.toggle("wb-browse", !open);
    const skip = document.querySelector(".skip");
    if (skip) skip.setAttribute("href", open ? "#detail-title" : "#filter-q");
    syncLandmark();
    positionBanner();
  }
  let route = location.search;
  const documentPane = () => reader.querySelector(".wb-document");
  function markCurrent(row, scroll) {
    selected()?.removeAttribute("aria-current");
    if (!row) return;
    row.setAttribute("aria-current", "page");
    if (scroll) row.scrollIntoView({ block: "nearest" });
  }
  function stopPreview() {
    detailRequest?.abort();
    reader.removeAttribute("aria-busy");
    active?.removeAttribute("aria-busy");
    active = null;
  }
  async function preview(row, mode, saved) {
    const compact = !wide.matches;
    if (!row || window.__umemUi.canLeaveReview?.() === false) return;
    if (compact && mode !== "click" && mode !== "history") return;
    if (mode === "arrow" && !active) position.save();
    position.reset();
    stopPreview();
    const next = detailRequest = new AbortController();
    const href = row.href;
    active = row;
    if (compact) row.setAttribute("aria-busy", "true");
    markCurrent(row, mode === "arrow");
    reader.setAttribute("aria-busy", "true");
    try {
      const page = await load(href, next.signal);
      if (next.signal.aborted) return;
      const article = page.querySelector(".wb-document");
      if (!article?.dataset.selected || article.dataset.selected !== identity(href)) throw Error("Missing memory");
      const hadFocus = documentPane().contains(document.activeElement);
      documentPane().replaceWith(article);
      window.__umemUi.bindDialogs(article);
      document.dispatchEvent(new CustomEvent("umem:document", {detail:article}));
      reader.scrollTop = 0;
      if (mode === "history") {
        const explicit = Boolean(identity(location.href));
        reading(explicit);
        window.__umemUi.setTitle(explicit ? page.title : listTitle);
        if (hadFocus || compact) article.querySelector("#detail-title")?.focus({preventScroll:true});
      } else if (mode !== "initial") {
        const replace = mode === "arrow" && history.state?.arrow;
        const fromList = !identity(location.href) && listMatches(href);
        history[replace ? "replaceState" : "pushState"]({ arrow: mode === "arrow", fromList }, "", href);
        route = location.search;
        reading(true);
        window.__umemUi.setTitle(page.title);
        if (mode === "click" || hadFocus) article.querySelector("#detail-title")?.focus({ preventScroll: true });
      }
      if (mode === "initial") positionBanner();
      position.restore(saved);
    } catch (err) {
      if (next.signal.aborted) return;
      if (mode === "history") location.reload();
      else if (mode !== "initial") location.assign(href);
      else {
        markCurrent(null);
        reader.querySelector(".wb-placeholder").textContent = "预览暂不可用，请点选记忆重试。";
      }
    } finally {
      if (detailRequest === next) {
        reader.removeAttribute("aria-busy");
        row.removeAttribute("aria-busy");
        active = null;
      }
    }
  }

  function showFirst() {
    const saved = history.state?.readingSpot;
    if (!wide.matches) {
      position.restore(saved);
      return;
    }
    if (body.classList.contains("wb-reading")) {
      markCurrent(links().find(row => identity(row.href) === documentPane().dataset.selected), !saved);
      position.restore(saved);
    } else {
      let returnSpot;
      if (new URLSearchParams(location.search).has("notice")) {
        try {
          returnSpot = JSON.parse(sessionStorage.getItem("umem-review-position"));
          sessionStorage.removeItem("umem-review-position");
          if (returnSpot?.library !== body.dataset.library) returnSpot = null;
        } catch {}
      }
      const rows = links();
      const offset = saved?.index >= 0 ? saved.index : (returnSpot?.index || 0);
      const first = rows[Math.min(offset, rows.length - 1)];
      if (returnSpot && first) {
        list.querySelector(".memory-column-results").scrollTop = returnSpot.scroll;
        first.focus({preventScroll: true});
        first.scrollIntoView({block: "nearest"});
      }
      if (first && first.closest(".memory-column-results") && !list.querySelector(".memory-remote")) {
        preview(first, "initial", saved);
      }
    }
  }
  async function populate() {
    if (list.querySelector(".memory-column")) return showFirst();
    if (!wide.matches && !rail.getClientRects().length) {
      position.restore(history.state?.readingSpot);
      return;
    }
    const request = searchRequest = new AbortController();
    try {
      const page = await load(list.dataset.listUrl, request.signal);
      if (request.signal.aborted) return;
      list.replaceChildren(...page.querySelector(".wb-list").childNodes);
      updateStatus(page);
      showFirst();
    } catch {
      if (!request.signal.aborted) {
        unavailableStatus();
        const back = reader.querySelector(".reading-back").cloneNode(true);
        back.className = "btn btn-secondary";
        list.replaceChildren(back);
      }
    }
  }
  rail.addEventListener("railshown", () => {
    if (!wide.matches && !list.childElementCount) populate();
  });
  wide.addEventListener("change", () => {
    positionBanner();
    if (wide.matches) populate();
    else stopPreview();
  });
  window.addEventListener("popstate", (event) => {
    if (route === location.search) return;
    if (window.__umemUi.canLeaveReview?.() === false) {
      history.pushState(null, "", location.pathname + route);
      return;
    }
    cancelSearch();
    stopPreview();
    position.reset();
    if (listMatches(location.href) && list.querySelector(".memory-column")) {
      const rows = links();
      const target = identity(location.href);
      const saved = event.state?.readingSpot;
      if (!wide.matches && !target) {
        route = location.search;
        const from = selected();
        markCurrent(null);
        reading(false);
        window.__umemUi.setTitle(listTitle);
        from?.focus({preventScroll: true});
        position.restore(saved, {onlyList: true});
        return;
      }
      const row = target ? rows.find(link => identity(link.href) === target) : rows[saved?.index] || rows[0];
      if (row) {
        route = location.search;
        preview(row, "history", saved || {left: 0, top: 0});
        return;
      }
    }
    location.reload();
  });
  document.addEventListener("click", event => {
    const target = event.target.closest("a,button");
    if (!target || event.defaultPrevented) return;
    if (target.matches(".memory-column-controls a:not(.search-clear), .wb-list [data-new-memory]")) {
      // A click can beat the search debounce. Carry the current input into the
      // server-generated action without changing any of its other filters.
      const url = new URL(target.href);
      const value = list.querySelector("#filter-q").value.trim();
      if (value) url.searchParams.set("q", value);
      else url.searchParams.delete("q");
      target.href = url;
      if (!event.metaKey && !event.ctrlKey && !event.shiftKey) cancelSearch();
      return;
    }
    if (!target.matches(".memory-column-results :is(.entry-link,.wb-task), .wb-body .link-pill") ||
        event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const row = target.matches(".entry-link,.wb-task") ? target : links().find(link => link.href === target.href);
    if (!row) return;
    if (!wide.matches && (!target.matches(".entry-link") || !listMatches(target.href))) return;
    event.preventDefault();
    cancelSearch();
    row.scrollIntoView({block: "nearest"});
    preview(row, "click");
  });
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || document.querySelector("dialog[open]")) return;
    if (body.classList.contains("reader-wide") || body.classList.contains("wb-open") || !wide.matches || !["ArrowUp", "ArrowDown"].includes(event.key) || event.altKey ||
        event.metaKey || event.ctrlKey || event.shiftKey || !event.target.closest ||
        event.target.closest("textarea,select,input,button,summary,details,form,[contenteditable=true]")) return;
    const rows = links();
    if (!rows.length) return;
    event.preventDefault();
    const index = rows.indexOf(active || selected());
    const row = rows[Math.max(0, Math.min(rows.length - 1, index + (event.key === "ArrowUp" ? -1 : 1)))];
    if (row !== (active || selected())) {
      if (event.target.closest(".entry-link,.wb-task")) row.focus({ preventScroll: true });
      preview(row, "arrow");
    }
  });

  // Keep the live input and IME composition intact across server-ranked searches.
  async function search(input) {
    if (window.__umemUi.canLeaveReview?.() === false) {
      input.value = new URL(list.dataset.listUrl, location.href).searchParams.get("q") || "";
      return;
    }
    stopPreview();
    const request = searchRequest = new AbortController();
    const url = new URL(input.form.action);
    url.search = new URLSearchParams(new FormData(input.form));
    if (!input.value.trim()) url.searchParams.delete("q");
    list.setAttribute("aria-busy", "true");
    try {
      const page = await load(url, request.signal);
      if (request.signal.aborted) return;
      const nextList = page.querySelector(".wb-list");
      const caret = [input.selectionStart, input.selectionEnd];
      const focus = document.activeElement;
      const selector = ".memory-column-controls :is(summary,a,button)";
      // Keep a menu open if the user tabbed into it while the request was pending.
      for (const menu of list.querySelectorAll(".library-tools details[open]")) {
        const next = nextList.querySelector(menu.matches(".order-pop") ? ".order-pop" : ".library-pop:not(.order-pop)");
        if (next) next.open = true;
      }
      const key = e => {
        if (e.matches("summary")) return e.closest(".order-pop") ? "order" : "filter";
        // Localized labels can differ from the incoming server markup.
        const { sourceAttribute, sourceLabel } = window.__umemUi;
        const group = sourceAttribute(e.closest("nav"), "aria-label") || "";
        const label = sourceAttribute(e, "aria-label") || sourceLabel(e).trim();
        return [group, e.tagName, label].join("/");
      };
      const successor = focus.matches(selector) && list.contains(focus) ?
        [...nextList.querySelectorAll(selector)].find(e => key(e) === key(focus)) : null;
      updateStatus(page);
      nextList.querySelector("#filter-q").replaceWith(input);
      list.replaceChildren(...nextList.childNodes);
      if (focus === input) {
        input.focus({ preventScroll: true });
        input.setSelectionRange(...caret);
      } else if (successor) successor.focus({ preventScroll: true });
      stopPreview();
      documentPane().replaceWith(page.querySelector(".wb-document"));
      document.dispatchEvent(new CustomEvent("umem:document", {detail:documentPane()}));
      reader.querySelector(".wb-placeholder").replaceWith(page.querySelector(".wb-placeholder"));
      reader.scrollTop = 0;
      list.dataset.listUrl = nextList.dataset.listUrl;
      reading(false);
      listTitle = page.title;
      window.__umemUi.setTitle(page.title);
      position.reset();
      history.replaceState(null, "", url);
      route = location.search;
      showFirst();
    } catch {
      if (!request.signal.aborted) input.form?.requestSubmit();
    } finally {
      if (searchRequest === request) list.removeAttribute("aria-busy");
    }
  }
  function cancelSearch() {
    clearTimeout(typing);
    searchRequest?.abort();
    list.removeAttribute("aria-busy");
  }
  // Some IMEs issue their last input before compositionend, with isComposing still true.
  function scheduleSearch(event) {
    if (event.target.id !== "filter-q") return;
    cancelSearch();
    if (!event.isComposing && event.type !== "compositionstart") {
      typing = setTimeout(() => search(event.target), 230);
    }
  }
  for (const type of ["input", "compositionstart", "compositionend"]) {
    list.addEventListener(type, scheduleSearch);
  }
  window.addEventListener("umem-review-edit", () => {
    cancelSearch();
    stopPreview();
  });
  list.addEventListener("submit", cancelSearch);
  positionBanner();
  populate();
  // Typing can begin while the deferred script is still downloading.
  const initialQuery = list.querySelector("#filter-q");
  if (initialQuery && initialQuery.value !== initialQuery.defaultValue) {
    typing = setTimeout(() => search(initialQuery), 230);
  }
})();
