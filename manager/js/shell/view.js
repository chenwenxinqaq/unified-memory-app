import { receipt } from '../shared/receipts.js';
import { modifier } from '../shared/search.js';
import { query } from '../shared/dom.js';
import { blockedEditorTitle } from '../shared/read-errors.js';
import { layerName } from '../shared/format.js';
import { detailHeader, feedback } from '../shared/detail.js';
import { serverMessage } from '../shared/messages.js';
import { displayDialog, updateDialog } from './display.js';
import { rail, destination, parent } from './rail.js';
import { libraryLabel, t } from './i18n.js';

export function screenTitle({screen, blocked, preview}) {
  return blocked ? blockedEditorTitle(blocked) : t(preview ? 'reviewPreview' : screen);
}

function trailTitle(data) {
  if (data.screen !== 'library') return screenTitle(data);
  const {filters} = data;
  if (filters.q) return t('results');
  if (filters.layer) return layerName(filters.layer);
  return t(filters.lens || 'library');
}

function header(data, {h, link, button, glyph}) {
  const {library, label, screen} = data;
  const up = parent(screen);
  const origin = data.parent ? query(data.parent) : destination(library, up);
  const icon = (names, cls, text, attrs) => button(names.map(name => glyph(name,18)), 'icon-btn '+cls,
    {type:'button', title:t(text), 'aria-label':t(text), ...attrs});
  return h('header', {class:'app-bar', 'data-screen':screen, translate:'no'},
    h('div', 'bar-origin',
      icon(['sidebar','menu'], 'nav-trigger','toggle', {'aria-controls':'wb-rail', 'aria-expanded':'true'}),
      h('nav', {class:'trail', 'aria-label':t('trail')},
        link(query({library}), libraryLabel(library, label), 'trail-library'), glyph('arrow',14),
        up && [link(origin, t(up), 'trail-parent'), glyph('arrow',14)],
        h('span', 'trail-current', trailTitle(data)))),
    h('div', 'bar-tools',
      button([glyph('search',16), h('span', null, t('search')), h('kbd', null, modifier+' K')], 'omnibox',
        {type:'button', 'data-cmdk-trigger':true, 'aria-label':t('searchKey', modifier), 'aria-keyshortcuts':'Meta+k Control+k'}),
      icon(['theme','sun'], 'theme-switch','darkMode'),
      icon(['preferences'], 'view-options','display', {'aria-haspopup':'dialog', 'aria-controls':'display-dialog'})));
}

function dock({library, screen}, {h, link, button, glyph}) {
  const section = parent(screen) || screen;
  return h('nav', {class:'portable-nav', 'aria-label':t('frequent'), translate:'no'},
    [['library','shortLibrary'], ['activity','shortActivity'], ['quotas','shortQuotas'], ['skills','skills']].map(([key, label]) =>
      link(destination(library,key), [glyph(key,20), h('span', null, t(label))], '', {'aria-current':section === key && 'page'})),
    button([glyph('more',20), h('span',null,t('more'))], '',
      {type:'button', 'aria-controls':'wb-rail', 'aria-expanded':'false',
        'aria-current':['clients','sync_hub','index','vault'].includes(section) && 'page'}));
}

export function render(data, ui, csrf) {
  return [ui.link('#'+data.skip, t('skip'), 'skip', {translate:'no'}), rail(data, ui, csrf), header(data, ui),
    ui.button('', 'wb-scrim', {type:'button', 'aria-label':t('dismiss'), tabindex:-1, translate:'no'}),
    dock(data, ui), displayDialog(ui,modifier), !data.desktop && updateDialog(ui)];
}

export function sheet(data, ui) {
  const {screen, desktop, client, error, notice} = data;
  const inbox = screen === 'memory_import';
  const title = inbox ? t('inbox',client) : screenTitle(data);
  const actions = inbox && ui.link(destination(data.library, 'clients'), t('back'), 'btn btn-ghost btn-compact');
  return [
    feedback(ui, {error:error && serverMessage(error), notice:receipt(notice)}),
    (inbox || ['activity','quotas','clients'].includes(screen)) && detailHeader(ui, {desktop, title, actions}),
  ];
}
