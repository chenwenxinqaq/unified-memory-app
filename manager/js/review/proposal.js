import { diffBox } from '../shared/diff.js';
import { formFields } from '../shared/forms.js';
import { action } from './actions.js';
import { t } from './i18n.js';

function metadata({h}, before, after) {
  const keys = ['environment_id', 'valid_until', 'verified_at', 'layer', 'title', 'description', 'aliases', 'keywords'];
  const exists = Object.keys(before).length > 0;
  const read = (obj, key) => obj[key] || (key === 'layer' ? 'L0' : '');
  function label(key, value) {
    if (key === 'environment_id') return value ? t('local', value) : t('global');
    if (key === 'valid_until' && !value) return t('forever');
    if (key === 'verified_at' && !value) return t('unverified');
    if (Array.isArray(value) && value.length) return lang => value.join(lang === 'en' ? ', ' : '、');
    return value.length ? value : t('none');
  }
  return h('dl', 'review-metadata', keys.map(key => {
    const old = read(before, key), next = read(after, key);
    const differs = exists && JSON.stringify(old || '') !== JSON.stringify(next || '');
    if ((key === 'title' && !differs) || (!old.length && !next.length &&
        !['environment_id', 'valid_until', 'verified_at'].includes(key))) return;
    return h('div', differs ? 'changed' : null, h('dt', null, t(key === 'title' ? 'headline' : key)),
      h('dd', null, differs ? [h('span', 'review-before', label(key, old)), ' → ',
        h('strong', 'review-after', label(key, next))] : label(key, next)));
  }));
}

function editForm(data, fields, ui) {
  const {h, post, button} = ui;
  const {field} = formFields(ui, data.id + '-');
  return h('details', 'l0-edit-details', h('summary', null, t('edit')),
    post('/l0_review#feedback', {...fields, op:'preview'}, 'edit-form',
      h('p', 'review-notice', t('hint')),
      field('title', t('headline'), {value:data.title, maxlength:data.limits.title, required:true}),
      field('description', t('description'), {value:data.after.description, maxlength:data.limits.description, required:true}),
      field('body', t('body'), {rows:8, value:data.body, required:true}),
      button(t('preview'), 'btn btn-compact')));
}

export function proposal(data, ui, csrf) {
  const {h} = ui;
  const {stale, writable, edit} = data;
  const fields = {csrf, ...data.fields};
  const approved = edit ? {...fields, ...edit, preview_digest:data.preview_digest} : fields;
  return h('article', {class:'review-card', id:data.id, 'data-draft':edit && 'preview'},
    h('header', 'review-head',
      h('p', null, t('author', data.client || t('client'), t(data.action)), edit && t('edited')),
      h('h2', null, data.title)),
    stale ? h('p', 'review-notice', t('stale')) :
      [metadata(ui, data.before, data.after), diffBox(data.diff, ui, t('same'))],
    writable && !stale && editForm(data, fields, ui),
    h('div', 'review-actions', writable ? [
      !stale && action(ui, '/l0_review', approved, 'approve', t(edit ? 'approveEdit' : 'approve'), true),
      action(ui, '/l0_review', fields, 'reject', t('reject')),
    ] : t('readonly')));
}
