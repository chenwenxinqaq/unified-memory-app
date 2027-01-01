const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const [web, desktop, executablePath] = process.argv.slice(2);
const master = 'test-vault-synthetic-password';
const secret = 'test-vault-synthetic-value</template><img src=x>';

async function check(browser, base, width, theme, language) {
  const page = await browser.newPage({viewport:{width, height:800}, reducedMotion:'reduce'});
  const issues = [];
  page.setDefaultTimeout(8000);
  page.on('pageerror', e => issues.push(e.name));
  await page.route('**/*', route => route.request().url().startsWith(base) ? route.continue() : route.abort());
  await page.addInitScript(({theme,language}) => {
    localStorage.setItem('umem-ui-theme', theme);
    localStorage.setItem('umem-ui-tone', theme === 'bento' ? 'dark' : 'light');
    localStorage.setItem('umem-ui-language', language);
  }, {theme,language});
  await page.goto(base + '?view=vault');
  const receipt = page.locator('#vault-receipt');
  const password = page.locator('.vault-panel input[name=master_password]:visible');
  const use = page.locator('form:has(#vault-action)');
  const send = async (form, failure = false) => {
    const response = page.waitForResponse(r => r.url() === base + 'vault');
    await form.locator('button[type=submit]').click();
    assert.equal((await response).headers()['cache-control'], 'no-store');
    await (failure ? page.locator('#vault-failed') : receipt).waitFor();
    assert.equal(await password.inputValue(), '');
    assert.ok(!await page.evaluate(() => JSON.stringify([localStorage,sessionStorage,history.state])
      .includes('test-vault-synthetic')));
  };
  if (base === web) {
    await page.locator('#init-master_password').fill(master);
    await page.locator('#init-confirm_password').fill(master);
    await send(page.locator('form:has(#init-master_password)'));
  }
  await page.locator('#vault-action').waitFor();
  assert.ok(!await page.locator('#vault-value').isVisible());
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  if (base === web) {
    await page.selectOption('#vault-action', 'put');
    await page.fill('#vault-id', 'sample');
    await page.fill('#vault-title', '演示凭据');
    await page.fill('#vault-value', JSON.stringify({value:secret}));
    await password.fill(master);
    await send(use);
    assert.ok(!(await receipt.innerText()).includes(secret));
  }
  await page.selectOption('#vault-action', 'read');
  await page.fill('#vault-id', 'sample');
  await password.fill('invalid');
  await send(use, true);
  assert.ok(!await receipt.isVisible());
  const warning = page.locator('#vault-refresh');
  for (const status of [403, 409, 503]) {
    await page.route(base + 'vault', route => route.fulfill({status, json:{error:secret}}), {times:1});
    await password.fill(master);
    await use.locator('button[type=submit]').click();
    await warning.waitFor();
    await page.locator('#vault-refresh:focus').waitFor();
    assert.ok((await warning.innerText()).includes(language === 'en' ? 'Refresh the page' : '刷新页面'));
    assert.ok(!await page.locator('#vault-failed').isVisible());
    assert.ok(!await page.locator('body').evaluate((e, value) => e.textContent.includes(value), secret));
    assert.equal(await password.inputValue(), '');
  }
  await password.fill(master);
  await send(use);
  assert.ok((await receipt.innerText()).includes(secret));
  assert.equal(await receipt.locator('img').count(), 0);
  assert.ok(!await page.evaluate(async () => (await (await fetch('/api/page?view=vault')).text())
    .includes('test-vault-synthetic')));
  await receipt.locator('button').click();
  assert.equal(await receipt.locator('pre').textContent(), '');
  await page.selectOption('#vault-action', 'read');
  await page.fill('#vault-id', 'sample');
  await password.fill(master);
  await send(use);
  await page.goto(base + '?view=sync_hub');
  await page.goBack();
  await page.locator('#vault-action').waitFor();
  assert.equal(await receipt.locator('pre').textContent(), '');
  assert.equal(await password.inputValue(), '');
  assert.deepEqual(issues, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({headless:true, ...(executablePath ? {executablePath} : {channel:'chrome'})});
  try {
    await check(browser, web, 390, 'bento', 'en');
    await check(browser, desktop, 1140, 'classic', 'zh-CN');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
