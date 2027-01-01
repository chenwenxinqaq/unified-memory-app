import { query } from '../shared/dom.js';
import { serverMessage } from '../shared/messages.js';
import { t } from './i18n.js';

export function render({action, library, url, interactive}, {h, link, glyph}) {
  return h('section', {class:'sync-progress-card', 'aria-labelledby':'sync-progress-title'},
    h('header', 'sync-progress-header', h('span', 'sync-progress-icon', glyph('sync',23)),
      h('div', null, h('h1', {id:'sync-progress-title'}, t(action)), h('p', 'task-caption', t('caption')))),
    h('div', {class:'sync-progress-track', role:'progressbar', 'aria-labelledby':'sync-progress-title'}),
    interactive && h('aside', {class:'sync-progress-help', 'aria-labelledby':'sync-auth-title'},
      h('h2', {id:'sync-auth-title'}, glyph('shield',18), ' ', t('auth')), h('p', null, t('instructions'))),
    h('div', 'sync-progress-actions', link(url, t('refresh'), 'btn btn-ghost'),
      link(query({library,view:'sync_hub'}), t('hub'), 'btn btn-secondary')));
}

export function notice(job, {h, link, button}) {
  const {state, label, interactive} = job;
  const name = t(state);
  const title = label ? t('tagged', name, label) : name;
  const hint = state === 'running' ? t(interactive ? 'authorize' : 'continue') :
    job.message ? serverMessage(job.message) : state === 'rejected' && t('retry');
  return h('div', {class:'sync-notice', 'data-state':state === 'rejected' ? 'error' : state, translate:'no'},
    h('span', {class:'sync-notice-indicator', 'aria-hidden':'true'}),
    h('div', null, h('strong', null, title), hint && h('p', null, hint), job.link && link(job.link, t(state+'Link'))),
    state !== 'running' && button('×', 'sync-notice-dismiss', {type:'button', 'aria-label':t('dismiss', title)}));
}
