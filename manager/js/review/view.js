import { query } from '../shared/dom.js';
import { detailHeader } from '../shared/detail.js';
import { proposal } from './proposal.js';
import { t } from './i18n.js';

export function render(data, ui, csrf) {
  if (data.card) return proposal(data.card, ui, csrf);
  const {h, link} = ui;
  const {cards, library, desktop, preview} = data;
  const actions = (!desktop || preview) && link(query({library, view:preview ? 'l0_review' : ''}),
    t(preview ? 'pending' : 'back'), 'btn btn-ghost btn-compact');
  return [
    detailHeader(ui, {desktop, title:t(preview ? 'revision' : 'title'), actions}),
    preview && h('p', 'task-caption', t('verify')),
    cards.length ? h('section', 'l0-review-panel', cards.map(card => proposal(card, ui, csrf))) :
      h('section', 'activity-usage', h('div', 'usage-head', h('span', 'usage-hint', t('empty')))),
  ];
}
