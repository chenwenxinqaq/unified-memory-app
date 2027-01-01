import { labels } from './i18n.js';

const f = labels({
  now:['刚刚','just now'], minutes:['{0} 分钟前','{0} min ago'],
  hours:['{0} 小时前','{0} h ago'], days:['{0} 天前','{0} d ago'],
  L0:['约束','Constraints'], L1:['方法','Methods'], L2:['偏好','Preferences'],
  L3:['项目','Projects'], L4:['归档','Archive'],
});

export function ago(seconds) {
  if (!Number.isFinite(seconds)) return '—';
  if (seconds < 60) return f('now');
  if (seconds < 3600) return f('minutes', Math.floor(seconds / 60));
  if (seconds < 86400) return f('hours', Math.floor(seconds / 3600));
  return f('days', Math.floor(seconds / 86400));
}

export const layerName = id => /^L[0-4]$/.test(id) ? f(id) : id;
export const count = n => Number.isFinite(n) ? n.toLocaleString('en-US') : '—';
export const percentage = n => Number.isFinite(n) ? Math.round(n * 100) + '%' : '—';
