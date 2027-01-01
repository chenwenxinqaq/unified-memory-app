import { labels } from './i18n.js';

// Only for receipts and the manager's own errors. Never interpret document text.
const catalog = {
  skillEnabled:['技能已启用并同步到已连通客户端。','Skill enabled and synced to connected clients.'],
  skillDisabled:['技能已停用并从已连通客户端卸载。','Skill disabled and removed from connected clients.'],
  skillRequest:['技能操作或筛选条件无效。','Invalid skill action or filter.'],
  skillOrigin:['请在个人库管理本机技能的启用状态。','Manage local skills from the personal library.'],
  conflict:['冲突内容或可用范围已变化，请刷新并重新核对。','The conflict or your access changed. Refresh and review the two copies again.'],
  refresh:['请刷新页面后重试。','Refresh and try again.'],
  pending:['已加入待确认列表，请核对内容和类别后再归入记忆库。','Pending review. Check the content and category before adding to your library.'],
  unchanged:['已找到相同内容，本次没有新增待确认记忆。','This content is already in the queue. No new items were added.'],
  personal:['导入候选只能归入个人库。','Only a personal library can receive imported memories.'],
  changed:['导入原文已更新，请重新核对。','The imported text changed. Review the new version first.'],
  stale:['目标条目已变化，请重新核对后导入。','The target entry changed. Review it before importing.'],
  missing:['所选合并目标已不在索引中，请刷新后重试。','The selected entry is no longer indexed. Refresh and try again.'],
};
const msg = labels(catalog);
const byText = new Map(Object.entries(catalog).map(([key,[source]]) => [source, msg(key)]));

export function serverMessage(text) {
  const prefix = '操作未完成：';
  if (typeof text === 'string' && text.startsWith(prefix)) {
    const detail = text.slice(prefix.length);
    return lang => lang === 'en' ? 'Action incomplete. ' + (byText.get(detail)?.(lang) ?? detail) : text;
  }
  return byText.get(text) || (lang => lang === 'en' ? globalThis.window?.__umemUi?.english?.(text) ?? text : text);
}
