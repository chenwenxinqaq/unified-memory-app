// Keep review drafts and receipts scoped to the active document, including swapped panes.
import { createView } from '../shared/dom.js';
import { serverMessage } from '../shared/messages.js';
import { proposal } from './proposal.js';
import { t } from './i18n.js';

const bindings = new WeakMap();
document.addEventListener('umem:languagechange', () => {
  for (const node of document.querySelectorAll('.review-card, .review-error')) {
    bindings.get(node)?.localize(document.documentElement.lang);
  }
});
const text = key => t(key)(document.documentElement.lang);

function bindReview() {
  const ui = window.__umemUi;
  const otherDraft = ui.hasDraft;
  let pending = false;
  const draft = () => document.querySelector(".review-card[data-draft]");
  const dirty = () => pending || !!draft();
  ui.hasDraft = () => dirty() || !!otherDraft?.();
  ui.canLeaveReview = () => {
    if (pending) return false;
    if (!draft()) return true;
    if (!confirm(text('discard'))) return false;
    document.querySelectorAll(".review-card[data-draft]").forEach(node => node.removeAttribute("data-draft"));
    return true;
  };
  window.addEventListener("beforeunload", event => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });

  function message(card, text, href) {
    card.querySelector(".review-error")?.remove();
    const ui = createView();
    const alert = ui.h('div', {class:'message error review-error', role:'alert'}, text,
      href && [' ', ui.link(href.startsWith(location.origin + '/') ? href.slice(location.origin.length) : '/',
        t('latest'), null, {target:'_blank', rel:'noopener'})]);
    bindings.set(alert, ui);
    card.prepend(alert);
    alert.tabIndex = -1;
    alert.focus();
  }

  document.addEventListener("input", event => {
    const card = event.target.closest(".review-card .edit-form")?.closest(".review-card");
    if (!card) return;
    const changed = [...event.target.form.elements].some(
      input => input.matches('input:not([type=hidden]),textarea') && input.value !== input.defaultValue
    );
    if (changed) card.dataset.draft = "edited";
    else if (card.querySelector('[name=preview_digest]')) card.dataset.draft = "preview";
    else delete card.dataset.draft;
    const approve = card.querySelector('input[name="op"][value="approve"]')?.form;
    if (approve) approve.querySelector("button").disabled = changed;
    window.dispatchEvent(new Event("umem-review-edit"));
  });

  document.addEventListener("submit", async event => {
    const form = event.target;
    // The daily reset form lives in the panel header, outside the individual cards.
    const card = form.closest(".review-card") ||
      (form.matches('[action^="/upkeep"]') && form.closest(".l0-review-panel"));
    const inQueue = form.elements.namedItem("return_review")?.value === "1";
    if (!card && !(inQueue && form.matches('[action^="/verify_topic"],[action^="/verify_note"]'))) return;
    event.preventDefault();
    if (pending) return;
    const scope = card || form.closest(".wb-document");
    const fields = new URLSearchParams(new FormData(form));
    const op = fields.get("op");
    if (op === "approve" && card.dataset.draft === "edited") {
      return message(scope, t('changed'));
    }
    // Preview is local to this card. A successful write navigates the whole page.
    const losesDraft = [...document.querySelectorAll(".review-card[data-draft]")].some(
      node => node !== card || op === "reject"
    );
    if (op !== "preview" && losesDraft && !confirm(text('continue'))) return;
    const current = document.querySelector(".wb-list [aria-current].wb-task, .wb-list .entry-link[aria-current]");
    const check = current?.href || location.href;
    window.dispatchEvent(new Event("umem-review-edit"));
    pending = true;
    // The Electron update notice remains actionable during a pending verification.
    const targets = card ? [card] : scope.querySelectorAll(":scope > .wb-reader-head, :scope > .wb-body");
    const locked = op === "preview" ? [scope] : [...new Set([
      ...targets, ...document.querySelectorAll(".review-card, .l0-review-panel .usage-head form"),
    ])];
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
        failure = result.error ? serverMessage(result.error) : t('conflict');
        return;
      }
      if (op === "preview") {
        const item = result.preview;
        if (!card.isConnected || !item || item.id !== card.id || !result.preview_digest ||
            item.preview_digest !== result.preview_digest || !item.edit ||
            !['proposal_id', 'revision', 'library', 'mount_revision', 'environment_id'].every(
              name => item.fields[name] === fields.get(name))) throw Error("Invalid preview");
        const view = createView();
        const next = proposal(item, view, fields.get('csrf'));
        bindings.set(next, view);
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
      failure = t(op === 'preview' ? 'failed' : 'missing');
    } finally {
      clearTimeout(timeout);
      if (pending) {
        pending = false;
        locked.forEach(node => node.inert = false);
        scope.removeAttribute("aria-busy");
        if (failure) message(scope, failure, check);
      }
    }
  }, {capture:true});
}

bindReview();
