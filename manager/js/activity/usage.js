import { query } from '../shared/dom.js';
import { count, layerName, percentage } from '../shared/format.js';
import { labels } from '../shared/i18n.js';
import { t } from './i18n.js';

const tools = {
  memory_search:['搜索','Search'], memory_read:['读取','Read'], memory_list:['列表','List'],
  memory_upsert:['写入','Upsert'], memory_archive:['归档','Archive'], memory_libraries:['库列表','Libraries'],
  memory_history:['历史版本','History'], memory_lint:['体检','Health check'], memory_restore:['恢复版本','Restore'],
};
const toolName = labels(tools);

function table(h, headers, rows, id) {
  const row = (items, tag) => h('tr', null, items.map(item => h(tag, null, item)));
  return h('div', {class:'analysis-table', tabindex:0},
    h('table', {class:'usage-table', 'aria-labelledby':id},
      h('thead', null, row(headers, 'th')), h('tbody', null, rows.map(items => row(items, 'td')))));
}

function layers(h, byLayer, limit) {
  const headings = ['layer','returned','promoted','active','upserts'].map(key => t(key));
  const rows = Object.entries(byLayer).sort().map(([layer, c]) => [
    [layer, ' ', layerName(layer)], c.returned, c.tracked ? c.promoted + '/' + c.tracked : '—', c.opened, c.upserts,
  ]);
  return h('div', null,
    h('div', 'usage-head', h('h3', {id:'layer-usage-heading'}, t('layerTitle'))),
    table(h, headings, rows, 'layer-usage-heading'),
    h('p', 'act-meta', t('layerNote')), h('p', 'act-meta', t('limit', limit)));
}

function byTool(h, week) {
  const rows = Object.entries(week.by_tool).sort((a, b) => b[1].tokens - a[1].tokens)
    .map(([k, row]) => [Object.hasOwn(tools, k) ? toolName(k) : k, row.calls, count(row.tokens), count(row.avg_tokens)]);
  if (week.session_injections) {
    const n = week.session_injections, total = week.session_injection_tokens;
    rows.push([t('injection'), n, count(total), count(Math.round(total / n))]);
  }
  return rows.length ? table(h, [t('tool'), t('calls'), 'token', t('avg')], rows, 'usage-tools')
    : h('p', 'act-meta', t('noSize'));
}

function ranks(h, data) {
  const peak = Math.max(0, ...Object.values(data));
  if (!peak) return h('p', 'act-meta', t('none'));
  return h('ul', {class:'usage-ranks', role:'list'}, Object.entries(data).map(([rank, value]) =>
    h('li', null, h('span', 'usage-rank', t('rank', rank)),
      h('progress', {class:'usage-bar', max:peak, value, 'aria-label':t('rank', rank)}, value),
      h('span', 'usage-count', t('used', value)))));
}

export function usage({library, today, week, ref_limit}, {h, link}) {
  if (!week.searches && !week.session_injections && !Object.keys(week.by_tool).length &&
      !Object.values(week.by_layer).some(layer => Object.values(layer).some(Boolean))) return null;
  const stats = [
    [t('today'), count(today.tokens), 'token'],
    [t('week'), count(Object.keys(week.by_tool).length ? week.tokens_total : null), 'token'],
    [t('opened'), percentage(week.read_rate), t('results', week.results_read, week.results_returned)],
    [t('unused'), week.searches_without_read, t('searches', week.searches)],
  ];
  return h('section', {class:'activity-usage', id:'activity-analysis', 'aria-labelledby':'usage-heading'},
    h('div', 'usage-head', h('h2', {id:'usage-heading'}, t('usage')),
      h('span', {class:'usage-hint', title:t('cost')}, t('usageHint'), link(query({library, view:'quotas'}), t('quota')))),
    h('div', 'usage-stats', stats.map(([label, value, unit]) =>
      h('div', 'usage-stat', h('span', null, label), h('strong', null, value, h('small', null, unit))))),
    layers(h, week.by_layer, ref_limit),
    h('div', 'usage-cols', h('div', null, h('h4', {id:'usage-tools'}, t('byTool')), byTool(h, week)),
      h('div', null, h('h4', null, t('rankTitle')), ranks(h, week.read_ranks))));
}
