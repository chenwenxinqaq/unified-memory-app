import { query } from '../shared/dom.js';
import { layerName } from '../shared/format.js';
import { t as list } from '../library/i18n.js';
import { symbol } from '../shared/icons.js';
import { libraryLabel, t } from './i18n.js';

const parents = new Map(Object.entries({skill:'skills', memory_import:'clients', upkeep:'activity', conflicts:'sync_hub',
  edit_index:'index', new:'library', edit:'library', edit_topic:'library', l0_review:'library'}));
export const parent = screen => parents.get(screen);
export function destination(library, name) {
  return query({library, ...(name === 'library' ? {} : name === 'skills' ? {tab:'skills'} : {view:name})});
}

function librarySwitch({libraries, library, label, screen}, {h, link}) {
  if (libraries.length < 2) {
    const title = libraryLabel(library, label);
    return h('div', {class:'wb-only-library', title}, title);
  }
  function name(entry) {
    const title = libraryLabel(entry.key, entry.label);
    return [h('span', {title}, title),
      entry.access !== 'personal' && h('small', null, t(entry.access === 'readonly' ? 'only' : 'team'))];
  }
  const skills = screen === 'skills' || screen === 'skill';
  return h('details', 'library-pop library-switch',
    h('summary', {title:t('switch')}, name(libraries.find(item => item.key === library)), '⌄'),
    h('div', 'library-popover', h('nav', {'aria-label':t('switch')}, h('ul', 'lib-pills',
      libraries.map(item => h('li', null, link(destination(item.key, skills ? 'skills' : 'library'), name(item), '',
        {'aria-current':item.key === library && 'page'})))))));
}

function context(data, {h, link, button}, csrf) {
  const {library, current, paths, device, update} = data;
  function version() {
    if (update === 'desktop') return h('div', {class:'rail-version', id:'rail-version', hidden:true});
    if (update === 'cli') return button(t('check'), '', {type:'button', id:'cli-update-check', 'data-csrf':csrf});
    return h('span', {class:'preview-label', title:update === 'preview' && t('previewHint')}, t(update));
  }
  return h('div', 'wb-bottom',
    h('div', null, link(destination(library,'activity'), list('status'), 'wb-status'), version()),
    h('details', 'wb-context library-pop',
      h('summary', {title:t('stats'), class:'wb-device','aria-busy':'true'}, h('span', null, device), ' · ', t('loading')),
      h('div', 'library-popover', h('dl', null,
        h('dt', null, t('current')), h('dd', null, h('code', null, current)),
        Object.entries(paths).map(([key,value]) => [h('dt', null, t(key)), h('dd', null, h('code', null, value))]),
        h('dt', {id:'wb-version-label', hidden:true}, t('version')), h('dd', {id:'wb-version', hidden:true})),
      h('p', null, t('metricHint')))));
}

export function rail(data, ui, csrf) {
  const {h, link, button, glyph} = ui;
  const {library, screen, layers, quota, vault, reviews} = data;
  const section = screen === 'l0_review' ? screen : parent(screen) || screen;
  const {lens, layer, layout} = screen === 'library' ? data.filters : {};
  const group = (id, label, rows, name = label) => h('nav', {class:'wb-'+id, 'aria-label':t(name)}, h('h2', null, t(label)), rows);
  const active = yes => yes ? 'page' : null;
  function filter(key, category) {
    const code = category ? key : '';
    const value = !category && key !== 'library' ? key : '';
    const on = section === 'library' && (category ? layer === code : !layer && (lens || '') === value);
    const label = category ? layerName(key) : t(key === 'library' ? 'available' : key);
    const icon = category ? h('b', 'wb-tag layer-badge layer-'+code, code) : glyph(key,18);
    return link(query({library, lens:value, layer:code, layout}),
      [icon, h('span', null, label), h('small', {'data-count':key})],
      category ? 'wb-view' : 'wb-view wb-'+key, {'aria-current':active(on), title:label, 'data-label':label});
  }
  function tool(name) {
    const badge = name === 'quotas' && quota && h('small',
      {class:'wb-badge wb-badge-'+quota[1], title:t('quotaHint', quota[0])}, quota[0]);
    return link(destination(library, name), [glyph(name === 'sync_hub' ? 'sync' : name,18), h('span', null, t(name)), badge], '',
      {'aria-current':active(section === name), title:t(name), 'data-label':t(name), 'data-quota-nav':name === 'quotas' && section === name});
  }
  return h('aside', {id:'wb-rail', class:'wb-rail', 'aria-label':t('nav'), translate:'no',
    'data-summary-url':screen !== 'library' && query({view:'overview', library})},
    h('div', 'wb-brand',
      link(query({library}), [symbol(), h('strong', null, 'Unified Memory')], '', {'aria-label':'Unified Memory'}),
      button(glyph('close',18), 'icon-btn rail-close', {type:'button', 'aria-label':t('closeNav')})),
    h('div', 'wb-switch', glyph('collection',17), librarySwitch(data, ui)),
    h('div', 'wb-rail-scroll',
      group('views', 'library', ['library','attention','hits'].map(name => filter(name,false)), 'views'),
      group('layers', 'layers', layers.map(code => filter(code,true))),
      group('tools', 'workspace', ['activity','quotas','skills'].map(tool)),
      group('manage', 'manage', [tool('clients'), vault && tool('vault'), tool('sync_hub'), tool('index'), reviews && tool('l0_review')])),
    context(data, ui, csrf));
}
