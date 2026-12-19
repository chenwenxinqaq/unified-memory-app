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
          !window.confirm(window.__umemUi.translate("本页还有其他未保存的修改。仅提交当前表单并放弃其他修改吗？"))) return;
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
})();
