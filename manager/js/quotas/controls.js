import { decorateEmpty } from '../shared/illustrations.js';
import { node, glyph, agentSymbols } from '../shared/icons.js';
// Native controls keep their state while background reads or a language change
// update the dashboard. Server values are assigned to properties or text nodes.
export { node };
export function svg(tag, attrs, value) {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, val] of Object.entries(attrs)) n.setAttribute(key, val);
  if (value != null) n.textContent = value;
  return n;
}

export function icon(path) {
  const mark = svg('svg', {viewBox:'0 0 24 24', width:18, height:18, fill:'none', stroke:'currentColor',
    'stroke-width':1.8, 'stroke-linecap':'round', 'stroke-linejoin':'round', 'aria-hidden':true});
  mark.append(svg('path', {d:path}));
  return mark;
}

export function providerIcon(id) {
  const badge = node('span', 'provider-icon');
  badge.dataset.id = id;
  if (agentSymbols[id]) badge.append(icon(agentSymbols[id]));
  return badge;
}

export function progress(value, severity, name) {
  const bar = node('progress', 'quota-progress quota-fill-' + severity);
  bar.max = 100;
  bar.value = Number(Math.min(100, Math.max(0, value)).toFixed(1));
  bar.setAttribute('aria-label', name);
  return bar;
}

// Arrow keys move focus without saving a preference. Space and Enter retain
// their native button behavior, including forms for the date range.
export function choiceGroup(group) {
  group.setAttribute('role', 'group');
  group.onkeydown = event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const buttons = [...group.querySelectorAll('button:enabled')];
    const i = buttons.indexOf(event.target);
    if (i < 0) return;
    const n = buttons.length;
    const target = {ArrowLeft:i-1, ArrowRight:i+1, ArrowUp:i-1, ArrowDown:i+1, Home:0, End:n-1}[event.key];
    if (target == null) {
      if (event.key === 'Escape') group.querySelector('[aria-pressed=true]')?.focus();
      return;
    }
    event.preventDefault();
    buttons[(target+n) % n].focus();
  };
}

function form(operation, cls, fields = {}) {
  const f = node('form', cls);
  f.dataset.operation = operation;
  f.method = 'post';
  const endpoint = operation === 'refresh' || operation === 'clear' ? operation : 'config';
  f.action = '/api/quotas/' + endpoint;
  for (const [name, value] of Object.entries(fields)) {
    const input = node('input');
    Object.assign(input, {type: 'hidden', name, value});
    f.append(input);
  }
  return f;
}

function checkbox(name, checked, title) {
  const row = node('label', 'quota-check-row');
  const input = node('input');
  Object.assign(input, {type: 'checkbox', name, value: '1', checked});
  row.append(input, title);
  return row;
}

// Keep bindings local to this mount. No text matching or document traversal.
export function createControls(root, state, signal) {
  const { config: cfg, options } = state;
  const bindings = [];
  function bind(el, key, attribute) {
    bindings.push(fmt => {
      const value = typeof key === 'string' ? fmt.t(key) : key(fmt);
      if (attribute) el.setAttribute(attribute, value);
      else el.textContent = value;
    });
    return el;
  }
  const text = (tag, cls, key) => bind(node(tag, cls), key);
  let language;
  function localize(fmt) {
    if (language === fmt.language) return;
    bindings.forEach(update => update(fmt));
    language = fmt.language;
  }
  const button = (cls, key) => Object.assign(text('button', 'btn ' + cls, key), {type: 'submit'});
  const intro = !cfg.enabled;
  const config = form(intro ? 'enable' : 'save', intro ? 'quota-enable-form' : 'quota-settings-form',
    intro ? {providers_present: 1, enabled: 1} : {providers_present: 1});
  const group = node('fieldset', 'quota-check-group');
  group.append(text('legend', '', intro ? 'selectAgents' : 'tracking'));
  for (const id of options.provider_order) {
    const item = state.providers.find(p => p.provider === id);
    const name = node('span');
    name.append(node('strong', '', item.display_name));
    if (intro) {
      const small = node('small');
      small.append(bind(document.createTextNode(''), item.detected ? 'detected' : 'notDetected'), ' · ', node('code', '', item.source_label));
      name.append(small);
    }
    const row = checkbox('provider_' + id, intro ? item.detected : item.enabled, name);
    name.before(providerIcon(id));
    group.append(row);
  }
  const online = node('span');
  online.append(text('strong', '', 'online'), text('small', '', 'onlineHelp'));
  config.append(group, checkbox('agy_usage_enabled', cfg.agy_usage_enabled, online));

  const live = node('span', 'quota-live-hint');
  live.id = 'quota-live-hint';
  live.setAttribute('role', 'status');
  if (intro) {
    const card = node('div', 'ops-callout ops-callout-info quota-intro-card');
    const head = node('div', 'ops-callout-head');
    const description = node('div');
    description.append(text('strong', '', 'intro'), text('p', '', 'privacy'));
    head.append(description);
    decorateEmpty(head, 'pulse');
    const actions = node('div', 'quota-enable-actions');
    actions.append(button('btn-primary', 'enable'), live);
    config.append(actions);
    card.append(head, config);
    return { element: card, live, localize };
  }

  const toolbar = node('div', 'quota-toolbar');
  const ranges = bind(node('div', 'quota-seg'), 'range', 'aria-label');
  choiceGroup(ranges);
  for (const days of options.lookback_days) {
    const f = form('range', 'quota-inline-form', {lookback_days: days});
    f.dataset.quotaRangeForm = days;
    const choice = text('button', 'quota-seg-btn', fmt => fmt.range(days));
    choice.type = 'submit';
    bind(choice, fmt => days ? fmt.t('daysDescription', days) : fmt.t('allTime'), 'aria-description');
    f.append(choice);
    ranges.append(f);
  }
  const actions = node('div', 'quota-toolbar-right');
  const agy = node('span', 'quota-live-hint');
  agy.id = 'quota-agy-hint';
  agy.setAttribute('role', 'status');
  const refreshForm = form('refresh', 'quota-inline-form');
  refreshForm.id = 'quota-refresh-all-form';
  const refresh = node('button', 'btn btn-primary btn-compact');
  refresh.type = 'submit';
  refresh.id = 'quota-refresh-all';
  const caption = node('span');
  refresh.append(glyph('sync'), caption);
  refreshForm.append(refresh);

  const settings = node('details', 'quota-settings-pop');
  settings.id = 'quota-settings-details';
  const toggle = node('summary', 'btn btn-secondary btn-compact');
  toggle.append(glyph('tools'), text('span', '', 'settings'));
  const panel = bind(node('div', 'quota-settings-panel'), 'usageSettings', 'aria-label');
  panel.setAttribute('role', 'region');
  const heading = node('h2');
  const close = bind(node('button', 'icon-btn close-settings'), 'closeSettings', 'aria-label');
  close.type = 'button';
  close.append(icon('M6 6l12 12M18 6 6 18'));
  heading.append(text('span', '', 'usageSettings'), close);
  const grid = node('div', 'quota-settings-grid');
  function select(name, title, choices, label) {
    const field = node('label');
    const input = node('select');
    input.name = name;
    for (const value of choices) {
      const item = text('option', '', fmt => label(fmt, value));
      item.value = value;
      item.selected = cfg[name] === value;
      input.append(item);
    }
    field.append(text('span', '', title), input);
    grid.append(field);
  }
  select('poll_interval_sec', 'poll', options.poll_intervals, (fmt, n) => fmt.poll(n));
  const thresholds = [...new Set([70, 80, 90, cfg.warn_used_percent])].sort((a, b) => a - b);
  select('warn_used_percent', 'alerts', thresholds, (fmt, n) => fmt.t('threshold', n));
  select('display_metric', 'metric', ['remaining', 'used'], (fmt, key) => fmt.t(key));
  const save = node('div', 'quota-settings-actions');
  save.append(button('btn-primary btn-compact', 'save'));
  config.append(grid, save);
  const danger = node('div', 'quota-danger-row');
  const clear = form('clear');
  const disable = form('disable', '', {enabled: 0});
  clear.append(button('btn-ghost btn-compact', 'clear'));
  disable.append(button('btn-danger-ghost btn-compact', 'disable'));
  danger.append(clear, disable);
  panel.append(heading, config, danger);
  settings.append(toggle, panel);
  actions.append(live, refreshForm, settings);
  toolbar.append(ranges, actions);

  function dismiss() {
    settings.open = false;
    toggle.focus({preventScroll:true});
  }
  close.onclick = dismiss;
  document.addEventListener('pointerdown', e => {
    if (!settings.contains(e.target)) settings.open = false;
  }, {signal});
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && settings.open) dismiss();
  }, {signal});
  settings.addEventListener('focusout', e => {
    if (e.relatedTarget && !settings.contains(e.relatedTarget)) settings.open = false;
  });
  // Update only settings that actually changed on the server. A poll must
  // not undo a draft in the popover, remount the chart or move keyboard focus.
  let applied = cfg;
  function sync(next) {
    const current = next.config;
    if (next.mode === 'local_with_agy') {
      if (!agy.isConnected) live.before(agy);
    } else agy.remove();
    for (const id of options.provider_order) {
      const enabled = current.providers[id].enabled;
      if (enabled !== applied.providers[id].enabled) config.elements['provider_' + id].checked = enabled;
    }
    if (current.agy_usage_enabled !== applied.agy_usage_enabled) {
      config.elements.agy_usage_enabled.checked = current.agy_usage_enabled;
    }
    for (const key of ['display_metric', 'poll_interval_sec', 'warn_used_percent']) {
      if (current[key] !== applied[key]) config.elements[key].value = current[key];
    }
    applied = current;
  }
  return { element: toolbar, live, localize, ranges, refresh, caption, agy, settings, dismiss, sync };
}
