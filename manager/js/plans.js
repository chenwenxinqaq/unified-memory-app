// Reuse the same sanitized snapshot as the usage rows. Switching views never
// starts a scan, makes an account request or changes the selected date range.
(() => {
  const root = document.querySelector('#quotas-root[data-enabled="1"]');
  if (!root) return;
  const { one, node } = window.__umemUi.controls;
  const modes = node('div', 'usage-modes');
  modes.setAttribute('role', 'group');
  modes.setAttribute('aria-label', '用量视图');
  const usage = node('button', '', '用量趋势');
  const plans = node('button', '', '套餐额度');
  usage.type = plans.type = 'button';
  usage.setAttribute('aria-controls', 'quota-summary quota-trend-wrap quota-cards');
  plans.setAttribute('aria-controls', 'plan-summary');
  modes.append(usage, plans);
  const header = one('.detail-header', root.parentElement);
  if (!header) return;
  header.append(modes);
  header.classList.add('usage-header');

  const panel = node('section', 'plan-overview');
  panel.id = 'plan-summary';
  panel.setAttribute('aria-label', '各 Agent 套餐额度');
  const trend = one('#quota-trend-wrap', root);
  trend.after(panel);
  const usageOnly = [...root.querySelectorAll('.quota-seg, #quota-summary, #quota-trend-wrap, .quota-list-box, .quota-foot-line')];
  function switchMode(showPlans) {
    for (const block of usageOnly) block.hidden = showPlans;
    panel.hidden = !showPlans;
    usage.setAttribute('aria-pressed', String(!showPlans));
    plans.setAttribute('aria-pressed', String(showPlans));
  }
  function choose(showPlans) {
    switchMode(showPlans);
    const url = new URL(location.href);
    url.hash = showPlans ? 'plans' : '';
    try { history.replaceState(history.state, '', url); } catch {}
  }
  plans.addEventListener('click', () => choose(true));
  usage.addEventListener('click', () => choose(false));
  window.addEventListener('hashchange', () => switchMode(location.hash === '#plans'));
  switchMode(location.hash === '#plans');

  const source = { local_log: '本机会话日志', agy_cli: 'AGY CLI 当前账号' };
  const order = ['codex', 'antigravity', 'claude', 'deepseek'];
  function makeWindow(win, group, metric, format) {
    const line = node('div', 'plan-window');
    const groupLabel = group.name === format.provider ? '' : group.name;
    const name = [...new Set([groupLabel, win.label].filter(Boolean))].join(' · ') || group.name;
    line.append(node('span', 'plan-window-name', name));
    if (win.passed_reset || Date.parse(win.reset_at) <= Date.now()) {
      line.append(node('span', 'plan-pending', '已过重置，待更新'));
      return line;
    }
    const amount = metric === 'used' ? win.used_percent : win.remaining_percent;
    if (amount == null || !Number.isFinite(Number(amount))) {
      line.append(node('span', 'plan-pending', '暂无记录'));
      return line;
    }
    const value = (metric === 'used' ? '已用 ' : '剩余 ') + format.percent(amount);
    const sev = ['critical', 'warn'].includes(win.severity) ? win.severity : 'ok';
    line.dataset.level = sev;
    const bar = node('progress', 'quota-progress quota-fill-' + sev);
    bar.max = 100;
    bar.value = Math.max(0, Math.min(100, Number(amount)));
    bar.setAttribute('aria-label', format.provider + '，' + name + '，' + value);
    const reset = format.reset(win.reset_at, false);
    const status = sev === 'critical' ? '告急' : sev === 'warn' ? '预警' : '';
    const note = node('div', 'plan-timing');
    if (status) note.append(node('b', '', status));
    note.append(node('span', '', reset.title || '未提供重置时间'));
    line.append(node('strong', '', value), bar, note);
    return line;
  }
  function providerCard(item, metric, format) {
    const card = node('section', 'plan-card');
    card.dataset.id = item.provider;
    const title = node('h2', '', item.display_name);
    const row = [...root.querySelectorAll('[data-quota-row]')].find(r => r.dataset.quotaRow === item.provider);
    const icon = row && one('.provider-icon', row);
    if (icon) title.prepend(icon.cloneNode(true));
    const available = item.enabled && item.status !== 'not_installed';
    const quota = available && item.quota;
    if (quota?.plan) title.append(node('small', 'quota-plan-tag', quota.plan));
    card.append(title);
    if (!quota) {
      const status = !item.enabled ? '统计已关闭' : !available ? '未检测到客户端' : item.quota_status || '暂无额度记录';
      card.append(node('p', 'plan-state', status));
      if (available && item.quota_hint) card.append(node('p', 'plan-note', item.quota_hint));
      return card;
    }
    const observed = Date.parse(quota.observed_at);
    const when = Number.isFinite(observed) ? format.past(quota.observed_at) + '更新' : '更新时间未知';
    const meta = node('p', 'plan-note', (source[quota.source] || '本地额度快照') + ' · ' + when);
    if (Number.isFinite(observed)) meta.title = new Date(observed).toLocaleString();
    card.append(meta);
    if (item.quota_hint) card.append(node('p', 'plan-note plan-caution', item.quota_hint));
    for (const group of quota.groups || []) {
      for (const win of group.windows || []) card.append(makeWindow(win, group, metric, {...format, provider: item.display_name}));
    }
    if (!one('.plan-window', card)) card.append(node('p', 'plan-state', item.quota_status || '暂无额度记录'));
    return card;
  }

  window.__umemUi.renderPlans = (state, format) => {
    const metric = state.config.display_metric || root.dataset.metric;
    const providers = [...state.providers].sort((a, b) => order.indexOf(a.provider) - order.indexOf(b.provider));
    panel.replaceChildren(...providers.map(item => providerCard(item, metric, format)));
  };
})();
