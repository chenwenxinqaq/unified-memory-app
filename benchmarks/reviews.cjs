// Invoked only by reviews.py, using synthetic data and isolated local manager processes.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright-core");

const [output, desktop, web, executablePath] = process.argv.slice(2);
const report = { checks: [], errors: [] };
const proposal = ".wb-task[data-review=proposal]";
const merge = ".wb-task[data-review=upkeep]";
const reminder = ".entry-link[href*='stale.md']";
const queue = ".memory-column-results :is(.entry-link,.wb-task)";
const card = ".wb-document .review-card";
const editor = ".l0-edit-details";
const query = (base, fields = {}) => base + "?" + new URLSearchParams({lens: "attention", ...fields});
const shot = (page, name) => page.screenshot({path: path.join(output, name + ".png"), animations: "disabled"});

function check(name, condition) {
  assert.ok(condition, name);
  report.checks.push(name);
}

async function pageFor(browser, base, width = 1140) {
  const page = await browser.newPage({
    viewport: { width, height: width < 720 ? 844 : 790 },
    serviceWorkers: "block", reducedMotion: "reduce",
  });
  page.setDefaultTimeout(7000);
  page.on("pageerror", error => report.errors.push("JavaScript: " + error.message));
  await page.route("**/*", route =>
    route.request().url().startsWith(base) ? route.continue() : route.abort()
  );
  return page;
}

async function expectCount(page, count, name) {
  await page.locator(queue).first().waitFor();
  const badge = page.locator('[data-count="attention"]');
  const header = page.locator(".wb-list-head span[aria-live]");
  check(name, await page.locator(queue).count() === count &&
    await badge.textContent() === String(count) && (await header.textContent()).trim() === count + " 条");
}

async function changedMetadata(page, label, before, after) {
  const row = page.locator(".review-metadata .changed").filter({has: page.locator("dt", {hasText: label})});
  await row.waitFor();
  const diff = await page.locator(".review-card .diff-view").boundingBox();
  const box = await row.boundingBox();
  check("highlight " + label, box.y + box.height <= diff.y &&
    (await row.locator(".review-before").innerText()).includes(before) &&
    (await row.locator(".review-after").innerText()).includes(after) &&
    await row.evaluate(e => getComputedStyle(e).backgroundColor !== "rgba(0, 0, 0, 0)"));
}

async function openProposal(page, title) {
  const link = page.locator(proposal).filter({hasText: title});
  await link.click();
  await page.locator(".review-head h2").filter({hasText: title}).waitFor();
  await page.waitForURL(url => url.searchParams.has("proposal"));
}

async function draftChecks(page) {
  await page.goto(query(desktop));
  await expectCount(page, 4, "two proposals, one merged reminder and one duplicate pair");
  await openProposal(page, "文件外发检查");
  await changedMetadata(page, "适用范围", "仅本机", "跨环境通用");
  await changedMetadata(page, "有效期", "2099-05-31", "2099-12-31");
  await changedMetadata(page, "检索摘要", "确认收件人", "确认收件人和附件");
  check("unchanged L0 line stays neutral", await page.locator(".diff-ctx").filter({hasText: "核对收件人。"}).count() === 1);
  await shot(page, "scope-expiry");
  const route = new URL(page.url()).search;
  await page.locator(editor + " summary").click();
  const input = page.locator(editor + " textarea");
  const draft = "未保存的修订，请勿丢失。";
  await input.fill(draft);
  check("draft disables direct approval", await page.locator(".review-actions .btn-primary").isDisabled());

  async function cancel(name, attempt) {
    const prompted = page.waitForEvent("dialog", {timeout: 3500}).then(async dialog => {
      const valid = dialog.type() === "confirm" && dialog.message().includes("修订");
      await dialog.dismiss();
      return valid;
    });
    const [valid] = await Promise.all([prompted, attempt()]);
    // Chromium delivers the dismissal before the popstate handler restores the URL.
    await page.waitForURL(url => url.search === route);
    check("cancel " + name + " retains draft and route", valid && new URL(page.url()).search === route &&
      await input.inputValue() === draft && await page.evaluate(() => window.__umemUi.hasDraft()));
  }
  await cancel("switch", () => page.locator(merge).click());
  await cancel("search", () => page.locator("#filter-q").fill("other"));
  check("cancelled search restores query", await page.locator("#filter-q").inputValue() === "");
  await cancel("history back", () => page.evaluate(() => history.back()));
  check("draft is not stashed in storage", await page.evaluate(() =>
    !JSON.stringify([localStorage, sessionStorage]).includes("未保存")));
  page.once("dialog", dialog => dialog.accept());
  await page.locator(merge).click();
  await page.locator(".review-links").waitFor();
  check("confirmed discard releases draft", !await page.evaluate(() => window.__umemUi.hasDraft()));
}

async function simultaneousDrafts(page) {
  await page.goto(desktop + "?view=l0_review");
  const rows = page.locator(".l0-review-panel .review-card");
  await rows.nth(1).waitFor();
  for (const i of [0, 1]) {
    await rows.nth(i).locator(editor + " summary").click();
    await rows.nth(i).locator("textarea").fill("未保存的草稿 " + i);
  }
  await rows.first().locator(".edit-form button").click();
  const preview = rows.first().locator("input[name=preview_digest]");
  await preview.waitFor({state: "attached"});
  check("local preview preserves both drafts", await page.locator(".review-card[data-draft]").count() === 2 &&
    await rows.nth(1).locator("textarea").inputValue() === "未保存的草稿 1");
  let writes = 0;
  page.on("request", req => { if (req.method() === "POST") writes++; });
  // Keep the first card's reviewed draft, and decline discarding the second.
  const prompted = page.waitForEvent("dialog", {timeout: 3500}).then(async dialog => {
    const valid = dialog.type() === "confirm";
    await dialog.dismiss();
    return valid;
  });
  const [confirmed] = await Promise.all([prompted, rows.first().locator(".review-actions .btn-primary").click()]);
  await shot(page, "two-drafts");
  check("cancel approval keeps the other draft", confirmed && writes === 0 &&
    !await rows.first().evaluate(e => e.inert) && await preview.count() === 1 &&
    (await rows.first().locator(".diff-view").innerText()).includes("未保存的草稿 0") &&
    await rows.nth(1).locator("textarea").inputValue() === "未保存的草稿 1");
}

async function approveOnce(page) {
  await page.goto(query(desktop));
  await openProposal(page, "文件外发检查");
  const form = page.locator(".review-actions form:has(.btn-primary)");
  const fields = await form.evaluate(e => Object.fromEntries(new FormData(e)));
  let posts = 0;
  const observe = req => {
    if (req.method() === "POST" && req.url() === desktop + "l0_review") posts++;
  };
  page.on("request", observe);
  await form.evaluate(e => { e.requestSubmit(); e.requestSubmit(); });
  await page.waitForURL(url => url.searchParams.get("notice") === "l0_approved");
  page.off("request", observe);
  check("rapid double submit sends one write", posts === 1);
  await expectCount(page, 3, "approval removes only its proposal");
  const replay = await page.request.post(desktop + "l0_review", {
    form: fields, headers: {Accept: "application/json"},
  });
  check("same receipt cannot apply twice", replay.status() === 409 && !!(await replay.json()).error);
}

async function narrowAndReadonly(page) {
  await page.goto(query(web));
  await openProposal(page, "文件外发检查");
  const back = page.locator(".reading-back");
  check("phone fallback", await back.isVisible() && !await page.locator(".wb-list").isVisible() &&
    await page.locator(card).isVisible() && await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await shot(page, "phone-proposal");
  await back.click();
  await page.locator(".wb-list").waitFor();
  await expectCount(page, 4, "phone list renders the full queue before counting proposals");
  check("phone returns to review list", new URL(page.url()).searchParams.get("lens") === "attention" &&
    await page.locator(proposal).count() === 2);
  await page.goto(query(web, {library: "team"}));
  await expectCount(page, 1, "readonly expiry counts once");
  await page.locator(reminder).click();
  await page.locator(".review-prompt").waitFor();
  check("readonly offers no edits", (await page.locator(".review-prompt").innerText()).includes("只读") &&
    !await page.locator(".wb-document form, .wb-document a[href*='edit_topic']").count());
  await page.locator(".review-prompt a[href*='upkeep=']").click();
  await page.locator(card).waitFor();
  check("readonly archive cannot be applied or dismissed", (await page.locator(card).innerText()).includes("只读") &&
    !await page.locator(".review-actions form, .review-actions button").count());
  await shot(page, "phone-readonly");
}

async function lostReply(page) {
  await page.goto(query(web));
  await openProposal(page, "清理前确认");
  let posts = 0, applied = false, release;
  const gate = new Promise(resolve => { release = resolve; });
  // Let the manager commit a real write, then hold its reply past the client's own timeout.
  await page.route(web + "l0_review", async route => {
    posts++;
    if (posts > 1) return route.abort("failed");
    const reply = await route.fetch({maxRetries: 0});
    applied = reply.status() === 200 && (await reply.json()).location.includes("l0_approved");
    await gate;
    await route.abort("failed").catch(() => {});
  });
  try {
    await page.locator(".review-actions .btn-primary").click();
    await page.locator(".review-card[aria-busy=true]").waitFor();
    await page.locator(merge).click();
    check("pending write blocks pane switch", await page.locator(".review-card[aria-busy=true]").isVisible());
    const warning = page.locator(".review-error");
    await warning.waitFor({timeout: 26000});
    check("lost receipt warns before retry", applied && (await warning.innerText()).includes("未收到") &&
      await warning.locator("a").isVisible());
    await shot(page, "missing-receipt");
    await page.goto(query(web));
    await expectCount(page, 2, "fresh queue confirms committed write");
    check("no automatic resubmission", posts === 1 && !await page.locator(proposal).count());
  } finally {
    release();
  }
}

async function ignoreArchive(page) {
  await page.goto(query(desktop));
  await page.locator(reminder).click();
  const link = page.locator(".review-prompt a[href*='upkeep=']");
  await link.waitFor();
  check("deduplicated archive reminder", await page.locator(reminder).count() === 1 &&
    !await page.locator(merge).filter({hasText: "已完成的迁移"}).count() &&
    !await page.locator(".wb-document form[action^='/verify_topic']").count());
  await link.click();
  await page.locator(card).waitFor();
  await page.locator(".review-actions button").filter({hasText: "忽略"}).click();
  await page.waitForURL(url => url.searchParams.get("notice") === "upkeep_dismissed");
  await expectCount(page, 2, "dismissing archive keeps independent expiry reminder");
  await page.locator(reminder).click();
  await page.locator(".review-prompt").waitFor();
  check("expiry still actionable without dismissed link", !await link.count() &&
    (await page.locator(".review-prompt").innerText()).includes("已过期") &&
    await page.locator(".review-prompt a[href*='edit_topic']").isVisible());
  await shot(page, "retained-expiry");
}

async function mergePair(page) {
  await page.goto(query(web));
  await page.locator(merge).click();
  await page.locator(".review-links").waitFor();
  const links = page.locator(".review-links a");
  check("two source links", await links.count() === 2);
  check("unchanged target context is neutral",
    await page.locator(".diff-ctx").filter({hasText: "Keep command"}).count() === 1 &&
    !await page.locator(".diff-add,.diff-del").filter({hasText: "Keep command"}).count() &&
    await page.locator(".diff-add").filter({hasText: "Source command"}).count() === 1);
  await shot(page, "merge");
  for (const [index, slug, sentence] of [[0, "keep", "Keep command"], [1, "source", "Source command"]]) {
    await links.nth(index).click();
    await page.locator(".inspector-full").waitFor();
    check("open original " + slug, new URL(page.url()).searchParams.get("topic") === "methods/" + slug + ".md" &&
      (await page.locator(".inspector-full").innerText()).includes(sentence));
    await page.goBack();
    await page.locator(".review-links").waitFor();
  }
  await page.locator(".review-actions button").filter({hasText: "应用建议"}).click();
  await page.waitForURL(url => url.searchParams.get("notice") === "upkeep_applied");
  await expectCount(page, 1, "only expiry remains after merge");
  check("remaining queue item", await page.locator(reminder).count() === 1 && !await page.locator(merge).count());
  await page.goto(web + "?view=upkeep");
  const daily = await page.locator(".l0-review-panel").innerText();
  check("daily report reflects dismissal and merge", daily.includes("暂无整理建议") && daily.includes("恢复已忽略"));
}

async function emptyProposals(page, base) {
  const platform = base === desktop ? "desktop" : "web";
  await page.goto(base + "?view=l0_review");
  await page.locator(".activity-usage.illustrated").waitFor();
  check(platform + " empty proposals", await page.locator(".activity-usage.illustrated svg").count() > 0 &&
    await page.locator(".detail-header .detail-actions a").count() === Number(base === web));
  await page.goto(base + "?view=upkeep");
  const daily = page.locator(".l0-review-panel.illustrated");
  await daily.waitFor();
  check(platform + " empty daily report", await daily.locator("svg.art").count() === 1 &&
    await page.locator(".detail-header .detail-actions a").count() === Number(base === web));
  let posts = 0;
  await page.route(base + "upkeep", route => {
    posts++;
    return route.fulfill({status:409, json:{error:"请刷新页面后重试。"}});
  });
  const pending = await daily.locator(".usage-head form").evaluate(form => {
    form.requestSubmit();
    form.requestSubmit();
    return !!form.closest("[inert][aria-busy=true]");
  });
  const message = daily.locator(".review-error");
  await message.waitFor();
  check(platform + " daily reset blocks duplicate submissions and recovers", pending && posts === 1 &&
    await message.evaluate(e => e === document.activeElement && !e.closest("[inert], [aria-busy=true]")));
}

async function main() {
  const executable = executablePath || (process.env.PLAYWRIGHT_BROWSERS_PATH && chromium.executablePath());
  const browser = await chromium.launch({
    headless: true, ...(executable ? {executablePath: executable} : {channel: "chrome"}),
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    for (const [test, base, width] of [
      [narrowAndReadonly, web, 390], [draftChecks, desktop], [simultaneousDrafts, desktop],
      [approveOnce, desktop],
      [lostReply, web], [ignoreArchive, desktop], [mergePair, web],
      [emptyProposals, desktop], [emptyProposals, web],
    ]) {
      const page = await pageFor(browser, base, width);
      try {
        await test(page, base);
        console.log(test.name + " passed");
      } catch (error) {
        await shot(page, test.name + "-error").catch(() => {});
        report.errors.push(test.name + ": " + error.message.slice(0, 500));
        console.error(test.name + ": " + error.message.slice(0, 500));
      } finally {
        await page.close();
      }
    }
  } finally {
    await browser.close();
    fs.writeFileSync(path.join(output, "review-browser.json"), JSON.stringify(report, null, 2) + "\n");
  }
  if (report.errors.length) process.exitCode = 1;
}
main().catch(error => { console.error(error); process.exitCode = 1; });
