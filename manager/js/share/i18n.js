import { labels } from '../shared/i18n.js';

export const t = labels({
  title:['分享个人记忆到共享库','Share a personal memory with a team'],
  before:['将「','Copy “'], after:['」复制到团队库。团队成员可查看副本，个人库原文保留。','” to a shared library. Your team can view the copy. Your personal original stays in place.'],
  aliases:['团队可见的别名','Aliases visible to the team'], keywords:['团队可见的关键词','Keywords visible to the team'],
  destination:['目标共享库','Destination library'], layer:['副本类别（原文为{0}）','Copy category (originally {0})'],
  choose:['请选择共享副本的类别','Choose a category for the copy'],
  consent:['我已确认副本适合新的类别','I have checked that this copy belongs in the new category'],
  overwrite:['我已核对同名条目，确认覆盖此版本（旧版将保存在本机回收站）',
    'I have reviewed the existing entry and agree to replace this version. Its previous version will go to local trash.'],
  cancel:['取消','Cancel'], share:['确认分享','Share copy'], blocked:['此库无法使用同名条目，请换一个目标库。','An entry by this name cannot be used here. Choose another library.'],
  open:['查看「{0}」','View “{0}”'], updated:[' · 更新于 {0}',' · Updated {0}'],
  match:['。请核对同名条目，只有选择相同类别才能覆盖。','. Review the existing entry. You can replace it only in the same category.'],
  none:['此库没有可写类别，请换一个目标库。','This library has no writable categories. Choose another one.'],
  empty:['请为副本选择合适的类别。','Choose a category for the copy.'],
  unavailable:['此库不接受原类别，请为副本选择合适的类别。','The original category is unavailable here. Choose one for the copy.'],
  changed:['仅更改副本的类别，个人记忆保留原类别。','Only the copy will change category. Your original keeps its current category.'],
  same:['副本与原文的类别相同。','The copy and original use the same category.'],
});
