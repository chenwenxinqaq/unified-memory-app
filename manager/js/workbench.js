// The server owns visibility, ranking and write controls. Only swap panes from the same library.
(() => {
  const rail = document.querySelector(".wb-rail");
  if (!rail) return;
  const { body } = document;
  const wide = matchMedia("(min-width:980px)");
  const reader = document.querySelector(".wb-reader");
  const list = document.querySelector(".wb-list");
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
        wide.removeEventListener("change", loadOverview);
        window.removeEventListener("online", loadOverview);
      } catch {
        unavailableStatus();
      } finally {
        loading = false;
      }
    }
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
    active = null;
  }
  async function preview(row, mode) {
    if (!row || !wide.matches || !window.__umemUi.canLeaveReview()) return;
    stopPreview();
    const next = detailRequest = new AbortController();
    const href = row.href;
    active = row;
    markCurrent(row, mode === "arrow");
    reader.setAttribute("aria-busy", "true");
    try {
      const page = await load(href, next.signal);
      if (next.signal.aborted || !wide.matches) return;
      const article = page.querySelector(".wb-document");
      if (!article?.dataset.selected || article.dataset.selected !== identity(href)) throw Error("Missing memory");
      const hadFocus = documentPane().contains(document.activeElement);
      documentPane().replaceWith(article);
      positionBanner();
      window.__umemUi.bindDialogs(article);
      window.__umemUi.bindShare(article);
      reader.scrollTop = 0;
      if (mode !== "initial") {
        const replace = mode === "arrow" && history.state?.arrow;
        history[replace ? "replaceState" : "pushState"]({ arrow: mode === "arrow" }, "", href);
        route = location.search;
        body.classList.replace("wb-browse", "wb-reading");
        document.title = page.title;
        if (mode === "click" || hadFocus) article.querySelector("#detail-title")?.focus({ preventScroll: true });
      }
    } catch (err) {
      if (next.signal.aborted) return;
      if (mode !== "initial") location.assign(href);
      else {
        markCurrent(null);
        reader.querySelector(".wb-placeholder").textContent = "预览暂不可用，请点选记忆重试。";
      }
    } finally {
      if (detailRequest === next) {
        reader.removeAttribute("aria-busy");
        active = null;
      }
    }
  }

  function showFirst() {
    if (!wide.matches) return;
    if (body.classList.contains("wb-reading")) {
      markCurrent(links().find(row => identity(row.href) === documentPane().dataset.selected), true);
    } else {
      let position;
      if (new URLSearchParams(location.search).has("notice")) {
        try {
          position = JSON.parse(sessionStorage.getItem("umem-review-position"));
          sessionStorage.removeItem("umem-review-position");
          if (position?.library !== body.dataset.library) position = null;
        } catch {}
      }
      const rows = links();
      const first = rows[Math.min(position?.index || 0, rows.length - 1)];
      if (position && first) {
        list.querySelector(".memory-column-results").scrollTop = position.scroll;
        first.focus({preventScroll: true});
        first.scrollIntoView({block: "nearest"});
      }
      if (first && first.closest(".memory-column-results") && !list.querySelector(".memory-remote")) {
        preview(first, "initial");
      }
    }
  }
  async function populate() {
    if (list.querySelector(".memory-column")) return showFirst();
    if (!wide.matches && !rail.getClientRects().length) return;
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
  matchMedia("(min-width:720px)").addEventListener("change", event => {
    if (event.matches && !wide.matches && !list.childElementCount) populate();
  });
  wide.addEventListener("change", () => {
    positionBanner();
    if (wide.matches) populate();
    else stopPreview();
  });
  window.addEventListener("popstate", () => {
    if (route !== location.search) {
      if (window.__umemUi.canLeaveReview()) location.reload();
      else history.pushState(null, "", location.pathname + route);
    }
  });
  function toggleRail(open) {
    body.classList.toggle("wb-open", open);
    const menu = list.querySelector(".wb-menu");
    menu?.setAttribute("aria-expanded", String(open));
    if (open) rail.querySelector(".library-switch summary, .wb-view")?.focus();
    else menu?.focus();
  }
  document.addEventListener("click", event => {
    const target = event.target.closest("a,button");
    if (!target || event.defaultPrevented) return;
    if (target.matches(".wb-menu, .wb-scrim")) return toggleRail(target.matches(".wb-menu"));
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
    if (!wide.matches || !target.matches(".memory-column-results :is(.entry-link,.wb-task), .wb-body .link-pill") ||
        event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const row = target.matches(".entry-link,.wb-task") ? target : links().find(link => link.href === target.href);
    if (!row) return;
    event.preventDefault();
    cancelSearch();
    row.scrollIntoView({block: "nearest"});
    preview(row, "click");
  });
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || document.querySelector("dialog[open]")) return;
    if (event.key === "Escape" && body.classList.contains("wb-open")) return toggleRail(false);
    if (!wide.matches || !["ArrowUp", "ArrowDown"].includes(event.key) || event.altKey ||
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
    if (!window.__umemUi.canLeaveReview()) {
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
        const group = e.closest("nav")?.getAttribute("aria-label") || "";
        const label = e.getAttribute("aria-label") || e.firstChild?.textContent.trim();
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
      reader.querySelector(".wb-placeholder").replaceWith(page.querySelector(".wb-placeholder"));
      reader.scrollTop = 0;
      list.dataset.listUrl = nextList.dataset.listUrl;
      body.classList.replace("wb-reading", "wb-browse");
      positionBanner();
      document.title = page.title;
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
