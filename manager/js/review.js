// Keep review drafts and receipts scoped to the active document, including swapped panes.
(() => {
  const ui = window.__umemUi;
  const otherDraft = ui.hasDraft;
  let pending = false;
  const draft = () => document.querySelector(".review-card[data-draft]");
  const dirty = () => pending || !!draft();
  ui.hasDraft = () => dirty() || !!otherDraft?.();
  ui.canLeaveReview = () => {
    if (pending) return false;
    if (!draft()) return true;
    if (!confirm(window.__umemUi.translate("还有未提交的修订。放弃修订并离开？"))) return false;
    document.querySelectorAll(".review-card[data-draft]").forEach(node => node.removeAttribute("data-draft"));
    return true;
  };
  window.addEventListener("beforeunload", event => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });

  function message(card, text, href) {
    const alert = card.querySelector(".review-error") || document.createElement("div");
    alert.className = "message error review-error";
    alert.setAttribute("role", "alert");
    alert.textContent = text;
    if (href) {
      const check = document.createElement("a");
      check.href = href;
      check.textContent = " 打开最新状态";
      check.target = "_blank";
      check.rel = "noopener";
      alert.append(check);
    }
    card.prepend(alert);
    alert.tabIndex = -1;
    alert.focus();
  }

  document.addEventListener("input", event => {
    const card = event.target.closest(".review-card .edit-form")?.closest(".review-card");
    if (!card) return;
    card.dataset.draft = "edited";
    const approve = card.querySelector('input[name="op"][value="approve"]')?.form;
    if (approve) approve.querySelector("button").disabled = true;
    window.dispatchEvent(new Event("umem-review-edit"));
  });

  document.addEventListener("submit", async event => {
    const form = event.target;
    const card = form.closest(".review-card");
    const inQueue = form.elements.namedItem("return_review")?.value === "1";
    if (!card && !(inQueue && form.matches('[action^="/verify_topic"],[action^="/verify_note"]'))) return;
    event.preventDefault();
    if (pending) return;
    const scope = card || form.closest(".wb-document");
    const fields = new URLSearchParams(new FormData(form));
    const op = fields.get("op");
    if (op === "approve" && card.dataset.draft === "edited") {
      return message(scope, "内容已修改，请先重新预览差异。");
    }
    // Preview is local to this card. A successful write navigates the whole page.
    const losesDraft = [...document.querySelectorAll(".review-card[data-draft]")].some(
      node => node !== card || op === "reject"
    );
    if (op !== "preview" && losesDraft && !confirm(window.__umemUi.translate("要放弃未提交的修订并继续吗？"))) return;
    const current = document.querySelector(".wb-list [aria-current].wb-task, .wb-list .entry-link[aria-current]");
    const check = current?.href || location.href;
    window.dispatchEvent(new Event("umem-review-edit"));
    pending = true;
    // The Electron update notice remains actionable during a pending verification.
    const targets = card ? [card] : scope.querySelectorAll(":scope > .wb-reader-head, :scope > .wb-body");
    const locked = op === "preview" ? [scope] : [...new Set([...targets, ...document.querySelectorAll(".review-card")])];
    locked.forEach(node => node.inert = true);
    scope.setAttribute("aria-busy", "true");
    let failure;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(form.action, {
        method: "POST", body: fields, headers: {Accept: "application/json"},
        redirect: "error", signal: controller.signal,
      });
      const result = await response.json();
      if (!response.ok) {
        failure = result.error || "版本或权限已变化，请核对最新状态。";
        return;
      }
      if (op === "preview") {
        const next = new DOMParser().parseFromString(result.preview_html, "text/html").querySelector(".review-card");
        if (!next || next.id !== card.id || !result.preview_digest ||
            next.querySelector('[name="preview_digest"]')?.value !== result.preview_digest) {
          throw Error("Invalid preview");
        }
        next.dataset.draft = "preview";
        card.replaceWith(next);
        next.tabIndex = -1;
        next.focus({preventScroll:true});
        next.scrollIntoView({block:"start"});
        return;
      }
      if (!result.location) throw Error("Missing receipt");
      const dest = new URL(result.location, location.href);
      if (dest.origin !== location.origin) throw Error("Invalid destination");
      // Carry only the row position. Never store text, digests or authentication fields.
      if (inQueue) {
        const rows = [...document.querySelectorAll(".memory-column-results :is(.entry-link,.wb-task)")];
        const index = Math.max(0, rows.indexOf(current));
        const scroll = document.querySelector(".memory-column-results")?.scrollTop || 0;
        try {
          sessionStorage.setItem("umem-review-position", JSON.stringify({index, scroll, library:fields.get("library")}));
        } catch {}
      }
      document.querySelectorAll(".review-card[data-draft]").forEach(node => node.removeAttribute("data-draft"));
      pending = false;
      location.replace(dest.href);
    } catch {
      failure = op === "preview" ? "预览失败，已保留修订。" : "未收到操作回执。请先核对最新状态，避免重复提交。";
    } finally {
      clearTimeout(timeout);
      if (pending) {
        pending = false;
        locked.forEach(node => node.inert = false);
        scope.removeAttribute("aria-busy");
        if (failure) message(scope, failure, check);
      }
    }
  });
})();
