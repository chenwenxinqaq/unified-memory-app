import { referenceLink } from '../shared/reference.js';
import { query } from '../shared/dom.js';
import { count, ago } from '../shared/format.js';
import { t } from './i18n.js';
import { approvals, health } from './health.js';
import { usage } from './usage.js';
import { trend, history } from './trend.js';

function cards({today, legacy}, {h}) {
  const scope = t(legacy ? 'current' : 'all');
  const chips = ['checkpoints_today','nudges_today','errors'].filter(k => today[k]);
  const stats = ['reads_today','writes_today','empty_searches_today','checkpoints_today','nudges_today']
    .filter((k, i) => i < 2 || today[k]).map(k => t('stat', t(k), today[k]));
  const tiles = [['reads_today', 'search', 0], ['writes_today', 'file', 1],
    ['empty_searches_today', 'target', 3], ['tokens', 'bolt', 2]];
  return [
    h('div', 'recent-panel-title', h('span', {class:'recent-stats', title:t('hint')},
      lang => [scope, ...stats].map(v => v(lang)).join(' · '))),
    h('div', 'activity-origin', h('span', {'data-mark':'auto'}, scope),
      chips.map(k => h('span', k === 'errors' ? 'act-err' : null, t('stat', t(k), today[k]))),
      h('span', 'metric-note', t('note'))),
    h('dl', 'day-totals', tiles.map(([key, icon, color]) =>
      h('div', 'day-total color-' + color,
        h('dt', null, h('span', {class:'panel-sign', 'data-mark':icon}), t(key)),
        h('dd', null, count(today[key]), h('small', null, t(key === 'tokens' ? 'estimate' : 'times')))))),
  ];
}

export function recent({recent, library, filters, legacy}, {h, link}, active = false) {
  const ref = row => reference({row, library, filters}, {link});
  const meta = row => [row.client || t('unknown'), ' · ', ago(row.age)];
  const column = (key, name, mark, render) => !!recent[key].length && h('section', {'data-mark':mark},
    h('h3', null, t(name)), h('ul', {role:'list'}, recent[key].map(row => h('li', null, render(row)))));
  if (!Object.values(recent).some(rows => rows.length)) {
    if (active) return null;
    return h('div', 'activity-empty', h('strong', null, t('noActivity')), h('p', null,
      t(legacy ? 'reconnect' : 'prompt'), ' ', link(query({library, ...filters, view:'activity'}), t('refresh'), '', {'data-refresh':true})));
  }
  return h('div', 'activity-cols',
    column('writes', 'recentWrites', 'file', r => [ref(r), h('span', 'act-meta', r.archived && t('archive'), meta(r))]),
    column('queries', 'recentQueries', 'search', r => [h('span', null, r.query),
      h('span', 'act-meta', t('matches', r.hits), ' · ', meta(r))]),
    column('hits', 'recentHits', 'target', r => [ref(r), h('span', {class:'act-meta', title:t('hitsHint')}, t('hits', r.hits))]));
}

function clients({clients, library, now, skill_only}, {h, link}) {
  const rows = clients.map(({name, status, activity:c}) => {
    const state = skill_only ? status.replace(/^hooks_/, 'skill_') : status;
    const cls = state === 'skill_ready' ? 'meta-chip' : state.endsWith('_ready') ? 'chip-ok' : 'chip-warn';
    return h('li', null, h('strong', null, name), ' ', state && h('span', cls, t(state)),
      h('span', 'act-meta', c ? t('last', ago(now - c.last_t), c.reads_today, c.writes_today)
        : t(skill_only ? 'onDemand' : 'inactive'),
        !!c?.errors_today && [' · ', h('span', 'act-err', t('callsFailed', c.errors_today))]));
  });
  return h('section', {class:'activity-usage', id:'activity-agents'}, h('div', 'usage-head',
    h('h2', null, t('agents')), link(query({library, view:'clients'}), t('manage'), 'btn btn-ghost btn-compact')),
    h('ul', {class:'activity-clients', role:'list'}, rows.length ? rows : h('li', 'act-meta', t('noClients'))));
}

export function render(data, ui, csrf) {
  const {h} = ui;
  if (data.failed) return h('p', {class:'activity-empty', role:'alert'}, t('failed'));
  const active = data.days.some(d => d.reads || d.writes);
  const overview = h('div', {id:'activity-overview'}, trend(data.days, h, data.week.write_pipeline),
    recent(data, ui, active), history(data.legacy, !active, h));
  const analysis = usage(data, ui);
  const report = health(data, ui, csrf);
  const {counts = {}, rows = []} = data.health;
  const urgent = !!(counts.error || counts.warning);
  const tab = (id, key, icon, badge) => ui.link('#' + id,
    [t(key), !!badge && h('span', urgent ? 'attention' : null, badge)], 'activity-tab', {'data-mark':icon});
  const tabs = h('nav', {class:'activity-tabs', 'aria-label':t('tabs')},
    tab('activity-overview', 'overview', 'grid'), analysis && tab('activity-analysis', 'usage', 'bolt'),
    tab('lint-section', 'health', 'shield', rows.length), tab('activity-agents', 'clients', 'screen'));
  return h('section', {class:'activity-panel', 'aria-label':t('title')}, cards(data, ui), approvals(data, ui),
    urgent && report, tabs, h('div', 'activity-pages', overview, analysis, !urgent && report, clients(data, ui)));
}


export function reference({row, library, filters}, {link}) {
  return referenceLink(link, row, library, filters);
}
