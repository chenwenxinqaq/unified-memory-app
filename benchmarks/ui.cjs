// Invoked by ui.py after starting both manager processes with temporary libraries.
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const [output, desktop, web, executablePath] = process.argv.slice(2);
const sizes = [
  { type: "desktop", width: 1140, height: 790, minimumRows: 5 },
  { type: "desktop", width: 730, height: 505, minimumRows: 1 },
  { type: "desktop", width: 920, height: 690, minimumRows: 1, dark: true },
  { type: "web", width: 390, height: 844, minimumRows: 1 },
  { type: "web", width: 668, height: 854, minimumRows: 3 },
  { type: "web", width: 600, height: 740, minimumRows: 1 },
  { type: "web", width: 1100, height: 790, minimumRows: 1 },
];

function writeJSON(name, data) {
  fs.writeFileSync(path.join(output, name + ".json"), JSON.stringify(data, null, 2) + "\n");
}

// Runs inside the page. Hit-testing excludes controls behind a sticky toolbar or a clipped pane.
function measure() {
  const visible = e => e && e.getClientRects().length > 0;
  const rows = [...document.querySelectorAll(".entry-link")].filter(visible);
  const firstVisible = selector => [...document.querySelectorAll(selector)].find(visible);
  function box(e) {
    if (!visible(e)) return null;
    const r = e.getBoundingClientRect();
    return [r.x, r.y, r.right, r.bottom].map(Math.round);
  }
  function onScreen(e) {
    if (!visible(e)) return false;
    const r = e.getBoundingClientRect();
    const hit = document.elementFromPoint(r.x + r.width / 2, r.y + Math.min(10, r.height / 2));
    return r.left >= -0.5 && r.top >= -0.5 && r.bottom <= innerHeight + 0.5 &&
      r.right <= innerWidth + 0.5 && e.contains(hit);
  }
  const search = firstVisible("input#filter-q");
  const editor = firstVisible("textarea#body");
  const save = [...document.querySelectorAll("button[type=submit]")].find(
    e => visible(e) && e.form?.id === "memory-editor"
  );
  // The rail is fixed. Its list must scroll on short windows to reveal the
  // selected destination, without moving the rail or its brand and switch.
  const groups = firstVisible(".wb-views");
  const scroller = firstVisible(".wb-rail-scroll");
  const current = firstVisible(".wb-rail-scroll [aria-current]");
  return {
    width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight,
    count: rows.length, shown: rows.filter(onScreen).length, first: box(rows[0]),
    rail: box(firstVisible(".wb-rail")),
    groupsY: groups ? Math.round(groups.getBoundingClientRect().top + scroller.scrollTop) : null,
    navCurrent: current ? onScreen(current) : null,
    workspace: box(firstVisible(".wb-list, .workspace")),
    topbar: box(firstVisible(".wb-reader-head") || firstVisible(".wb-list-head") || firstVisible(".app-bar")),
    navigation: box(firstVisible(".nav-trigger")),
    badges: box(firstVisible(".detail-badges")), badgesVisible: onScreen(firstVisible(".detail-badges")),
    title: box(firstVisible("#detail-title")),
    search: box(search), searchVisible: onScreen(search),
    editor: box(editor), editorVisible: onScreen(editor), save: box(save), saveVisible: onScreen(save),
    newButton: box(firstVisible("a[data-new-memory]")),
  };
}

class Scenario {
  constructor(page, size) {
    this.page = page;
    this.size = size;
    this.wide = size.width >= 600;
    this.key = size.type + "-" + size.width + (size.dark ? "-dark" : "");
    this.base = size.type === "desktop" ? desktop : web;
    this.report = { size, tests: {}, metrics: {}, errors: [] };
    this.createLink = page.locator("a[data-new-memory]:visible").first();
    this.editor = page.locator("form#memory-editor");
    this.entries = page.locator(".entry-link:visible");
    page.setDefaultTimeout(6000);
    page.on("pageerror", e => this.report.errors.push("JavaScript: " + e.message));
    page.on("response", response => {
      if (response.status() === 404 && response.request() === this.unmountedCommand) {
        this.report.tests.palette_missing = true;
        return;
      }
      if (response.status() === 409 && response.request() === this.rejectedSync) {
        this.report.tests.rejected_sync = true;
        return;
      }
      if (response.status() === 409 && response.request() === this.rejectedSave) {
        this.report.tests.rejected_save = true;
        return;
      }
      if (response.status() >= 400) this.report.errors.push(response.status() + " " + response.url());
    });
  }

  go(params = {}) {
    return this.page.goto(this.base + "?" + new URLSearchParams(params));
  }

  async step(name, run) {
    try {
      await run();
    } catch (e) {
      this.report.errors.push(name + ": " + e.message.slice(0, 700));
      await this.screenshot(name + "-error").catch(() => {});
    }
  }

  screenshot(name) {
    return this.page.screenshot({
      path: path.join(output, this.key + "-" + name + ".png"), animations: "disabled",
    });
  }

  async capture(name) {
    await this.page.waitForLoadState("load");
    await this.page.evaluate(() => document.fonts.ready);
    if (await this.page.locator(".wb-rail[data-summary-url]").isVisible()) {
      await this.page.locator(".wb-device:not([aria-busy])").waitFor();
    }
    if (this.wide && await this.page.locator(".wb-browse .entry-link:not(:has(.memory-remote))").count()) {
      await this.page.locator('.wb-document:not([data-selected=""])').first().waitFor({state: "visible"});
    }
    await this.screenshot(name);
    const metrics = await this.page.evaluate(measure);
    this.report.metrics[name] = metrics;
    this.report.tests[name + "_fits"] = metrics.width <= this.size.width + 1;
    if (this.size.type === "desktop" && this.report.metrics.list) {
      const drawer = await this.page.locator("body.wb-open").count() > 0;
      this.report.tests[name + "_rail"] = this.wide ?
        !!metrics.rail && metrics.rail.every((v,i) => v === this.report.metrics.list.rail?.[i]) &&
          metrics.groupsY === this.report.metrics.list.groupsY :
        !!metrics.navigation && metrics.navigation[1] === this.report.metrics.list.navigation?.[1] &&
          Boolean(metrics.rail) === drawer;
    }
    return metrics;
  }

  async checkUpdateNotice() {
    const { page, size, report: { tests } } = this;
    const notice = page.locator("#app-update-banner");
    const {postUpgradeNotice} = require("../desktop/updater.cjs");
    const show = error => page.evaluate(notice => window.showUpdate({
      currentVersion: "1.2.3", status: "idle", notice,
    }), postUpgradeNotice("0.1.39", "0.1.38", error ? "error" : "verified"));
    const fits = () => notice.evaluate(n => {
      const b = n.getBoundingClientRect();
      const head = n.previousElementSibling;
      return head?.matches(".wb-reader-head, .wb-list-head") && head.getBoundingClientRect().top === document.querySelector(".app-bar").getBoundingClientRect().bottom &&
        b.top >= head.getBoundingClientRect().bottom && b.bottom <= innerHeight &&
        n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight &&
        [...n.querySelectorAll("button")].every(btn => {
          const r = btn.getBoundingClientRect();
          return btn.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
        });
    });
    await show(false);
    tests.complete_notice = await fits() && (await notice.innerText()).includes("v0.1.38 → v0.1.39") &&
      (await notice.innerText()).includes("恢复旧版读写趋势") && (await notice.innerText()).includes("重连 MCP");
    await this.screenshot("updated");
    if (this.wide) {
      const match = url => url.searchParams.has("topic");
      let resume;
      const pending = new Promise(resolve => { resume = resolve; });
      const delay = async route => { await pending; await route.continue(); };
      await page.route(match, delay);
      try {
        await this.entries.nth(1).click();
        await page.locator(".wb-reader[aria-busy]").waitFor();
        tests.notice_during_preview = await fits() && !await page.locator(".wb-preview-loading").isVisible();
      } finally {
        resume();
        await page.unroute(match, delay);
      }
      await page.waitForURL(url => url.searchParams.has("topic"));
      tests.notice_after_preview = await fits();
      await this.go();
      await page.locator(".wb-document:not([data-selected=''])").waitFor();
      await show(false);
      await page.setViewportSize({width: 599, height: 505});
      try {
        await page.locator(".wb-list #app-update-banner").waitFor();
        tests.notice_after_resize = await fits();
      } finally {
        await page.setViewportSize({width: size.width, height: size.height});
      }
      await page.locator(".wb-document #app-update-banner").waitFor();
    }
    const progress = async status => page.evaluate(status => window.showUpdate({
      currentVersion: "1.2.3", latestVersion: "1.2.4", status, progress: {percent: 45},
      error: "校验未通过", notice: {kind: "success", message: "上次已更新"},
    }), status);
    for (const [status, action] of [["downloading","取消"],["ready","立即重启并安装"],["error","重试"]]) {
      await progress(status);
      tests["notice_behind_" + status] = await notice.getByText(action).isVisible() &&
        !(await notice.innerText()).includes("上次已更新");
    }
    await show(true);
    tests.notice_error = await fits() && await notice.getByText("查看日志").isVisible();
    await notice.getByText("知道了").click();
    tests.notice_dismiss = !await notice.isVisible();
    const rail = page.locator('.rail-ver-btn');
    await page.evaluate(() => {
      window.umemDesktop.checkForUpdates = () => new Promise(resolve => window.delayedCheck = resolve);
    });
    await rail.click();
    await page.evaluate(() => {
      window.showUpdate({status:'downloading', currentVersion:'1.2.3', latestVersion:'1.2.4',
        progress:{transferred:0, total:0, bytesPerSecond:0, percent:0}});
      window.delayedCheck({status:'up-to-date', currentVersion:'1.2.3'});
    });
    tests.update_delayed = await notice.locator('progress').getAttribute('value') === '0' && await rail.isDisabled();
    const detail = notice.locator('.update-banner-detail');
    tests.update_start_hint = (await detail.innerText()).includes('SHA-256') && !(await detail.innerText()).includes('0 B');
    await page.evaluate(() => window.showUpdate({status:'downloading', latestVersion:'1.2.4',
      progress:{transferred:2048, total:4096, bytesPerSecond:0, percent:50}}));
    tests.update_waiting = await detail.textContent() === '2 KB / 4 KB';
    await progress('verifying');
    tests.update_unknown = !await notice.locator('progress[value]').count();
    await page.evaluate(() => window.showUpdate({status:'available', latestVersion:'1.2.4',
      canAutoInstall:true, releaseNotes:'# <b>保存</b>'}));
    tests.update_literal = !await notice.locator('b').count() && (await notice.innerText()).includes('<b>保存</b>');
    await notice.getByText('稍后').click();
    tests.update_later = !await notice.isVisible();
    await progress('ready');
    tests.update_ready = await notice.getByText('立即重启并安装').isVisible();
    await page.evaluate(() => window.showUpdate({currentVersion:'1.2.3',status:'idle'}));
  }

  async cliUpdate() {
    const {page, report: {tests}} = this;
    await this.go({view:'new'});
    const field = this.editor.locator('#body');
    const calls = [];
    let release;
    const gate = new Promise(resolve => release = resolve);
    const match = url => url.pathname.startsWith('/cli_update');
    const intercept = async route => {
      const request = route.request();
      if (request.method() === 'GET') {
        await gate;
        return route.fulfill({json:{version:'1.2.4'}});
      }
      const body = new URLSearchParams(request.postData());
      const apply = body.get('action') === 'install';
      calls.push([body.get('action'), !!body.get('csrf'), body.get('version')]);
      return route.fulfill({json:{latest_version:'1.2.4', current_version:'1.2.3', can_replace:true,
        update_available:!apply, restart_version:apply ? '1.2.4' : ''}});
    };
    await page.route(match, intercept);
    try {
      const install = async () => {
        await page.locator('#cli-update-check').click();
        await page.locator('#cli-update-install').click();
      };
      const result = page.locator('#cli-update-result');
      await field.fill('edited');
      await install();
      await result.filter({hasText:'请先保存'}).waitFor();
      tests.update_rejected_dirty = calls.length === 1 && await field.inputValue() === 'edited';
      await page.keyboard.press('Escape');
      await field.fill('');
      await install();
      await result.filter({hasText:'正在重新连接'}).waitFor();
      await page.keyboard.press('Escape');
      await field.fill('edited during restart');
      release();
      await page.waitForFunction(() => document.querySelector('#cli-update-result').textContent.includes('请先保存编辑'));
      tests.update_preserved_draft = await field.inputValue() === 'edited during restart' &&
        JSON.stringify(calls) === JSON.stringify([['check',true,null],['check',true,null],['install',true,'1.2.4']]);
      await field.fill('');
    } finally {
      release();
      await page.unroute(match, intercept);
    }
  }

  async checkPreviewResize() {
    const { page, size, report: { tests } } = this;
    const match = url => url.searchParams.has("topic");
    const loading = page.locator(".wb-preview-loading");
    let release;
    const blocked = new Promise(resolve => { release = resolve; });
    const delay = async route => { await blocked; await route.continue(); };
    await page.setViewportSize({width: 599, height: 505});
    await this.go();
    await page.route(match, delay);
    try {
      await page.setViewportSize({width: 600, height: 505});
      await loading.waitFor();
      tests.preview_skeleton = await loading.locator("span:visible").count() === 3 &&
        !await page.locator(".wb-placeholder").isVisible();
      await this.screenshot("loading");
      await page.setViewportSize({width: 599, height: 505});
      await loading.waitFor({state: "hidden"});
      tests.preview_aborted = !await page.locator(".wb-reader[aria-busy]").count();
      await page.setViewportSize({width: 600, height: 505});
      await loading.waitFor();
      release();
      await page.locator(".wb-document #detail-title").waitFor();
      tests.preview_ready = !await loading.isVisible() && !await page.locator(".wb-reader[aria-busy]").count();
    } finally {
      release();
      await page.unroute(match, delay);
      await page.setViewportSize({width: size.width, height: size.height});
    }
  }

  async checkLayout() {
    const { page, size, report: { tests } } = this;
    tests.platform_updater = await page.evaluate(platform => {
      const modules = performance.getEntriesByType('resource').map(entry => new URL(entry.name).pathname);
      const loaded = name => modules.some(path => path.endsWith('/js/updates/' + name + '.js'));
      return loaded(platform) && !loaded(platform === 'desktop' ? 'cli' : 'desktop');
    }, size.type === 'desktop' ? 'desktop' : 'cli');
    tests.flat_browse = await page.evaluate(() => {
      const visible = e => e.getClientRects().length > 0;
      const buttons = [...document.querySelectorAll(".wb-list-head .btn, .wb-reader-head .btn")].filter(visible);
      // Measure the foreground users see. CSS may report a color-mix as
      // color(srgb ...) and secondary buttons may be fully transparent.
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 1;
      const paint = canvas.getContext("2d", {willReadFrequently: true});
      function luminance(...layers) {
        paint.clearRect(0, 0, 1, 1);
        for (const color of layers) {
          paint.fillStyle = color;
          paint.fillRect(0, 0, 1, 1);
        }
        const [r,g,b] = [...paint.getImageData(0,0,1,1).data].slice(0,3).map(component => {
          const v = component / 255;
          return v <= .04045 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4);
        });
        return .2126*r + .7152*g + .0722*b;
      }
      const ratio = (a, b) => (Math.max(a,b) + .05) / (Math.min(a,b) + .05);
      const highlighted = [];
      for (const button of buttons) {
        const panel = getComputedStyle(button.closest(".wb-list,.wb-reader")).backgroundColor;
        const header = getComputedStyle(button.closest(".wb-list-head,.wb-reader-head")).backgroundColor;
        const style = getComputedStyle(button);
        if (style.backgroundImage !== "none") return false;
        const base = luminance(panel, header);
        const fill = luminance(panel, header, style.backgroundColor);
        if (ratio(fill, luminance(panel, header, style.backgroundColor, style.color)) < 4.5) return false;
        if (ratio(base, fill) >= 3) highlighted.push(button);
      }
      return highlighted.length === 1 && highlighted[0].matches("[data-new-memory]");
    });
    tests.single_search = await page.locator("[data-cmdk-trigger]:visible").count() === 1 &&
      await page.locator(".app-bar .omnibox").isVisible() &&
      await page.locator(".memory-column .memory-search").count() === 1;
    await page.keyboard.press("Control+k");
    tests.palette_keyboard = await page.locator(".cmdk-dialog[open] .cmdk-input").isVisible();
    await page.keyboard.press("Escape");
    tests.toolbars = await page.evaluate(() => {
      const bar = document.querySelector(".app-bar").getBoundingClientRect();
      const heads = [...document.querySelectorAll(".wb-list-head, .wb-reader-head")].filter(e => e.offsetHeight);
      return bar.top === 0 && bar.height >= 52 && bar.height <= 64 && heads.length > 0 &&
        heads.every(e => e.getBoundingClientRect().top === bar.bottom && e.offsetHeight >= 50 && e.offsetHeight <= 65);
    });
    if (size.type === "desktop") {
      tests.mac_spacing = await page.evaluate(() => {
        const target = document.querySelector(innerWidth >= 600 ? ".wb-brand a" : ".nav-trigger");
        const r = target.getBoundingClientRect();
        return (r.top >= 37 || r.left >= 80) && document.documentElement.classList.contains("electron-mac");
      });
    }
    const nav = page.locator(".wb-rail-scroll");
    const openRail = async () => {
      if (!(await nav.isVisible())) await page.locator(".nav-trigger").click();
      await nav.waitFor();
    };
    const closeRail = async () => {
      if (await page.locator("body.wb-open").count()) await page.keyboard.press("Escape");
    };
    await openRail();
    if (size.type === "desktop") {
      tests.update_button = await page.locator(".wb-bottom .rail-ver-btn").isVisible() &&
        await page.locator(".wb-context #wb-version").textContent() === "v1.2.3";
    }
    // Every destination must be reachable. Short windows scroll within the
    // drawer instead of shrinking the navigation below usable target sizes.
    const fits = () => nav.evaluate(container => {
      const bounds = container.getBoundingClientRect();
      const links = [...container.querySelectorAll("a")];
      const initial = container.scrollTop;
      const routes = links.map(link => {
        const q = new URL(link.href).searchParams;
        return q.get("view") || q.get("tab") || q.get("layer") || q.get("lens") || "all";
      });
      const expected = ["all", "attention", "hits", "L0", "L1", "L2", "L3", "L4",
        "activity", "quotas", "skills", "clients", "sync_hub", "index", "l0_review"];
      const allFit = expected.length === routes.length && expected.every(route => routes.includes(route)) && links.every(e => {
        e.scrollIntoView({block:"nearest"});
        const r = e.getBoundingClientRect();
        return r.top >= bounds.top - 1 && r.bottom <= bounds.bottom + 1 &&
          r.height >= 29 && r.left >= 0 && r.right <= innerWidth &&
          e.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
      });
      container.scrollTop = initial;
      return allFit;
    });
    tests.complete_nav = await fits();
    if (size.width !== 730) {
      await closeRail();
      return;
    }
    try {
      for (const width of [599, 600, 668, 719, 720, 979, 980]) {
        await closeRail();
        await page.setViewportSize({width, height: 505});
        const responsive = await nav.isVisible() === (width >= 600) &&
          await page.locator(".wb-reader").isVisible() === (width >= 600);
        await openRail();
        tests["breakpoint_" + width] = responsive && await fits();
      }
    } finally {
      await page.setViewportSize({width: size.width, height: size.height});
      await openRail();
    }
    const navCount = await nav.locator("a").count();
    const last = nav.locator("a").last();
    const lastHit = () => last.evaluate(e => {
      const r = e.getBoundingClientRect();
      return e === document.activeElement && e.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
    });
    await nav.locator("a").first().focus();
    for (let i = 1; i < navCount; i++) await page.keyboard.press("Tab");
    tests.nav_keyboard = await lastHit();
    const fontSize = value => nav.locator("a").evaluateAll((nodes, px) => nodes.forEach(e => { e.style.fontSize = px; }), value);
    await fontSize("26px");
    try {
      await nav.locator("a").first().focus();
      for (let i = 1; i < navCount; i++) await page.keyboard.press("Tab");
      tests.large_text = await lastHit();
    } finally {
      await fontSize("");
    }
    const toggle = page.locator(".wb-switch summary");
    await toggle.click();
    const menu = page.locator(".wb-switch .lib-pills");
    // Stress layout with a long label and enough rows to require internal scrolling.
    await menu.evaluate(ul => {
      const item = ul.querySelector("li:has(small)");
      while (ul.children.length < 20) ul.append(item.cloneNode(true));
      ul.lastChild.querySelector("span").textContent = "长名称测试".repeat(30);
    });
    const twentieth = menu.locator("a").last();
    await twentieth.focus();
    tests.long_library = await twentieth.evaluate(e => {
      const suffix = e.querySelector("small").getBoundingClientRect();
      const r = e.getBoundingClientRect();
      const panel = e.closest(".library-popover");
      const label = e.querySelector("span");
      return panel.scrollTop > 0 && label.scrollWidth > label.clientWidth &&
        suffix.right <= r.right && suffix.width > 20 &&
        e.contains(document.elementFromPoint(suffix.x + suffix.width / 2, suffix.y + suffix.height / 2));
    });
    await page.keyboard.press("Escape");
    tests.switch_focus = await toggle.evaluate(e => e === document.activeElement && !e.parentNode.open);
    await page.setViewportSize({width: 599, height: 505});
    try {
      await openRail();
      await closeRail();
      tests.drawer_restores_focus = await page.locator(".nav-trigger:focus").isVisible();
      await openRail();
      await page.setViewportSize({width: 600, height: 505});
      await page.locator(".wb-open").waitFor({state:"detached"});
      tests.drawer_to_sidebar = await nav.isVisible() && await page.locator(".wb-list").isVisible() &&
        await page.locator(".wb-reader").isVisible() && !await page.locator(".app-bar[inert], .wb-rail[aria-modal]").count();
    } finally {
      await closeRail();
      await page.setViewportSize({width:size.width, height:size.height});
    }
  }

  async checkWorkbench() {
    const { page, report: { tests } } = this;
    await this.go();
    tests.order = await page.locator(".memory-group").evaluateAll(groups =>
      groups.map(group => group.querySelector("h2").id).join() === "group-L0,group-L3,group-L1,group-L2,group-L4"
    );
    tests.scope_row = await page.locator(".memory-scopes a:visible").count() === 4;
    tests.layer_counts = await page.locator(".wb-layers small").evaluateAll(nodes =>
      nodes.length === 5 && nodes.reduce((n, e) => n + Number(e.textContent), 0) === 12
    );
    if (this.wide) {
      await page.locator(".wb-document #detail-title").filter({ hasText: "外发文档确认范围" }).waitFor();
      const next = await this.entries.nth(1).locator(".entry-title").textContent();
      const readerRequest = page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === "/api/page" && url.searchParams.has("topic");
      });
      await page.keyboard.press("ArrowDown");
      const {page: name, data} = await (await readerRequest).json();
      tests.reader_data = name === "reader" && data.title === next && !data.groups && !data.fields?.csrf;
      await page.locator("#detail-title").filter({hasText: next}).waitFor();
      tests.arrow_down = await page.locator(".entry-link[aria-current] .entry-title").innerText() === next;
      await page.keyboard.press("ArrowUp");
      await page.locator("#detail-title").filter({ hasText: "外发文档确认范围" }).waitFor();
      tests.arrow_up = await page.locator(".entry-link[aria-current]").count() === 1;
    }
    if (this.size.type === "desktop" && this.size.width === 1140) {
      // Let an old selection finish after a new one. Only the current pane can install.
      const match = url => url.pathname === "/api/page" && url.searchParams.get("topic") === "methods/case-9.md";
      let release;
      const stalled = new Promise(resolve => { release = resolve; });
      await page.route(match, async route => {
        await stalled;
        await route.continue().catch(() => {});
      });
      try {
        const started = page.waitForRequest(request => match(new URL(request.url())));
        await page.locator(".entry-link[href*='case-9.md']").click();
        await started;
        await page.locator(".entry-link[href*='case-11.md']").click();
        await page.locator(".wb-document[data-selected='topic:projects/case-11.md']").waitFor();
      } finally {
        release();
        await page.unroute(match);
      }
      tests.newest_reader = (await page.locator("#detail-title").innerText()) === "青禾发布进度";
      await page.locator(".wb-reader").evaluate(pane => {
        pane.querySelector(".prose").append("Long article ".repeat(600));
        pane.scrollTop = pane.scrollHeight;
      });
      await page.locator(".trail.past-heading").waitFor({state:"attached"});
      tests.reader_trail = await page.locator(".wb-list-head h1").isVisible();
      await page.locator(".entry-link[href*='case-9.md']").click();
      await page.locator(".trail.past-heading").waitFor({state:"detached"});
      await page.locator("#versions-title").click();
      const compare = page.locator("[data-version-diff]").first();
      await compare.click();
      const before = page.locator(".version-diff-slot .diff-del").first();
      await before.waitFor();
      tests.version_diff_text = (await before.textContent()).includes("<img src=x>") &&
        !await page.locator(".version-diff-slot img").count();
      await compare.click();
      tests.version_hide = !await before.isVisible() && await compare.getAttribute("aria-expanded") === "false";
    }
    await page.locator(".memory-view-switch [href*='layout=time']").click();
    await this.capture("time");
    tests.timeline = !await page.locator(".memory-group").count() && await this.entries.count() === 12;
    await page.locator(".memory-view-switch [href*='layout=layer']").click();
    await page.waitForURL(url => url.searchParams.get("layout") === "layer");
    tests.regroup = await page.locator(".memory-group").count() === 5;
    if (!this.wide) await page.locator(".nav-trigger").click();
    await page.locator(".wb-rail .wb-attention").click();
    await this.capture("attention");
    tests.attention = new URL(page.url()).searchParams.get("lens") === "attention" &&
      await this.entries.count() === 1 && (await this.entries.innerText()).includes("AI 新写入 · 待核实") &&
      (await page.locator(".wb-task").innerText()).includes("Codex 提议");
    await page.locator(".wb-task").click();
    // On wide screens the initial preview can already be visible while the
    // explicit selection is still waiting for its server-authorized route.
    await page.waitForURL(url => url.searchParams.has("proposal"));
    await page.locator(".review-card .review-actions button").filter({hasText:"批准生效"}).waitFor();
    tests.proposal = await page.locator(".review-card .review-metadata").isVisible() &&
      new URL(page.url()).searchParams.has("proposal") &&
      await this.entries.count() === (this.wide ? 1 : 0);
    await this.capture("approval");
    if (!this.wide) {
      await page.locator(".reading-back").click();
      await page.locator(".wb-browse .wb-task").first().waitFor();
      tests.review_back = new URL(page.url()).searchParams.get("lens") === "attention" &&
        await page.locator(".wb-task").count() === 1;
    }
    await this.go();
    if (!this.wide) await page.locator(".nav-trigger").click();
    await page.locator(".wb-rail .wb-hits").click();
    await this.capture("hits");
    tests.sort_hits = (await page.locator(".order-pop summary").innerText()).includes("命中次数") &&
      (await this.entries.first().innerText()).includes("Antigravity 命中 9 次");
    tests.hit_view = new URL(page.url()).searchParams.get("lens") === "hits" && await this.entries.count() === 3 &&
      await this.entries.filter({hasText:"Antigravity 命中 9 次"}).count() === 1;
  }

  async checkScope() {
    const { page, report: { tests } } = this;
    await this.go();
    await page.locator("#filter-q").fill("青禾");
    await page.locator(".memory-scopes a[href*='env=local']").click();
    tests.quick_filter = new URL(page.url()).searchParams.get("q") === "青禾" && !await this.entries.count();
    await this.go({ q: "青禾" });
    const local = page.locator('nav[aria-label="适用环境"] a[href*="env=local"]');
    if (!(await local.isVisible())) {
      await page.locator(".library-tools summary").filter({ hasText: "筛选" }).click();
    }
    await this.capture("filters");
    tests.scope_via_ui = await local.isVisible();
    await local.click();
    const scoped = await this.capture("scope");
    tests.scope_local = scoped.count === 0 && new URL(page.url()).searchParams.get("env") === "local";
    await page.locator(".library-empty a").filter({ hasText: "当前可用" }).click();
    const recovered = await this.capture("recovered");
    tests.scope_recover = recovered.count === 2 && new URL(page.url()).searchParams.get("q") === "青禾";
    await this.go({ env: "other" });
    const other = await this.capture("other");
    tests.scope_other = other.count === 1 && (await this.entries.innerText()).includes("另一台设备的调试配置");
    tests.scope_other_readonly = !(await this.createLink.count());
  }

  async checkLibrary(library) {
    const { page, report: { tests } } = this;
    await this.go();
    if (!this.wide) await page.locator(".nav-trigger").click();
    const link = page.locator('nav[aria-label="切换记忆库"] a[href*="library=' + library + '"]');
    if (!(await link.isVisible())) {
      await page.locator("details.library-switch > summary").click();
      if (library === "design") {
        await this.capture("switch");
        tests.library_menu = await page.locator(".library-switch").evaluate(switcher => {
          const trigger = switcher.querySelector("summary").getBoundingClientRect();
          const menu = switcher.querySelector(".library-popover").getBoundingClientRect();
          const rail = switcher.closest(".wb-rail").getBoundingClientRect();
          return menu.left >= rail.left && menu.right <= innerWidth && menu.bottom <= innerHeight &&
            Math.abs(menu.left - trigger.left) < 2 && menu.width >= trigger.width - 1 &&
            menu.top >= trigger.bottom && menu.top <= trigger.bottom + 12;
        });
      }
    }
    await link.click();
    const metrics = await this.capture(library);
    tests[library + "_via_ui"] = new URL(page.url()).searchParams.get("library") === library;
    tests[library + "_list"] = metrics.count === (library === "empty" ? 0 : 1);
    if (library === "design") {
      tests.design_new = !(await this.createLink.count());
      return;
    }
    const href = await this.createLink.getAttribute("href");
    tests[library + "_new"] = new URL(href, this.base).searchParams.get("library") === library;
    if (library === "empty") {
      tests.empty_help = await page.locator('.library-empty a.wb-compose[href*="view=new"]').isVisible() &&
        await page.locator("[data-new-memory]").count() === 1 &&
        !(await page.locator(".wb-placeholder").textContent()).includes("选择一条记忆");
      tests.empty_templates = await page.locator(".wb-starter:visible").count() === 2 &&
        (await page.locator(".wb-starters:visible").innerText()).includes("跨环境通用");
      for (const [slug, layer, section] of [["method", "L1", "操作步骤"], ["project", "L3", "下一步"]]) {
        await page.locator('.wb-starter:visible[href*="starter=' + slug + '"]').click();
        await this.editor.waitFor();
        await page.waitForLoadState("load");
        const consent = this.editor.locator('input[name=memory_scope][type=checkbox][required]');
        tests["starter_" + slug] = await this.editor.locator("select[name=layer]").inputValue() === layer &&
          (await this.editor.locator("#body").inputValue()).includes("## " + section) &&
          !await this.editor.locator("#title").inputValue() &&
          await this.editor.locator("[name=library]").inputValue() === library &&
          !(await consent.isChecked()) && !await page.evaluate(() => window.__umemUi.hasDraft());
        await page.locator(".editor-actions a").click();
        await page.locator(".library-empty").waitFor();
        await page.waitForLoadState("load");
      }
      await page.locator("#filter-q").fill("uni-no-match");
      await page.locator(".library-empty h2").filter({hasText: "没找到"}).waitFor();
      tests.empty_live_search = !await page.locator(".wb-starter").count() &&
        (await page.locator(".wb-placeholder").textContent()).includes("缩短搜索词");
      await page.locator("#filter-q").fill("");
      await page.locator(".wb-starter:visible").first().waitFor();
      tests.empty_live_reset = await page.locator(".wb-starter:visible").count() === 2;
      await this.go({library, lens: "hits"});
      tests.empty_hits = (await page.locator(".library-empty").innerText()).includes("近 7 天") &&
        !(await page.locator(".wb-placeholder").textContent()).includes("选择一条记忆");
      return;
    }
    await this.createLink.click();
    await this.capture("shared-new");
    const consent = this.editor.locator('input[name=memory_scope][type=checkbox][required]');
    tests.shared_requires_consent = await consent.count() === 1 && !(await consent.isChecked()) &&
      await this.editor.locator("[name=library]").inputValue() === library;
    const jump = this.editor.locator('[data-jump-properties]');
    if (this.size.type === 'desktop' && await jump.isVisible()) {
      tests.shared_scope_pending = (await jump.textContent()).includes('跨环境待确认');
      await jump.click();
      tests.shared_scope_not_auto = await consent.evaluate(e => e === document.activeElement && !e.checked);
      await consent.check();
      tests.shared_scope_confirmed = (await jump.textContent()).includes('跨环境通用');
      await consent.uncheck();
    }
  }

  async checkShare() {
    const { page, report: { tests } } = this;
    const dialog = page.locator("#share-dialog");
    const dest = dialog.locator("#share-target-lib");
    const layer = dialog.locator("#share-target-layer");
    const previous = await dialog.locator("[name=target_mount]").inputValue();
    const change = dialog.locator("[name=confirm_layer_change]");
    const different = await layer.evaluate(select =>
      Array.from(select.options).find(o => o.value && o.value !== select.value).value);
    await layer.selectOption(different);
    tests.share_consent = await change.isVisible() && await change.evaluate(c => c.required && !c.checked);
    await change.check();
    await dest.selectOption({index:1});
    tests.share_reset = !(await change.isChecked()) && await dialog.locator("[name=target_mount]").inputValue() !== previous;
    tests.share_unwritable = await dest.locator('option[value="design"]').count() === 0;
  }

  async checkPhoneActions() {
    const { page, size, report: { tests } } = this;
    const summary = page.locator(".detail-actions summary");
    const pop = page.locator(".detail-actions .action-menu-pop");
    const share = pop.locator('[commandfor="share-dialog"]');
    const copy = pop.locator("[data-copy-target]");
    const resize = width => page.setViewportSize({width, height: size.height});
    const oneRow = () => page.locator(".wb-reader-head").evaluate(header => {
      const controls = [...header.querySelectorAll(".reading-back, .btn:not(.action-menu-pop *)")];
      return controls.length === 4 && controls.every(e => {
        const r = e.getBoundingClientRect();
        return Math.abs(r.top - controls[0].getBoundingClientRect().top) < 1 && r.height >= 44 && r.width >= 44 &&
          r.left >= 0 && r.right <= innerWidth && e.contains(document.elementFromPoint(r.x+r.width/2, r.y+22));
      });
    });
    tests.phone_actions = await oneRow() && await share.count() === 1 && await copy.count() === 1;
    await page.mouse.move(1, 1);
    await summary.tap();
    await pop.waitFor();
    tests.phone_more = await pop.evaluate(e => [...e.querySelectorAll("a, button")].every(el => {
      const r = el.getBoundingClientRect();
      return r.height >= 44 && el.contains(document.elementFromPoint(r.x+r.width/2, r.y+22));
    }));
    await this.screenshot("more");
    await share.tap();
    await page.locator("#share-dialog[open]").waitFor();
    await this.checkShare();
    await page.keyboard.press("Escape");
    tests.phone_dialog = await summary.evaluate(e => e === document.activeElement && !e.parentElement.open);
    await summary.press("Enter");
    await page.keyboard.press("Tab");
    tests.phone_tab = await share.evaluate(e => e === document.activeElement);
    await page.keyboard.press("Tab");
    await resize(541);
    const wideCopy = page.locator(".detail-actions > [data-copy-target]");
    await wideCopy.waitFor();
    tests.phone_restore = await wideCopy.evaluate(e => e === document.activeElement) &&
      await page.locator('.detail-actions > [commandfor="share-dialog"]').isVisible();
    await resize(540);
    await copy.waitFor();
    tests.phone_focus = await copy.evaluate(e => e === document.activeElement);
    await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {
      value: {writeText: async text => { window.copiedBody = text; }},
    }));
    await copy.press("Enter");
    await copy.filter({hasText: "已复制"}).waitFor();
    tests.phone_copy = await page.evaluate(() => window.copiedBody === document.getElementById("copy-markdown-source").value);
    await page.keyboard.press("Escape");
    tests.phone_escape = !await pop.isVisible() && await summary.evaluate(e => e === document.activeElement);
    await resize(320);
    await this.go({topic: "methods/case-7.md", q: "预览"});
    tests.phone_local = await oneRow() && !await share.count() && await copy.count() === 1;
    await this.go({library: "design", topic: "methods/design.md"});
    tests.phone_readonly = await page.locator(".detail-actions > [data-copy-target]").isVisible() &&
      !await page.locator(".detail-actions :is(form,details,.wb-compose,[commandfor])").count();
  }

  async browse() {
    const { page, report: { tests } } = this;
    await page.route("**/*", route =>
      route.request().url().startsWith(this.base) ? route.continue() : route.abort()
    );
    await this.step("list", async () => {
      await this.go();
      const list = await this.capture("list");
      tests.list_count = list.count === 12;
      tests.list_shown = list.shown >= this.size.minimumRows;
      tests.search_visible = list.searchVisible;
      if (this.size.type === "web") {
        await page.locator(".skip").focus();
        await page.keyboard.press("Enter");
        tests.skip_search = await page.locator("#filter-q:focus").isVisible();
      }
    });
    if (this.size.type === "desktop") await this.step("update_notice", () => this.checkUpdateNotice());
    await this.step("layout", () => this.checkLayout());
    if (this.size.type === "web" && this.size.width === 1100) await this.step("cli_update", () => this.cliUpdate());
    if (this.size.type === "desktop") await this.step("commands", () => this.commands());
    if (this.size.width === 730) await this.step("preview_resize", () => this.checkPreviewResize());
    await this.step("read", async () => {
      await this.go();
      await this.entries.filter({ hasText: "青禾发布进度" }).click();
      await page.locator("#detail-title").filter({hasText: "青禾发布进度"}).waitFor();
      const read = await this.capture("read");
      tests.read = (await page.locator("body").innerText()).includes("始终以最新确认结果为准");
      tests.unclipped = read.badgesVisible && read.badges[1] >= read.topbar[3] && read.title[1] >= read.badges[3];
      tests.heading_focus = await page.locator("#detail-title").evaluate(e =>
        e === document.activeElement && getComputedStyle(e).outlineStyle === "none"
      );
      const actions = page.locator(".sheet-actions .btn:visible, .detail-actions .btn:visible");
      const narrowTools = this.size.width <= 540 || await page.locator(".wb-reader").evaluate(e => e.clientWidth < 415);
      tests.reader_more = await page.locator(".detail-actions .action-menu-pop :is(button[data-copy-target],button[commandfor='share-dialog'])").count() === (narrowTools ? 2 : 0);
      if (!narrowTools) {
        const share = page.locator('.detail-actions > [commandfor="share-dialog"]');
        await share.press("Enter");
        await page.locator("#share-dialog[open]").waitFor();
        await this.checkShare();
        await page.keyboard.press("Escape");
        tests.share_focus = await share.evaluate(e => e === document.activeElement);
      }
      tests.action_hierarchy = await actions.evaluateAll((buttons, expected) =>
        buttons.length === expected && buttons[0].classList.contains("wb-compose") &&
        buttons.slice(1).every(e => e.classList.contains("btn-secondary")) &&
        new Set(buttons.map(e => e.offsetHeight)).size === 1, narrowTools ? 3 : 5
      );
      tests.reader_fields = await page.locator(".inspector-grid dt").count() === 4 &&
        await page.locator(".inspector-brief").isVisible() && await page.locator(".inspector-full").isVisible();
      tests.hit_detail = (await page.locator(".inspector-grid").innerText()).includes("Antigravity") &&
        (await page.locator(".inspector-grid").innerText()).includes("9 次");
      tests.references = await page.locator(".link-group .link-pill").count() === 3 &&
        await page.locator(".link-group.incoming .link-pill").count() === 1;
      await page.locator(".inspector-scope").click();
      tests.scope_confirmation = await page.locator("#scope-dialog[open] .scope-confirm").isVisible();
      await page.keyboard.press("Escape");
      tests.stable_reader = this.wide ? read.count === 12 &&
        read.workspace[0] === this.report.metrics.list.workspace[0] &&
        read.workspace[2] === this.report.metrics.list.workspace[2] :
        !read.count && await page.locator(".reading-back").isVisible();
      if (this.size.type === "desktop") {
        await page.locator("[data-cmdk-trigger]:visible").first().click();
        tests.quick_search = await page.locator(".cmdk-dialog[open] .cmdk-input").isVisible();
        await page.keyboard.press("Escape");
      }
    });
    if (this.size.width <= 540) await this.step("phone_actions", async () => {
      try {
        await this.checkPhoneActions();
      } finally {
        await page.setViewportSize({width: this.size.width, height: this.size.height});
      }
    });
    if (this.size.type === "desktop") {
      await this.step("review_links", async () => {
        tests.external_review = await page.evaluate(async () => {
          let copied, prompted;
          window.umemDesktop = { copyText: text => { copied = text; return true; } };
          window.confirm = msg => { prompted = msg; return true; };
          const a = document.createElement("a");
          a.target = "_blank";
          a.href = "https://example.invalid/review";
          document.body.append(a);
          a.click();
          const passed = copied === a.href && prompted?.includes(a.href);
          a.href = "/?library=design#detail-title";
          a.id = "review-link";
          a.innerText = "查看目标";
          return Boolean(passed);
        });
        await page.locator("#review-link").evaluate(a => a.click());
        await page.waitForURL(url => url.searchParams.get("library") === "design");
        tests.same_window_review = page.context().pages().length === 1;
      });
    }
    await this.step("search", async () => {
      await this.go();
      const search = page.locator("input#filter-q:visible");
      const live = page.waitForResponse(r => {
        const url = new URL(r.url());
        return url.pathname === "/api/page" && url.searchParams.get("q") === "青禾" && !url.searchParams.has("topic");
      });
      await search.evaluate(input => {
        input.focus();
        input.dispatchEvent(new CompositionEvent("compositionstart", {bubbles: true}));
        input.value = "青禾";
        input.dispatchEvent(new InputEvent("input", {bubbles: true, isComposing: true}));
        input.dispatchEvent(new CompositionEvent("compositionend", {bubbles: true, data: input.value}));
      });
      await page.waitForURL(url => url.searchParams.get("q") === "青禾");
      const payload = await (await live).json();
      tests.json_search = payload.page === "library" && payload.data.total === 2 &&
        payload.data.groups.every(group => group.rows.every(row => !("body" in row)));
      tests.instant_results = await search.evaluate(e => e === document.activeElement) && await this.entries.count() === 2;
      await search.press("Enter");
      await page.waitForURL(url => url.searchParams.get("q") === "青禾");
      tests.search = (await this.capture("search")).count === 2;
    });
    if (this.size.type === "desktop") await this.step("search_focus", async () => {
      await this.go();
      const field = page.locator("#filter-q");
      await field.evaluate(input => {
        input.value = "青禾";
        input.dispatchEvent(new InputEvent("input", {bubbles:true}));
        document.querySelector('.memory-view-switch [href*="layout=time"]').focus();
      });
      await page.waitForURL(url => url.searchParams.get("q") === "青禾");
      tests.search_time_focus = await page.locator('.memory-view-switch a:focus').evaluate(a => {
        const params = new URL(a.href).searchParams;
        return params.get("layout") === "time" && params.get("sort") === "updated";
      });
      for (const [lang, label] of [["en", "Search memories"], ["zh-CN", "搜索记忆"]]) {
        await page.locator('[data-language-choice="' + lang + '"]').evaluate(e => e.click());
        tests["live_search_label_" + lang] = await field.evaluate((e, value) =>
          e.getAttribute("aria-label") === value && e.placeholder === value + "…" && e.value === "青禾", label);
      }
    });
    await this.step("filtered_return", async () => {
      const params = { q: "青禾", layer: "L3", env: "global", sort: "created" };
      await this.go(params);
      await this.entries.filter({ hasText: "青禾发布进度" }).click();
      await page.waitForURL(url => url.searchParams.has("topic"));
      if (this.wide) {
        tests.preserved_results = await this.entries.count() === 2;
        await page.goBack();
        await page.locator(".wb-browse #filter-q").waitFor();
      } else {
        await page.locator(".reading-back").click();
      }
      await page.locator(".wb-browse .entry-link").first().waitFor();
      const restored = new URL(page.url()).searchParams;
      tests.filtered_return = await this.entries.count() === 2 &&
        Object.entries(params).every(([k, v]) => restored.get(k) === v);
    });
    await this.step("workbench", () => this.checkWorkbench());
    if (this.wide) await this.step("preview_failure", async () => {
      const fail = route => route.abort("failed");
      const match = url => url.searchParams.has("topic");
      await page.route(match, fail, {times: 1});
      await this.go();
      const recovery = page.locator(".wb-placeholder").filter({hasText: "重试"});
      await recovery.waitFor();
      await this.entries.first().click();
      await page.locator(".wb-document #detail-title").waitFor();
      tests.preview_recovery = !await recovery.isVisible() && !await page.locator(".wb-preview-loading").isVisible();
    });
    await this.step("scope", () => this.checkScope());
    for (const library of ["design", "sample", "empty"]) {
      await this.step(library, () => this.checkLibrary(library));
    }
    await this.step("conflicts", async () => {
      await this.go({library:"sample", view:"conflicts"});
      const card = page.locator(".conflict-card").first();
      await card.waitFor();
      await this.capture("conflicts");
      const toggle = card.locator(".comparison-tools [aria-expanded]");
      const columns = card.locator(".conflict-columns");
      if (!await columns.isVisible()) await toggle.click();
      tests.conflict_both = await columns.locator("pre").count() === 2 &&
        (await card.locator(".diff-add").last().innerText()).includes("远端补充");
      await toggle.click();
      tests.conflict_toggle = !await columns.isVisible() && await toggle.getAttribute("aria-expanded") === "false";
      await card.locator("summary").click();
      const field = card.locator("textarea");
      const original = await field.inputValue();
      await field.fill(original + "合并草稿");
      tests.conflict_draft = await page.evaluate(() => window.__umemUi.hasDraft());
      await field.fill(original);
      tests.conflict_revert = await page.evaluate(() => !window.__umemUi.hasDraft());
      const quick = card.locator(".conflict-quick-actions");
      tests.conflict_group = !await quick.locator("#feedback").count();
      await page.route(url => url.pathname === "/resolve_conflict", route =>
        route.fulfill({json:{error:"冲突内容或可用范围已变化，请刷新并重新核对。"}}), {times:1});
      await quick.locator("button").first().click();
      const error = card.locator(":scope > #feedback[role=alert]");
      await error.waitFor();
      tests.conflict_error = await error.evaluate(e =>
        document.activeElement === e && e.nextElementSibling?.classList.contains("conflict-card-head"));
    });
    await this.step("skills", async () => {
      await this.go({ tab: "skills" });
      await page.locator(".skills-collection").waitFor();
      await this.capture("skills");
      tests.skill_search = await page.locator('input#filter-q[aria-label="搜索技能"]').isVisible();
      const switcher = page.locator("[data-layout=grid]");
      await switcher.focus();
      await page.keyboard.press("ArrowRight");
      tests.skill_layout = await page.locator(".skills-collection.as-list [data-layout=list][aria-pressed=true]").count() === 1;
      await page.keyboard.press("ArrowLeft");
      await page.locator(".skills-collection .entry-link[href*='skill=sample-check']").click();
      await page.locator(".skill-guide article").waitFor();
      tests.skill_outline = await page.locator(".skill-guide .toc-jump").isVisible() &&
        await page.locator(".skill-guide pre code").textContent() === "完成";
      await page.locator(".skill-guide .prose a").first().click();
      await page.locator(".skill-guide .prose h2").waitFor();
      tests.skill_guide = await page.locator(".skill-guide .prose h2").textContent() === "附录";
      await page.locator('.detail-actions a[href*="raw=1"]').click();
      tests.skill_raw = (await page.locator("pre.markdown-raw").textContent()).includes("[清单](SKILL.md)");
      await page.locator(".skill-back").click();
      await page.locator(".skills-collection").waitFor();
    });
    for (const view of ["activity", "quotas", "clients", "sync_hub", "index", "upkeep"]) {
      await this.step(view, async () => {
        await this.go({ view });
        await page.mouse.move(1, 1);
        const metrics = await this.capture(view);
        if (this.size.type === "web" && this.size.width <= 800) {
          tests[view + "_toolbar"] = metrics.topbar[3] === this.report.metrics.activity.topbar[3];
        }
        if (this.wide) tests[view + "_current_visible"] = metrics.navCurrent === true;
        tests[view + "_sidebar"] = await page.evaluate(() => {
          const rail = document.querySelector(".wb-rail");
          const content = document.querySelector(".workspace,.paper");
          if (innerWidth < 600) return !rail.offsetWidth;
          const edge = rail.getBoundingClientRect().right;
          return rail.offsetWidth > 0 && edge <= content.getBoundingClientRect().left + 1 &&
            content.clientWidth > 370 && !content.closest("[inert]") &&
            !document.querySelector(".wb-scrim").offsetWidth;
        });
        const active = page.locator(".wb-rail-scroll a[aria-current]");
        tests[view + "_selected"] = await active.count() === 1 &&
          new URL(await active.getAttribute("href"), this.base).searchParams.get("view") ===
            (view === "upkeep" ? "activity" : view);
        if (view === "quotas" && this.size.type === "desktop" && this.size.width === 730) {
          // An active item can be in the viewport but clipped by the fixed footer.
          // Check both the actual scroll area and its hit target after a toggle.
          const fullyVisible = () => active.evaluate(async link => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const rail = link.closest(".wb-rail");
            await Promise.all(rail.getAnimations().map(a => a.finished.catch(() => {})));
            // Animation.finished resolves before the transitionend handler adjusts scrollTop.
            await new Promise(resolve => requestAnimationFrame(resolve));
            const area = link.closest(".wb-rail-scroll").getBoundingClientRect();
            const r = link.getBoundingClientRect();
            return r.top >= area.top - 1 && r.bottom <= area.bottom + 1 &&
              link.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
          });
          try {
            await page.setViewportSize({width: 750, height: 555});
            tests.quota_nav_short = await fullyVisible();
            const start = await active.evaluate(el => el.closest(".wb-rail-scroll").scrollTop);
            await page.emulateMedia({reducedMotion:"no-preference"});
            for (const mode of ["small", "full"]) {
              await page.locator(".nav-trigger").click();
              tests["quota_nav_" + mode] = await page.locator("html").getAttribute("data-rail") === mode &&
                await fullyVisible();
            }
            const end = await active.evaluate(el => el.closest(".wb-rail-scroll").scrollTop);
            tests.quota_nav_stable = end <= start + 10;
            await page.setViewportSize({width: 730, height: 502});
            tests.quota_nav_resized = await fullyVisible();
          } finally {
            await page.emulateMedia({reducedMotion:"reduce"});
            await page.setViewportSize({width: this.size.width, height: this.size.height});
          }
        }
        if (view === "upkeep") {
          const approvals = page.locator(".l0-review-panel .review-pending");
          tests.daily_title = await page.locator(".l0-review-panel h3").count() === 0 &&
            (await page.locator("#detail-title").innerText()).includes("记忆整理日报");
          await approvals.click();
          await page.waitForURL(url => url.searchParams.get("lens") === "attention");
          tests.daily_approval = await page.locator(".wb-task[href*='proposal=']").count() === 1;
        }
        if (view === "clients") {
          const panel = page.locator("dialog.client-setup");
          const connect = page.locator(".agent-btns form:has(input[name=op][value=connect]) button:visible").first();
          await connect.click();
          await panel.waitFor();
          const picker = panel.locator(".setup-picker");
          const rail = panel.locator(".setup-client");
          const narrow = await picker.isVisible();
          const next = narrow ? picker : rail.nth(1);
          const expected = await picker.locator('option').nth(1).textContent();
          await next.focus();
          await page.keyboard.press(narrow ? "ArrowDown" : "Enter");
          tests.client_setup_focus = await next.evaluate(el => el === document.activeElement);
          // Some native pickers only open on ArrowDown. Commit the same choice
          // before checking the re-render and the title of the selected client.
          if (narrow && await picker.evaluate(el => el.selectedIndex === 0)) {
            await picker.selectOption({index:1});
          }
          tests.client_setup_selected = await picker.evaluate(el => el.selectedIndex === 1) &&
            await panel.locator('.setup-current h2').textContent() === expected &&
            await next.evaluate(el => el === document.activeElement);
          await page.evaluate(() => document.dispatchEvent(new Event("umem:languagechange")));
          tests.client_setup_language = await next.evaluate(el => el === document.activeElement);
          await page.keyboard.press("Escape");
          await panel.waitFor({state:"hidden"});
          if (this.size.type === "desktop") {
            await page.locator('[data-edit-defaults]').click();
            const mcp = panel.locator('[data-focus=mcp]');
            await mcp.click();
            const alertCancel = panel.locator('.setup-alert button').first();
            tests.client_disable_focus = await alertCancel.evaluate(el => el === document.activeElement);
            const footerCancel = panel.locator('.setup-footer [data-focus=cancel]');
            await footerCancel.focus();
            await page.evaluate(() => document.dispatchEvent(new Event('umem:languagechange')));
            tests.client_dialog_cancel = await footerCancel.evaluate(el => el === document.activeElement);
            await alertCancel.click();
            tests.client_disable_cancelled = await mcp.isChecked() &&
              await mcp.evaluate(el => el === document.activeElement) && !await panel.locator('.setup-alert').count();
            await page.keyboard.press('Escape');
            await panel.waitFor({state:'hidden'});
          }
          tests.single_client_card = await page.locator(".ops-flat").evaluate(panel => {
            const names = [...panel.querySelectorAll(".agent-name-row strong")].map(e => e.textContent);
            return names.length > 0 && new Set(names).size === names.length &&
              panel.innerText.split("Claude Desktop").length <= 2;
          });
          if (this.size.type === "desktop") {
            tests.management_search = await page.locator(".app-bar .omnibox").isVisible();
            tests.management_height = await page.locator(".app-bar").evaluate(e => e.offsetHeight === parseFloat(getComputedStyle(e).getPropertyValue("--appbar")));
            tests.library_highlight = await page.locator(".wb-switch .library-switch:not([open])").count() === 1 &&
              await page.locator(".wb-switch a[aria-current]").count() === 1;
          }
        } else if (view === "sync_hub") {
          tests.sync_back_link = await page.locator('#page-root .detail-actions a').count() ===
            Number(this.size.type !== 'desktop');
          const drawers = page.locator(".mount-edit-drawer > summary");
          await page.locator('.hub-toolbar a[href="#add-mount"]').click();
          await page.locator("#add-mount[open]").waitFor();
          await page.locator("#m-mode").selectOption("rw");
          tests.mount_permissions = (await page.locator("#m-mode-hint").innerText()).includes("允许写入") &&
            await page.locator("#add-mount input[name^=layer_]:checked").count() === 3;
          await page.locator("#m-mode").selectOption("ro");
          tests.mount_readonly = (await page.locator("#m-mode-hint").innerText()).includes("仅从团队库读取");
          await page.locator('#add-mount > summary').click();
          tests.vault_config = await page.locator("#vault-settings [name=auto_sync]").inputValue() === "false";
          if (this.size.type === "desktop") await this.syncNotices();
          tests.one_disclosure = await drawers.evaluateAll(items => items.length > 0 && items.every(e =>
            getComputedStyle(e).display === "flex" && getComputedStyle(e, "::after").content !== "none" && !/[▾⌄▶]/u.test(e.textContent)
          ));
        } else if (view === "index") {
          const menu = page.locator(".rule-reader .doc-toc");
          const jump = menu.locator(".toc-jump");
          const open = await jump.getAttribute("aria-expanded");
          await jump.click();
          tests.rules_outline = await jump.getAttribute("aria-expanded") !== open;
          await page.locator('.detail-actions a[href*="raw=1"]').click();
          tests.rules_raw = await page.locator(".rule-reader pre.markdown-raw").innerText().then(v => v.includes("##"));
          await page.locator('.detail-actions a[href*="view=index"]').click();
          tests.rules_reader = await page.locator(".rule-reader .prose").waitFor().then(() => true);
        } else if (view === "activity") {
          tests.recent_titles = await page.locator(".activity-cols").evaluate(e =>
            !!e.querySelector("a") && !e.innerText.includes(".md") &&
              [...e.querySelectorAll("section")].every(s => s.querySelector("li"))
          );
        }
      });
    }
  }

  async create() {
    const { page, editor, report: { tests } } = this;
    const title = "验收记录 " + this.key;
    const body = "这是一条由自动化操作创建的范围测试记录。";
    await this.go();
    await this.createLink.click();
    const metrics = await this.capture("new");
    if (await page.locator(".wb-rail").isVisible()) {
      tests.editor_activity = (await page.locator(".wb-device").innerText()).includes("7 天活跃 2 端");
    } else if (this.size.width === 390) {
      await page.setViewportSize({width: 1100, height: 740});
      await page.locator(".wb-device:not([aria-busy])").waitFor();
      tests.editor_after_resize = (await page.locator(".wb-device").innerText()).includes("7 天活跃 2 端");
      await page.setViewportSize({width: this.size.width, height: this.size.height});
    }
    tests.clean_editor = await page.evaluate(() => !window.__umemUi.hasDraft());
    tests.show_save = metrics.saveVisible;
    tests.show_body = metrics.editorVisible;
    tests.single_focus = await editor.locator("#title").evaluate(e => {
      e.focus();
      const style = getComputedStyle(e);
      return style.outlineStyle === "solid" && style.outlineWidth === "2px" &&
        style.borderColor === "rgba(0, 0, 0, 0)" && style.boxShadow === "none" &&
        style.backgroundColor === getComputedStyle(document.querySelector("#body")).backgroundColor;
    });
    tests.scope_default = await editor.evaluate(form => {
      const fields = new FormData(form);
      return fields.get("memory_scope") === "local" && fields.get("library") === "primary";
    });
    if (this.size.type === "desktop") {
      const scope = editor.locator("[name=memory_scope]");
      const jump = editor.locator("[data-jump-properties]");
      const compact = this.size.width <= 1130;
      tests.editor_scope_visible = await (compact ? jump : scope).evaluate(control => {
        const rect = control.getBoundingClientRect();
        return rect.top >= 0 && rect.bottom <= innerHeight && control.contains(
          document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
      });
      if (compact) {
        await jump.click();
        tests.editor_scope_focus = await scope.evaluate(e => e === document.activeElement);
        await scope.selectOption("global");
        tests.editor_scope_change = (await jump.textContent()).includes("跨环境通用");
        await scope.selectOption("local");
        tests.editor_scope_restore = (await jump.textContent()).includes("仅当前环境") &&
          !await page.evaluate(() => window.__umemUi.hasDraft());
      }
    }
    await editor.locator("#title").fill(title);
    await editor.locator("textarea#body").fill(body);
    if (this.size.type === "desktop") {
      const field = editor.locator("#body");
      await field.selectText();
      await field.press("Control+b");
      tests.editor_bold = await field.inputValue() === "**" + body + "**";
      await field.fill(body);
    }
    const initialCount = await editor.locator("#editor-metrics").textContent();
    const split = editor.locator("[data-editor-tab=split]");
    const wideEnough = await editor.evaluate(e => e.clientWidth >= 820);
    tests.split_available = await split.isVisible() === wideEnough;
    const loaded = page.waitForResponse(r => new URL(r.url()).pathname === "/preview_markdown");
    await (wideEnough ? split : editor.locator("[data-editor-tab=preview]")).click();
    const preview = await (await loaded).json();
    tests.semantic_preview = !("html" in preview) && preview.content.blocks.length > 0 && preview.chars === [...body].length;
    await editor.locator("#editor-preview article").waitFor();
    tests.preview_counter = initialCount === await editor.locator("#editor-metrics").textContent();
    tests.preview_layout = (await editor.locator("#editor-preview").innerText()).includes(body) &&
      (await editor.locator("#body").isVisible()) === wideEnough;
    if (wideEnough && this.size.type === "desktop") {
      const example = "## Draft\n\n<em>literal</em> 🚀";
      await editor.locator("#body").fill(example);
      await editor.locator("#editor-preview h2").filter({hasText:"Draft"}).waitFor();
      tests.split_text_only = !await editor.locator("#editor-preview em").count() &&
        (await editor.locator("#editor-preview").textContent()).includes("<em>literal</em>");
      await editor.locator("#body").fill(body);
    }
    await editor.locator("[data-editor-tab=write]").click();
    tests.preview_keeps_draft = await editor.locator("#body").inputValue() === body &&
      await page.evaluate(() => window.__umemUi.hasDraft());
    const submit = page.locator('button[type=submit][form="memory-editor"]:visible');
    tests.form_target = await submit.evaluate(e => e.form && new URL(e.form.action).pathname === "/save");
    if (this.size.type === "desktop" && this.size.width === 1140) {
      // A rejected save must keep the draft, re-enable the action and never trigger a hidden retry.
      let attempts = 0;
      const match = url => url.pathname === "/save";
      await page.route(match, route => {
        attempts++;
        this.rejectedSave = route.request();
        return route.fulfill({status:409, json:{error:"请刷新页面后重试。"}});
      });
      try {
        await editor.locator("#body").press("Control+s");
        await page.locator("#feedback[role=alert]").waitFor();
        tests.retained_draft = !!tests.rejected_save && await editor.locator("#body").inputValue() === body &&
          await submit.isEnabled() && await page.evaluate(() => window.__umemUi.hasDraft()) && attempts === 1;
      } finally {
        await page.unroute(match);
      }
    }
    const before = page.url();
    await submit.click();
    await page.waitForURL(url => url.href !== before && url.searchParams.has("notice"));
    await this.capture("created");
    tests.create = (await page.locator("body").innerText()).includes(body) && !(await editor.count());
    for (const scope of ["global", "local"]) {
      await page.locator(".inspector-scope").click();
      await page.locator(".scope-confirm button[value='" + scope + "']").click();
      await page.waitForURL(url => url.searchParams.get("notice") === "scope_" + scope);
      tests["confirmed_" + scope] = (await page.locator(".inspector-full").innerText()).includes(body) &&
        (await page.locator(".inspector-scope").innerText()).includes(scope === "global" ? "通用" : "仅本");
    }
    await this.go({ env: "local", q: title });
    tests.saved_locally = await this.entries.filter({ hasText: title }).count() === 1;
    await this.go({ env: "global", q: title });
    tests.not_global = await this.entries.filter({ hasText: title }).count() === 0;
  }

  async reviewQueue() {
    const { page, report: { tests } } = this;
    await this.go({ lens: "attention" });
    await page.locator(".wb-task").click();
    await page.locator(".l0-edit-details summary").click();
    const edited = "需明确核对目标文件和接收人后，再决定是否覆盖。";
    const body = page.locator(".l0-edit-details textarea");
    const original = await body.inputValue();
    await body.fill(edited);
    await body.fill(original);
    tests.reverted_review = !await page.evaluate(() => window.__umemUi.hasDraft());
    await body.fill(edited);
    tests.proposal_draft = await page.evaluate(() => window.__umemUi.hasDraft());
    await page.locator(".l0-edit-details button").click();
    const approval = page.getByRole("button", {name:"批准修订并生效"});
    await approval.waitFor();
    tests.preview = (await page.locator(".review-card .diff-view").innerText()).includes(edited) &&
      await page.evaluate(() => window.__umemUi.hasDraft());
    await this.capture("preview");
    await page.locator('[data-language-choice="en"]').evaluate(e => e.click());
    tests.translated_review = await page.getByRole("button", {name:"Approve revision"}).isVisible() &&
      (await page.locator(".review-card .diff-view").innerText()).includes(edited) &&
      await body.inputValue() === edited;
    await page.locator('[data-language-choice="zh-CN"]').evaluate(e => e.click());
    const toggle = page.locator(".l0-edit-details summary");
    await toggle.click();
    await body.fill(edited + " Changed.");
    await toggle.click();
    tests.outdated_review = await approval.isDisabled();
    await toggle.click();
    await body.fill(edited);
    await toggle.click();
    tests.restored_review = await approval.isEnabled() && await page.evaluate(() => window.__umemUi.hasDraft());
    await approval.click();
    await page.waitForURL(url => url.searchParams.get("notice") === "l0_approved");
    await page.locator("#detail-title").filter({hasText:"访谈整理进展"}).waitFor();
    tests.approve = await page.locator(".wb-task").count() === 0 &&
      await page.locator(".review-prompt").isVisible() &&
      await page.locator('[data-count="attention"]').textContent() === "1";
    await this.go({topic: "constraints/confirm-overwrite.md"});
    tests.revised_content = (await page.locator(".wb-body").innerText()).includes(edited);
    await this.go({lens: "attention"});
    await this.entries.filter({hasText: "访谈整理进展"}).click();
    await page.locator("#detail-title").filter({hasText:"访谈整理进展"}).waitFor();
    await page.locator('form[action^="/verify_topic"] button').click();
    await page.waitForURL(url => url.searchParams.get("notice") === "topic_verified");
    tests.cleared = !await this.entries.count() && !await page.locator(".wb-task").count() &&
      await page.locator('[data-count="attention"]').textContent() === "" &&
      (await page.locator(".wb-placeholder").textContent()).includes("已处理完毕");
  }

  async importDraft() {
    const { page, report: { tests } } = this;
    const title = "导入测试 " + this.key;
    const text = "带有人工修订的待确认正文 " + this.key;
    await this.go({ view: "memory_import", client: "gemini" });
    const paste = page.locator('.import-review form.edit-form:has(input[value="text"])');
    const file = paste.locator("[data-import-file]");
    tests.file_empty = await page.locator(".import-queue .empty .art").isVisible();
    await file.setInputFiles({name:"wrong.ext", mimeType:"text/plain", buffer:Buffer.from("wrong file")});
    tests.file_rejected = await file.inputValue() === "" && await paste.locator("textarea").inputValue() === "";
    await file.evaluate(input => {
      const transfer = new DataTransfer();
      const sample = new File(["from disk"], "example.md");
      sample.arrayBuffer = () => new Promise(resolve => {
        window.finishFileTest = () => resolve(new TextEncoder().encode("from disk").buffer);
      });
      transfer.items.add(sample);
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", {bubbles:true}));
    });
    await paste.locator("textarea").fill("while loading");
    await page.evaluate(() => window.finishFileTest());
    tests.file_draft = await paste.locator("textarea").inputValue() === "while loading" &&
      await paste.locator("button[type=submit]").isEnabled();
    await paste.locator("textarea").fill("");
    await file.setInputFiles({name:"example.md", mimeType:"text/markdown", buffer:Buffer.from("from disk")});
    await paste.locator("button[type=submit]:enabled").waitFor();
    tests.file_import = await paste.locator("textarea").inputValue() === "from disk" &&
      await paste.locator('input[name="title"]').inputValue() === "example";
    await paste.locator('input[name="title"]').fill(title);
    await paste.locator("textarea").fill(text);
    tests.paste_guard = await page.evaluate(() => window.__umemUi.hasDraft());
    await paste.locator('button[type="submit"]').click();
    await page.waitForURL(url => url.searchParams.get("notice") === "import_pending");
    // Mutate the native control as soon as the module inserts it. Draft
    // comparisons must always use the original server defaults.
    await page.addInitScript(() => {
      const observer = new MutationObserver(() => {
        const field = document.querySelector('.import-review form:has(input[value="approve"]) textarea');
        if (field) {
          observer.disconnect();
          field.value += " 提前输入";
        }
      });
      observer.observe(document, {childList:true, subtree:true});
    });
    await page.locator(".import-review .entry-list a").filter({ hasText: title }).click();
    await page.waitForLoadState("load");
    const review = page.locator('.import-review form.edit-form:has(input[value="approve"])');
    tests.early_draft = await page.evaluate(() => window.__umemUi.hasDraft());
    await review.locator("textarea").fill(text);
    tests.draft_reverted = await page.evaluate(() => !window.__umemUi.hasDraft());
    await review.locator("textarea").fill(text + " 已核对");
    tests.review_guard = await page.evaluate(() => window.__umemUi.hasDraft());
    await review.locator('label[for="layer-opt-L3"]').click();
    await review.locator('button[type="submit"]').click();
    await page.waitForURL(url => url.searchParams.get("notice") === "memory_import_approved");
    tests.review_save = (await page.locator("body").innerText()).includes(text + " 已核对");
  }

  async syncNotices() {
    const { page, report: { tests } } = this;
    // Intercept both endpoints. No remote repository is contacted by this exercise.
    // A prior version persisted even temporary errors in this tab's dismissal list.
    await page.evaluate(() => sessionStorage.setItem('dismissed-sync-jobs', '["submit-error"]'));
    await this.go({view:'sync_hub'});
    const setup = url => url.pathname === '/sync_setup';
    const jobs = url => url.pathname === '/sync_jobs';
    let count = 0, payload;
    let job = {id:'ui-demo', label:'<b>保存</b>', state:'running', interactive:true};
    const submit = async route => {
      if (!this.rejectedSync) {
        this.rejectedSync = route.request();
        return route.fulfill({status:409, json:{error:'setup failure'}});
      }
      count++;
      payload = new URLSearchParams(route.request().postData());
      await route.fulfill({status:202, json:{id:job.id}});
    };
    const poll = route => route.fulfill({json:count ? [job] : []});
    const refresh = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    const card = page.locator('.sync-notice');
    await page.route(setup, submit);
    await page.route(jobs, poll);
    try {
      const form = page.locator('#personal-sync');
      await form.evaluate(el => el.open = true);
      await form.locator('[name=remote_url]').fill('https://git.invalid/demo.git');
      await form.locator('[name=after_save]').click();
      await card.filter({hasText:'setup failure'}).waitFor();
      tests.sync_error_after_upgrade = !!tests.rejected_sync && await card.getAttribute('data-state') === 'error';
      await card.locator('button').click();
      await form.locator('[name=after_save]').click();
      await card.filter({hasText:'GitHub'}).waitFor();
      tests.sync_payload = count === 1 && !!payload.get('csrf') && payload.get('after_save') === 'sync' &&
        payload.get('target_library') === 'personal' && !await card.locator('b,button').count();
      job = {...job, state:'conflict', link:'/?library=sample&view=conflicts#feedback'};
      await refresh();
      await card.locator('button').waitFor();
      tests.sync_conflict = await card.locator('a').getAttribute('href') === job.link &&
        (await card.innerText()).includes('<b>保存</b>');
      await card.locator('button').click();
      const again = page.waitForResponse(response => jobs(new URL(response.url())));
      await refresh();
      await (await again).finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      tests.sync_dismissed = !await card.count() && count === 1;
    } finally {
      await page.unroute(setup, submit);
      await page.unroute(jobs, poll);
    }
  }

  async commands() {
    const { page, report: { tests } } = this;
    const input = page.locator('.cmdk-dialog[open] input');
    const active = page.locator('.cmdk-item[aria-selected=true]');
    const open = async () => {
      await page.locator('.omnibox').click();
      await active.waitFor();
    };
    await this.go({library:'design'});
    await open();
    tests.palette_readonly = await input.evaluate(el => el === document.activeElement) &&
      !await page.locator('.cmdk-item[href*="view=new"]').count() &&
      await page.locator('.cmdk-item[data-kind=action]').evaluateAll(items =>
        items.length >= 3 && items.every(item => new URL(item.href).searchParams.get('library') === 'design'));
    await page.keyboard.press('ArrowUp');
    tests.palette_wrap = await active.evaluate(el => el.matches(':last-child') &&
      el.id === document.querySelector('.cmdk-input').getAttribute('aria-activedescendant'));
    await page.keyboard.press('Escape');
    tests.palette_restore = await page.locator('.omnibox:focus').isVisible();
    await this.go();
    await open();
    const target = page.url();
    await input.fill('青禾');
    await input.press('Enter');
    await page.locator('.cmdk-item .search-mark').first().waitFor();
    tests.palette_no_stale = target === page.url() &&
      await active.locator('.search-mark').first().innerText() === '青禾';
    const commands = url => url.pathname === '/api/commands';
    await page.route(commands, route => {
      this.unmountedCommand = route.request();
      return route.fulfill({status:404, json:{error:'unknown_library'}});
    }, {times:1});
    await input.fill('x');
    await page.locator('.cmdk-empty').filter({hasText:'记忆库已变化'}).waitFor();
    tests.palette_changed = !!tests.palette_missing && !await active.count() && await input.getAttribute('aria-activedescendant') === null;
    await input.fill('客户端接入');
    await page.locator('.cmdk-item[data-kind="action"][href*="view=clients"]').waitFor();
    await page.keyboard.press('Escape');
  }

  async language() {
    const { page, report: { tests } } = this;
    const select = async lang => {
      await page.locator(".view-options").click();
      const button = page.locator(`[data-language-choice="${lang}"]`);
      await button.click();
      const pressed = await button.getAttribute("aria-pressed");
      await page.keyboard.press("Escape");
      return pressed === "true";
    };
    await this.go({ topic: "projects/case-11.md" });
    await page.locator(".prose").waitFor();
    // Use exact UI strings as document data to catch accidental translation.
    const sample = () => page.evaluate(() => [
      document.querySelector("#detail-title").textContent,
      document.querySelector(".inspector-brief p").textContent,
      document.querySelector(".prose").textContent,
    ]);
    await page.evaluate(() => {
      document.querySelector("#detail-title").textContent = "删除";
      document.querySelector(".inspector-brief p").textContent = "保存";
      document.querySelector(".prose").innerHTML = "<h2>新建</h2><p>复制</p>";
    });
    const before = await sample();
    const copy = page.locator('.wb-reader-head [data-copy-target]');
    if (this.size.type === 'desktop') {
      await page.evaluate(() => {
        // A document click has no element target. Delegates should ignore it.
        document.dispatchEvent(new MouseEvent('click'));
        window.copyCount = 0;
        window.umemDesktop.copyText = async value => {
          window.copyCount++;
          window.copiedBody = value;
          return true;
        };
      });
      // Two clicks while the desktop bridge is resolving must copy only once.
      await copy.evaluate(button => { button.click(); button.click(); });
      await copy.filter({hasText:"已复制"}).waitFor({state:'attached'});
    }
    tests.locale_switch = await select("en") && await page.locator("html").getAttribute("lang") === "en" &&
      await page.locator(".view-options").getAttribute("aria-label") === "Display & shortcuts";
    const updateControl = this.size.type === 'desktop' ? '.rail-ver-btn' : '#cli-update-check';
    tests.locale_update = await page.locator(updateControl).textContent() === 'Check for updates';
    tests.locale_library = await page.locator('.trail-library').textContent() === 'Local library' &&
      await page.locator('.library-switch summary span').textContent() === 'Local library' &&
      await page.locator('.wb-views .wb-library').getAttribute('data-label') === 'Available';
    tests.locale_navigation = await page.locator('.wb-rail-scroll a').evaluateAll(links =>
      links.length > 0 && links.every(el => el.dataset.label === el.querySelector('span').textContent) &&
      links.some(el => el.dataset.label === 'Activity'));
    if (this.size.type === 'desktop') {
      tests.locale_scopes_fit = await page.locator('.memory-scopes').evaluate(group => {
        const labels = [...group.querySelectorAll('a')].map(item => {
          const range = document.createRange();
          range.selectNodeContents(item);
          return {text:range.getBoundingClientRect(), bounds:item.getBoundingClientRect(),
            fits:item.scrollWidth <= item.clientWidth};
        });
        return labels.length === 4 && group.scrollWidth <= group.clientWidth &&
          labels.every(({text, bounds, fits}, i) => fits && text.width > 0 &&
            text.left >= bounds.left && text.right <= bounds.right &&
            (!i || text.left - labels[i-1].text.right >= 3));
      });
      tests.rail_update_label = await page.locator('.wb-bottom .rail-ver-btn').evaluate(button =>
        button.title === button.textContent && getComputedStyle(button).whiteSpace === 'nowrap' &&
        button.scrollWidth <= button.clientWidth &&
        button.getBoundingClientRect().height < parseFloat(getComputedStyle(button).lineHeight) * 1.5);
      const zoom = page.locator('.reader-zoom');
      await zoom.click();
      tests.zoom_english = await zoom.getAttribute('aria-label') === 'Exit focus mode (Esc)';
      await page.locator('[data-language-choice="zh-CN"]').evaluate(e => e.click());
      tests.zoom_switch = await zoom.getAttribute('title') === '退出专注阅读 (Esc)' &&
        await zoom.getAttribute('aria-pressed') === 'true';
      await page.locator('[data-language-choice="en"]').evaluate(e => e.click());
      await page.keyboard.press("Escape");
      tests.zoom_exit = await zoom.getAttribute('title') === 'Focus mode' &&
        await zoom.getAttribute('aria-pressed') === 'false';
      await copy.filter({hasText:/^Copy$/}).waitFor({state:'attached'});
      tests.copy_binding = await copy.getAttribute('aria-label') === 'Copy text' &&
        !await copy.getAttribute('aria-labelledby') &&
        await page.evaluate(() => window.copyCount === 1 &&
          window.copiedBody === document.getElementById("copy-markdown-source").value);
    }
    tests.locale_content = JSON.stringify(before) === JSON.stringify(await sample());
    await this.go({view:'clients', notice:'session_saved'});
    tests.locale_feedback = (await page.title()) === 'Clients · Unified Memory' &&
      (await page.locator('#feedback').textContent()).includes('Session search settings saved.');
    await this.go({view:'clients', notice:'__proto__'});
    tests.locale_unknown = !await page.locator('#feedback').count();
    await this.go({library:'design', view:'new'});
    const blocked = async label => (await page.title()).startsWith(label+' · ') &&
      await page.locator('.trail-current').textContent() === label &&
      await page.locator('#detail-title').textContent() === label &&
      !await page.locator('body.editing-memory,#memory-editor').count();
    tests.locale_blocked = await blocked('Unable to edit entry') &&
      await select('zh-CN') && await blocked('无法编辑条目') && await select('en') && await blocked('Unable to edit entry');
    await this.go();
    tests.locale_persisted = await page.locator("#filter-q").getAttribute("placeholder") === "Search memories…";
    await this.entries.first().click();
    await page.locator("#brief-title").waitFor();
    tests.locale_reader = (await page.locator("#brief-title").textContent()).includes("Summary");
    await this.screenshot("english");
    if (this.size.type === "desktop") {
      await page.waitForURL(url => ['entry','topic'].some(key => url.searchParams.has(key)));
      const readerTitle = await page.title();
      await page.goBack();
      await page.waitForFunction(() => document.title === 'Library · Unified Memory');
      await page.goForward();
      await page.waitForFunction(title => document.title === title, readerTitle);
      tests.locale_history = readerTitle !== 'Library · Unified Memory' &&
        readerTitle.startsWith((await page.locator('#detail-title').innerText()).trim());
    }
    await this.go({tab:"skills", notice:"skill_enabled"});
    const receipt = page.locator("#feedback");
    tests.skill_receipt = await receipt.innerText() === "Skill enabled and synced to connected clients." &&
      await select("zh-CN") && await receipt.innerText() === "技能已启用并同步到已连通客户端。" &&
      await select("en") && await receipt.innerText() === "Skill enabled and synced to connected clients.";
    await this.go({tab:"skills", notice:"skill_disabled"});
    tests.skill_disabled = await receipt.innerText() === "Skill disabled and removed from connected clients.";
    if (this.size.type === "desktop") {
      const {postUpgradeNotice} = require("../desktop/updater.cjs");
      await page.evaluate(notice => window.showUpdate({status:"idle", notice}), postUpgradeNotice('0.1.51','0.1.50','verified'));
      const update = page.locator('#app-update-banner');
      const noticeText = await update.innerText();
      tests.locale_receipt = noticeText.includes('Update complete') && noticeText.includes('reconnect MCP') &&
        noticeText.includes('Classic and Bento') && noticeText.includes('connected sources across projects') &&
        noticeText.includes('disable it in Clients') && !noticeText.includes('更新完成');
      await update.getByText('Got it').click();
      await page.keyboard.press("Control+k");
      await page.locator(".cmdk-input").fill("Local library");
      const local = page.locator('.cmdk-item[data-kind="action"] .cmdk-item-sub');
      await local.first().waitFor();
      tests.palette_local = (await local.allTextContents()).join('|') === 'Write to Local library|Local library';
      await page.locator(".cmdk-input").fill("Sharing & Git");
      const command = page.locator('.cmdk-item[data-kind="action"][href*="view=sync_hub"]');
      await command.waitFor();
      tests.palette_en = await command.locator(".cmdk-item-title").innerText() === "Sharing & Git sync";
      await page.keyboard.press("Enter");
      await page.waitForURL(url => url.searchParams.get('view') === 'sync_hub');
    }
    await this.go({ view:"new" });
    const field = this.editor.locator("#body");
    const draft = "新建\n\n# 保存\n\nDraft";
    await field.fill(draft);
    const scope = this.editor.locator('[data-jump-properties] span');
    const jump = this.editor.locator('[data-jump-properties]');
    const initialScope = await scope.textContent();
    const initialDescription = await jump.getAttribute('aria-description');
    tests.locale_draft = await select("zh-CN") && await field.inputValue() === draft &&
      await page.evaluate(() => window.__umemUi.hasDraft()) &&
      await page.locator(".view-options").getAttribute("aria-label") === "显示与快捷键";
    tests.locale_draft_scope = initialScope === 'This environment only' && await scope.textContent() === '仅当前环境' &&
      initialDescription === 'Go to environment settings' && await jump.getAttribute('aria-description') === '跳到适用环境设置';
    await field.fill("");
    tests.locale_auto = await select("auto") && await page.evaluate(() =>
      document.documentElement.lang === (/^zh(?:-|$)/i.test(navigator.language) ? "zh-CN" : "en"));
    await select("zh-CN");
  }

  async theme() {
    const { page, report: { tests } } = this;
    await this.go({ view: "new" });
    const field = this.editor.locator("#body");
    const draft = "未保存的草稿";
    await field.fill(draft);
    const appearance = () => page.evaluate(() => {
      const { theme, tone } = document.documentElement.dataset;
      const choice = document.querySelector('[data-theme-choice][aria-pressed=true]');
      return { theme, tone, selected: choice?.dataset.themeChoice,
        color: getComputedStyle(document.querySelector(".wb-rail")).backgroundColor };
    });
    const original = await appearance();
    await page.locator(".view-options").click();
    await page.locator('[data-theme-choice="bento"]').click();
    const bento = await appearance();
    tests.theme_live = bento.theme === "bento" && bento.selected === "bento" &&
      bento.tone === original.tone && bento.color !== original.color;
    const choices = page.locator(".setting-pills:has([data-theme-choice])");
    const selectedIsVisible = group => {
      const selected = getComputedStyle(group.querySelector('[aria-pressed="true"]'));
      const other = getComputedStyle(group.querySelector('[aria-pressed="false"]'));
      return getComputedStyle(group, "::before").content === "none" &&
        selected.backgroundColor !== other.backgroundColor && selected.backgroundColor !== selected.color &&
        group.scrollWidth <= group.clientWidth + 1;
    };
    // Exercise more choices than the sliding track supports without adding a real theme.
    await choices.evaluate(group => {
      const extra = group.cloneNode(false);
      extra.id = "test-many-themes";
      for (const name of ["Classic", "Bento", "Ocean", "Mint", "Slate"]) {
        const button = document.createElement("button");
        button.textContent = name;
        button.setAttribute("aria-pressed", String(name === "Slate"));
        extra.append(button);
      }
      group.after(extra);
    });
    const extra = page.locator("#test-many-themes");
    tests.theme_many_options = await extra.evaluate(selectedIsVisible);
    await extra.evaluate(group => group.remove());
    const outlinedOptions = group => [...group.querySelectorAll("button,a")].every(item => {
      const style = getComputedStyle(item);
      return parseFloat(style.borderWidth) >= 1 && style.borderStyle === "solid";
    });
    await page.emulateMedia({forcedColors: "active"});
    try {
      tests.theme_forced_colors = await choices.evaluate(selectedIsVisible);
      tests.theme_forced_borders = await choices.evaluate(outlinedOptions);
    } finally {
      await page.emulateMedia({forcedColors: "none"});
    }
    tests.theme_draft = await field.inputValue() === draft && await page.evaluate(() => window.__umemUi.hasDraft());
    await page.keyboard.press("Escape");
    await field.fill("");
    await this.go({ topic: "projects/case-11.md" });
    tests.theme_restored = (await appearance()).color === bento.color;
    await this.capture("bento");
    // A narrow reader replaces the list. Navigate back to the actual scope links.
    await this.go();
    await page.emulateMedia({forcedColors: "active"});
    try {
      tests.theme_forced_links = await page.locator(".memory-scopes").first().evaluate(group => {
        const on = getComputedStyle(group.querySelector("a[aria-current]"));
        const off = getComputedStyle(group.querySelector("a:not([aria-current])"));
        return on.backgroundColor !== off.backgroundColor && on.backgroundColor !== on.color &&
          on.outlineStyle === "none" && parseFloat(off.borderWidth) >= 1 && off.borderStyle === "solid";
      });
      const scope = page.locator(".memory-scopes a").first();
      await scope.focus();
      await page.keyboard.press("Tab");
      tests.theme_forced_focus = await page.locator(".memory-scopes").first().evaluate(group => {
        const focused = group.querySelector(":focus-visible");
        const selected = group.querySelector("[aria-current]");
        if (!focused || focused === selected) return false;
        const ring = getComputedStyle(focused);
        return ring.outlineStyle === "solid" && parseFloat(ring.outlineWidth) >= 2 &&
          parseFloat(ring.outlineOffset) > 0 && getComputedStyle(selected).outlineStyle === "none";
      });
      await this.go({ view: "clients" });
      await page.locator("[data-edit-defaults]").click();
      const presets = page.locator(".setup-presets").first();
      await presets.locator("button").first().click();
      tests.theme_forced_presets = await presets.evaluate(selectedIsVisible) &&
        await presets.evaluate(outlinedOptions);
      await page.locator(".setup-close").click();
    } finally {
      await page.emulateMedia({forcedColors: "none"});
    }
    await page.locator(".view-options").click();
    await page.locator('[data-theme-choice="classic"]').click();
    tests.theme_classic = JSON.stringify(await appearance()) === JSON.stringify(original);
  }

  finish() {
    const { metrics, tests, errors } = this.report;
    const failed = Object.keys(tests).filter(k => !tests[k]);
    const summary = {
      key: this.key, shown: metrics.list?.shown, checks: Object.keys(tests).length, failed, errors,
      passed: !failed.length && !errors.length,
    };
    writeJSON(this.key, this.report);
    console.log(JSON.stringify(summary));
    return summary;
  }
}

async function main() {
  let chromium;
  try {
    ({ chromium } = require("playwright-core"));
  } catch (error) {
    console.error("Install playwright-core or set NODE_PATH to the directory containing it.");
    throw error;
  }
  const executable = executablePath || (process.env.PLAYWRIGHT_BROWSERS_PATH && chromium.executablePath());
  const browser = await chromium.launch({
    headless: true,
    ...(executable ? { executablePath: executable } : { channel: "chrome" }),
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    const scenarios = await Promise.all(sizes.map(async size => {
      const page = await browser.newPage({
        viewport: { width: size.width, height: size.height }, colorScheme: size.dark ? "dark" : "light",
        reducedMotion: "reduce", serviceWorkers: "block", hasTouch: size.width <= 540,
      });
      // Exercise the Mac CSS and updater state, without creating a native window.
      if (size.type === "desktop") await page.addInitScript(() => {
        Object.defineProperty(navigator, "platform", {value: "MacIntel"});
        window.umemDesktop = {
          onUpdateState(listener) { window.showUpdate = listener; },
          async dismissNotice() { return {currentVersion: "1.2.3", status: "idle"}; },
          async getUpdateState() { return { currentVersion: "1.2.3", status: "idle" }; },
        };
      });
      return new Scenario(page, size);
    }));
    // All windows share the same libraries. Finish list checks before changing the corpus.
    await Promise.all(scenarios.map(scenario => scenario.browse()));
    await scenarios[0].step("reviewQueue", () => scenarios[0].reviewQueue());
    for (const scenario of scenarios) {
      await scenario.step("create", () => scenario.create());
      await scenario.step("import", () => scenario.importDraft());
    }
    await Promise.all(scenarios.map(scenario => scenario.step("language", () => scenario.language())));
    await Promise.all(scenarios.map(scenario => scenario.step("theme", () => scenario.theme())));
    const results = scenarios.map(scenario => scenario.finish());
    const passed = results.every(result => result.passed);
    writeJSON("summary", { passed, browser: browser.version(), results });
    if (!passed) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
