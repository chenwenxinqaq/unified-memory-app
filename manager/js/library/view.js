import { receipt } from '../shared/receipts.js';
import { controls, address } from './filters.js';
import { groups, taskLink } from './rows.js';
import { layerName } from '../shared/format.js';
import { feedback } from '../shared/detail.js';
import { serverMessage } from '../shared/messages.js';
import { empty, emptyKind } from './empty.js';
import { t } from './i18n.js';

export { groups };

function heading({q, layer, lens}) {
  if (lens === 'hits') return t('hits');
  if (q) return t('results');
  if (layer) return [layer, ' ', layerName(layer)];
  return t(lens || 'library');
}

export function column(data, ui) {
  const {h, link} = ui;
  const tasks = tail => data.tasks.filter(item => (item.kind === 'upkeep') === tail).map(item => taskLink(data, ui, item));
  return h('section', {class:'memory-column', 'aria-label':t('list')},
    controls(data, ui), h('div', 'memory-column-results', data.total ? [
      data.incomplete && data.filters.lens === 'attention' &&
        h('p', {class:'message error', role:'alert'}, t('check'), ' · ', link(address(data), t('retry'))),
      tasks(false), groups(data, ui), tasks(true),
    ] : empty(data, ui)));
}

export function placeholder(data, ui) {
  return ui.h('div', 'wb-placeholder', data.total ? t(data.groups.length ? 'choose' : 'open') : empty(data, ui, true));
}

export function render(data, ui) {
  const {h, link, glyph} = ui;
  const {error, notice, total, filters} = data;
  const compose = data.can_create && (total > 0 || !['first','incomplete'].includes(emptyKind(data)));
  return [
    feedback(ui, {error:error && serverMessage(error), notice:receipt(notice)}),
    !!data.unreadable?.length && h('p', 'message error', t('failed', lang => data.unreadable.join(lang === 'en' ? ', ' : '、'))),
    h('header', 'wb-list-head', h('h1', null, heading(filters)),
      h('span', {'aria-live':'polite'}, t(total === 1 ? 'one' : 'total', total)),
      compose && link(address(data, {view:'new'}, '#detail-title'), [glyph('plus'), t('new')], 'btn wb-compose',
        {'data-new-memory':true, 'aria-label':t('compose')})),
    column(data, ui),
  ];
}
