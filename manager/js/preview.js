(() => {
  // Live Markdown preview, char/token counter, and pre-save secret warning in the editor.
  const editorBody = document.getElementById("body");
  const editorPreview = document.getElementById("editor-preview");
  const editorMetrics = document.getElementById("editor-metrics");
  const editorSecretAlert = document.getElementById("editor-secret-alert");
  const editorTabs = Array.from(document.querySelectorAll("[data-editor-tab]"));
  if (editorBody && editorPreview && editorTabs.length) {
    const form = editorBody.closest("form");
    const splitTab = editorTabs.find(tab => tab.dataset.editorTab === "split");
    let editorMode = "write";

    // Match scripts/audit_log.py: Unicode code points, CJK + ceil(other / 4).
    // A UTF-16 length would otherwise count astral symbols twice in the editor.
    const cjk = /[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]/u;
    function updateEditorMetrics(c, t) {
      if (!editorMetrics) return;
      if (typeof c !== "number" || typeof t !== "number") {
        c = t = 0;
        for (const ch of editorBody.value) {
          c++;
          if (cjk.test(ch)) t++;
        }
        t += Math.ceil((c-t)/4);
      }
      editorMetrics.textContent = `${c} 字 · 约 ${t} tokens`;
      editorMetrics.classList.toggle("is-long", c > 6000);
    }

    let pending, timer, composing = false;
    const splitMinWidth = 820;
    function clearPreview() {
      clearTimeout(timer);
      pending?.abort();
      pending = null;
      editorPreview.removeAttribute("aria-busy");
    }
    async function fetchPreview() {
      if (!form || editorMode === "write") return;
      clearPreview();
      const request = pending = new AbortController();
      const data = new URLSearchParams();
      const csrfInput = form.querySelector('input[name="csrf"]');
      if (csrfInput) data.set("csrf", csrfInput.value);
      const libInput = form.querySelector('input[name="library"]');
      if (libInput) data.set("library", libInput.value);
      const mountRevision = form.querySelector('input[name="mount_revision"]');
      if (mountRevision) data.set("mount_revision", mountRevision.value);
      const origTopic = form.querySelector('input[name="orig_topic"]');
      if (origTopic) data.set("orig_topic", origTopic.value);
      const titleInput = form.querySelector('input[name="title"]');
      if (titleInput) data.set("title", titleInput.value);
      const descInput = form.querySelector('input[name="description"]');
      if (descInput) data.set("description", descInput.value);
      data.set("body", editorBody.value);

      editorPreview.setAttribute("aria-busy", "true");
      if (!editorPreview.hasChildNodes()) editorPreview.textContent = "正在渲染预览…";
      try {
        const res = await fetch("/preview_markdown", {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
          body: data.toString(),
          credentials: "same-origin",
          signal: request.signal,
        });
        if (!res.ok) throw new Error("Preview unavailable");
        const payload = await res.json();
        if (request !== pending) return;
        // The same-origin endpoint uses the reader's escaped Markdown renderer.
        editorPreview.innerHTML = payload.html || "";
        if (!editorPreview.textContent.trim()) editorPreview.textContent = "填写正文后可在这里查看预览。";
        updateEditorMetrics(payload.chars, payload.tokens);
        if (editorSecretAlert) {
          editorSecretAlert.textContent = payload.secret_warning || "";
          editorSecretAlert.hidden = !payload.secret_warning;
        }
        if (editorMode === "split") alignPreview();
      } catch {
        if (request === pending) editorPreview.textContent = "预览暂时不可用。原文已保留，可以继续编辑。";
      } finally {
        if (request === pending) {
          pending = null;
          editorPreview.removeAttribute("aria-busy");
        }
      }
    }

    // Never make the writer follow the preview. In particular, selecting text
    // in the right pane must not move the caret or reposition the document.
    function alignPreview() {
      const range = editorBody.scrollHeight - editorBody.clientHeight;
      editorPreview.scrollTop = range > 0 ?
        editorBody.scrollTop / range * (editorPreview.scrollHeight - editorPreview.clientHeight) : 0;
    }

    function setEditorMode(mode, focus = true) {
      clearPreview();
      editorMode = mode;
      form.dataset.editorMode = mode;
      for (const tab of editorTabs) {
        const chosen = tab.dataset.editorTab === editorMode;
        tab.tabIndex = chosen ? 0 : -1;
        tab.setAttribute("aria-selected", String(chosen));
      }
      editorBody.hidden = mode === "preview";
      editorPreview.hidden = mode === "write";
      if (mode !== "write") fetchPreview();
      if (focus && mode !== "preview") editorBody.focus({preventScroll: true});
    }

    function syncWidth() {
      if (!splitTab) return;
      const narrow = form.clientWidth < splitMinWidth;
      if (narrow && editorMode === "split") {
        const restore = document.activeElement === splitTab || editorPreview.contains(document.activeElement);
        setEditorMode("write", restore);
      }
      splitTab.hidden = narrow;
    }

    for (const tab of editorTabs) {
      tab.tabIndex = tab.dataset.editorTab === "write" ? 0 : -1;
      tab.addEventListener("click", () => setEditorMode(tab.dataset.editorTab));
      tab.addEventListener("keydown", event => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const tabs = editorTabs.filter(button => !button.hidden);
        const step = event.key === "ArrowLeft" ? -1 : 1;
        const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length-1 :
          (tabs.indexOf(tab) + step + tabs.length) % tabs.length;
        setEditorMode(tabs[next].dataset.editorTab, false);
        tabs[next].focus();
      });
    }
    function edited(event) {
      if (!["body", "title", "description"].includes(event.target.name)) return;
      if (event.target === editorBody) updateEditorMetrics();
      clearPreview();
      if (editorMode !== "write" && !event.isComposing && !composing)
        timer = setTimeout(fetchPreview, 320);
    }
    form.addEventListener("input", edited);
    form.addEventListener("compositionstart", () => { composing = true; });
    form.addEventListener("compositionend", event => { composing = false; edited(event); });
    editorBody.addEventListener("scroll", () => {
      if (editorMode === "split") alignPreview();
    }, {passive: true});
    editorBody.addEventListener("invalid", () => {
      if (editorMode === "preview") setEditorMode("write");
    });
    window.addEventListener("pagehide", clearPreview);
    window.addEventListener("pageshow", event => {
      if (event.persisted) fetchPreview();
    });
    new ResizeObserver(syncWidth).observe(form);
    syncWidth();
    updateEditorMetrics();
  }
})();
