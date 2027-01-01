import { query } from '../shared/dom.js';
import { detailHeader } from '../shared/detail.js';
import { diffBox } from '../shared/diff.js';
import { formFields } from '../shared/forms.js';
import { t } from './i18n.js';

function comparison(n, {h, glyph, button}) {
  const id = 'sources-' + n;
  const style = 'btn btn-secondary btn-compact';
  return h('div', 'comparison-tools', h('h2', 'conflict-subhead', t('diff')),
    button([glyph('grid'), h('span', null, t('hide'))], style, {
      type:'button', title:t('toggle'), 'aria-controls':id, 'aria-expanded':'true',
    }),
    button([glyph('link'), t('scroll')], style, {
      type:'button', title:t('link'), 'aria-controls':id, 'aria-pressed':'true',
    }));
}

function conflict(item, n, {key, readonly}, ui, csrf) {
  const {h, post, glyph, button} = ui;
  const {field, actions, submit} = formFields(ui);
  const url = '/resolve_conflict#feedback';
  const fields = strategy => ({csrf, library:key, conflict_revision:item.revision, conflict_file:item.path, strategy});
  const quick = (strategy, label, style) =>
    post(url, fields(strategy), '', button(t(label), 'btn btn-' + style + ' btn-compact'));
  const pane = (label, text) => h('div', 'conflict-col', h('p','conflict-col-title',label),
    h('pre', {class:'markdown-raw conflict-pre', tabindex:0, 'aria-label':label}, text));
  const local = t('localVersion', item.original);
  const remote = t('remoteVersion', item.path);
  return h('article', 'conflict-card',
    h('div', {class:'conflict-card-head', 'data-feedback-anchor':true},
      h('div', null, h('strong', null, t('conflict', n), h('code', null, item.original)),
        h('p', 'hub-card-path', t('remoteCopy'), h('code', null, item.path))),
      !readonly && h('div', 'conflict-quick-actions', quick('keep_local','local','secondary'),
        item.can_replace && quick('use_remote','remote','primary'))),
    (readonly || item.moved) && h('p', 'field-hint', t(readonly ? 'readonly' : 'moved')),
    comparison(n, ui), diffBox(item.diff, ui, t(readonly ? 'identical' : 'same'), [local, remote]),
    h('div', {class:'conflict-columns', id:'sources-'+n}, pane(local, item.local), pane(remote, item.remote)),
    item.can_replace && h('details', 'mount-edit-drawer', h('summary', null, glyph('edit'), t('custom')),
      post(url, fields('custom_merge'), 'edit-form hub-inline-form',
        field('merged_content', t('field'), {id:'merged-'+n, rows:14, required:true, value:item.local}),
        actions(submit(t('save'), 'primary btn-compact')))));
}

export function render(data, ui, csrf) {
  const {h, link} = ui;
  const {pairs, skipped, key, label, desktop} = data;
  const home = query({library:key});
  const style = 'btn btn-ghost btn-compact';
  return [
    detailHeader(ui, {desktop, title:t('title', label), actions:[
      link(query({library:key, view:'sync_hub'}, '#detail-title'), t('sync'), style), link(home, t('back'), style),
    ]}),
    pairs.length || skipped ? h('div', 'conflict-list',
      !!skipped && h('p', 'agent-issue', t('skipped', skipped)),
      pairs.map((row, index) => conflict(row, index+1, data, ui, csrf)))
      : h('div', 'empty-state-card', h('h2', null, t('empty')), h('p', null, t('clean'), link(home, t('home')))),
  ];
}
