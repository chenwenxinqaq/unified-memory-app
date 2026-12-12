// Markdown editor live preview, metrics, secret alert, and file import picker.
(() => {
  for (const input of document.querySelectorAll("[data-import-file]")) {
    input.closest("[data-import-file-picker]").hidden = false;
    const form = input.form;
    const status = form.querySelector("[data-import-file-status]");
    const title = form.elements.namedItem("title");
    const body = form.elements.namedItem("body");
    const button = form.querySelector('button[type="submit"]');
    input.addEventListener("change", async () => {
      const [file] = input.files;
      if (!file) {
        button.disabled = false;
        return;
      }
      button.disabled = true;
      try {
        if (!/\.(md|mdc|txt)$/i.test(file.name) || file.size > body.maxLength * 4) {
          throw new Error("请选择大小合适的 Markdown 或纯文本文件。");
        }
        const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
        if (file !== input.files[0]) return;
        if (text.length > body.maxLength || !text.trim() || text.includes("\0")) {
          throw new Error("文件为空、过长或包含无法导入的字符。");
        }
        const hasHeadingOrTitle = /^(?:---\r?\n[\s\S]*?\r?\n---\r?\n\s*)?#{1,6}\s+\S/.test(text)
          || /^---\r?\n[\s\S]*?^title\s*:\s*\S/m.test(text);
        if (!title.value.trim() && !hasHeadingOrTitle) {
          title.value = file.name.replace(/\.[^.]+$/, "").slice(0, title.maxLength);
        }
        body.value = text;
        status.textContent = "已载入文件，可以核对后加入待确认。";
      } catch (error) {
        if (file === input.files[0]) {
          status.textContent = error instanceof TypeError ? "文件须为 UTF-8 文本。" : error.message;
        }
      } finally {
        if (file === input.files[0]) button.disabled = false;
      }
    });
  }

  const editor = document.getElementById("memory-editor");
  if (editor) {
    // The native form remains usable without JS. Move the actual submit button
    // into the desktop toolbar, keeping its form association and validation.
    const toolbar = document.querySelector(".desk-top");
    const actions = editor.querySelector(".editor-actions");
    if (toolbar && actions) toolbar.append(actions);

    // Compact the server-rendered choices without changing any allowed values.
    for (const group of editor.querySelectorAll(".editor-options .choice-fieldset")) {
      const radios = Array.from(group.querySelectorAll('input[type="radio"]'));
      if (!radios.length || !radios.some(radio => radio.checked)) continue;
      const label = document.createElement("label");
      label.className = "field";
      label.textContent = group.querySelector("legend").textContent;
      const select = document.createElement("select");
      select.name = radios[0].name;
      select.required = true;
      if (select.name === "memory_scope") select.setAttribute("aria-describedby", "memory_scope-hint");
      for (const radio of radios) {
        const text = radio.labels[0].textContent.trim().replace(/^L[0-4]\s+/, "");
        select.add(new Option(text, radio.value, radio.defaultChecked, radio.checked));
      }
      label.append(select);
      group.replaceWith(label);
    }
    const scope = editor.elements.namedItem("scope");
    const updateDestination = () => {
      editor.querySelector("[data-editor-destination]").textContent =
        scope?.value === "user" ? "· 个人手记" : "· 知识库";
    };
    editor.addEventListener("change", updateDestination);
    updateDestination();
    window.addEventListener("pageshow", event => {
      updateDestination();
      if (!event.persisted && document.activeElement?.id === "detail-title") {
        editor.querySelector("[autofocus]")?.focus({ preventScroll: true });
      }
    });
  }

  // Import and L0 review pages can have more than one editable draft.
  const forms = [...document.querySelectorAll("form.edit-form[method=post]")].filter(form => !form.closest(".review-card"));
  if (forms.length) {
    // Compare on departure rather than serializing large bodies on every keystroke.
    // A validation failure redisplays an unsaved draft even before further typing.
    const snapshot = form => JSON.stringify([...new FormData(form)]);
    const initial = new Map(forms.map(form => {
      // Typing or browser form restoration can precede this deferred script.
      // Read server defaults from a detached copy without disturbing the live draft.
      const defaults = form.cloneNode(true);
      defaults.reset();
      return [form, snapshot(defaults)];
    }));
    const changed = form => form.dataset.retry === "1" || snapshot(form) !== initial.get(form);
    const feedback = document.getElementById("feedback") || document.createElement("p");
    if (!feedback.isConnected) {
      feedback.id = "feedback";
      feedback.tabIndex = -1;
      feedback.hidden = true;
      forms[0].before(feedback);
    }
    let submitted = false;
    let pending = false;
    const hasDraft = () => !submitted && (pending || forms.some(changed));
    window.__umemUi.hasDraft = hasDraft;
    window.addEventListener("beforeunload", event => {
      if (!hasDraft()) return;
      event.preventDefault();
      event.returnValue = true;
    });

    let save, normalLabel;
    function setPending(value) {
      pending = value;
      for (const form of forms) form.inert = value;
      if (save) {
        save.disabled = value;
        save.textContent = value ? "正在保存…" : normalLabel;
      }
    }

    // Keep the draft in the current document until the server acknowledges this
    // exact write. No localStorage, automatic retries or re-post on refresh.
    async function submitDraft(event) {
      if (event.defaultPrevented) return;
      event.preventDefault();
      if (pending || submitted) return;
      const form = event.currentTarget;
      if (forms.some(other => other !== form && changed(other)) &&
          !window.confirm("本页还有其他未保存的修改。仅提交当前表单并放弃其他修改吗？")) return;
      save = event.submitter || [...form.elements].find(element => element.type === "submit");
      normalLabel = save?.textContent;
      const body = new URLSearchParams(new FormData(form));
      if (form !== editor) form.before(feedback);
      setPending(true);
      feedback.hidden = true;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 30000);
      let reason = "未能确认保存结果，草稿仍在本页。请先核对记忆库，避免重复写入。";
      try {
        const response = await fetch(form.action, {
          method: "POST", body, headers: { Accept: "application/json" },
          redirect: "error", signal: controller.signal,
        });
        const json = response.headers.get("Content-Type")?.includes("application/json");
        const receipt = json ? await response.json() : { error: await response.text() };
        if (response.ok && typeof receipt.location === "string" && receipt.location.startsWith("/?")) {
          submitted = true;
          window.location.assign(receipt.location);
          return;
        }
        if (receipt.error) reason = receipt.error;
      } catch {
        submitted = false;
      } finally {
        clearTimeout(timeout);
        if (!submitted) setPending(false);
      }
      feedback.setAttribute("role", "alert");
      feedback.className = "message error";
      feedback.textContent = reason;
      feedback.hidden = false;
      feedback.focus();
      feedback.scrollIntoView({ block: "center" });
    }
    for (const form of forms) form.addEventListener("submit", submitDraft);
    window.addEventListener("pageshow", event => {
      submitted = false;
      if (event.persisted) setPending(false);
    });
    for (const form of forms) form.addEventListener("invalid", event => {
      const advanced = event.target.closest("details");
      if (advanced) advanced.open = true;
    }, true);
  }

  // Live Markdown preview, char/token counter, and pre-save secret warning in the editor.
  const editorBody = document.getElementById("body");
  const editorPreview = document.getElementById("editor-preview");
  const editorMetrics = document.getElementById("editor-metrics");
  const editorSecretAlert = document.getElementById("editor-secret-alert");
  const editorTabs = Array.from(document.querySelectorAll("[data-editor-tab]"));
  if (editorBody && editorPreview && editorTabs.length) {
    const form = editorBody.closest("form");
    let previewSeq = 0;
    let editorMode = "write";

    function estimateLocalTokens(text) {
      if (!text) return 0;
      let ascii = 0;
      for (let i = 0; i < text.length; i += 1) {
        if (text.charCodeAt(i) < 128) ascii += 1;
      }
      const nonAscii = text.length - ascii;
      return Math.max(1, Math.round(ascii / 4 + nonAscii / 1.5));
    }

    function updateEditorMetrics(chars, tokens) {
      if (!editorMetrics) return;
      const c = typeof chars === "number" ? chars : editorBody.value.length;
      const t = typeof tokens === "number" ? tokens : estimateLocalTokens(editorBody.value);
      editorMetrics.textContent = `${c} 字 · 约 ${t} tokens`;
      editorMetrics.classList.toggle("is-long", c > 6000);
    }

    async function fetchPreview() {
      if (!form) return;
      const seq = ++previewSeq;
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

      editorPreview.textContent = "正在渲染预览…";
      try {
        const res = await fetch("/preview_markdown", {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
          body: data.toString(),
          credentials: "same-origin",
        });
        if (seq !== previewSeq) return;
        if (!res.ok) {
          editorPreview.textContent = "预览渲染失败，请回到编辑模式继续。";
          return;
        }
        const payload = await res.json();
        if (seq !== previewSeq) return;
        editorPreview.innerHTML = payload.html || "";
        updateEditorMetrics(payload.chars, payload.tokens);
        if (editorSecretAlert) {
          if (payload.secret_warning) {
            editorSecretAlert.textContent = payload.secret_warning;
            editorSecretAlert.hidden = false;
          } else {
            editorSecretAlert.textContent = "";
            editorSecretAlert.hidden = true;
          }
        }
      } catch {
        if (seq === previewSeq) {
          editorPreview.textContent = "预览请求失败，请回到编辑模式继续。";
        }
      }
    }

    function setEditorMode(mode) {
      editorMode = mode === "preview" ? "preview" : "write";
      for (const tab of editorTabs) {
        tab.setAttribute("aria-selected", tab.dataset.editorTab === editorMode ? "true" : "false");
      }
      const showPreview = editorMode === "preview";
      editorBody.hidden = showPreview;
      editorPreview.hidden = !showPreview;
      if (showPreview) {
        fetchPreview();
      } else {
        editorBody.focus();
      }
    }

    for (const tab of editorTabs) {
      tab.addEventListener("click", () => setEditorMode(tab.dataset.editorTab));
    }
    editorBody.addEventListener("input", () => updateEditorMetrics());
    editorBody.addEventListener("invalid", () => {
      if (editorMode === "preview") setEditorMode("write");
    });
    updateEditorMetrics();
  }
})();
