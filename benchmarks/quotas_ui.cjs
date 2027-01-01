// Run with benchmarks/ui.py --quotas. The manager and all session logs are disposable.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');
const [out, desktop, web, executablePath] = process.argv.slice(2);
const results = [];
const errors = [];

// Use a synthetic account response so this race never contacts an account.
// The delayed request has the same date range as the newly saved configuration.
async function delayedAccount(page, url) {
  const api = new URL('/api/quotas', url).href;
  const state = await (await page.request.get(api)).json();
  state.mode = 'local_with_agy';
  state.config.agy_usage_enabled = true;
  state.config.providers.antigravity.enabled = true;
  const account = state.providers.find(p => p.provider === 'antigravity');
  account.enabled = true;
  let release;
  const held = new Promise(done => { release = done; });
  let checks = 0;
  const handler = async route => {
    const request = route.request();
    const path = request.url();
    if (path === api || path === api + '?scan=0') return route.fulfill({json:state});
    if (path === api + '/clear') {
      account.quota = null;
      account.notice = {status:'waiting', hint:'agy_waiting'};
      return route.fulfill({json:{ok:true, cleared:true, state}});
    }
    if (path === api + '/agy') {
      checks++;
      account.quota = null;
      account.notice = {status:'query_failed', hint:'agy_timeout'};
      const stale = JSON.parse(JSON.stringify(state));
      await held;
      return route.fulfill({json:{refresh:{status:'failed', retry_after:900}, state:stale}});
    }
    assert.equal(path, api + '/config');
    state.config.display_metric = new URLSearchParams(request.postData()).get('display_metric');
    return route.fulfill({json:{ok:true, state}});
  };
  await page.route('**/api/quotas**', handler);
  try {
    await Promise.all([page.waitForRequest(api + '/agy'), page.goto(url)]);
    await page.click('[data-quota-row=codex] summary');
    await page.click('[data-series=codex]');
    await page.click('#quota-settings-details > summary');
    await page.selectOption('[name=display_metric]', 'remaining');
    await page.click('.quota-settings-actions button');
    await page.waitForSelector('#quotas-root[data-metric=remaining]');
    const current = page.waitForResponse(api + '?scan=0');
    release();
    await current;
    await page.waitForSelector('#quota-agy-hint:has-text("AGY 更新失败")');
    assert.equal(await page.locator('#quotas-root').getAttribute('data-metric'), 'remaining');
    assert.equal(await page.locator('[data-quota-row=codex]').evaluate(el => el.open), true);
    assert.equal(await page.locator('[data-series=codex]').getAttribute('aria-pressed'), 'true');
    assert.equal(checks, 1);

    await page.click('#quota-settings-details > summary');
    await page.click('[data-operation=clear] button');
    await page.waitForSelector('#quota-settings-details:not([open])');
    assert.match(await page.innerText('#quota-agy-hint'), /前台每 15 分钟/);

    // A cache cleared elsewhere is reflected by the next local snapshot too.
    await page.goto(url);
    await page.waitForSelector('#quota-agy-hint:has-text("AGY 更新失败")');
    account.notice = {status:'waiting', hint:'agy_waiting'};
    await page.click('#quota-settings-details > summary');
    await page.click('.quota-settings-actions button');
    await page.waitForSelector('#quota-settings-details:not([open])');
    assert.match(await page.innerText('#quota-agy-hint'), /前台每 15 分钟/);
    assert.equal(checks, 2);

    // Another tab changed the range and revoked AGY while this page was open.
    await page.route(api + '/agy', async route => {
      const local = structuredClone(state);
      local.config.agy_usage_enabled = false;
      local.config.lookback_days = 30;
      local.mode = 'local_only';
      await route.fulfill({json:{refresh:{status:'disabled'}, state:local}});
    }, {times:1});
    await page.goto(url);
    await page.waitForSelector('#quotas-root[data-days="30"]');
    assert.equal(await page.locator('#quota-agy-hint').count(), 0);
    assert.equal(await page.isChecked('[name=agy_usage_enabled]'), false);
    // Let any zero-delay foreground timer run, then observe requests inside the
    // renderer so the assertion does not race Playwright's network event delivery.
    const requested = await page.evaluate(async () => {
      const original = window.fetch;
      let called = false;
      window.fetch = (...args) => {
        if (args[0] === '/api/quotas/agy') called = true;
        return original(...args);
      };
      try {
        window.dispatchEvent(new Event('focus'));
        await new Promise(resolve => setTimeout(resolve, 0));
        return called;
      } finally {
        window.fetch = original;
      }
    });
    assert.equal(requested, false);
    assert.equal(checks, 2);
  } finally {
    release();
    await page.unroute('**/api/quotas**', handler);
  }
  await page.goto(url);
  await page.waitForSelector('#quota-summary');
}

// A second tab can turn tracking off while the first has unsaved settings.
// A disabled response must discard queued actions and clear success messages.
async function staleTabs(page, url) {
  const other = await page.context().newPage();
  other.setDefaultTimeout(7000);
  other.on('pageerror', error => errors.push(String(error)));
  const writes = [];
  const collect = request => {
    if (request.method() === 'POST') writes.push(new URL(request.url()).pathname);
  };
  try {
    for (const operation of ['save', 'clear', 'refresh']) {
      if (operation !== 'refresh') await page.click('#quota-settings-details > summary');
      await other.goto(url);
      await other.click('#quota-settings-details > summary');
      await other.click('[data-operation=disable] button');
      await other.waitForSelector('.quota-enable-form');
      await page.bringToFront();
      writes.length = 0;
      page.on('request', collect);
      await page.evaluate(op => {
        document.querySelector('[data-operation=' + op + ']').requestSubmit();
        document.querySelector('[data-quota-range-form="30"]').requestSubmit();
      }, operation);
      await page.waitForSelector('.quota-enable-form');
      assert.equal(await page.textContent('#quota-live-hint'), '');
      assert.equal(await page.locator('#quota-summary, .quota-settings-panel, .usage-modes, [data-quota-nav] small').count(), 0);
      const current = await (await page.request.get(new URL('/api/quotas?scan=0', url).href)).json();
      assert.equal(current.config.enabled, false);
      assert.equal(current.config.lookback_days, 7);
      assert.deepEqual(writes, ['/api/quotas/' + (operation === 'save' ? 'config' : operation)]);
      page.off('request', collect);
      if (operation !== 'refresh') {
        await page.click('.quota-enable-form button');
        await page.waitForSelector('#quota-summary');
      }
    }
  } finally {
    page.off('request', collect);
    await other.close();
  }
}

async function queuedRanges(page) {
  const buttons = [30, 7, 0];
  const posted = [];
  const path = '**/api/quotas/config';
  const handler = async route => {
    posted.push(new URLSearchParams(route.request().postData()).get('lookback_days'));
    await route.continue();
  };
  await page.route(path, handler);
  await page.evaluate(values => {
    for (const n of values) document.querySelector('[data-quota-range-form="' + n + '"] button').click();
  }, buttons);
  await page.waitForSelector('#quotas-root[data-days="0"] .quota-seg:not([aria-busy])');
  assert.deepEqual(posted, ['30', '0']);
  await page.unroute(path, handler);
  await page.route(path, route => route.fulfill({status:503, body:'unavailable'}), {times:1});
  await page.click('[data-quota-range-form="7"] button');
  await page.waitForSelector('#quota-live-hint:has-text("未能切换时段")');
  assert.equal(await page.locator('[data-quota-range-form="0"] button').getAttribute('aria-pressed'), 'true');
  await page.click('[data-quota-range-form="7"] button');
  await page.waitForSelector('#quotas-root[data-days="7"] .quota-seg:not([aria-busy])');
}

async function exercise(browser, shell, theme, language, width, height) {
  const base = shell === 'web' ? web : desktop;
  const url = base + '?view=quotas';
  const id = [shell, theme, language, width].join('-');
  const context = await browser.newContext({viewport:{width, height}, reducedMotion:'reduce'});
  const page = await context.newPage();
  page.setDefaultTimeout(7000);
  const find = selector => page.locator(selector);
  const shot = name => page.screenshot({path:path.join(out, id + '-' + name + '.png')});
  const requests = [];
  page.on('pageerror', error => errors.push(String(error)));
  page.on('request', request => {
    const target = new URL(request.url());
    if (target.pathname.startsWith('/api/quotas')) requests.push(request.method() + ' ' + target.pathname);
    if (target.origin !== new URL(base).origin) errors.push('External URL: ' + target.origin);
  });
  await page.route('**/api/quotas/agy', route => {
    errors.push('Unrequested AGY lookup');
    return route.abort();
  });
  await page.addInitScript(({theme, language}) => {
    localStorage.setItem('umem-ui-theme', theme);
    localStorage.setItem('umem-ui-language', language);
    localStorage.setItem('umem-ui-tone', language === 'en' ? 'dark' : 'light');
  }, {theme, language});
  const checkWidth = async () => {
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll(
      '.quota-seg-btn, .usage-modes button, .plot-choice button, .quota-kpi strong, .quota-toolbar button, .plan-window strong'
    )].filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1).map(el => el.textContent)), []);
  };
  const settings = find('#quota-settings-details > summary');
  const submit = find('.quota-settings-actions button');
  const row = find('[data-quota-row=codex]');
  const range = days => find('[data-quota-range-form="' + days + '"] button');
  const days = n => page.waitForSelector('#quotas-root[data-days="' + n + '"] .quota-seg:not([aria-busy])');
  const refresh = async () => {
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/quotas/refresh')),
      find('#quota-refresh-all').click()]);
    await page.waitForSelector('#quota-refresh-all:enabled');
  };
  try {
    await page.goto(base + '?view=activity');
    assert.equal(await page.evaluate(() => performance.getEntriesByType('resource')
      .some(r => r.name.includes('/js/quotas/'))), false);
    assert.deepEqual(requests, []);
    if (id.startsWith('web-classic-zh')) {
      await page.route('**/api/quotas', r => r.fulfill({status:503, body:'unavailable'}), {times:1});
      await page.goto(url);
      await find('.quota-load button').click();
      requests.shift();
    } else await page.goto(url);
    await page.waitForSelector('.quota-enable-form');
    assert.deepEqual(requests, ['GET /api/quotas']);
    assert.equal(await find('html').getAttribute('data-theme'), theme);
    assert.equal(await find('[name=agy_usage_enabled]').isChecked(), false);
    assert.equal(await find('[name=provider_codex]').isChecked(), true);
    assert.equal(await find('#quota-refresh-all').count(), 0);
    await shot('opt-in');
    await find('.quota-enable-form button').click();
    await days(7);
    assert.equal(await find('.quota-row').count(), 4);
    await settings.click();
    await find('[name=display_metric]').selectOption('used');
    await find('[name=poll_interval_sec]').selectOption('0');
    await find('[name=warn_used_percent]').selectOption('70');
    await submit.click();
    await page.waitForSelector('#quotas-root[data-metric=used] #quota-settings-details:not([open])');
    const badge = find('[data-quota-nav] .wb-badge-warn');
    assert.equal(await badge.textContent(), '1');
    await page.reload();
    await days(7);
    const checkReading = async () => {
      assert.deepEqual(await find('.quota-kpi[data-percent]').evaluateAll(items => items.map(i => i.dataset.percent)), ['70.3', '70.3']);
      assert.equal(await find('.quota-kpi strong').first().innerText(), '10.3K');
      assert.match(await find('.quota-kpi strong').last().innerText(), /70\.3%/);
      assert.equal(await row.locator('progress').getAttribute('value'), '70.3');
      assert.match(await row.locator('.quota-inline-bar b').innerText(), /70\.3%/);
      assert.equal(await row.locator('.quota-model-table code').textContent(), '<b>设置</b> & Usage');
      assert.equal(await row.locator('.quota-model-table code b').count(), 0);
      assert.equal(await find('body').textContent().then(s => s.includes('not-for-browser')), false);
      assert.equal(await find('.quota-seg [aria-pressed=true]').count(), 1);
      assert.equal(await range(7).getAttribute('aria-label'), null);
      assert.equal(await range(7).getAttribute('aria-description'), language === 'en' ? 'Last 7 days' : '统计近 7 天');
    };
    await checkReading();
    assert.equal(await badge.getAttribute('title'), language === 'en' ? 'Agents with quota alerts: 1' : '有 1 个 Agent 额度触发预警');
    await checkWidth();
    await shot('usage');
    const motion = id.startsWith('web-classic-zh');
    if (motion) await page.emulateMedia({reducedMotion:'no-preference'});
    await row.locator('summary').click();
    await refresh();
    await checkReading();
    assert.equal(await row.evaluate(el => el.open), true);

    assert.equal(await row.evaluate(el => el.classList.contains('persist-open')), true);
    if (motion) {
      const animation = () => row.locator('.quota-row-detail').evaluate(el => getComputedStyle(el).animationName);
      assert.equal(await animation(), 'none');
      await row.locator('summary').click();
      await page.waitForSelector('[data-quota-row=codex]:not(.persist-open)');
      await row.locator('summary').click();
      assert.notEqual(await animation(), 'none');
      await page.evaluate(() => { document.documentElement.dataset.calm = 'yes'; });
      assert.equal(await animation(), 'none');
      await page.emulateMedia({reducedMotion:'reduce'});
    }
    const before = requests.length;
    await range(7).focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await range(30).evaluate(el => el === document.activeElement), true);
    await page.keyboard.press('Escape');
    assert.equal(await range(7).evaluate(el => el === document.activeElement), true);
    await find('[data-chart-kind=line]').focus();
    await page.keyboard.press('End');
    await page.keyboard.press('Space');
    assert.equal(await find('[data-chart-kind=bars]').getAttribute('aria-pressed'), 'true');
    await find('[data-series=codex]').click();
    const chart = find('.plot-graph');
    await chart.focus();
    await page.keyboard.press('Home');
    assert.equal(await chart.getAttribute('aria-valuenow'), '0');
    await page.keyboard.press('End');
    assert.equal(await chart.getAttribute('aria-valuenow'), '6');
    assert.ok((await chart.getAttribute('aria-valuetext')).includes(language === 'en' ? '10,250 tokens' : '10,250 Token'));
    await find('.usage-modes button').first().focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await find('.usage-modes button').last().evaluate(el => el === document.activeElement), true);
    await page.keyboard.press('Space');
    assert.equal(await page.evaluate(() => location.hash), '#plans');
    assert.equal(await find('#quota-summary').isVisible(), false);
    assert.equal(await find('.plan-card').count(), 4);
    assert.match(await find('.plan-window strong').first().innerText(), /70\.3%/);
    await checkWidth();
    await shot('plans');
    await find('.usage-modes button').first().click();
    assert.equal(requests.length, before);
    await page.emulateMedia({forcedColors:'active'});
    assert.ok(await range(7).evaluate(el => {
      const style = getComputedStyle(el);
      return style.outlineStyle !== 'none' || style.backgroundColor !== getComputedStyle(el.closest('.quota-seg')).backgroundColor;
    }));
    await page.emulateMedia({forcedColors:'none'});

    await range(30).click();
    await days(30);
    assert.equal(await chart.getAttribute('aria-valuemax'), '29');
    assert.equal(await find('.plot-stack').count(), 30);
    assert.equal(await row.locator('.qr-strong').innerText(), '20.5K');
    assert.equal(await row.evaluate(el => el.open), true);
    assert.equal(await find('[data-series=codex]').getAttribute('aria-pressed'), 'true');
    await page.reload();
    await days(30);
    assert.equal(await chart.getAttribute('aria-valuemax'), '29');
    await refresh();
    assert.equal(await chart.getAttribute('aria-valuemax'), '29');
    await range(0).click();
    await days(0);
    assert.equal(await row.locator('.qr-strong').innerText(), '30.8K');
    assert.equal(await find('.plot-header h2').first().innerText(), language === 'en' ? 'Monthly trends' : '月度趋势');
    await range(7).click();
    await days(7);
    if (id.startsWith('web-bento-zh')) {
      await queuedRanges(page);
      await delayedAccount(page, url);
    }
    if (shell === 'desktop') await page.setViewportSize({width:768, height:844});
    await settings.click();
    const panel = await find('.quota-settings-panel').boundingBox();
    assert(panel.y >= 0 && panel.y + panel.height <= page.viewportSize().height + 1);
    await find('[name=warn_used_percent]').selectOption('90');
    const prior = requests.length;
    const alternate = language === 'en' ? 'zh-CN' : 'en';
    await page.evaluate(language => window.dispatchEvent(new StorageEvent('storage',
      {key:'umem-ui-language', newValue:language})), alternate);
    assert.equal(await find('[name=warn_used_percent]').inputValue(), '90');
    assert.equal(await find('#quota-settings-details').evaluate(el => el.open), true);
    assert.equal(await range(7).textContent(), alternate === 'en' ? '7d' : '近 7 天');
    assert.equal(await submit.innerText(), alternate === 'en' ? 'Save' : '保存');
    assert.equal(await badge.getAttribute('title'), alternate === 'en' ? 'Agents with quota alerts: 1' : '有 1 个 Agent 额度触发预警');
    assert.equal(requests.length, prior);
    await page.keyboard.press('Escape');
    assert.equal(await settings.evaluate(el => el === document.activeElement), true);
    await settings.click();
    await find('[data-operation=clear] button').click();
    await page.waitForFunction(() => !document.querySelector('.quota-kpi[data-percent]'));
    assert.equal(await find('.quota-kpi strong').last().innerText(), '—');
    assert.equal(await row.locator('progress').count(), 0);
    assert.equal(await badge.count(), 0);
    if (id.startsWith('web-bento-zh')) {
      await staleTabs(page, url);
    } else {
      await settings.click();
      await find('[data-operation=disable] button').click();
    }
    await page.waitForSelector('.quota-enable-form');
    assert.equal(await find('.usage-modes').count(), 0);
    assert.equal(await find('[name=agy_usage_enabled]').isChecked(), false);
    assert.deepEqual(errors, []);
    results.push({id, passed:true, requests:requests.length});
    console.log('PASS', id);
  } catch (e) {
    await shot('failed');
    console.error(id, errors, requests);
    throw e;
  } finally {
    await context.close();
  }
}

(async () => {
  const browser = await chromium.launch(executablePath ? {executablePath} : {channel:'chrome'});
  try {
    for (const theme of ['classic', 'bento']) {
      await exercise(browser, 'web', theme, 'zh-CN', 390, 844);
      await exercise(browser, 'desktop', theme, 'en', 1180, 830);
    }
    fs.writeFileSync(path.join(out, 'summary.json'), JSON.stringify({passed:true, results}, null, 2) + '\n');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
