import test from 'node:test';
import assert from 'node:assert/strict';
import { createView } from '../manager/js/shared/dom.js';
import { percentage } from '../manager/js/shared/format.js';
import { mount } from '../manager/js/shared/page.js';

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
