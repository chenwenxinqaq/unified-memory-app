import { query } from '../shared/dom.js';
import { formFields } from '../shared/forms.js';
import { layerTitle } from '../shared/layers.js';
import { t } from './i18n.js';

export function choice(target, source, layer = target.layers.includes(source) ? source : '') {
  const {existing, layers} = target;
  const changed = !!layer && layer !== source;
  const replace = !!existing.revision && existing.layer === layer;
  const blocked = existing.blocked || (!!existing.revision && !replace);
  const hint = !layers.length ? 'none' : !layer ? layers.includes(source) ? 'empty' : 'unavailable' : changed ? 'changed' : 'same';
  return {layer, changed, replace, blocked, hint, revision:replace ? existing.revision : ''};
}

export function layerChoices({h}, layers, selected) {
  return [h('option', {value:''}, t('choose')), layers.map(key =>
    h('option', {value:key, selected:key === selected}, layerTitle(key), ' (' + key + ')'))];
}

export function existingHint({link, h}, {key, existing}, state) {
  if (existing.blocked) return [h('span', null, t('blocked'))];
  if (!existing.revision) return [];
  const href = query({library:key, topic:existing.path}, '#detail-title');
  return [link(href, t('open', existing.title), '', {target:'_blank', rel:'noopener'}), ' · ' + existing.layer,
    existing.updated ? h('span', null, t('updated', existing.updated.slice(0,16).replace('T',' '))) : '',
    !state.replace ? h('span', null, t('match')) : ''];
}

export function render(data, ui, csrf) {
  const {h, button, fields} = ui;
  const {layer, targets, library, topic, revision} = data;
  const first = targets[0];
  const initial = choice(first, layer);
  const {field, check} = formFields(ui);
  return h('dialog', {id:'share-dialog', class:'confirm-dialog share-dialog', closedby:'any', 'aria-labelledby':'share-dialog-title'},
    h('div', 'dialog-body', h('h2', {id:'share-dialog-title'}, t('title')),
      h('p', null, t('before'), h('strong', null, data.title), t('after')),
      ['aliases','keywords'].map(key => !!data[key].length && h('p', null, t(key), ' · ',
        lang => data[key].join(lang === 'en' ? ', ' : '、'))),
      h('form', {action:'/share_topic#feedback', method:'post', class:'share-form'},
        fields({csrf, library, topic, revision, target_mount:first.mount, target_revision:initial.revision}),
        field('target_library', t('destination'), {id:'share-target-lib', required:true, value:first.key,
          choices:targets.map(({key,label}) => [key,label])}),
        h('div', 'field-group',
          h('label', {class:'field-label', for:'share-target-layer'}, t('layer', layerTitle(layer))),
          h('select', {id:'share-target-layer', name:'target_layer', 'aria-describedby':'share-layer-hint', required:true},
            layerChoices(ui, first.layers, initial.layer)),
          h('p', {id:'share-layer-hint', class:'field-hint', 'aria-live':'polite'}, t(initial.hint))),
        h('div', {id:'share-layer-change', hidden:true}, check('confirm_layer_change', t('consent'), false, {disabled:true})),
        h('p', {class:'agent-issue', id:'share-existing', 'aria-live':'polite', hidden:!initial.blocked && !initial.replace},
          existingHint(ui,first,initial)),
        h('div', {id:'share-overwrite', hidden:!initial.replace},
          check('overwrite', t('overwrite'), false, {disabled:!initial.replace, required:initial.replace})),
        h('div', 'dialog-actions',
          button(t('cancel'), 'btn btn-ghost', {type:'button', commandfor:'share-dialog', command:'close'}),
          button(t('share'), 'btn btn-primary', {disabled:!!initial.blocked || !initial.layer})))));
}
