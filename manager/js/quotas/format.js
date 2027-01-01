import { translator } from './i18n.js';

export const exact = n => Number.isFinite(n) ? n.toLocaleString('en-US') : '—';
export const percent = n => Number.isFinite(n) ? n.toFixed(1).replace(/\.0$/, '') + '%' : '—';
export function tokens(n) {
  if (!Number.isFinite(n)) return '—';
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e4) return (n / 1e3).toFixed(1) + 'K';
  return exact(n);
}

export const expired = win => !!win?.passed_reset || Date.parse(win?.reset_at) <= Date.now();

// All three surfaces (summary, details, plans) use the same metric and rounding.
// An absent reading is distinct from a real zero, even on the first paint.
export function reading(win, metric) {
  const value = win?.[metric + '_percent'];
  return Number.isFinite(value) && !expired(win) ? value : null;
}

export function format(language) {
  const t = translator(language);
  const range = days => days ? t('days', days) : t('all');
  const poll = seconds => seconds === 0 ? t('manual')
    : seconds >= 300 ? t('pollMinutes', seconds / 60) : t('pollSeconds', seconds);
  const turns = count => count === 1 ? t('oneTurn') : t('turns', exact(count));
  function label(value, metric, short = false) {
    if (!Number.isFinite(value)) return '—';
    const key = metric === 'used' ? (short ? 'shortUsed' : 'usedPercent')
      : (short ? 'shortRemaining' : 'remainingPercent');
    return t(key, percent(value));
  }
  function windowName(win) {
    if (win.id === 'weekly') return t('week');
    if (win.id === '5h') return t('hours', 5);
    const minutes = win.duration_mins;
    if (minutes > 0) {
      if (minutes % 1440 === 0) return t('durationDays', minutes / 1440);
      if (minutes % 60 === 0) return t('hours', minutes / 60);
      return t('minutes', minutes);
    }
    if (win.id === 'window' && win.label === '额度窗口') return t('window');
    return win.label || win.window || t('window');
  }
  function past(iso) {
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts)) return t('noTime');
    const seconds = Math.max(0, (Date.now() - ts) / 1000);
    if (seconds < 60) return t('now');
    if (seconds < 3600) return t('minutesAgo', Math.floor(seconds / 60));
    if (seconds < 86400) return t('hoursAgo', Math.floor(seconds / 3600));
    return t('daysAgo', Math.floor(seconds / 86400));
  }
  function source(quota) {
    const key = quota.source === 'agy_cli' || quota.source === 'local_log' ? quota.source : 'local_snapshot';
    const when = Number.isFinite(Date.parse(quota.observed_at)) ? t('updated', past(quota.observed_at)) : t('unknownTime');
    return t(key) + ' · ' + when;
  }
  function reset(win) {
    const ts = Date.parse(win.reset_at);
    if (!Number.isFinite(ts) || ts <= 0) return { text: '', title: '' };
    const dt = new Date(ts);
    const pad = n => String(n).padStart(2, '0');
    const date = pad(dt.getMonth() + 1) + '-' + pad(dt.getDate()) + ' ' + pad(dt.getHours()) + ':' + pad(dt.getMinutes());
    const mins = Math.ceil((ts - Date.now()) / 60000);
    if (expired(win)) return { text: t('resetPassed'), title: t('resetTitle', date) };
    const left = mins < 60 ? mins + 'm' : mins < 1440 ? Math.floor(mins / 60) + 'h' : Math.floor(mins / 1440) + 'd';
    return { text: t('resetsIn', left), title: t('reset', dt.getFullYear() + '-' + date) };
  }
  function notice(item) {
    const { status, hint, file } = item.notice;
    const detail = hint ? t('hint.' + hint) : '';
    return {
      status: status ? t('status.' + status, item.quota?.balances?.join(' / ')) : '',
      hint: file ? [detail, t('hint.' + item.provider), t('file', file)].filter(Boolean).join(' ') : detail,
    };
  }
  return { language, t, range, poll, turns, label, windowName, past, source, reset, notice };
}
