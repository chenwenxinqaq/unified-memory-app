import { labels } from '../shared/i18n.js';

export const t = labels({
  sync:['正在同步','Syncing'], test:['正在验证连接','Checking connection'], mount:['正在挂载共享库','Adding shared library'],
  caption:['正在连接远端仓库，本页会自动刷新。','Connecting to the remote repository. This page refreshes automatically.'],
  auth:['GitHub 授权','GitHub authorization'],
  instructions:['如果浏览器打开了授权页，请在该页面完成确认。返回工作台后可以继续查看同步状态。',
    'If an authorization page opens, confirm in your browser. You can return to the workspace to check sync status.'],
  refresh:['查看最新状态','Check status'], hub:['返回共享与同步','Back to sharing & sync'],
  running:['正在同步','Syncing'], error:['同步未完成','Sync incomplete'], success:['同步完成','Sync complete'],
  conflict:['同步有冲突','Sync conflicts'], rejected:['无法启动同步','Cannot start sync'],
  authorize:['如果浏览器打开了 GitHub 授权页，请在浏览器中完成。','If GitHub opens in your browser, authorize there.'],
  continue:['可以继续使用记忆库。','You can keep using the library.'],
  retry:['请刷新页面后重试。','Reload and try again.'],
  successLink:['查看同步','View sync'], conflictLink:['处理冲突','Resolve conflicts'], errorLink:['返回同步','Back to sync'],
  dismiss:['关闭通知（{0}）','Dismiss notice ({0})'], tagged:['{0} · {1}','{0} · {1}'],
});
