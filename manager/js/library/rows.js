import { highlighter } from '../shared/search.js';
import { percentage, count } from '../shared/format.js';
import { timestamp } from '../shared/time.js';
import { signalLabel, reviewLabel } from '../shared/signals.js';
import { serverMessage } from '../shared/messages.js';
import { t as daily } from '../upkeep/i18n.js';
import { t } from './i18n.js';
import { address } from './filters.js';

function notes({h}, item, queue) {
  const {owner, local, target, signal, via} = item;
  const label = signalLabel(signal);
  const attention = signal.review || signal.expiry != null;
  const badges = [
    target.entry && h('span', null, t('note')),
    owner && h('span', {class:local ? 'memory-local' : 'memory-remote', title:t('device', owner)},
      local ? t('scopelocal') : t('foreign', item.device)),
    via && h('span', 'memory-signal', t(via === 'alias' ? 'alias' : 'keyword')),
    queue && signal.review && signal.expiry != null && h('span', 'memory-signal attention', reviewLabel),
    label && h('span', 'memory-signal' + (attention ? ' attention' : ''), label),
    signal.review && (signal.expiry == null || queue) && h('small', null, t('prompt')),
  ].filter(Boolean);
  return !!badges.length && h('div', 'memory-notes', badges);
}

export function groups(data, ui) {
  const {h, link} = ui;
  const {mark, snippet} = highlighter(ui, data.terms);
  function renderRow(item, grouped) {
    const {target, title, description, layer, date} = item;
    const current = data.selected && (target.topic ? target.topic === data.selected.topic : target.entry === data.selected.entry);
    return h('li', null, link(address(data, target, '#detail-title'), [
      h('div', 'memory-row-title',
        !grouped && h('span', {class:'layer-badge layer-' + layer, title:t('group' + layer)}, layer),
        h('strong', {class:'entry-title', title}, mark(title)), date && timestamp(ui, date)),
      description && h('p', 'entry-desc', snippet(description)), notes(ui, item, data.filters.lens === 'attention'),
    ], 'entry-link', {'aria-current':current && 'page'}));
  }
  return [
    data.fuzzy && h('p', 'scope-explanation', t('fuzzy')),
    data.groups.map(({layer, rows}) => {
      const entries = h('ul', {class:'entry-list memory-rows', role:'list'}, rows.map(item => renderRow(item, !!layer)));
      if (!layer) return entries;
      return h('section', {class:'memory-group', 'aria-labelledby':'group-' + layer},
        h('h2', {id:'group-' + layer}, h('span', 'layer-badge layer-' + layer, layer),
          t('group' + layer), h('span', 'memory-group-count', rows.length)), entries);
    }),
    !!data.cited.length && h('p', 'see-also', t(data.first_cites ? 'cited' : 'related'), ' ',
      data.cited.map(({topic, title}, i) => [i > 0 && (lang => lang === 'en' ? ', ' : '、'),
        link(address(data, {topic}), title)])),
  ];
}

function summary(task) {
  const {kind, type, name, facts, conflicts, title} = task;
  if (kind === 'proposal') return [title, t('proposed', task.client || t('agent'))];
  if (kind === 'sync_issue') return [t(conflicts ? 'conflicts' : 'settings'),
    conflicts ? t('countConflicts', conflicts) : serverMessage(task.issue)];
  if (type === 'merge_duplicate') return [title, t('merge', percentage(task.overlap))];
  if (type === 'archive_stale') return [daily('archive', name), t('upkeep', facts.expired ?
    daily('expired', facts.expired) : facts.stale ? daily('stale', facts.stale, facts.updated) : t('stale'))];
  if (type === 'trim_oversized') return [name, t('shorten', count(task.saved))];
  return [daily('rebuild', count(facts.issues)), t('repair')];
}

export function taskLink(data, {h}, task) {
  const [title, reason] = summary(task);
  return h('a', {class:'wb-task', 'data-review':task.kind,
    href:address(data, {[task.kind]:task.id}, '#detail-title')}, h('span', null, reason), h('strong', null, title));
}
