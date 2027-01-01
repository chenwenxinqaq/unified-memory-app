import { labels } from '../shared/i18n.js';

export const t = labels({
  reviewPreview:['修订预览','Revision preview'],
  skip:['跳到内容区','Skip to content'], nav:['工作台导航','Workspace navigation'], closeNav:['关闭导航','Close navigation'],
  dismiss:['收起导航','Hide navigation'], switch:['切换记忆库','Switch library'], only:[' · 只读',' · Read-only'], team:[' · 共写',' · Editable'],
  local:['统一本地记忆','Local library'], available:['全部可用','Available'],
  library:['记忆库','Library'], results:['搜索结果','Search results'], attention:['待我关注','Needs attention'], hits:['AI 近期命中','Recent AI hits'],
  views:['待处理事项','Tasks'], layers:['记忆分层','Layers'], workspace:['工作区','Workspace'], manage:['管理','Manage'],
  activity:['读写动态','Activity'], quotas:['Agent 用量','Agent usage'], skills:['技能','Skills'], skill:['技能文档','Skill document'],
  clients:['客户端接入','Clients'], vault:['密钥箱','Vault'], sync_hub:['共享与同步','Sharing & sync'],
  index:['记忆规则与索引','Rules & index'], l0_review:['约束审批','Constraint review'],
  memory_import:['导入确认','Review import'], inbox:['{0} 待确认记忆','Pending memories · {0}'], back:['返回客户端接入','Back to clients'],
  conflicts:['冲突处理','Resolve conflicts'], upkeep:['整理日报','Daily upkeep'], edit_index:['编辑索引','Edit index'],
  edit:['编辑手记','Edit note'], edit_topic:['编辑记忆','Edit memory'], new:['新建记忆','New memory'],
  quotaHint:['有 {0} 个 Agent 额度触发预警','Agents with usage alerts ({0})'],
  trial:['隔离试用','Isolated trial'], preview:['本地预览','Local preview'],
  previewHint:['使用本机记忆库，保存和确认操作会生效。','Using local libraries. Saves and confirmations take effect.'],
  check:['检查更新','Check for updates'], close:['关闭','Close'], version:['应用版本','App version'],
  indexPath:['记忆入口','Memory index'], skillsPath:['统一技能库','Shared skills folder'], notesPath:['个人手记','Personal notes'],
  stats:['查看环境编号和活跃统计','Environment ID and activity'], loading:['7 天活跃 …','Active in 7 days …'],
  current:['当前环境编号','Environment ID'], metricHint:['活跃客户端按近 7 天使用过本库可见记忆的 AI 客户端去重。命中次数统计成功搜索或读取这条记忆的次数。',
    'Active clients used visible memories in this library in the last 7 days. Hits count successful searches and reads.'],
  trail:['当前位置','Current location'], search:['搜索与跳转','Quick search'], searchKey:['搜索与跳转 {0} K','Quick search {0} K'],
  toggle:['切换导航栏','Toggle navigation'], openRail:['展开导航栏','Expand navigation'], hideRail:['收起导航栏','Collapse navigation'],
  lightMode:['切换浅色外观','Switch to light mode'], darkMode:['切换深色外观','Switch to dark mode'],
  zoom:['专注阅读','Focus mode'], unzoom:['退出专注阅读 (Esc)','Exit focus mode (Esc)'],
  display:['显示与快捷键','Display & shortcuts'], frequent:['常用页面','Frequent pages'],
  shortLibrary:['记忆','Library'], shortActivity:['动态','Activity'], shortQuotas:['用量','Usage'], more:['更多','More'],
  language:['界面语言 · Language','Language · 界面语言'], system:['跟随系统','System'], theme:['界面主题','Theme'],
  classic:['经典','Classic'], tone:['明暗模式','Appearance'], auto:['自动','Auto'], light:['浅色','Light'], dark:['深色','Dark'],
  density:['列表间距','List spacing'], regular:['标准','Regular'], dense:['紧凑','Compact'], motion:['减少动态效果','Reduce motion'],
  shortcuts:['快捷键','Keyboard shortcuts'], select:['切换记忆（宽屏列表）','Switch memories (wide list)'],
  save:['保存编辑','Save edits'], exit:['关闭菜单或对话框','Close menu or dialog'],
  preferences:['显示偏好只保存在当前浏览器或桌面窗口。','Display preferences are local to this browser or desktop window.'],
  filter:['检索与筛选','Search and filters'], syncStatus:['同步状态','Sync status'],
});

// The default personal label is provided by the app. Custom and mounted names are user data.
export function libraryLabel(key, label) {
  return key === 'primary' && label === t('local')('zh-CN') ? t('local') : label;
}
