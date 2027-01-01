import { labels } from './i18n.js';

const t = labels({
  bound:['✓ 远端已绑','✓ Remote connected'], only:['○ 仅本地 Git','○ Local Git only'],
  notInitialized:['○ 未初始化 Git','○ Git not initialized'], conflicts:['⚠ {0} 冲突','⚠ {0} conflicts'],
  personal:['个人主库','Personal'], readonly:['共享只读','Read-only shared library'], team:['团队共写','Team library'],
  active:['⟳ 后台同步中','⟳ Syncing'], stale:['! 上次后台同步未完成','! Previous sync incomplete'],
  conflict:['⚠ 后台同步有冲突','⚠ Background sync conflicts'], error:['! 后台同步失败','! Background sync failed'],
  idle:['后台同步已开启','Background sync enabled'], remote:['✓ 远端已配','✓ Remote configured'],
  behind:['↓ 落后 {0}','↓ {0} behind'], ahead:['↑ 待推送 {0}','↑ {0} ahead'],
  local:['○ 未绑远端','○ No remote'], dirty:['● {0} 未提交','● {0} uncommitted'], off:['○ 未启用 Git','○ Git disabled'],
});

export function syncChips(s, {h}) {
  const chip = (key, cls = 'meta-chip', n) => h('span', cls, t(key, n));
  return [
    chip(s.role === 'personal' ? 'personal' : s.readonly ? 'readonly' : 'team'),
    s.auto && chip(s.state, s.state === 'active' ? 'chip-ok' : s.state === 'idle' ? 'meta-chip' : 'chip-warn'),
    gitChips(s, {h}),
  ];
}

export function gitChips(s, {h}, detailed = false) {
  const chip = (key, cls, n) => h('span', cls, t(key, n));
  if (!s.repo) return chip(detailed ? 'notInitialized' : 'off', 'chip-off');
  return [h('span', 'meta-chip', 'Git: ', s.branch),
    s.remote ? chip(detailed ? 'bound' : 'remote', 'chip-ok') : chip(detailed ? 'only' : 'local', 'chip-off'),
    !!s.dirty && chip('dirty','chip-warn',s.dirty),
    (s.remote || detailed) && !!s.ahead && chip('ahead','chip-warn',s.ahead),
    (s.remote || detailed) && !!s.behind && chip('behind','chip-warn',s.behind),
    detailed && !!s.conflicts && chip('conflicts','chip-warn',s.conflicts)];
}
