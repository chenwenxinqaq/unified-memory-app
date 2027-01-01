import { labels } from '../shared/i18n.js';

export const t = labels({
  palette:['快速跳转与搜索','Quick search and navigation'], search:['快速搜索','Quick search'],
  hint:['搜索所有记忆库、标题、关键词，或输入操作名称…','Search all libraries or type an action…'],
  close:['Esc 关闭搜索','Close search (Esc)'], results:['搜索结果','Search results'],
  keys:['↑↓ 选择 · Enter 打开 · Esc 关闭','↑↓ Select · Enter Open · Esc Close'],
  empty:['没有匹配的记忆或操作。','No matching memories or actions.'],
  loading:['正在搜索…','Searching…'], failure:['搜索失败，请重试。','Search failed. Try again.'],
  changed:['记忆库已变化，请刷新后重新选择。','Libraries have changed. Reload and choose a library again.'],
  items:['记忆条目','Memories'], recent:['最近更新','Recently updated'], actions:['快捷操作','Actions'],
  fuzzy:['可能相关','Possible match'],
  new:['新建记忆','New memory'], newHint:['写入 {0}','Write to {0}'],
  activity:['读写动态与体检','Activity & health'], activityHint:['查看 AI 调用、7 天趋势与一键修复','AI access, 7-day trends and repairs'],
  clients:['客户端接入','Clients'], clientsHint:['管理 Claude / Codex / Cursor / Claude Desktop','Manage Claude / Codex / Cursor / Claude Desktop'],
  sync_hub:['共享与 Git 同步','Sharing & Git sync'], sync_hubHint:['查看个人同步与团队共享记忆库','Personal sync and shared libraries'],
  skills:['Skills 技能中心','Skills'], skillsHint:['启用或停用跨客户端共享技能','Enable or disable shared skills'],
  index:['查看 MEMORY.md 规范与索引','MEMORY.md rules & index'],
});
