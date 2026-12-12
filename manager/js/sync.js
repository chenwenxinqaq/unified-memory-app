// Background Git sync status polling, form submission guard, and inline version diffs.
(() => {
  const { currentLibraryKey } = window.__umemUi;

  function bindShare(root) {
    const share = root.querySelector("#share-dialog .share-form");
    if (!share) return;
    const library = share.elements.target_library;
    const layer = share.elements.target_layer;
    const source = layer.dataset.source;
    const confirmChange = share.elements.confirm_layer_change;
    const hint = share.querySelector("#share-layer-hint");
    const existingHint = share.querySelector("#share-existing");
    const overwrite = share.elements.overwrite;

    function updateShare() {
      const changed = !!layer.value && layer.value !== source;
      const selected = library.selectedOptions[0].dataset;
      const existing = JSON.parse(selected.existing);
      const canOverwrite = !!existing.revision && existing.layer === layer.value;
      const blocked = existing.blocked || (!!existing.revision && !canOverwrite);
      share.elements.target_mount.value = selected.mount;
      share.elements.target_revision.value = canOverwrite ? existing.revision : "";
      overwrite.checked = false;
      overwrite.disabled = !canOverwrite;
      overwrite.required = canOverwrite;
      share.querySelector("#share-overwrite").hidden = !canOverwrite;
      share.querySelector("button[type=submit]").disabled = !!blocked;
      existingHint.hidden = !blocked && !canOverwrite;
      existingHint.textContent = "";
      if (existing.blocked) {
        existingHint.textContent = "此库无法使用同名条目，请换一个目标库。";
      } else if (existing.revision) {
        const link = document.createElement("a");
        link.href = "/?" + new URLSearchParams({library: library.value, topic: existing.path}) + "#detail-title";
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = "查看「" + existing.title + "」";
        existingHint.append(link, " · " + existing.layer);
        if (existing.updated) existingHint.append(" · 更新于 " + existing.updated.slice(0, 16).replace("T", " "));
        if (!canOverwrite) existingHint.append("。请核对同名条目，只有选择相同类别才能覆盖。");
      }
      confirmChange.checked = false;
      confirmChange.required = changed;
      share.querySelector("#share-layer-change").hidden = !changed;
      if (layer.options.length === 1) hint.textContent = "此库没有可写类别，请换一个目标库。";
      else if (!layer.value) hint.textContent = "请为副本选择合适的类别。";
      else hint.textContent = changed ? "仅更改副本的类别，个人记忆保留原类别。" : "副本与原文的类别相同。";
    }

    function selectLibrary() {
      const labels = JSON.parse(library.selectedOptions[0].dataset.layers);
      layer.replaceChildren(new Option("请选择共享副本的类别", ""));
      for (const [id, label] of Object.entries(labels)) layer.add(new Option(label, id));
      layer.value = Object.hasOwn(labels, source) ? source : "";
      updateShare();
      if (!layer.value && layer.options.length > 1) hint.textContent = "此库不接受原类别，请为副本选择合适的类别。";
    }
    library.addEventListener("change", selectLibrary);
    layer.addEventListener("change", updateShare);
    share.closest("dialog").addEventListener("close", selectLibrary);
    selectLibrary();
  }
  bindShare(document);
  window.__umemUi.bindShare = bindShare;

  const syncNotices = document.getElementById("sync-notices");
  const syncCards = new Map();
  let dismissedJobs = [];
  try {
    const storedJobs = JSON.parse(sessionStorage.getItem("dismissed-sync-jobs"));
    if (Array.isArray(storedJobs)) dismissedJobs = storedJobs;
  } catch {
    // Status notifications still work when storage is unavailable.
  }

  function renderSyncNotice(job) {
    if (dismissedJobs.includes(job.id)) return;
    const previous = syncCards.get(job.id);
    const snapshot = JSON.stringify(job);
    if (previous?.snapshot === snapshot) return;

    const card = document.createElement("div");
    card.className = "sync-notice";
    card.dataset.state = job.state;
    const indicator = document.createElement("span");
    indicator.className = "sync-notice-indicator";
    indicator.setAttribute("aria-hidden", "true");
    const copy = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = job.label ? `${job.title} · ${job.label}` : job.title;
    copy.append(title);
    if (job.message) {
      const message = document.createElement("p");
      message.textContent = job.message;
      copy.append(message);
    }
    if (job.link) {
      const link = document.createElement("a");
      link.href = job.link;
      link.textContent = job.link_text;
      copy.append(link);
    }
    card.append(indicator, copy);
    if (job.state !== "running") {
      const dismiss = document.createElement("button");
      dismiss.type = "button";
      dismiss.className = "sync-notice-dismiss";
      dismiss.setAttribute("aria-label", `关闭通知：${title.textContent}`);
      dismiss.textContent = "×";
      dismiss.addEventListener("click", () => {
        dismissedJobs = [...dismissedJobs, job.id].slice(-32);
        try { sessionStorage.setItem("dismissed-sync-jobs", JSON.stringify(dismissedJobs)); } catch {}
        card.remove();
        syncCards.delete(job.id);
      });
      card.append(dismiss);
    }
    if (previous) previous.card.replaceWith(card);
    else syncNotices.prepend(card);
    syncCards.set(job.id, { snapshot, card });
  }

  let syncPollTimer;
  let syncPollVersion = 0;
  async function watchSyncJobs() {
    clearTimeout(syncPollTimer);
    const version = ++syncPollVersion;
    if (document.hidden) return;
    let delay = 8000;
    try {
      const response = await fetch("/sync_jobs");
      if (!response.ok) throw new Error("Sync status unavailable");
      const jobs = await response.json();
      if (version !== syncPollVersion) return;
      const current = new Set(jobs.map(job => job.id));
      for (const [id, entry] of syncCards) {
        if (id !== "submit-error" && !current.has(id)) {
          entry.card.remove();
          syncCards.delete(id);
        }
      }
      for (const job of jobs) renderSyncNotice(job);
      if (jobs.some(job => job.state === "running")) delay = 1200;
    } catch {
      if (syncCards.size) delay = 2000;
    }
    if (version === syncPollVersion && !document.hidden) {
      syncPollTimer = setTimeout(watchSyncJobs, delay);
    }
  }

  async function submitBackgroundSync(form, submitter) {
    const body = new URLSearchParams(new FormData(form));
    if (submitter.name) body.append(submitter.name, submitter.value);
    submitter.disabled = true;
    try {
      const response = await fetch(new URL(form.action).pathname, {
        method: "POST", headers: { Accept: "application/json" }, body, keepalive: true,
      });
      if (response.status !== 202) {
        const detail = response.headers.get("Content-Type")?.startsWith("application/json")
          ? (await response.json()).error : "请刷新页面后重试。";
        throw new Error(detail);
      }
      syncCards.get("submit-error")?.card.remove();
      syncCards.delete("submit-error");
    } catch (error) {
      dismissedJobs = dismissedJobs.filter(id => id !== "submit-error");
      renderSyncNotice({ id: "submit-error", state: "error", title: "无法启动同步", message: error.message });
    } finally {
      submitter.disabled = false;
      watchSyncJobs();
    }
  }

  if (syncNotices) {
    watchSyncJobs();
    document.addEventListener("visibilitychange", watchSyncJobs);
    window.addEventListener("pageshow", event => { if (event.persisted) watchSyncJobs(); });
  }

  // Keep sync in the background and prevent double-submission of other forms.
  document.addEventListener("submit", event => {
    const form = event.target;
    if (form.method !== "post") return;
    if (event.defaultPrevented || !form.checkValidity()) return;
    const submitter =
      event.submitter instanceof HTMLButtonElement
        ? event.submitter
        : form.querySelector("button[type='submit']");
    const action = new URL(form.action).pathname;
    if (syncNotices && submitter && (action === "/sync" || (action === "/sync_setup" && submitter.value === "sync"))) {
      event.preventDefault();
      if (!submitter.disabled) submitBackgroundSync(form, submitter);
      return;
    }
    if (submitter) {
      requestAnimationFrame(() => {
        submitter.disabled = true;
      });
    }
  });

  document.addEventListener("click", (event) => {
    const diffBtn = event.target.closest("[data-version-diff]");
    if (diffBtn) {
      const li = diffBtn.closest("li");
      const slot = li ? li.querySelector(".version-diff-slot") : null;
      if (!slot) return;
      if (!slot.hidden && slot.dataset.loaded === "1") {
        slot.hidden = true;
        diffBtn.textContent = "对比差异";
        return;
      }
      if (slot.dataset.loaded === "1") {
        slot.hidden = false;
        diffBtn.textContent = "收起差异";
        return;
      }
      const library = diffBtn.getAttribute("data-library") || currentLibraryKey();
      const version = diffBtn.getAttribute("data-version") || "";
      diffBtn.disabled = true;
      diffBtn.textContent = "加载中…";
      fetch(`/version_diff?library=${encodeURIComponent(library)}&version=${encodeURIComponent(version)}`, { cache: "no-store" })
        .then((res) => res.json().then((data) => ({ ok: res.ok, data })))
        .then(({ ok, data }) => {
          slot.replaceChildren();
          if (!ok || data.error) {
            const p = document.createElement("p");
            p.className = "field-hint";
            p.textContent = data.error || "无法加载版本差异。";
            slot.appendChild(p);
          } else if (data.identical) {
            const p = document.createElement("p");
            p.className = "field-hint";
            p.textContent = "该历史备份与当前正文内容完全一致。";
            slot.appendChild(p);
          } else {
            const summary = document.createElement("div");
            summary.className = "version-diff-meta";
            const stats = [];
            if (data.added) stats.push(`当前新增 +${data.added} 行`);
            if (data.removed) stats.push(`当前删去 -${data.removed} 行`);
            if (data.verified_at) stats.push(`备份核实日期 ${data.verified_at}`);
            if (data.valid_until) stats.push(`备份有效期 ${data.valid_until}`);
            summary.textContent = stats.join(" · ") || "正文差异对比（备份 → 当前）";
            slot.appendChild(summary);

            const box = document.createElement("div");
            box.className = "diff-view";
            for (const line of data.diff_lines || []) {
              const row = document.createElement("div");
              let cls = "diff-ctx";
              if (line.startsWith("+++") || line.startsWith("---")) cls = "diff-meta";
              else if (line.startsWith("@@")) cls = "diff-hunk";
              else if (line.startsWith("+")) cls = "diff-add";
              else if (line.startsWith("-")) cls = "diff-del";
              row.className = `diff-line ${cls}`;
              row.textContent = line;
              box.appendChild(row);
            }
            slot.appendChild(box);
            if (data.truncated) {
              const more = document.createElement("p");
              more.className = "field-hint";
              more.textContent = "差异较长，仅展示前 300 行。";
              slot.appendChild(more);
            }
          }
          slot.dataset.loaded = "1";
          slot.hidden = false;
          diffBtn.disabled = false;
          diffBtn.textContent = "收起差异";
        })
        .catch(() => {
          slot.replaceChildren();
          const p = document.createElement("p");
          p.className = "field-hint";
          p.textContent = "无法加载版本差异。";
          slot.appendChild(p);
          slot.hidden = false;
          diffBtn.disabled = false;
          diffBtn.textContent = "重试对比";
        });
    }
  });
})();
