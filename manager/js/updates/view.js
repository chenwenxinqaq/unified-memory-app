import { serverMessage } from '../shared/messages.js';
import { t as shell } from '../shell/i18n.js';
import { receipt } from './receipt.js';
import { t } from './i18n.js';

function bytes(n) {
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 1048576) return (n / 1048576).toFixed(1)+' MB';
  if (n >= 1024) return (n / 1024).toFixed(0)+' KB';
  return n+' B';
}
function transfers({transferred, total, bytesPerSecond}) {
  const count = bytes(transferred);
  const rate = bytes(bytesPerSecond);
  return [count && total > 0 ? count+' / '+bytes(total) : count, rate && rate+'/s'].filter(Boolean).join(' · ');
}
function summary(notes) {
  const first = String(notes || '').trim().split(/\r?\n/, 1)[0].replace(/^#+\s*/, '');
  return first.length > 140 ? first.slice(0, 140)+'…' : first;
}
function percent(progress) {
  return Number.isFinite(progress?.percent) ? Math.max(0, Math.min(100, progress.percent)) : null;
}

export function rail(state, {button}, recent) {
  const {status, latestVersion, progress} = state;
  const control = (label, variant, action) => button(label, 'rail-ver-btn' + (variant ? ' is-'+variant : ''),
    {type:'button', 'data-update':action, disabled:!action, title:label});
  switch (status) {
    case 'checking': return control(t('checking'));
    case 'downloading': {
      const value = percent(progress);
      return control(value == null ? t('downloading') : t('percent', value), 'available');
    }
    case 'verifying': return control(t('verifying'), 'available');
    case 'ready': return control(t('restartUpdate'), 'ready', 'install');
    case 'installing': return control(t('installing'), 'ready');
    case 'available':
      if (latestVersion) return control(t('update', latestVersion), 'available', state.canAutoInstall ? 'download' : 'release');
      break;
    case 'error': return control(t('retryCheck'), 'error', 'check');
    case 'up-to-date':
      if (recent) return control(t('current'), 'ready', 'check');
  }
  return control(shell('check'), '', 'check');
}

export function banner(state, snoozed) {
  const {status, latestVersion:v, currentVersion, canAutoInstall:auto, notice, progress = {}} = state;
  const hidden = (key) => snoozed === key+':'+v;
  const skipped = state.skippedVersion && [v, state.latestTag].includes(state.skippedVersion);
  if (status === 'downloading') {
    const n = percent(progress);
    return {title:[t('transfer',v), n != null && t('ratio', n)], detail:transfers(progress || {}) || t('verifyAfter'),
      progress:progress || {}, actions:['cancel']};
  }
  if (status === 'verifying') return {title:t('verify',v), detail:t('verifyDetail'), progress:{}};
  if (status === 'installing') return {variant:'success', title:t('installingTitle',v), detail:t('installingHint')};
  if (status === 'ready' && v && !hidden('ready')) return {
    variant:'success', title:t('ready',v), detail:t('readyHint'), actions:['install','later'], primary:'install',
  };
  if (status === 'available' && v && !skipped && !hidden('avail')) return {
    title:t('available',v),
    detail:auto ? summary(state.releaseNotes) || t('auto', currentVersion) :
      state.installBlockDetail ? serverMessage(state.installBlockDetail) : t('manual', currentVersion),
    actions:auto ? ['download','notes','skip','later'] : ['release','skip','later'],
    primary:auto ? 'download' : 'release',
  };
  if (status === 'error') return {
    variant:'error', title:t('incomplete'), detail:state.error ? serverMessage(state.error) : t('unavailable'),
    primary:'retry', actions:['retry','release','log'],
  };
  if (!notice?.message) return null;
  const error = notice.kind === 'error';
  return {...receipt(notice), variant:error ? 'error' : 'success', primary:error && 'release',
    actions:error ? ['log','release','dismiss'] : ['dismiss']};
}

export function render(data, {h, button}) {
  const {title, highlight, detail, progress, primary, actions} = data;
  return [
    h('div', 'update-banner-main', h('div', {class:'update-banner-title', id:'update-banner-title'}, title),
      highlight && h('div', 'update-banner-highlight', highlight),
      detail && h('div', 'update-banner-detail', detail),
      progress && h('progress', {class:'update-progress', max:100, value:percent(progress),
        'aria-labelledby':'update-banner-title'})),
    actions && h('div', 'update-banner-actions', actions.map(name =>
      button(t(name), 'btn btn-'+(name === primary ? 'primary' : 'ghost')+' btn-compact',
        {type:'button', 'data-update':name}))),
  ].filter(Boolean);
}
