import { query } from '../shared/dom.js';
import { select } from '../shared/forms.js';
import { detailHeader, feedback } from '../shared/detail.js';
import { layerTitle } from '../shared/layers.js';
import { serverMessage } from '../shared/messages.js';
import { blockedEditorTitle, readMessage } from '../shared/read-errors.js';
import { t } from './i18n.js';
import { toolbar } from './toolbar.js';
export { preview } from './preview.js';

function bar(data, {h, glyph, link, button, text}) {
  const {mode, library, target, filters, label, scope} = data;
  const cancel = query({library, ...filters, ...target, view:mode === 'edit_index' ? 'index' : null},
    mode === 'new' ? '' : '#detail-title');
  return h('div', 'editor-bar', h('span', 'editor-location', glyph('folder',17), t('target'),
    h('strong', null, label || (library === 'primary' ? t('personal') : library)),
    h('span', {'data-editor-destination':true}, '· ', t(scope === 'user' ? 'user' : 'library')),
    h('span', {class:'unsaved-status', hidden:true}, t('unsaved'))),
  h('div', 'editor-actions',
    mode !== 'edit_index' && button(
      [glyph('tools'), h('span', null, text(t(data.shared ? 'scopePending' : data.memory_scope)))], '',
      {type:'button', 'data-jump-properties':true, 'aria-controls':'memory-scope', 'aria-description':t('jump'), title:t('jump')}),
    link(cancel, t('cancel'), 'btn btn-ghost'),
    button(t('save_' + mode), 'btn btn-primary', {form:'memory-editor', 'aria-keyshortcuts':'Meta+s Control+s', title:t('saveKey')})));
}

function article(data, ui) {
  const {h, button, glyph} = ui;
  const tab = (value, icon, controls, attrs) => button([glyph(icon,15), t(value)], 'editor-tab',
    {type:'button', role:'tab', 'aria-selected':String(value === 'write'), 'data-editor-tab':value,
      'aria-controls':controls, tabindex:value === 'write' ? 0 : -1, ...attrs});
  const label = (name, text, hint) => h('label', {for:name}, t(text), ' ', h('span', 'required', t(hint)));
  const body = {class:'auto-grow-textarea', name:'body', maxlength:data.limits.body, required:true};
  if (data.mode === 'edit_index') return h('div', 'field writing-page index-page',
    label('index-body', 'full', 'required'), toolbar(ui),
    h('textarea', {...body, id:'index-body', rows:24, autofocus:!data.retry}, data.body));
  return h('section', {class:'writing-page', 'aria-label':t('content')},
    h('div', 'field', label('title', 'title', 'required'),
      h('input', {id:'title', name:'title', type:'text', value:data.title, maxlength:data.limits.title,
        placeholder:t('example'), required:true, autofocus:data.mode === 'new' && !data.retry})),
    h('div', 'field',
      h('div', 'editor-field-head', label('body', 'body', 'markdown'),
        h('div', 'editor-tools',
          h('span', {id:'editor-metrics', class:'editor-metrics', 'aria-live':'polite'}),
          h('div', {class:'editor-tabs', role:'tablist', 'aria-label':t('modes')},
            tab('write','edit','body'), tab('preview','book','editor-preview'),
            tab('split','split','body editor-preview',{title:t('splitTitle'), hidden:true})))),
      h('div', {id:'editor-secret-alert', class:'editor-secret-alert', role:'alert', hidden:true}),
      toolbar(ui),
      h('textarea', {...body, id:'body', rows:6, placeholder:t('text')}, data.body),
      h('div', {class:'editor-preview', id:'editor-preview', role:'region', 'aria-label':t('region'), tabindex:0, hidden:true})));
}

function advanced(data, {h}) {
  const fresh = data.mode === 'new';
  const terms = data.terms || !!data.aliases.length || !!data.keywords.length;
  function field(name, text, attrs) {
    return h('div', 'field', h('label', {for:name}, t(text)),
      h('input', {id:name, name, type:'text', value:data[name], ...attrs}));
  }
  const term = (name, count, length) => h('div', 'field', h('label', {for:name}, t(name)),
    h('textarea', {id:name, name, rows:3, placeholder:t('limit', count, length), disabled:!data.terms}, data[name].join('\n')));
  const storage = data.allow_notes && h('fieldset', 'choice-fieldset', h('legend', null, t('storage')),
    h('div', 'radio-cards', ['index','user'].map(value => h('span', 'radio-pill',
      h('input', {type:'radio', id:'scope-opt-'+value, name:'scope', value, checked:data.scope === value}),
      h('label', {for:'scope-opt-'+value}, t(value === 'index' ? 'main' : 'user'))))));
  const open = !!(data.retry || data.slug || data.valid_until || (fresh && data.scope === 'user'));
  return h('details', {class:'editor-advanced', open},
    h('summary', null, t(fresh ? 'moreNew' : 'more'), terms && t('terms')),
    h('div', 'editor-advanced-body',
      field('description','summary',{maxlength:data.limits.description, placeholder:t('summaryHint')}),
      storage,
      fresh && field('slug','slug',{maxlength:90, autocorrect:'off', autocapitalize:'none', spellcheck:'false',
        placeholder:'weekly-report-export'}),
      h('div', 'form-row-two', field('verified_at','verified_at',{type:'date'}), field('valid_until','valid_until',{type:'date'})),
      terms && h('div', 'form-row-two', term('aliases',5,48), term('keywords',8,24)),
      terms && !data.terms && h('p', 'field-hint', t('locked')),
      !data.shared && h('span', 'field-hint', t('current'), h('code', null, data.current))));
}

function properties(data, ui) {
  const {h, glyph} = ui;
  const layer = data.layers.includes(data.layer) ? data.layer : data.layers[0];
  return h('aside', {class:'writing-properties','aria-labelledby':'properties-title'},
    h('h2', {id:'properties-title'}, glyph('tools',18), t('properties')),
    h('div', 'editor-options',
      h('label', 'field', t('category'), select(ui, {name:'layer', required:true}, data.layers.map(k => [k, layerTitle(k)]), layer)),
      data.shared ? h('label', 'field-hint', h('input', {type:'checkbox', name:'memory_scope', value:'global', required:true, id:'memory-scope'}),
        t('consent')) : [
        h('label', 'field', t('env'), select(ui, {name:'memory_scope', id:'memory-scope', required:true, 'aria-describedby':'memory_scope-hint'},
          [['local',t('local')],['global',t('global')]], data.memory_scope)),
        h('p', {class:'field-hint', id:'memory_scope-hint'}, t('scopeHint')),
      ]), advanced(data, ui));
}

function blocked(data, ui) {
  const {h, link} = ui;
  const {library, filters, owner, target, label, reason, path, blocked} = data;
  const other = blocked === 'foreign';
  const title = blockedEditorTitle(blocked);
  const badges = blocked === 'readonly' && h('div','detail-badges',h('span','meta-chip',t('badge')));
  const error = data.error ? serverMessage(data.error) : other ? !owner && readMessage('damaged') :
    blocked === 'topic' ? readMessage(reason, label, path) : ['index','readonly'].includes(blocked) && t(blocked,label);
  return [feedback(ui, {error}), detailHeader(ui, {desktop:data.desktop, title, badges}),
    other && owner ? link(query({library, ...filters, env:'other', ...target}), readMessage('switch', owner), 'btn btn-ghost') :
      link(query({library}), t('back'), 'btn btn-ghost')];
}

export function render(data, ui, csrf) {
  if (data.blocked) return blocked(data, ui);
  const {h, fields} = ui;
  const {mode, desktop, layer, path, error} = data;
  const index = mode === 'edit_index';
  const badges = mode === 'edit_topic' && h('div', 'detail-badges',
    h('span', 'layer-badge layer-'+layer, layer, ' · ', data.layers.includes(layer) ? layerTitle(layer) : null));
  const meta = path && h('p', 'detail-path', h('code', null, path));
  const info = mode === 'edit' ? t('fileNote', t(data.status), data.type, data.updated) : !index && t('fileTopic', data.type);
  return [error && feedback(ui, {error:serverMessage(error)}),
    detailHeader(ui, {desktop, title:t(mode), badges, meta}),
    h('div', 'editor-wrap',
      h('form', {class:'edit-form', id:'memory-editor', method:'post', action:index ? '/save_index#feedback' : '/save#feedback',
        'data-retry':Number(data.retry), 'aria-labelledby':'detail-title'},
      fields({csrf, ...data.fields}), bar(data, ui), article(data, ui), !index && properties(data, ui)),
      path && h('div', 'file-info', info && h('span', null, info), h('code', null, path)))];
}
