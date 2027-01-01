import { labels } from '../shared/i18n.js';
import { address, reset } from './filters.js';

const t = labels({
  incomplete:['暂时无法显示记忆','Memories unavailable'], retry:['重新读取','Retry'],
  incompleteHint:['未能完整读取当前库。请检查文件或挂载后重试。','Some files could not be read. Check the library files or mount and retry.'],
  incompleteDetail:['读取未完成，暂时无法判断是否有匹配的记忆。','Results are incomplete. There may still be matches.'],
  local:['没有匹配的本环境专属记忆','No local memories match'], global:['没有匹配的通用记忆','No global memories match'],
  other:['没有匹配的其他环境记忆','No matches from other environments'],
  localHint:['此筛选不含通用记忆。旧版未标记环境的记忆按通用处理。','Global memories, including older entries without an environment ID, are excluded.'],
  globalHint:['此筛选不含仅在当前环境使用的记忆。','This filter excludes memories limited to this environment.'],
  otherHint:['查看其他环境不会切换当前设备的环境编号。','Browsing other environments does not change this device’s ID.'],
  available:['查看当前可用的记忆','Show available memories'],
  envDetail:['切回当前可用，可同时查看通用和本机专属的记忆。','Select Available to see both global and local memories.'],
  filtered:['没有符合筛选条件的记忆','No memories match these filters'], reset:['清除筛选','Clear filters'],
  filteredHint:['可以移除部分条件，或保留关键词重新搜索。','Remove a filter or search again using the same keywords.'],
  filteredDetail:['调整类别、时间或来源，匹配的记忆会显示在这里。','Change the category, date or source to see other matches.'],
  query:['没找到相关记忆','No matching memories'], clear:['清除搜索词','Clear search'],
  queryHint:['试试项目名或操作关键词。','Try a project name or an action.'],
  queryDetail:['缩短搜索词，或试试记忆标题中的关键词。','Try a shorter query or a word from the title.'],
  attention:['暂无待关注的记忆','Nothing needs your attention'], attentionHint:['当前没有需要你处理的事项。','You have no pending tasks.'],
  attentionDetail:['已处理完毕。新提案、待核实记忆和同步问题会出现在这里。','New proposals, verification requests and sync issues will appear here.'],
  hits:['暂无命中记录','No recent hits'], all:['查看全部记忆','View all memories'],
  hitsHint:['近 7 天没有记录到 AI 客户端成功检索或读取本库记忆。','No successful AI searches or reads in this library in the last 7 days.'],
  hitsDetail:['一次请求对同一条记忆只计一次命中。命中不代表 AI 已经采纳。','A request can hit each memory once. A hit does not imply the AI used the content.'],
  archived:['当前没有活跃记忆','No active memories'], notes:['查看已归档手记','View archived notes'],
  archivedHint:['你还可以查看之前归档的手记。','You can still view previously archived notes.'],
  archivedDetail:['已归档的手记保留在原库中，可以切换来源查看。','Archived notes stay in this library. Switch sources to see them.'],
  readonly:['当前库暂无可用记忆','No available memories'], sync:['共享与同步','Sharing and sync'],
  readonlyHint:['这是只读库。请切换记忆库，或联系维护者。','This library is read-only. Switch libraries or contact its maintainer.'],
  readonlyDetail:['当前挂载只允许阅读。维护者更新内容后，可同步查看。','Sync this read-only library after the maintainer updates it.'],
  first:['还没有可用的记忆','No memories yet'], create:['新建第一条记忆','Create your first memory'],
  firstHint:['写下结论和适用条件，方便 AI 下次找到。','Write down a conclusion and when to use it so AI can find it later.'],
  connect:['接入客户端','Connect a client'], starters:['从模板起草','Start from a template'], blank:['写一条清晰的记忆','Write a clear memory'],
  personal:['默认仅当前环境可用。保存前可以改为跨环境通用。','Entries default to this environment. You can change the scope before saving.'],
  shared:['共享库的记忆跨环境通用。保存前需确认适用于其他环境。','Shared memories apply across environments. Confirm the scope before saving.'],
  method:['记一条可复用方法','Record a reusable method'], methodHint:['例如，导出周报前怎样核对数据','How to check data before exporting a weekly report'],
  project:['记录项目当前状态','Capture project status'], projectHint:['例如，产品发布前还需确认哪些事项','What remains to check before release'],
});

export function emptyKind({incomplete, filters:f, archived, can_create}) {
  if (incomplete) return 'incomplete';
  if (f.env) return f.env;
  if (f.layer || f.window || f.source || f.status) return 'filtered';
  if (f.q) return 'query';
  if (f.lens) return f.lens;
  return archived ? 'archived' : can_create ? 'first' : 'readonly';
}

function starters(data, {h, link}) {
  const cards = Object.entries(data.starters || {}).map(([starter, layer]) =>
    link(address(data, {view:'new', starter}), [
      h('span', 'layer-badge layer-' + layer, layer),
      h('strong', null, t(starter)), h('small', null, t(starter + 'Hint')),
    ], 'wb-starter'));
  return h('section', 'wb-starters', h('h2', null, t(cards.length ? 'starters' : 'blank')), cards,
    h('p', null, t(data.personal ? 'personal' : 'shared')));
}

export function empty(data, ui, detail = false) {
  const {h, link} = ui;
  const kind = emptyKind(data);
  const first = kind === 'first';
  if (detail) return first ? starters(data, ui) : t(data.filters.env && !data.incomplete ? 'envDetail' : kind + 'Detail');
  const target = {
    incomplete:['retry', {}], filtered:['reset', reset], query:['clear', {q:''}],
    attention:['all', {lens:''}], hits:['all', {lens:''}],
    archived:['notes', {source:'user', status:'archived'}], readonly:['sync', {view:'sync_hub'}],
  };
  const [label, changes] = target[kind] || ['available', {env:''}];
  const action = first ? [
    link(address(data, {view:'new'}), t('create'), 'btn wb-compose', {'data-new-memory':true}),
    data.personal && link(address(data, {view:'clients'}), t('connect'), 'btn btn-secondary'),
  ] : link(address(data, changes), t(label));
  return [h('div', 'library-empty', h('h2', null, t(kind)), h('p', null, t(kind + 'Hint')), h('div', null, action)),
    first && starters(data, ui)];
}
