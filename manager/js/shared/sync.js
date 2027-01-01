import { labels } from './i18n.js';

const t = labels({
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
    s.repo ? [h('span', 'meta-chip', 'Git: ', s.branch),
      s.remote ? [chip('remote','chip-ok'), !!s.behind && chip('behind','chip-warn',s.behind),
        !!s.ahead && chip('ahead','chip-warn',s.ahead)] : chip('local','chip-off'),
      !!s.dirty && chip('dirty','chip-warn',s.dirty)] : chip('off','chip-off'),
  ];
}
