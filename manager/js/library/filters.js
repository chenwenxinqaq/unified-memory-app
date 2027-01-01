import { query } from '../shared/dom.js';
import { layerName } from '../shared/format.js';
import { searchBox } from '../shared/search.js';
import { t } from './i18n.js';

export function address({library, filters}, changes, hash) {
  const params = {library, ...filters, ...changes};
  if (params.source === 'all') delete params.source;
  if (params.status === 'active') delete params.status;
  return query(params, hash);
}

export const reset = {layer:'', window:'', env:'', status:'', source:''};

function applied({layer, window, status, source}) {
  const selected = [];
  if (layer) selected.push([layerName(layer), {layer:''}]);
  if (window) selected.push([t('window' + window), {window:''}]);
  if (status === 'archived' || source) {
    selected.push([t('source' + (status === 'archived' ? 'archived' : source)), {source:'',status:''}]);
  }
  return selected;
}

export function controls(data, ui) {
  const {h, link, glyph} = ui;
  const {filters:f, library, scopes, order} = data;
  const {q, env = '', status = 'active', source = 'all'} = f;
  const selected = applied(f);
  // Stable keys let live search keep keyboard focus even when counts or labels change.
  const choice = (label, active, changes, count, aria) => link(address(data, changes),
    [label, count != null && h('span', null, count)], '', {'aria-current':active && 'page',
      'aria-label':aria,
      'data-choice':changes.layout === 'time' ? 'layout=time' : new URLSearchParams(changes).toString()});
  const scope = h('nav', {class:'memory-scopes', 'aria-label':t('scopes')}, scopes.map(value =>
    choice(t('scope' + value), env === value, {env:value}, null, !value && env ? t('clearEnv', t('env' + env)) : null)));
  const grouped = f.layout === 'layer' || (!f.layout && !q && order !== 'hits');
  const time = f.layout === 'time' || (!f.layout && q && ['updated','created'].includes(order));
  const layout = h('nav', {class:'memory-view-switch', 'aria-label':t('view')},
    choice(t('layer'), grouped, {layout:'layer'}),
    choice(t('time'), !!time, {layout:'time', sort:order === 'created' ? 'created' : q ? 'updated' : ''}));
  const facet = (key, render) => !!Object.keys(data[key]).length &&
    h('nav', {'aria-label':t(key), class:'facet-row'}, h('b', null, t(key)),
      h('div', null, Object.entries(data[key]).map(([value, count]) => render(value, count))));
  const facets = h('div', 'library-popover facets',
    facet('layers', (layer, count) => choice(layer ? [layer === 'L4' ? t('archiveLayer') : layerName(layer), ' · ', layer] :
      t('allLayers'), layer === (f.layer || ''), {layer}, count)),
    facet('windows', (window, count) => choice(t('window' + (window || 'All')), window === (f.window || ''), {window}, count)),
    facet('sources', (key, count) => {
      const archived = key === 'archived';
      const active = archived ? status === 'archived' : status === 'active' && source === key;
      return choice(t('source' + key), active,
        {source:archived ? 'user' : key, status:archived ? 'archived' : 'active'}, count);
    }),
    h('small', null, t('current'), '　', h('code', null, data.current)));
  const sort = value => t(value === 'hits' ? 'orderHits' : value);
  const orders = ['relevance', 'updated', 'hits', 'created', 'index'].map(value => {
    if (value === 'relevance' && !q) return null;
    const changes = {sort:value === 'relevance' ? '' : value};
    if (value === 'relevance' || value === 'hits') changes.layout = '';
    if (value === 'index') changes.layout = 'layer';
    return choice(sort(value), order === value, changes);
  });
  return h('div', 'memory-column-controls', searchBox(ui, {library, ...f}, 'memory', true), scope,
    h('div', 'library-tools', layout,
      h('details', {class:'library-pop', name:'library-tools'},
        h('summary', null, glyph('sliders',16), t('filters'), selected.length ? ' · ' + selected.length : ''), facets),
      h('details', {class:'library-pop order-pop', name:'library-tools'},
        h('summary', null, sort(order), h('span', {'aria-hidden':true}, '⌄')),
        h('nav', {'aria-label':t('sort'), class:'library-popover orders'}, orders))),
    !!selected.length && h('nav', {'aria-label':t('applied'), class:'applied-filters'},
      selected.map(([label, changes]) => link(address(data, changes), [label, ' ×'], '',
        {'aria-label':t('remove', label), 'data-choice':'remove-' + Object.keys(changes)[0]})),
      link(address(data, reset), t('reset'), 'filters-clear')),
    env === 'other' && h('p', 'scope-explanation', t('readonly')));
}
