import test from 'node:test';
import assert from 'node:assert/strict';
import { createView } from '../manager/js/shared/dom.js';
import { percentage } from '../manager/js/shared/format.js';
import { mount } from '../manager/js/shared/page.js';
import { serverMessage } from '../manager/js/shared/messages.js';

class Node {
  children = [];
  attributes = {};
  append(...items) { this.children.push(...items); }
  prepend(item) { this.children.unshift(item); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = value; }
  removeAttribute(key) { delete this.attributes[key]; }
}

test('views reject unsafe attributes and destinations and distinguish missing data', () => {
  global.document = {createElement: () => new Node()};
  const {link, post, h} = createView('en');
  for (const path of ['//host','/\\host','javascript:alert(1)','/\t/host','https://example.org']) {
    assert.throws(() => link(path, 'example'), TypeError);
    assert.throws(() => post(path, {}), TypeError);
  }
  assert.throws(() => h('input', {onfocus:'run()'}), TypeError);
  assert.equal(percentage(NaN), '—');
  assert.equal(percentage(0), '0%');
});

test('POST error page retries its canonical URL, ignores obsolete failures and localizes errors', async () => {
  const root = new Node();
  root.dataset = {page:'activity', csrf:'sample'};
  const state = {page:'activity', data:{}};
  const payload = {content:{textContent:JSON.stringify(state)}, remove() {}};
  global.document = Object.assign(new EventTarget(), {
    documentElement:{lang:'zh-CN'},
    getElementById:id => ({'page-root':root, 'page-state':payload})[id],
    createElement:() => new Node(),
    createTextNode:data => ({data}),
  });
  const origin = 'http://127.0.0.1:12345';
  global.location = {href:origin + '/verify_topic#feedback', origin, hash:'#feedback'};
  const calls = [];
  let rejectOld;
  global.fetch = url => {
    calls.push(url);
    if (calls.length === 1) return new Promise((_, reject) => { rejectOld = reject; });
    if (calls.length === 3) return Promise.resolve({ok:false, status:500});
    return Promise.resolve({ok:true, json:async () => state});
  };
  let refresh;
  mount(() => [null, [false, ['ok']]], (_, __, ctx) => { refresh = ctx.refresh; });
  const url = origin + '/?library=team&view=activity&q=test';
  const old = refresh(url);
  await refresh(url);
  rejectOld(new Error('obsolete'));
  await old;
  assert.deepEqual(root.children, ['ok']);
  await refresh(url);
  const retry = root.children[0].children.at(-1);
  assert.equal(retry.children[0].data, '重试');
  document.documentElement.lang = 'en';
  document.dispatchEvent(new Event('umem:languagechange'));
  assert.equal(retry.children[0].data, 'Retry');
  await retry.onclick(new Event('click'));
  assert.deepEqual(root.children, ['ok']);
  assert.deepEqual(calls, Array(4).fill('/api/page?library=team&view=activity&q=test'));
});

test('expired forms tell editors to keep the tab open in both languages', () => {
  const message = '此页已失效，修改未提交。请保留本页，在新标签页打开同一页面，核对并保存修改。';
  assert.equal(serverMessage(message)('zh-CN'), message);
  assert.match(serverMessage(message)('en'), /Keep this tab open.*new tab/);
});

test('activation feedback translates the manager prefix and keeps client details verbatim', () => {
  const heading = '启用方式已保存，部分客户端配置待检查。';
  const details = 'codex 保存、example <error> 请刷新页面后重试。';
  const full = '操作未完成：' + heading + details;
  assert.equal(serverMessage(full)('en'), 'Action incomplete. Memory mode saved. Check the remaining client settings. ' + details);
  assert.equal(serverMessage(full)('zh-CN'), full);
  assert.equal(serverMessage(heading)('en'), 'Memory mode saved. Check the remaining client settings.');
  assert.equal(serverMessage(details + heading), details + heading);
});

test('language changes preserve user titles and bind only application-owned receipts', async () => {
  global.document = Object.assign(new EventTarget(), {documentElement:{lang:'zh-CN'}});
  const {setTitle} = await import('../manager/js/shared/title.js');
  const {receipt} = await import('../manager/js/shared/receipts.js');
  const {t} = await import('../manager/js/shell/i18n.js');
  const locale = lang => {
    document.documentElement.lang = lang;
    document.dispatchEvent(new Event('umem:languagechange'));
  };
  setTitle('保存 · 记忆库');
  locale('en');
  assert.equal(document.title, '保存 · 记忆库 · Unified Memory');
  setTitle(t('vault'));
  assert.equal(document.title, 'Vault · Unified Memory');
  locale('zh-CN');
  assert.equal(document.title, '密钥箱 · Unified Memory');
  for (const key of ['constructor', '__proto__', '<em>saved</em>']) assert.equal(receipt(key), null);
  assert.equal(receipt('saved')('en'), 'Note saved.');
  assert.equal(receipt(['import_empty', '删除'])('en'), 'No 删除 memories available for direct import. Select a file or paste text.');
});
