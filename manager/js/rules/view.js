import { labels } from '../shared/i18n.js';
import { query } from '../shared/dom.js';
import { detailHeader } from '../shared/detail.js';
import { markdown } from '../shared/markdown.js';

const t = labels({
  title:['记忆规则与索引','Rules and index'], nav:['全库规则和索引','Library rules and index'],
  limited:['挂载范围内的适用索引','Index within this mount’s scope'],
  full:['全库原始索引（含所有环境）','Original library index (all environments)'],
  create:['新建','New'], add:['新建记忆','New memory'], edit:['编辑 MEMORY.md','Edit MEMORY.md'],
  source:['查看源码','View source'], read:['阅读视图','Reading view'],
  failed:['无法读取当前记忆库的规则与索引。','Cannot read this library’s rules and index.'],
  retry:['重新读取','Retry'],
});

export function render(data, ui) {
  const {h, link, glyph} = ui;
  const {params, desktop, limited, content, file, failed, raw} = data;
  const href = (view, source) => query({...params, view, raw:source ? 1 : ''}, '#detail-title');
  const actions = [
    data.can_create && link(href('new'), [glyph('plus'), t('create')], 'btn wb-compose',
      {'data-new-memory':true, 'aria-label':t('add')}),
    data.can_edit && link(href('edit_index'), t('edit'), 'btn btn-primary btn-compact'),
    !failed && link(href('index', !raw), t(raw ? 'read' : 'source'), 'btn btn-secondary btn-compact'),
  ];
  const meta = [
    h('p', 'index-scope', 'MEMORY.md · ', t(limited ? 'limited' : 'full')),
    h('p', 'detail-path', h('code', null, file)),
  ];
  return [
    detailHeader(ui, {desktop, title:t('title'), meta, actions}),
    failed ? h('p', {class:'message error', role:'alert'}, t('failed'), ' ',
      link(href('index', raw), t('retry'), 'btn btn-secondary'))
      : h('section', {class:'rule-reader', 'aria-label':t('nav')}, markdown(content, ui, {outlineAfter:true})),
  ];
}
