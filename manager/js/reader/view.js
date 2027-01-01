import { query } from '../shared/dom.js';
import { labels } from '../shared/i18n.js';
import { layerTitle } from '../shared/layers.js';
import { feedback } from '../shared/detail.js';
import { serverMessage } from '../shared/messages.js';
import { referenceLink } from '../shared/reference.js';
import { proposal } from '../review/proposal.js';
import { render as suggestion } from '../upkeep/view.js';
import { render as share } from '../share/view.js';
import { actions } from './actions.js';
import { inspector, content, metadata, sourceLabel } from './inspector.js';
import { versions } from './history.js';
export { inspector, content, versions };

const t = labels({
  library:['记忆库','Library'], search:['搜索结果','Search results'], attention:['待我关注','Needs attention'],
  back:['← 返回','← Back to '], goBack:['返回{0}','Back to {0}'], focus:['专注阅读','Focus mode'],
  note:['个人手记','Personal note'], archived:['已归档','Archived'], foreign:['其他环境 · 只读 · {0}','Other environment · Read-only · {0}'],
  links:['关联记忆','Related memories'], outgoing:['引用了 ({0})','References ({0})'], incoming:['被引用 ({0})','Backlinks ({0})'],
  proposal:['审批操作约束','Review constraint'], upkeep:['核对整理建议','Review upkeep suggestion'],
  sync_issue:['核对同步状态','Review sync status'], conflict:['{0} 个文件有冲突','Conflicting files ({0})'],
  sync:['同步状态已更新','Sync status updated'], details:['查看同步详情','See sync details'],
  restricted:['这条记忆属于其他环境','This memory belongs to another environment'],
  switch:['只读查看环境 {0} 的记忆','Read the memory from {0} in read-only mode'],
  damaged:['环境字段损坏，请在原始文件中核对适用范围。','Invalid environment ID. Check the scope in the original file.'],
  unavailable:['此项已处理、已变化或当前环境不可用，请刷新清单。','Item changed, completed, or unavailable. Refresh the queue.'],
  refresh:['刷新待我关注','Refresh queue'], error:['无法读取条目','Unable to read entry'],
  home:['返回当前库概览','Back to this library'],
  absent:['当前记忆库「{0}」的索引中没有条目「{1}」。该链接可能来自其他记忆库，或索引已更新。请切换到包含它的记忆库，或返回当前库概览。','The index of “{0}” has no entry for “{1}”. Switch libraries or return to the overview.'],
  missing:['当前记忆库「{0}」的索引包含「{1}」，但对应 Markdown 文件不存在。请刷新索引或从列表重新打开。','The Markdown file for “{1}” in “{0}” is missing. Refresh the index or reopen it from the list.'],
  invalid:['条目路径「{1}」无效，请从当前记忆库列表重新打开。','Invalid entry path “{1}”. Reopen it from this library.'],
  unreadable:['无法读取当前记忆库「{0}」中的「{1}」对应文件，请检查索引与记忆目录是否一致。','Cannot read “{1}” in “{0}”. Check that the index matches the folder.'],
  format:['无法读取当前记忆库「{0}」中的「{1}」，请检查条目格式。','Cannot read “{1}” in “{0}”. Check the file format.'],
});

export function links(data, {h, glyph, link}) {
  if (!data.links?.length && !data.backlinks?.length) return null;
  function group(rows, incoming) {
    if (!rows?.length) return null;
    return h('div', incoming ? 'link-group incoming' : 'link-group',
      h('span', 'link-group-label', glyph('link'), t(incoming ? 'incoming' : 'outgoing', rows.length)),
      h('div', 'link-pills', rows.map(row => referenceLink(link, row, data.library, data.filters,
        [h('span', 'link-pill-title', row.title), h('code', null, row.path)], 'link-pill'))));
  }
  return h('section', {class:'detail-block','aria-labelledby':'links-title'},
    h('h2', {class:'block-title', id:'links-title'}, t('links')),
    h('div', 'link-groups', group(data.links, false), group(data.backlinks, true)));
}

export function title(data) {
  return data.kind === 'memory' ? data.title : t(data.kind === 'unavailable' ? 'attention' : data.kind);
}

function memory(data, ui, csrf) {
  const {h} = ui;
  const {toolbar, prompt, dialog} = actions(data, ui, csrf, sourceLabel(data));
  const chip = label => h('span', 'meta-chip', label);
  return {toolbar, badges:h('div', 'detail-badges',
    h('span', 'layer-badge layer-' + data.layer, data.layer, ' · ', layerTitle(data.layer)),
    data.note && chip(t('note')), data.foreign && chip(t('foreign', data.owner)), data.archived && chip(t('archived'))),
  body:[prompt, inspector(data, ui, csrf), content(data, ui), links(data, ui), versions(data, ui, csrf),
    h('textarea', {id:'copy-markdown-source', hidden:true, readonly:true}, data.copy),
    metadata(data, ui), dialog, data.share && share(data.share, ui, csrf)]};
}

function detail(data, ui, csrf) {
  const {h, link} = ui;
  const {kind, library, filters, health} = data;
  const params = {library, ...filters};
  if (kind === 'memory') return memory(data, ui, csrf);
  if (kind === 'proposal') return {body:proposal(data.card, ui, csrf)};
  if (kind === 'upkeep') return {body:suggestion({card:data.card}, ui, csrf)};
  if (kind === 'sync_issue') {
    const view = health.conflicts ? 'conflicts' : 'sync_hub';
    return {body:[h('p', null, health.conflicts ? t('conflict', health.conflicts) :
      health.sync_issue ? serverMessage(health.sync_issue) : t('sync')),
    link(query({...params, view}), t('details'), 'btn btn-secondary')]};
  }
  if (kind === 'restricted') return data.owner ? {
    body:link(query({...params, env:'other', ...data.target}), t('switch', data.owner), 'btn btn-ghost'),
  } : {error:t('damaged')};
  if (kind === 'error') return {error:t(data.reason, data.label, data.target.topic || data.target.entry),
    toolbar:link(query({library}), t('home'), 'btn btn-ghost btn-compact')};
  return {error:t('unavailable'), body:link(query(params), t('refresh'))};
}

export function render(data, ui, csrf) {
  const {h, link, button, glyph} = ui;
  const {toolbar, badges, body, error} = detail(data, ui, csrf);
  const {library, filters, notice} = data;
  const back = t(filters.q ? 'search' : filters.lens === 'attention' ? 'attention' : 'library');
  return [
    h('header', 'wb-reader-head',
      link(query({library, ...filters}), [t('back'), h('span', 'back-location', back)], 'reading-back', {'aria-label':t('goBack', back)}),
      h('div', 'detail-actions', toolbar),
      button(glyph('zoom',18), 'icon-btn reader-zoom', {type:'button', 'aria-label':t('focus'), title:t('focus'), 'aria-pressed':'false'}),
      h('div', {class:'reading-progress','aria-hidden':'true'}, h('progress', {max:100, value:0}))),
    h('div', 'wb-body', feedback(ui, {error:data.error ? serverMessage(data.error) : error,
      notice:notice && serverMessage(notice)}),
      badges, h('h1', {id:'detail-title', tabindex:-1}, title(data)), body),
  ];
}
