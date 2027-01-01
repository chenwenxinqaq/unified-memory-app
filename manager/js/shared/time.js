import { labels } from './i18n.js';

const t = labels({
  unknown:['未知时间','Unknown time'], now:['刚刚','just now'], today:['今天','today'],
  previous:['昨天','yesterday'], yesterday:['昨天 {0}','yesterday {0}'],
  minute:['{0}分钟前','{0} min ago'], hour:['{0}小时前','{0} h ago'], day:['{0}天前','{0} d ago'],
  week:['{0}周前','{0} wk ago'], month:['{0}个月前','{0} mo ago'], year:['{0}年前','{0} yr ago'],
  new:['{0}写入','Created {0}'], upd:['{0}更新','Updated {0}'],
});

export function relative(at, now = new Date()) {
  const timed = at.includes('T');
  const date = new Date(timed ? at : at + 'T00:00:00');
  if (!Number.isFinite(+date)) return t('unknown');
  const day = d => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  const days = (day(now) - day(date)) / 86400000;
  if (timed) {
    const elapsed = Math.max(0, now - date) / 1000;
    if (elapsed < 60) return t('now');
    if (elapsed < 3600) return t('minute', Math.floor(elapsed / 60));
    if (!days && elapsed < 86400) return t('hour', Math.floor(elapsed / 3600));
    if (days === 1) return t('yesterday', date.toTimeString().slice(0,5));
  }
  if (days <= 0) return t('today');
  if (days === 1) return t('previous');
  if (days < 7) return t('day', days);
  if (days < 30) return t('week', Math.floor(days / 7));
  if (days < 365) return t('month', Math.floor(days / 30));
  return t('year', Math.floor(days / 365));
}

export function timestamp({h}, {at, created, fresh}, cls = 'entry-time') {
  const mode = created == null ? 'bare' : created ? 'new' : 'upd';
  return h('time', {class:cls && cls + (fresh ? ' entry-time-fresh' : ''), datetime:at, 'data-at':at, 'data-mode':mode},
    lang => timeText(at, mode, lang));
}
function timeText(at, mode, lang) {
  const value = relative(at);
  return (mode === 'bare' ? value : t(mode, value))(lang);
}
export function updateTimes(root = document) {
  for (const el of root.querySelectorAll('time[data-at]')) {
    el.firstChild.data = timeText(el.dataset.at, el.dataset.mode, document.documentElement.lang);
  }
}
