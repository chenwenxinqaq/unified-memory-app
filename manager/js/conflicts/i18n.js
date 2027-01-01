import { labels } from '../shared/i18n.js';

export const t = labels({
  title:['同步冲突对比与合并 · {0}','Compare and merge conflicts · {0}'],
  sync:['共享与同步','Sharing and sync'], back:['返回记忆库','Back to library'],
  empty:['当前记忆库没有待处理的同步冲突','This library has no unresolved sync conflicts'],
  clean:['当前未发现冲突副本。','No conflicting copies found. '], home:['返回记忆库概览','Back to library overview'],
  skipped:['有 {0} 个冲突超出当前范围或无法安全读取。请在原环境、拥有相应类别权限的记忆库中核对。',
    '{0} conflicts are outside the current scope or cannot be read safely. Review them in their original environment with access to the relevant layers.'],
  conflict:['冲突 #{0}：','Conflict #{0} · '], remoteCopy:['远端副本：','Remote copy '],
  readonly:['此库为只读，仅可对比内容。','This library is read-only. You can compare the versions.'],
  moved:['原条目已移动，仅可保留当前本地版本。','The original entry moved. Only the current local version can be kept.'],
  local:['保留本地版本','Keep local version'], remote:['采用远端版本','Use remote version'],
  diff:['行级差异（− 本地，+ 远端）','Line changes (− local, + remote)'],
  same:['两份文件内容完全相同，可直接点击「保留本地版本」清理冲突副本。',
    'Both files have identical content. Choose Keep local version to remove the conflict copy.'],
  identical:['两份文件内容完全相同。','Both files have identical content.'],
  localVersion:['本地当前版本（{0}）','Local version ({0})'], remoteVersion:['远端同步版本（{0}）','Remote version ({0})'],
  toggle:['切换双栏原文','Toggle side-by-side view'], compare:['对比原文','Compare sources'], hide:['收起原文','Hide sources'],
  link:['联动滚动本地和远端原文','Scroll local and remote sources together'], scroll:['同步滚动','Sync scrolling'],
  custom:['手工合并两边内容后保存','Merge both versions manually'],
  field:['合并后的完整 Markdown（含 frontmatter）','Complete merged Markdown including frontmatter'],
  save:['保存合并结果并清除冲突','Save merge and resolve conflict'],
});
