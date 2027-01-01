import { labels } from './i18n.js';

export const readMessage = labels({
  partial:['当前挂载仅开放部分层级，无法编辑全库索引。','This mount exposes only some layers. Editing the full index is unavailable.'],
  cannotEdit:['无法编辑条目','Unable to edit entry'],
  restricted:['这条记忆属于其他环境','This memory belongs to another environment'],
  switch:['只读查看环境 {0} 的记忆','Read the memory from {0} in read-only mode'],
  damaged:['环境字段损坏，请在原始文件中核对适用范围。','Invalid environment ID. Check the scope in the original file.'],
  absent:['当前记忆库「{0}」的索引中没有条目「{1}」。该链接可能来自其他记忆库，或索引已更新。请切换到包含它的记忆库，或返回当前库概览。','The index of “{0}” has no entry for “{1}”. Switch libraries or return to the overview.'],
  missing:['当前记忆库「{0}」的索引包含「{1}」，但对应 Markdown 文件不存在。请刷新索引或从列表重新打开。','The Markdown file for “{1}” in “{0}” is missing. Refresh the index or reopen it from the list.'],
  invalid:['条目路径「{1}」无效，请从当前记忆库列表重新打开。','Invalid entry path “{1}”. Reopen it from this library.'],
  unreadable:['无法读取当前记忆库「{0}」中的「{1}」对应文件，请检查索引与记忆目录是否一致。','Cannot read “{1}” in “{0}”. Check that the index matches the folder.'],
  format:['无法读取当前记忆库「{0}」中的「{1}」，请检查条目格式。','Cannot read “{1}” in “{0}”. Check the file format.'],
});

export function blockedEditorTitle(reason) {
  return readMessage(reason === 'foreign' ? 'restricted' : reason === 'partial' ? 'partial' : 'cannotEdit');
}
