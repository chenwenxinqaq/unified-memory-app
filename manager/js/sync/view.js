import { query } from '../shared/dom.js';
import { gitChips } from '../shared/sync.js';
import { detailHeader } from '../shared/detail.js';
import { settings } from '../vault/settings.js';
import { addMount, describe, editMount, personalSync } from './forms.js';
import { t } from './i18n.js';

export { settings };

function mountCard(s, index, data, ui, csrf) {
  const {h, post, button, link, glyph} = ui;
  const {library, access, auth, can_edit, can_sync, options} = s;
  const [icon, color] = {personal:['book',0], rw:['branch',1], ro:['shield',2]}[access] || ['folder',3];
  const label = [
    h('span', 'panel-sign color-' + color, glyph(icon,20)),
    h('div', null, h('strong', null, s.label), h('span', 'hub-card-id', h('code', null, s.id))),
  ];
  const path = h('p', 'hub-card-path', t('path'), h('code', null, s.path));
  if (s.problem) return h('article', 'hub-card hub-card-unavailable',
    h('div', 'hub-card-head', label, h('div', 'hub-card-actions', h('span', 'chip-warn', t('unavailable')))),
    h('div', 'check-chips', h('span', 'chip-warn', t('problem', s.problem))), path, h('p', 'agent-issue', s.message));
  const base = {csrf, library, mount_revision:s.revision};
  const home = {...base, return_view:'sync_hub'};
  const test = ['github-browser','https-credential','ssh'].includes(auth) ? auth : 'test';
  const tools = (can_sync || can_edit) && h('div', 'hub-drawer-tools',
    can_sync && post('/sync_test#feedback', base, '', button(t(test), 'btn btn-secondary btn-compact')),
    can_edit && post('/rebuild_index#feedback', home, '', button(t('rebuild'), 'btn btn-secondary btn-compact')));
  return h('article', {class:'hub-card intent-row', 'data-access':access},
    h('div', 'hub-card-head', label, h('div', 'hub-card-actions intent-actions',
      s.can_resolve && link(query({library,view:'conflicts'}, '#detail-title'), t('resolve'), 'btn btn-warn btn-compact'),
      can_sync && post('/sync#feedback', home, '',
        button([glyph('sync',15), t(access === 'ro' ? 'pull' : 'now')], 'btn btn-primary btn-compact')),
      s.can_open && link(query({library}), t('browse'), 'btn btn-ghost btn-compact'))),
    h('div', 'check-chips', h('span', 'meta-chip', t(access)), h('span', 'meta-chip', t('layers', s.layers.join('/'))),
      !s.enabled && h('span', 'chip-off', t('disabled')), gitChips(s.git, ui, true)),
    describe(s, index, data, ui, csrf),
    h('details', 'stray-files', h('summary', null, glyph('folder',15), t('addresses')), path,
      s.remote && h('p', 'hub-card-path', t('remote'), h('code', null, s.remote))),
    !!(tools || options) && h('details', 'mount-edit-drawer',
      h('summary', null, glyph('tools',15), t(options ? 'settings' : 'tools')),
      tools, options && editMount(s, index, data, ui, csrf)));
}

export function render(data, ui, csrf) {
  const {h, link, glyph} = ui;
  return [
    detailHeader(ui, {desktop:data.desktop, title:t('title'),
      actions:!data.desktop && link(query({library:data.key}), t('back'), 'btn btn-ghost btn-compact')}),
    h('div', 'sync-hub',
      h('section', {class:'hub-section', id:'mounted-libraries'},
        h('div', 'hub-toolbar', h('h2', 'hub-section-title', t('libraries', data.cards.length)),
          h('nav', {'aria-label':t('nav')},
            link('#personal-sync', [glyph('sync'), t('sync')], 'btn btn-secondary btn-compact'),
            link('#add-mount', [glyph('plus'), t('add')], 'btn btn-primary btn-compact'))),
        h('p', 'field-hint', t('hint')),
        h('div', 'hub-card-list', data.cards.map((s,i) => mountCard(s, i, data, ui, csrf)))),
      personalSync(data, ui, csrf), addMount(data, ui, csrf)),
    settings(data.vault, ui, csrf),
  ];
}
