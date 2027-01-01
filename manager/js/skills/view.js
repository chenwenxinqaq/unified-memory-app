import { receipt } from '../shared/receipts.js';
import { serverMessage } from '../shared/messages.js';
import { query } from '../shared/dom.js';
import { detailHeader, feedback } from '../shared/detail.js';
import { highlighter, searchBox } from '../shared/search.js';
import { markdown } from '../shared/markdown.js';
import { t } from './i18n.js';

const current = selected => ({'aria-current':selected && 'page'});
const colorIcons = ['branch','skills','folder','tag','file','target','bolt','calendar','review','cloud'];
const icons = {
  calendar:'calendar', code:'branch', design:'skills', diagram:'grid', review:'review', writing:'file',
  memory:'collection', 'lark-':'send', drive:'cloud',
};

function category({category}, {h}) {
  return h('span', 'layer-badge layer-' + (category === 'infra' ? 'L3' : 'L2'), t(category));
}

function status({enabled}, {h}) {
  return h('span', 'skill-state ' + (enabled ? 'on' : 'off'), t(enabled ? 'enabled' : 'disabled'));
}

function card(row, params, {mark, snippet}, ui) {
  const {h, link, glyph} = ui;
  const {folder, name, description, attached, total} = row;
  const code = [...folder].reduce((sum,ch,i) => sum + (i+1)*ch.codePointAt(0), 0);
  const symbol = Object.entries(icons).find(([word]) => folder.includes(word))?.[1] ||
    (row.category === 'infra' ? 'collection' : colorIcons[code % colorIcons.length]);
  return h('li', null, link(query({...params, skill:folder}, '#detail-title'), [
    h('div', 'entry-card-head', h('span', 'skill-sign color-' + code % 6, glyph(symbol,21)),
      h('strong', 'entry-title', mark(name)), status(row, ui)),
    h('p', 'entry-desc', description ? snippet(description) : t('description')),
    h('div', 'skill-foot', category(row, ui),
      !!total && h('span', 'skill-mount', glyph('clients',14), ' ', t('mounted', attached, total)), glyph('arrow',15)),
  ], 'entry-link'));
}

function collection({params, desktop, counts, rows, categories, filtered, empty}, ui) {
  const {h, link, glyph, button} = ui;
  const {library, tab, cat, sk_state, q} = params;
  const highlight = highlighter(ui, q);
  const modes = h('div', {class:'layout-switch', role:'group', 'aria-label':t('layout')},
    ['grid','list'].map(name => button(glyph(name === 'grid' ? 'grid' : 'toc'), 'icon-btn',
      {type:'button', title:t(name), 'aria-label':t(name), 'data-layout':name})));
  return h('section', {class:'skills-collection', 'aria-label':t('browse')},
    h('div', 'skill-filter', searchBox(ui, params, 'skills', desktop),
      h('nav', {class:'skill-states', 'aria-label':t('states')}, Object.entries(counts).map(([state, count]) =>
        link(query({...params, sk_state:state === 'all' ? '' : state}), [t(state), ' (' + count + ')'],
          'seg-link', current((sk_state || 'all') === state))))),
    h('div', 'skill-category', h('nav', {'aria-label':t('category')},
      h('div', 'overview-grid', Object.entries(categories).map(([key, n]) =>
        link(query({...params, cat:key}), [glyph(!key ? 'grid' : key === 'infra' ? 'collection' : 'skills'),
          t(key || 'all'), ' ', h('span', desktop ? 'pill-count' : 'overview-num', n)], 'overview-card', current(cat === key))))),
    h('div', 'result-count', h('h2', null, t('count', rows.length)),
      filtered && link(query({library, tab}), t('clear'), 'clear-skills'), !!rows.length && modes)),
    rows.length ? h('ul', {class:'entry-list', role:'list'}, rows.map(row => card(row, params, highlight, ui)))
      : h('p', 'empty', t(empty ? 'empty' : 'none'), !empty && !!(cat || sk_state) &&
        [' ', link(query({library, tab, q}), t('widen'), 'clear-skills')]));
}

function toggle({params, can_toggle, slug, skill, doc, content, enable_all}, ui, csrf) {
  if (!can_toggle || (!skill && !enable_all)) return null;
  const enabled = skill?.enabled;
  const [label, style] = enabled ? ['disable','danger-ghost'] : slug ? ['enable','primary'] : ['enableAll','secondary'];
  const values = {csrf, ...params, folder:slug || 'all', op:enabled ? 'disable' : 'enable', doc,
    raw:content?.raw != null ? '1' : ''};
  return ui.post('/skill#feedback', Object.fromEntries(Object.entries(values).filter(([,v]) => v)), '',
    ui.button(t(label), 'btn btn-' + style + ' btn-compact'));
}

function connections({skill, connections, params}, {h, glyph, link}) {
  if (!connections.length) return null;
  return h('aside', 'skill-connections',
    h('h2', null, glyph('clients'), t('clients'), h('span', null, skill.attached + ' / ' + connections.length)),
    h('ul', null, connections.map(({name, state, enabled}) => {
      const ok = ['linked','managed_copy'].includes(state);
      const warn = ['linked_other','broken_link','standalone'].includes(state);
      return h('li', 'attachment-' + (ok ? 'success' : warn ? 'warning' : 'absent'),
        t(ok || warn ? state : 'absent', name), !enabled && [' · ', t('disabled')]);
    })),
    link(query({library:params.library, view:'clients'}), [t('manage'), ' ', glyph('arrow',14)], 'btn btn-secondary'));
}

export function render(data, ui, csrf) {
  const {h, link, glyph} = ui;
  const {params, skill, title, slug, content, doc, problem, desktop, can_toggle} = data;
  const raw = content?.raw != null;
  const actions = [
    !!slug && link(query(params), [glyph('return',15), t('back')], 'btn btn-secondary btn-compact skill-back'),
    !!doc && problem !== 'missing' && link(query({...params, skill:slug}, '#detail-title'), t('main'), 'btn btn-secondary btn-compact'),
    skill && link(query({...params, skill:slug, doc, raw:raw ? '' : '1'}, '#detail-title'),
      t(raw ? 'read' : 'raw'), 'btn btn-ghost btn-compact'),
    toggle(data, ui, csrf),
  ];
  const meta = [
    skill && h('p', 'detail-path', h('code', null, 'skills/' + slug + '/' + (doc || 'SKILL.md'))),
    h('p', 'detail-path', t(can_toggle ? 'local' : 'shared')),
  ];
  return [
    feedback(ui, {error:data.error ? serverMessage(data.error) : problem && t(problem), notice:receipt(data.notice)}),
    detailHeader(ui, {desktop, title:problem ? t('issue') : slug ? title : t('title'), meta, actions,
      badges:skill && h('div', 'detail-badges', category(skill, ui), status(skill, ui))}),
    !slug && collection(data, ui),
    skill && h('div', 'skill-document', h('div', 'skill-guide',
      !!skill.description && !doc && h('div', 'doc-summary-banner', glyph('star',17), skill.description),
      markdown(content, ui)), connections(data, ui)),
  ];
}
