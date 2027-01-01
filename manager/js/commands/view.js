import { highlighter, modifier } from '../shared/search.js';
import { expiry } from '../shared/signals.js';
import { libraryLabel } from '../shell/i18n.js';
import { t } from './i18n.js';

export function dialog({h, button}) {
  return h('dialog', {class:'cmdk-dialog', 'aria-label':t('palette'), translate:'no'},
    h('div', 'cmdk-head',
      h('input', {type:'search', class:'cmdk-input', placeholder:t('hint'), 'aria-label':t('search'),
        autocomplete:'off', maxlength:120, spellcheck:'false', role:'combobox', 'aria-autocomplete':'list',
        'aria-expanded':'true', 'aria-controls':'quick-results'}),
      button(h('kbd', 'cmdk-kbd', 'ESC'), 'cmdk-close', {type:'button', 'aria-label':t('close')})),
    h('div', {class:'cmdk-list', id:'quick-results', 'aria-label':t('results'), role:'listbox'}),
    h('p', {class:'cmdk-empty', role:'status', hidden:true}),
    h('div', 'cmdk-foot', t('keys')));
}

export function render(data, ui) {
  const {h, link, text} = ui;
  const {mark} = highlighter(ui, data.query);
  const term = data.query.toLowerCase();
  const library = text(libraryLabel(data.library, data.label));
  const actions = data.actions.map(({name, href}) => ({href, name,
    title:text(t(name)), description:name === 'index' ? library : text(t(name+'Hint', library)),
  })).filter(row => [row.title, row.description].some(value => value.toLowerCase().includes(term)));
  let next = 0;
  function section(label, rows, kind) {
    if (!rows.length) return [];
    return [h('div', {class:'cmdk-group', role:'presentation'}, t(label)), rows.map(item =>
      link(item.href, [
        h('div', 'cmdk-item-main',
          h('div', 'cmdk-item-title',
            item.layer && h('span', 'cmdk-layer layer-'+item.layer, item.layer),
            h('span', null, mark(item.title || item.ref)),
            item.expired && h('span', 'cmdk-expired', expiry(-1)),
            item.fuzzy && h('span', 'meta-chip', t('fuzzy'))),
          item.description && h('div', 'cmdk-item-sub', mark(item.description))),
        item.library && h('span', 'cmdk-item-meta', libraryLabel(item.library_key, item.library)),
        item.name === 'new' && h('kbd', 'cmdk-kbd', modifier+' N'),
      ], 'cmdk-item', {id:'quick-result-'+next++, tabindex:-1, 'data-kind':kind, role:'option'}))];
  }
  return [section(data.query ? 'items' : 'recent', data.items, 'item'), section('actions', actions, 'action')];
}
