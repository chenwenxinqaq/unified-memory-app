import { serverMessage } from '../shared/messages.js';
import { query } from '../shared/dom.js';
import { importButton } from '../shared/import.js';
import { diffBox } from '../shared/diff.js';
import { layerOptions } from '../shared/layers.js';
import { t } from './i18n.js';

function destinations(item, ui) {
  const {h, link} = ui;
  const {prior, similar, merge} = item;
  const choice = (value, label) => h('label', 'merge-option',
    h('input', {type:'radio', name:'merge_target', required:!!prior, value, checked:value === merge}),
    h('span', null, label));
  if (prior) {
    if (!prior.changed) return h('p', 'field-hint', t('unchanged'));
    return h('fieldset', 'merge-suggestions', h('legend', null, t('changed')),
      prior.path && [diffBox(prior.diff, ui), choice(prior.path, t('append', prior.title))],
      choice(':new:', t('separate')));
  }
  if (!similar.length) return null;
  return h('fieldset', 'merge-suggestions', h('legend', null, t('similar')),
    choice('', t('create')),
    similar.map(({path, title, layer}) => choice(path, [t('merge'),
      link(query({topic:path}, '#detail-title'), title, '', {target:'_blank', rel:'noopener'}),
      ' ', h('code', null, path), ' (' + layer + ')'])));
}

function approve({candidate:item, limits, layers}, ui, fields) {
  if (!item) return null;
  const {h, button} = ui;
  const {prior, origin, retry} = item;
  return h('form', {class:'edit-form confirm-import', method:'post', action:'/memory_import', 'data-retry':Number(retry)},
    fields('approve', {import_id:item.id, revision:item.revision}), h('h2', null, t('review')),
    h('p', null, origin.join(' · '), prior && [' · ', prior.path ? t('prior', prior.path) : t('priorMissing')]),
    ['aliases','keywords'].map(key => !!item[key]?.length && h('p', null, t(key), ' · ',
      lang => item[key].join(lang === 'en' ? ', ' : '、'))),
    destinations(item, ui),
    ['title','description'].map(name => h('label', null, t(name), ' ',
      h('input', {type:'text', name, maxlength:limits[name], required:name === 'title', value:item[name]}))),
    h('label', null, t('body'), ' ', h('textarea', {name:'body', rows:14, required:true}, item.body)),
    layerOptions(ui, layers, item.layer),
    button(t('approve'), 'btn btn-primary'));
}

function fileForm({automatic, candidate, client, limits}, {h, button}, fields) {
  const specific = ['claude-desktop', 'cursor', 'workbuddy', 'gemini', 'deepseek'].includes(client);
  return h('details', {open:!automatic && !candidate}, h('summary', null, t('fromFile')),
    h('p', 'field-hint', t(specific ? client : 'other')),
    h('form', {class:'edit-form', method:'post', action:'/memory_import'}, fields('text'),
      h('label', null, t('title'), ' ', h('input', {type:'text', name:'title', maxlength:limits.title})),
      h('label', {'data-import-file-picker':true}, t('file'), ' ',
        h('input', {type:'file', accept:'.md,.mdc,.txt,text/plain,text/markdown', 'data-import-file':true})),
      h('p', {role:'status', 'data-import-file-status':true}),
      h('label', null, t('original'), ' ', h('textarea', {name:'body', rows:7, maxlength:limits.text, required:true})),
      button(t('add'), 'btn btn-ghost')));
}

function queue({rows, q, candidate, client, total}, {h, fields, link, button}) {
  const filters = {view:'memory_import', client};
  return h('aside', {class:'import-queue', 'aria-label':t('queue')},
    h('h2', null, t('total', total)),
    h('form', {action:'/', method:'get'}, fields(filters),
      h('label', null, t('searchLabel'), ' ', h('input', {type:'search', name:'q', value:q})),
      button(t('search'), 'btn btn-ghost btn-compact')),
    rows.length ? h('ul', 'entry-list', rows.map(({title, date, id}) => h('li', null,
      link(query({...filters, topic:id, q}, '#detail-title'),
        [h('span', null, title), ' ', h('small', null, date || t('unknownDate'))], '',
        {'aria-current':id === candidate?.id && 'page'})))) : h('p', 'empty', t('empty')));
}

export function render(data, ui, csrf) {
  const {h, link} = ui;
  if (data.error) return h('p', 'empty', serverMessage(data.error));
  const {client, clients, automatic} = data;
  const fields = (op, extra) => ui.fields({csrf, op, client, ...extra});
  return h('section', 'import-review',
    h('nav', {class:'sort-switch', 'aria-label':t('sources')}, Object.entries(clients).map(([id,name]) =>
      link(query({view:'memory_import', client:id}), name, 'pill-tab', {'aria-current':id === client && 'page'}))),
    h('div', 'import-workspace', automatic && importButton(ui, csrf, client), fileForm(data, ui, fields),
      approve(data, ui, fields)),
    queue(data, ui));
}
