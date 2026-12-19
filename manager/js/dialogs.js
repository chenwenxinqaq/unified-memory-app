// Dialog progressive enhancements, clipboard copy buttons, and safe-triangle menus.
(() => {
  const { copyText } = window.__umemUi;

  // Electron blocks popups. Review same-origin merge and share targets in
  // the current window, and let users inspect external links before copying.
  document.addEventListener("click", async event => {
    if (!window.umemDesktop || event.defaultPrevented) return;
    const link = event.target.closest?.('a[target="_blank"][href]');
    if (!link) return;
    event.preventDefault();
    if (link.origin === location.origin) {
      location.assign(link.href);
    } else if (["https:", "http:"].includes(link.protocol) &&
               window.confirm(window.__umemUi.translate("外部链接，复制地址后可在浏览器中打开。要复制吗？") + "\n\n" + link.href)) {
      try {
        await copyText(link.href);
      } catch {
        window.alert(window.__umemUi.translate("复制失败，请手动复制链接。") + "\n\n" + link.href);
      }
    }
  });

  // 1. Invoker Commands fallback for browsers without native commandForElement support.
  if (typeof HTMLButtonElement !== "undefined" && !("commandForElement" in HTMLButtonElement.prototype)) {
    document.addEventListener("click", (event) => {
      const targetEl = event.target instanceof Element ? event.target : null;
      const btn = targetEl ? targetEl.closest("button[commandfor][command]") : null;
      if (!btn) return;
      const dialogId = btn.getAttribute("commandfor");
      const dialog = dialogId ? document.getElementById(dialogId) : null;
      if (!(dialog instanceof HTMLDialogElement)) return;
      const cmd = btn.getAttribute("command");
      if (cmd === "show-modal" && !dialog.open) {
        dialog.showModal();
      } else if (cmd === "close" && dialog.open) {
        dialog.close();
      }
    });
  }

  document.addEventListener("click", async (event) => {
    const btn = event.target && event.target.closest ? event.target.closest("[data-copy-code]") : null;
    if (!btn) return;
    const wrap = btn.closest(".code-wrap");
    const code = wrap && wrap.querySelector("pre code");
    if (!code) return;
    const orig = btn.dataset.origLabel || window.__umemUi.sourceLabel(btn);
    btn.dataset.origLabel = orig;
    try {
      await copyText(code.textContent ?? "");
      btn.textContent = "已复制";
    } catch {
      btn.textContent = "复制失败";
    }
    window.setTimeout(() => {
      btn.textContent = orig;
    }, 1500);
  });

  // 7b. Desktop menus: open delay, close delay, and Safe Triangle (安全三角区) intent protection.
  const OPEN_DELAY_MS = 120;
  const CLOSE_DELAY_MS = 220;
  const pointInTriangle = (px, py, ax, ay, bx, by, cx, cy) => {
    const d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by);
    const d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy);
    const d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay);
    const hasNeg = d1 < 0 || d2 < 0 || d3 < 0;
    const hasPos = d1 > 0 || d2 > 0 || d3 > 0;
    return !(hasNeg && hasPos);
  };

  let pointerX = 0;
  let pointerY = 0;
  document.addEventListener("pointermove", (e) => {
    pointerX = e.clientX;
    pointerY = e.clientY;
  }, { passive: true });

  // Move only actions already authorized by the server. Keep the original
  // buttons so copy feedback and native dialog commands survive a resize.
  const compact = matchMedia("(max-width: 540px)");
  const reader = document.querySelector(".wb-reader");
  function placeReaderActions(root) {
    const menu = root.querySelector(".wb-reader-head .action-menu");
    const pop = menu?.querySelector(".action-menu-pop");
    if (!pop) return;
    const buttons = [...menu.parentElement.querySelectorAll('button[commandfor="share-dialog"], button[data-copy-target]')];
    // The reading pane can be narrower than a phone even in a desktop window.
    const inMenu = compact.matches || (reader?.clientWidth > 0 && reader.clientWidth < 415);
    if (!buttons.length || buttons.every(b => pop.contains(b) === inMenu)) return;
    const focused = document.activeElement;
    for (const button of buttons) button.classList.toggle("action-menu-item", inMenu);
    if (inMenu) pop.prepend(...buttons);
    else menu.before(...buttons);
    if (buttons.includes(focused)) {
      menu.open = inMenu;
      focused.focus({preventScroll: true});
    }
  }
  if (reader) new ResizeObserver(() => placeReaderActions(document)).observe(reader);
  compact.addEventListener("change", () => placeReaderActions(document));

  function bindDialogs(root) {
    placeReaderActions(root);
    // 2. Light-dismiss fallback for <dialog closedby="any"> and returnValue reset.
    if (typeof HTMLDialogElement !== "undefined") {
      const dialogs = root.querySelectorAll("dialog");
      for (const dialog of dialogs) {
        dialog.addEventListener("close", () => {
          dialog.returnValue = "";
        });
      }

      if (!("closedBy" in HTMLDialogElement.prototype)) {
        const outside = (e, dialog) => {
          const r = dialog.getBoundingClientRect();
          return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        };
        for (const dialog of root.querySelectorAll('dialog[closedby="any"]')) {
          let pressedOutside = false;
          dialog.addEventListener("pointerdown", (e) => {
            pressedOutside = outside(e, dialog);
          });
          dialog.addEventListener("pointerup", (e) => {
            if (pressedOutside && outside(e, dialog)) {
              dialog.close();
            }
          });
        }
      }
    }

    for (const btn of root.querySelectorAll("[data-copy-target]")) {
      btn.addEventListener("click", async () => {
        const src = document.getElementById(btn.getAttribute("data-copy-target"));
        if (!src) return;
        const orig = btn.dataset.origLabel || window.__umemUi.sourceLabel(btn);
        btn.dataset.origLabel = orig;
        try {
          await copyText(src.value ?? src.textContent ?? "");
          btn.textContent = "已复制";
        } catch {
          btn.textContent = "复制失败";
        }
        window.setTimeout(() => {
          btn.textContent = orig;
        }, 1500);
      });
    }

    for (const menu of root.querySelectorAll("details.action-menu")) {
      const summary = menu.querySelector("summary");
      const pop = menu.querySelector(".action-menu-pop");
      if (!summary || !pop) continue;
      let openTimer = 0;
      let closeTimer = 0;
      let exitPoint = null;

      const clearTimers = () => {
        if (openTimer) { window.clearTimeout(openTimer); openTimer = 0; }
        if (closeTimer) { window.clearTimeout(closeTimer); closeTimer = 0; }
      };

      const isInsideSafeTriangle = () => {
        if (!menu.open || !exitPoint) return false;
        const rect = pop.getBoundingClientRect();
        if (!rect.width && !rect.height) return false;
        const edgeX = exitPoint.x <= rect.left ? rect.left : (exitPoint.x >= rect.right ? rect.right : rect.left);
        return (
          pointInTriangle(pointerX, pointerY, exitPoint.x, exitPoint.y, edgeX, rect.top - 8, edgeX, rect.bottom + 8) ||
          pointInTriangle(pointerX, pointerY, exitPoint.x, exitPoint.y, rect.left, rect.top - 8, rect.right, rect.top - 8)
        );
      };

      const scheduleClose = () => {
        clearTimers();
        closeTimer = window.setTimeout(function checkClose() {
          if (menu.matches(":hover") || pop.matches(":hover")) return;
          if (isInsideSafeTriangle()) {
            closeTimer = window.setTimeout(checkClose, 80);
            return;
          }
          menu.removeAttribute("open");
          exitPoint = null;
        }, CLOSE_DELAY_MS);
      };

      menu.addEventListener("keydown", e => {
        if (e.key !== "Escape" || !menu.open || e.isComposing) return;
        e.preventDefault();
        clearTimers();
        menu.open = false;
        summary.focus();
      });
      pop.addEventListener("click", e => {
        if (!e.target.closest('button[command="show-modal"]')) return;
        // Restore focus to a visible control when the dialog closes.
        clearTimers();
        menu.open = false;
        summary.focus({preventScroll: true});
      });
      summary.addEventListener("pointerenter", e => {
        if (e.pointerType !== "mouse" || compact.matches) return;
        clearTimers();
        if (!menu.open) {
          openTimer = window.setTimeout(() => {
            for (const other of root.querySelectorAll("details.action-menu[open]")) {
              if (other !== menu) other.removeAttribute("open");
            }
            menu.setAttribute("open", "");
          }, OPEN_DELAY_MS);
        }
      });
      summary.addEventListener("pointerleave", (e) => {
        if (e.pointerType !== "mouse" || compact.matches) return;
        exitPoint = { x: e.clientX, y: e.clientY };
        scheduleClose();
      });
      pop.addEventListener("pointerenter", () => {
        clearTimers();
        exitPoint = null;
      });
      pop.addEventListener("pointerleave", e => {
        if (e.pointerType !== "mouse" || compact.matches) return;
        exitPoint = null;
        scheduleClose();
      });
    }
  }
  bindDialogs(document);
  window.__umemUi.bindDialogs = bindDialogs;

  document.addEventListener("click", (event) => {
    for (const menu of document.querySelectorAll("details.action-menu[open]")) {
      if (!menu.contains(event.target)) {
        menu.removeAttribute("open");
      }
    }
  });
})();
