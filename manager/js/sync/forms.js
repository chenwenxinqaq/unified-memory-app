import { formFields } from '../shared/forms.js';
import { shortLayer } from '../shared/layers.js';
import { t } from './i18n.js';

function mountFields({limit, layers}, ui, prefix) {
  const {h} = ui;
  const fields = formFields(ui, prefix);
  const {field} = fields;
  const description = (value = '', local = true, personal = false, id) =>
    field('description', t(local ? 'local' : 'description'), {
      id, rows:3, maxlength:limit, value,
      hint:t(local ? 'localHint' : personal ? 'personalHint' : 'teamHint'),
      placeholder:t(personal ? 'personalExample' : 'example'),
    });
  const mode = value => field('mode', t(value ? 'access' : 'mode'), {
    value:value || 'ro', choices:[['ro', [t('read'), value && (lang => lang === 'en' ? ' (ro)' : '（ro）')]], ['rw', [t('write'), value && (lang => lang === 'en' ? ' (rw)' : '（rw）')]]],
  });
  const allowed = selected => h('div', 'field-group',
    h('span', {class:'field-label', id:prefix+'layers'}, t(selected ? 'allowed' : 'recommended')),
    h('div', {class:'layer-check-row', role:'group', 'aria-labelledby':prefix+'layers'}, layers.map(key =>
      h('label', 'layer-check-chip', h('input', {type:'checkbox', name:'layer_'+key, value:1,
        checked:(selected || ['L1','L3','L4']).includes(key)}), h('span', null, key, ' ', shortLayer(key))))));
  return {...fields, description, mode, allowed};
}

export function personalSync({key, personal:s}, ui, csrf) {
  const {h, post, glyph} = ui;
  const {pair, field, check, actions, submit} = formFields(ui, 'p-');
  return h('details', {class:'hub-collapse', id:'personal-sync', open:!s.remote},
    h('summary', null, h('span', 'hub-section-title', glyph('sync',20), t('devices')),
      h('span', 'detail-collapse-hint', t(s.remote ? 'linked' : 'unlinked'))),
    h('p', 'field-hint', t('privacy')),
    post('/sync_setup#feedback', {csrf, library:key, target_library:'personal'}, 'hub-form',
      pair(field('remote_url', t('repository'), {id:'p-remote-url', value:s.remote, required:true, placeholder:t('personalExampleUrl')}),
        field('branch', t('branch'), {value:s.branch, placeholder:'main'})),
      check('auto_commit', t('autoCommit'), s.auto_commit), check('auto_push', t('autoPush'), s.auto_push),
      actions(submit(t('later'), 'ghost'), submit(t('connect'), 'primary', {name:'after_save', value:'sync'}))));
}

export function addMount(data, ui, csrf) {
  const {h, post, glyph} = ui;
  const {field, description, pair, mode, allowed, check, actions, submit} = mountFields(data, ui, 'm-');
  return h('details', {class:'hub-collapse', id:'add-mount'},
    h('summary', null, h('span', 'hub-section-title', glyph('plus',20), t('newMount')), h('span', 'detail-collapse-hint', t('team'))),
    post('/mount_add#feedback', {csrf, library:data.key}, 'hub-form',
      field('git_url', t('url'), {id:'m-git', placeholder:t('teamExampleUrl')}), mode(), description(),
      h('details', null, h('summary', null, t('advanced')),
        pair(field('mount_id', t('id'), {id:'m-id', pattern:'[a-z0-9][a-z0-9_\\-]{0,39}', placeholder:t('defaultId')}),
          field('label', t('label'), {maxlength:60, placeholder:t('defaultLabel')})),
        pair(field('path', t('directory'), {placeholder:t('defaultDirectory')}),
          field('branch', t('branch'), {placeholder:t('defaultBranch')}))),
      allowed(), check('auto_commit', t('sharedCommit'), true), check('auto_push', t('sharedPush')),
      actions(submit(t('add')))));
}

export function describe(s, index, data, ui, csrf) {
  const {h, post, glyph} = ui;
  if (s.invalid) return h('p', 'agent-issue', t('issue'));
  const {description, actions, submit} = mountFields(data, ui, '');
  return [h('div', 'library-description',
    s.description && h('p', {translate:'no'}, s.description),
    s.local && h('p', null, h('strong', {'data-ui-label':true}, t('local')), ' · ', h('span', {translate:'no'}, s.local)),
    !s.description && !s.local && h('p', null, t(s.access+'Empty'))),
  s.can_edit && h('details', 'mount-edit-drawer', h('summary', null, glyph('tools',15), t('descriptionEdit')),
    post('/library_description#feedback', {csrf, library:s.library, mount_revision:s.revision,
      previous_description:s.description}, 'hub-inline-form',
    description(s.description, false, s.access === 'personal', 'library-description-'+index),
    actions(submit(t('descriptionSave'), 'primary btn-compact'))))];
}

export function editMount(s, index, data, ui, csrf) {
  const {post} = ui;
  const {field, description, pair, mode, allowed, check, actions, submit} = mountFields(data, ui, 'mount-'+index+'-');
  const base = {csrf, library:data.key, mount_id:s.id, config_revision:data.config_revision};
  const {remote, branch, auto_push, auto_commit} = s.options;
  return [
    post('/mount_update#feedback', base, 'hub-inline-form',
      pair(field('label', t('label'), {value:s.label, required:true, maxlength:60}), mode(s.access)),
      description(s.local),
      pair(field('remote_url', t('optional'), {value:remote, placeholder:t('sample')}),
        field('branch', t('branch'), {value:branch, placeholder:'main'})),
      allowed(s.layers),
      ui.h('div', 'checkbox-inline-group', check('enabled', t('mount'), s.enabled),
        check('auto_commit', t('commit'), auto_commit), check('auto_push', t('push'), auto_push)),
      actions(submit(t('save'), 'primary btn-compact'))),
    post('/mount_remove#feedback', base, 'mount-remove-form', submit(t('remove'), 'danger-ghost btn-compact')),
  ];
}
