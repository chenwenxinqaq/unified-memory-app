import { count, percentage } from '../shared/format.js';
import { t } from './i18n.js';

function bar(key, height) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('class','trend-stick ' + key);
  const rect = document.createElementNS(svg.namespaceURI, 'rect');
  const attrs = {fill:'currentColor', width:'100%', rx:5, height:height*100+'%', y:(1-height)*100+'%'};
  for (const [name, value] of Object.entries(attrs)) rect.setAttribute(name, value);
  svg.append(rect);
  return svg;
}

function chart(days, h) {
  const peak = Math.max(1, ...days.flatMap(d => [d.reads, d.writes]));
  const items = days.map(d => h('div', {class:'trend-col', role:'button', 'data-reads':d.reads, 'data-writes':d.writes,
    'aria-description':t('day', d.iso_date || d.date, d.reads, d.writes, d.checkpoints, d.nudges)},
    h('div', 'trend-bars', bar('reads', d.reads / peak), bar('writes', d.writes / peak)),
    h('span', 'trend-counts', h('span', null, t('read', d.reads)), h('span', null, t('write', d.writes))),
    h('span', 'trend-day', d.date)));
  return [h('div', 'daily-trend', items), h('div', {class:'trend-selection', 'aria-live':'polite'})];
}

export function activateChart(chart, signal) {
  const days = Array.from(chart.children);
  const info = chart.nextElementSibling;
  function choose(el) {
    for (const day of days) {
      day.setAttribute('aria-pressed', String(day === el));
      day.tabIndex = day === el ? 0 : -1;
    }
    info.textContent = el.getAttribute('aria-description');
  }
  if (!days.length) return;
  for (const [i, day] of days.entries()) {
    day.onfocus = day.onclick = () => choose(day);
    day.onkeydown = e => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      if (['Enter',' '].includes(e.key)) { e.preventDefault(); choose(day); return; }
      const target = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:days.length-1}[e.key];
      if (target == null) return;
      e.preventDefault();
      days[(target + days.length) % days.length].focus();
    };
  }
  choose(days.at(-1));
  document.addEventListener('umem:languagechange', () => choose(days.find(d => d.tabIndex === 0)), {signal});
}

function pipeline(p, h) {
  if (!p || !(p.writes || p.checkpoints || p.nudges)) return null;
  const pill = (key, value, suffix) => h('span', null, t(key), ' ', h('strong', null, value), suffix);
  return h('div', 'pipeline-strip',
    !!p.writes && pill('append', p.append_writes + '/' + p.writes),
    !!p.checkpoints && pill('checkpoints_today', p.checkpoints),
    !!p.nudges && pill('conversion', percentage(p.nudge_conversion_rate), ' (' + p.nudge_conversions + '/' + p.nudges + ')'),
    p.write_p95_ms != null && pill('p95', p.write_p95_ms + ' ms',
      !!p.slow_writes && h('em', 'act-err', t('slow', p.slow_writes))));
}

function totals(days) {
  const sum = key => days.reduce((n, d) => n + d[key], 0);
  return t('total', sum('reads'), sum('writes'));
}

export function trend(days, h, stats) {
  if (!days.some(d => d.reads || d.writes || d.checkpoints || d.nudges)) return null;
  const id = stats ? 'trend-heading' : 'legacy-trend-heading';
  return h('section', {class:'activity-usage', 'aria-labelledby':id},
    h('div', 'usage-head', h('h2', {id}, t(stats ? 'trend' : 'legacy')),
      h('span', 'usage-hint', totals(days), ' ', h('span', 'trend-legend',
        h('i', 'trend-dot trend-dot-read'), t('reads'), ' ', h('i', 'trend-dot trend-dot-write'), t('writes')))),
    chart(days, h), pipeline(stats, h));
}

export function history(legacy, expanded, h) {
  if (!legacy) return null;
  const {daily, measured, tokens} = legacy;
  const detail = h('p', 'act-meta', t('legacyNote'), lang => lang === 'en' && measured ? ' ' : '', !!measured && t('measured', count(measured), count(tokens)));
  return expanded ? h('div', 'activity-legacy', trend(daily, h), detail)
    : h('details', 'activity-legacy', h('summary', null, t('legacy'), ' · ', totals(daily)), chart(daily, h), detail);
}
