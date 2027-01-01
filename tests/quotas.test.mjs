// Pure format tests, also runnable with node --test tests/quotas.test.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { format, percent, reading, tokens } from '../manager/js/quotas/format.js';

test('one rounding rule for first paint, refresh and plans', () => {
  assert.equal(percent(0.05), '0.1%');
  assert.equal(percent(70.15), '70.2%');
  assert.equal(percent(70.25), '70.3%');
  assert.equal(percent(99.99), '100%');
  assert.equal(tokens(10_250), '10.3K');
  const win = {used_percent:70.25, remaining_percent:29.75};
  const zh = format('zh-CN'), en = format('en');
  assert.equal(zh.label(reading(win, 'used'), 'used'), '已用 70.3%');
  assert.equal(en.label(reading(win, 'remaining'), 'remaining'), '29.8% left');
  assert.equal(zh.label(reading(win, 'remaining'), 'remaining', true), '剩 29.8%');
});

test('zero, missing, nonfinite and expired quota readings are distinct', () => {
  for (const metric of ['used', 'remaining']) {
    for (const value of [null, undefined, NaN, Infinity, -Infinity, false, '', '0']) {
      assert.equal(reading({[metric + '_percent']:value}, metric), null);
      assert.equal(format('en').label(value, metric), '—');
    }
    const win = {[metric + '_percent']:0};
    assert.equal(reading(win, metric), 0);
    assert.equal(reading({...win, passed_reset:true}, metric), null);
    assert.equal(reading({...win, reset_at:'2000-01-01T00:00:00Z', passed_reset:false}, metric), null);
    assert.equal(reading({...win, reset_at:null}, metric), 0);
    assert.equal(percent(reading(win, metric)), '0%');
  }
  assert.equal(tokens(null), '—');
  assert.equal(tokens(0), '0');
});

test('localized messages interpolate data literally and keep custom window names', () => {
  const en = format('en');
  assert.equal(en.windowName({id:'weekly', label:'每周'}), 'Weekly');
  assert.equal(en.windowName({id:'quota', label:'设置'}), '设置');
  assert.equal(en.windowName({duration_mins:120}), '2h');
  assert.equal(en.windowName({id:'window', label:'额度窗口'}), 'Quota window');
  assert.equal(en.windowName({id:'window', label:'自定义'}), '自定义');
  assert.equal(en.t('tokenCount', '1,024'), '1,024 tokens');
  const path = '~/设置/{0}/$&.json';
  const missing = en.notice({provider:'claude', notice:{status:'missing_status', hint:'invalid', file:path}});
  assert.equal(missing.status, 'No status snapshot');
  assert.ok(missing.hint.endsWith(path));
  const balance = {notice:{status:'balance'}, quota:{balances:['CNY 8.00']}};
  assert.equal(en.notice(balance).status, 'API balance · CNY 8.00');
  assert.equal(format('zh-CN').notice(balance).status, 'API 余额 CNY 8.00');
});
