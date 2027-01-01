import { query } from '../shared/dom.js';
import { formFields } from '../shared/forms.js';
import { detailHeader } from '../shared/detail.js';
import { t as common, vaultForm } from './settings.js';
import { t } from './i18n.js';

const settingsURL = query({library:'primary', view:'sync_hub'}, '#vault-settings');
const password = (field, name = 'master_password', label = 'password') =>
  field(name, t(label), {type:'password', required:true, autocomplete:'new-password', maxlength:4096});

function unlock(ui, form, initialized) {
  const {field, submit, actions} = formFields(ui, initialized ? 'vault-' : 'init-');
  if (!initialized) return form('init', password(field), password(field, 'confirm_password', 'confirm'),
    actions(submit(t('init'))));
  const choices = ['list', 'read', 'put', 'delete'].map(value => [value, t(value)]);
  return form('use', field('action', t('action'), {choices, value:'list'}),
    field('id', t('id'), {placeholder:'qq-mail', autocomplete:'off', spellcheck:'false'}),
    field('title', t('name'), {placeholder:t('sample')}),
    field('entry_ref', t('ref'), {placeholder:'methods/qq-mail-baidu-mac-access.md'}),
    field('value', t('value'), {rows:5, spellcheck:'false', autocomplete:'off', placeholder:'{}'}),
    password(field), actions(submit(t('submit'))));
}

function rekey(ui, form) {
  const {h} = ui;
  const {field, submit, actions} = formFields(ui, 'rekey-');
  return h('details', 'hub-collapse', h('summary', null, t('rekey')),
    form('rekey', password(field), password(field, 'new_password', 'newPassword'),
      password(field, 'confirm_password', 'confirmNew'), actions(submit(t('encrypt'), 'secondary'))));
}

function sync(ui, form, {auto_sync:auto, dirty}) {
  const {h, fields} = ui;
  const {submit, actions} = formFields(ui);
  return h('section', 'hub-section',
    h('div', 'hub-toolbar', h('h2', 'hub-section-title', t('sync')),
      h('span', 'meta-chip', common(auto ? 'on' : 'off'))),
    h('p', null, t(dirty ? 'dirty' : 'clean')),
    form('auto_sync', fields({auto_sync:!auto}), actions(submit(auto ? common('stop') : t('start'), 'secondary'))),
    form('pull', actions(submit(t('pull'), 'secondary'))), form('push', actions(submit(t('push')))),
    h('p', 'field-hint', t('syncHint')));
}

export function render(data, ui, csrf) {
  const {h, link, button} = ui;
  if (data.denied) return [
    detailHeader(ui, {desktop:data.desktop, title:t('title')}),
    h('p', {class:'message error', role:'alert'}, common('personal')),
  ];
  const form = vaultForm(ui, csrf, 'vault');
  const header = detailHeader(ui, {desktop:data.desktop, title:t('title'),
    actions:link(settingsURL, t('settings'), 'btn btn-ghost btn-compact')});
  const receipt = h('section', {class:'hub-section', id:'vault-receipt', hidden:true, tabindex:-1},
    h('div', 'hub-toolbar', h('h2', 'hub-section-title', t('result')),
      button(t('clear'), 'btn btn-ghost btn-compact', {type:'button'})),
    h('p', 'field-hint', t('hint')), h('pre', {class:'markdown-raw', translate:'no'}));
  return [header, h('div', 'sync-hub vault-panel', receipt,
    h('p', {id:'vault-progress', class:'message', role:'status', hidden:true}, t('working')),
    h('p', {id:'vault-refresh', class:'message error', role:'alert', tabindex:-1, hidden:true}, t('refresh')),
    h('p', {id:'vault-failed', class:'message error', role:'alert', tabindex:-1, hidden:true}, t('failed')),
    h('p', {id:'vault-uncertain', class:'message error', role:'alert', tabindex:-1, hidden:true}, t('uncertain')),
    data.failed ? h('p', {class:'message error', role:'alert'}, common('error')) :
      !data.enabled ? [h('p', null, t('inactive')), link(settingsURL, t('enable'), 'btn btn-primary')] : [
        h('section', 'hub-section', h('h2', 'hub-section-title', t('unlock')), h('p', null, t('intro')),
          unlock(ui, form, data.initialized)),
        sync(ui, form, data), data.initialized && rekey(ui, form),
      ])];
}
