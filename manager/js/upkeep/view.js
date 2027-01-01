import { query } from '../shared/dom.js';
import { count, percentage } from '../shared/format.js';
import { referenceLink } from '../shared/reference.js';
import { detailHeader } from '../shared/detail.js';
import { diffBox } from '../shared/diff.js';
import { serverMessage } from '../shared/messages.js';
import { action } from '../review/actions.js';
import { t } from './i18n.js';

const joined = values => lang => values.join(lang === 'en' ? ', ' : '、');

function describe(item, {h, link}) {
  const {facts, target, source, kind} = item;
  const ref = row => referenceLink(link, row, row.library);
  if (kind === 'merge_duplicate') {
    const terms = ['aliases', 'keywords'].map(name => {
      const values = facts.terms?.[name];
      return values?.length ? t(name, joined(values)) : null;
    });
    return {title:t('merge'), links:[t('keep'), ' · ', ref(target), h('br'), t('source'), ' · ', ref(source)],
      reason:[t('overlap', percentage(item.overlap)), terms, item.merge_error && serverMessage(item.merge_error)]};
  }
  if (kind === 'archive_stale') {
    return {title:t('archive', target.title), links:ref(target), reason:[
      facts.expired && t('expired', facts.expired), !!facts.stale && t('stale', facts.stale, facts.updated),
      t(item.reads ? 'verify' : 'unread', facts.days ?? 7, item.reads), t('destination'),
    ]};
  }
  if (kind === 'trim_oversized') {
    return {title:t('trim', target.title, count(item.saved)), links:ref(target),
      reason:t('reduction', count(item.before), count(facts.before_tokens), count(item.after), count(facts.after_tokens))};
  }
  return {title:t('rebuild', count(facts.issues)), reason:[
    t('mismatch', lang => joined(facts.refs)(lang) + (facts.more ? '…' : '')),
    item.writable && t(item.can_apply ? 'disk' : 'partial'),
  ]};
}

function suggestion(item, ui, csrf) {
  const {h} = ui;
  const {title, links, reason} = describe(item, ui);
  const fields = {csrf, ...item.fields};
  return h('article', {class:'review-card', id:item.id},
    h('header', 'review-head', h('p', null, t(item.kind)), h('h2', null, title)),
    links && h('p', 'review-links', links),
    h('p', 'review-notice', reason, !item.writable && t('readonly')),
    !!item.diff.length && diffBox(item.diff, ui),
    item.writable && h('div', 'review-actions',
      item.can_apply && action(ui, '/upkeep', fields, 'apply', t('apply'), true),
      action(ui, '/upkeep', fields, 'dismiss', t('dismiss'))));
}

export function panel(data, ui, csrf) {
  const {h, link} = ui;
  const {library, cards, dismissed, pending} = data;
  if (data.failed) return h('section', {class:'activity-usage', role:'alert'}, t('failed'), ' · ',
    link(query({library, view:'upkeep'}), t('retry')));
  const total = cards.length;
  return h('section', 'l0-review-panel',
    h('div', 'usage-head',
      h('span', 'usage-hint', t(total ? total === 1 ? 'one' : 'total' : 'empty', count(total)),
        !!pending && [' · ', link(query({library, lens:'attention'}),
          t(pending === 1 ? 'pendingOne' : 'pending', count(pending)), 'review-pending')]),
      !!dismissed && action(ui, '/upkeep', {csrf, ...data.reset}, 'reset_dismissed', t('reset', count(dismissed)))),
    cards.map(item => suggestion(item, ui, csrf)));
}

export function render(data, ui, csrf) {
  if (data.card) return suggestion(data.card, ui, csrf);
  const actions = !data.desktop && ui.link(query({library:data.library, view:'activity'}), t('back'), 'btn btn-ghost btn-compact');
  return [detailHeader(ui, {desktop:data.desktop, title:t('title', data.label), actions}), panel(data, ui, csrf)];
}
