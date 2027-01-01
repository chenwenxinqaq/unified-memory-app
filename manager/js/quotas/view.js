import { tokens, exact, reading, expired } from './format.js';
import { createControls, node, providerIcon, icon, svg, progress } from './controls.js';
import { createCharts } from './charts.js';
import { createPlans } from './plans.js';

const glyphs = [
  'M13 2 4 14h7l-1 8 10-12h-8Z', 'M5 19v-7m7 7V4m7 15V8',
  'M20 10a8 8 0 1 1-4.3-5.1M21 4l-9 9-3-3', 'M3 17a10 10 0 0 1 18 0M12 14l5-5M9 18h6',
];

function kpi(index, title, value, detail, amount, severity) {
  const box = node('div', 'quota-kpi');
  const label = node('span', '', title);
  label.prepend(icon(glyphs[index]));
  const strong = node('strong', '', index < 2 ? tokens(value) : value);
  if (index < 2) strong.title = exact(value);
  const note = node('small', '', detail);
  note.title = detail;
  if (index === 3) note.textContent = detail.replace('Antigravity · ', 'AGY · ').replace('Gemini Models', 'Gemini');
  box.append(label, strong, note);
  if (Number.isFinite(amount)) {
    if (severity) box.classList.add('quota-stat-' + severity);
    const meter = svg('svg', {class:'kpi-meter', viewBox:'0 0 48 48', 'aria-hidden':true, fill:'none', 'stroke-width':4});
    const circle = {cx:24, cy:24, r:21, pathLength:100};
    box.dataset.percent = amount.toFixed(1);
    meter.append(svg('circle', circle));
    const arc = Math.max(0, Math.min(100, Number(box.dataset.percent)));
    if (arc) meter.append(svg('circle', {...circle, 'stroke-dasharray':arc + ' 100'}));
    box.append(meter);
  }
  return box;
}

function summary(state, fmt) {
  const { config, summary: s } = state;
  const { t } = fmt;
  const period = fmt.range(config.lookback_days);
  const cache = Number.isFinite(s.period_cache_hit_rate) ? s.period_cache_hit_rate * 100 : null;
  const tight = s.tightest_quota;
  const value = reading(tight, config.display_metric);
  const parts = tight ? [tight.display_name, tight.group, (tight.label || tight.window) && fmt.windowName(tight)] : [];
  return [
    kpi(0, t('todayTokens'), s.today_tokens, fmt.turns(s.today_turns)),
    kpi(1, t('rangeTokens', period), s.period_tokens, t('active', s.active_count, s.enabled_count)),
    kpi(2, t('cacheHits'), cache == null ? '—' : cache.toFixed(1) + '%',
      t('cached', tokens(s.period_cached_input_tokens)), cache),
    kpi(3, t('tightest'), fmt.label(value, config.display_metric),
      [...new Set(parts.filter(Boolean))].join(' · ') || t('noPlan'), value, tight?.severity),
  ];
}

function inlineStatus(item, metric, fmt, notice) {
  const { t } = fmt;
  if (!item.enabled) return node('span', 'quota-dim', t('off'));
  if (item.status === 'not_installed') return node('span', 'quota-dim', t('notDetected'));
  const win = item.quota?.tightest;
  const value = reading(win, metric);
  if (value == null) {
    const status = node('span', 'quota-dim', expired(win) ? t('status.reset_passed') : notice.status || '—');
    status.title = notice.hint;
    return status;
  }
  const label = fmt.label(value, metric, true);
  const reset = fmt.reset(win);
  const level = win.severity || 'ok';
  const wrap = node('span', 'quota-inline-bar quota-sev-' + level);
  wrap.title = [win.group, fmt.windowName(win), reset.title].filter(Boolean).join(' · ');
  wrap.append(progress(value, level, item.display_name + ' · ' + label), node('b', '', label));
  if (reset.text) {
    const caption = node('small', '', reset.text);
    caption.title = reset.title;
    wrap.append(caption);
  }
  return wrap;
}

function modelTable(models, fmt) {
  const { t } = fmt;
  const table = node('table', 'usage-table quota-model-table');
  const head = table.createTHead().insertRow();
  for (const key of ['model', 'turnCount', 'totalTokens', 'output', 'cache']) {
    head.append(node('th', '', t(key)));
  }
  const body = table.createTBody();
  for (const m of models) {
    const row = body.insertRow();
    const name = !m.model || m.model === '未标注模型' ? t('unknownModel') : m.model;
    row.insertCell().append(node('code', '', name));
    row.insertCell().textContent = exact(m.turns);
    const count = row.insertCell();
    count.textContent = tokens(m.total_tokens);
    count.title = exact(m.total_tokens);
    row.insertCell().textContent = tokens(m.output_tokens);
    row.insertCell().textContent = m.input_tokens > 0 && Number.isFinite(m.cached_input_tokens)
      ? Math.round(m.cached_input_tokens * 100 / m.input_tokens) + '%' : '—';
  }
  return table;
}

function rowDetail(item, cfg, fmt, notice) {
  const { t } = fmt;
  const { quota, period } = item;
  const body = node('div', 'quota-row-detail');
  const meta = text => node('p', 'quota-detail-meta', text);
  const path = node('code', '', item.source_label);
  if (!item.enabled || item.status === 'not_installed') {
    const note = meta(t(item.enabled ? 'notFound' : 'offLog') + ' · ');
    note.append(path);
    body.append(note);
    return body;
  }
  if (quota) body.append(meta(fmt.source(quota)));
  if (notice.hint) body.append(meta(notice.hint));
  for (const group of quota?.groups || []) {
    for (const win of group.windows) {
      const strip = node('div', 'quota-detail-strip');
      const passed = expired(win);
      const label = passed ? t('status.reset_passed') : fmt.label(reading(win, cfg.display_metric), cfg.display_metric);
      strip.append(node('span', '', group.name + ' · ' + fmt.windowName(win)), node('b', '', label));
      if (!passed) strip.append(node('span', '', fmt.reset(win).title));
      body.append(strip);
    }
  }
  const stats = node('div', 'quota-detail-strip');
  for (const [key, value] of [['input', period.input_tokens], ['cacheHits', period.cached_input_tokens], ['output', period.output_tokens]]) {
    const part = node('span', '', t(key) + ' ');
    part.append(node('b', '', tokens(value)));
    stats.append(part);
  }
  const sessions = item.sessions_period === 1 ? t('oneSession') : t('sessions', exact(item.sessions_period));
  const source = node('span', 'quota-detail-src');
  source.append(path);
  stats.append(node('span', '', fmt.turns(period.turns) + ' · ' + sessions), source);
  body.append(meta(t('lastActivity', fmt.past(item.latest_activity_at))), stats);
  body.append(item.by_model.length ? modelTable(item.by_model, fmt)
    : meta(t('noConversations', fmt.range(cfg.lookback_days))));
  return body;
}

function updateRows(cards, state, fmt) {
  const { t } = fmt;
  const cfg = state.config;
  const range = fmt.range(cfg.lookback_days);
  const focused = cards.contains(document.activeElement) ? document.activeElement : null;
  const old = new Map([...cards.children].map(row => [row.dataset.quotaRow, row]));
  for (const [index, item] of state.providers.entries()) {
    const row = old.get(item.provider) || node('details');
    old.delete(item.provider);
    row.dataset.quotaRow = item.provider;
    row.className = row.open ? 'quota-row persist-open' : 'quota-row';
    row.ontoggle = () => { if (!row.open) row.classList.remove('persist-open'); };
    if (!item.enabled || item.status === 'not_installed') row.classList.add('is-muted');
    else if (item.severity !== 'ok') row.classList.add('is-' + item.severity);
    const head = row.firstElementChild || node('summary', 'quota-row-summary');
    const name = node('span', 'qr-name');
    name.append(providerIcon(item.provider), node('strong', '', item.display_name));
    if (item.quota?.plan) name.append(node('span', 'quota-plan-tag', item.quota.plan));
    const today = node('span', 'qr-num', tokens(item.today.total_tokens));
    today.title = t('todayTitle', exact(item.today.total_tokens), fmt.turns(item.today.turns));
    const period = node('span', 'qr-num qr-strong', tokens(item.period.total_tokens));
    period.dataset.period = range;
    period.title = t('periodTitle', range, exact(item.period.total_tokens));
    const cache = Number.isFinite(item.cache_hit_rate) ? Math.round(item.cache_hit_rate * 100) + '%' : '—';
    const status = node('span', 'qr-status');
    const notice = fmt.notice(item);
    status.append(inlineStatus(item, cfg.display_metric, fmt, notice));
    head.replaceChildren(name, today, period, node('span', 'qr-num qr-dim', cache), status);
    // Preserve native disclosure state and focus across reordering and polling.
    if (!head.parentNode) row.append(head);
    const detail = rowDetail(item, cfg, fmt, notice);
    if (head.nextElementSibling) head.nextElementSibling.replaceWith(detail);
    else row.append(detail);
    if (cards.children[index] !== row) cards.insertBefore(row, cards.children[index] || null);
  }
  for (const stale of old.values()) stale.remove();
  if (focused?.isConnected && document.activeElement !== focused) focused.focus({preventScroll:true});
}

// The rail lives outside the page. Reuse the snapshot instead of a second scan.
export function updateBadge(badge, fmt) {
  const link = document.querySelector('[data-quota-nav]');
  if (!link) return;
  const old = link.querySelector('.wb-badge');
  if (!badge) return old?.remove();
  const label = old || node('small');
  label.translate = false;
  label.className = 'wb-badge wb-badge-' + badge.tone;
  label.textContent = badge.count;
  label.title = fmt.t('alertCount', badge.count);
  if (!old) link.append(label);
}

export function mount(root, state) {
  const lifecycle = new AbortController();
  const controls = createControls(root, state, lifecycle.signal);
  const enabled = state.config.enabled;
  root.dataset.enabled = enabled ? '1' : '0';
  root.classList.toggle('quotas-optin', !enabled);
  root.replaceChildren(controls.element);
  const destroy = () => lifecycle.abort();
  if (!enabled) {
    for (const key of ['days', 'metric', 'pollSec']) delete root.dataset[key];
    return { controls, destroy, draw: (_, fmt) => controls.localize(fmt) };
  }

  const kpis = node('div', 'quota-kpis');
  kpis.id = 'quota-summary';
  const wrap = node('div');
  wrap.id = 'quota-trend-wrap';
  const list = node('section', 'quota-list-box');
  const columns = node('div', 'quota-list-head');
  const cards = node('div', 'quota-list-body');
  cards.id = 'quota-cards';
  const footer = node('p', 'quota-foot-line');
  const activity = node('a');
  activity.href = root.dataset.activity;
  list.append(columns, cards);
  root.append(kpis, wrap, list, footer);
  const charts = createCharts(root, wrap);
  lifecycle.signal.addEventListener('abort', charts.destroy);
  const plans = createPlans(root, lifecycle.signal);
  function draw(next, fmt) {
    const { t } = fmt;
    const cfg = next.config;
    root.dataset.days = cfg.lookback_days;
    root.dataset.metric = cfg.display_metric;
    root.dataset.pollSec = cfg.poll_interval_sec;
    controls.localize(fmt);
    controls.sync(next);
    for (const f of controls.ranges.children) {
      const selected = Number(f.dataset.quotaRangeForm) === cfg.lookback_days;
      const button = f.querySelector('button');
      button.classList.toggle('is-active', selected);
      button.setAttribute('aria-pressed', String(selected));
    }
    kpis.replaceChildren(...summary(next, fmt));
    list.setAttribute('aria-label', t('details'));
    const period = node('span', 'qr-num', fmt.range(cfg.lookback_days));
    period.id = 'quota-col-period';
    columns.replaceChildren(node('span', '', 'Agent'), node('span', 'qr-num', t('today')),
      period, node('span', 'qr-num', t('cache')), node('span', 'qr-status', t('status')));
    updateRows(cards, next, fmt);
    charts.draw(next, fmt);
    plans(next, fmt);
    activity.textContent = t('activity');
    footer.replaceChildren(t(next.mode === 'local_with_agy' ? 'onlineNote' : 'localNote') + ' · ', activity);
  }
  return { controls, destroy, draw };
}
