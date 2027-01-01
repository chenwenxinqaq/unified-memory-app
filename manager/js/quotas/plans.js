import { node, progress, providerIcon, choiceGroup } from './controls.js';
import { reading, expired } from './format.js';

function quotaWindow(item, group, win, metric, fmt) {
  const { t } = fmt;
  const line = node('div', 'plan-window');
  const groupName = group.name === item.display_name ? '' : group.name;
  const name = [...new Set([groupName, fmt.windowName(win)].filter(Boolean))].join(' · ');
  line.append(node('span', 'plan-window-name', name));
  const value = reading(win, metric);
  if (value == null) {
    line.append(node('span', 'plan-pending', t(expired(win) ? 'status.reset_passed' : 'noRecord')));
    return line;
  }
  const label = fmt.label(value, metric);
  const level = win.severity || 'ok';
  line.dataset.level = level;
  const note = node('div', 'plan-timing');
  if (level === 'critical' || level === 'warn') note.append(node('b', '', t(level)));
  note.append(node('span', '', fmt.reset(win).title || t('noReset')));
  line.append(node('strong', '', label),
    progress(value, level, [item.display_name, name, label].join(' · ')), note);
  return line;
}

function providerCard(item, metric, fmt) {
  const { t } = fmt;
  const card = node('section', 'plan-card');
  card.dataset.id = item.provider;
  const title = node('h2', '', item.display_name);
  title.prepend(providerIcon(item.provider));
  const available = item.enabled && item.status !== 'not_installed';
  const quota = available && item.quota;
  const { status, hint } = fmt.notice(item);
  if (quota?.plan) title.append(node('small', 'quota-plan-tag', quota.plan));
  card.append(title);
  if (!quota) {
    const empty = !item.enabled ? t('disabled') : !available ? t('noClient') : status || t('noQuota');
    card.append(node('p', 'plan-state', empty));
    if (available && hint) card.append(node('p', 'plan-note', hint));
    return card;
  }
  const meta = node('p', 'plan-note', fmt.source(quota));
  if (Number.isFinite(Date.parse(quota.observed_at))) {
    meta.title = new Date(quota.observed_at).toLocaleString(fmt.language);
  }
  card.append(meta);
  if (hint) card.append(node('p', 'plan-note plan-caution', hint));
  for (const group of quota.groups) {
    for (const win of group.windows) card.append(quotaWindow(item, group, win, metric, fmt));
  }
  if (!card.querySelector('.plan-window')) card.append(node('p', 'plan-state', status || t('noQuota')));
  return card;
}

// Switching tabs only changes visibility. The same reading supports both views.
export function createPlans(root, signal) {
  const header = root.parentElement.querySelector('.detail-header');
  const modes = node('div', 'usage-modes');
  modes.setAttribute('translate', 'no');
  choiceGroup(modes);
  const usage = node('button');
  const plans = node('button');
  usage.type = plans.type = 'button';
  usage.setAttribute('aria-controls', 'quota-summary quota-trend-wrap quota-cards');
  plans.setAttribute('aria-controls', 'plan-summary');
  modes.append(usage, plans);
  header.classList.add('usage-header');
  header.append(modes);
  signal.addEventListener('abort', () => {
    modes.remove();
    header.classList.remove('usage-header');
  });
  const panel = node('section', 'plan-overview');
  panel.id = 'plan-summary';
  root.querySelector('#quota-trend-wrap').after(panel);
  const trend = root.querySelectorAll('.quota-seg, #quota-summary, #quota-trend-wrap, .quota-list-box, .quota-foot-line');
  function switchMode(showPlans) {
    for (const block of trend) block.hidden = showPlans;
    panel.hidden = !showPlans;
    usage.setAttribute('aria-pressed', String(!showPlans));
    plans.setAttribute('aria-pressed', String(showPlans));
  }
  function choose(showPlans) {
    switchMode(showPlans);
    const url = new URL(location.href);
    url.hash = showPlans ? 'plans' : '';
    history.replaceState(history.state, '', url);
  }
  plans.onclick = () => choose(true);
  usage.onclick = () => choose(false);
  window.addEventListener('hashchange', () => switchMode(location.hash === '#plans'), {signal});
  switchMode(location.hash === '#plans');
  return (state, fmt) => {
    modes.setAttribute('aria-label', fmt.t('view'));
    usage.textContent = fmt.t('trends');
    plans.textContent = fmt.t('plans');
    panel.setAttribute('aria-label', fmt.t('planRegion'));
    panel.replaceChildren(...state.options.provider_order.map(id =>
      providerCard(state.providers.find(p => p.provider === id), state.config.display_metric, fmt)));
  };
}
