import { labels } from './i18n.js';

const t = labels({
  review:['AI 新写入 · 待核实','New AI entry · verify'], expired:['已过期','Expired'], today:['今天到期','Expires today'],
  tomorrow:['1 天后到期','Expires tomorrow'], soon:['{0} 天后到期','Expires in {0} days'],
  clients:['{0} 个客户端','{0} clients'], one:['{0} 命中 1 次','{0} · 1 hit'],
  hits:['{0} 命中 {1} 次','{0} · {1} hits'],
});

export const reviewLabel = t('review');
export function expiry(days) {
  if (days == null) return '';
  return t(days < 0 ? 'expired' : days === 0 ? 'today' : days === 1 ? 'tomorrow' : 'soon', days);
}
export function signalLabel(signal) {
  if (signal.expiry != null) return expiry(signal.expiry);
  if (signal.review) return reviewLabel;
  if (!signal.hits) return signal.label;
  const who = signal.clients.length === 1 ? signal.clients[0] : t('clients', signal.clients.length);
  return t(signal.hits === 1 ? 'one' : 'hits', who, signal.hits);
}
