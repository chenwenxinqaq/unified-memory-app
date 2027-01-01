import { query } from '../shared/dom.js';
import { labels } from '../shared/i18n.js';
import { t } from './i18n.js';

const issues = {
  'secret-leak':['包含疑似明文凭据','Possible plaintext credentials','Move secrets to a keychain or a private file with mode 0600. Keep only a location note.'],
  'expired-entry':['有效期已过，待复核','Expired','Check the facts, then update or clear the expiry date, or archive this entry.'],
  'duplicate-frontmatter':['正文里混进了 frontmatter','Extra frontmatter in the body','Save again with body text only.'],
  'index-missing':['不在索引里','Missing from the index','Only full-text matches can find this item. Save it again or rebuild the index.'],
  'index-orphan':['索引指向了不存在的文件','Index refers to a missing file','Remove the index line or rebuild the index.'],
  'missing-description':['缺摘要','Missing summary','Add a one-line description stating the conclusion.'],
  'missing-date':['缺验证日期','Missing verification date','Add verified_at or a YYYY-MM-DD verification date in the body.'],
  'stale-snapshot':['快照太久没更新','Outdated snapshot','Verify and update the snapshot or archive it.'],
  oversized:['条目过长','Long entry','Split the entry into smaller items or sections for selective reading.'],
  'duplicate-topic':['疑似同主题重复','Possible duplicate topic','Merge these entries and archive the older one.'],
};

const issue = labels(issues);

// Keep variable evidence (dates, file names and overlaps) out of the label dictionary.
function explanation(item) {
  const {check, detail, hint} = item;
  const zh = detail + ' → ' + hint;
  if (!Object.hasOwn(issues, check)) return zh;
  const [, , advice] = issues[check];
  const e = item.evidence;
  const evidence = {
    'expired-entry': () => 'valid_until ' + e.until,
    'secret-leak': () => e.kinds.join(', ') + (e.total > e.kinds.length ? ' (' + e.total + ' total)' : ''),
    'index-orphan': () => e.title,
    'stale-snapshot': () => 'Over ' + e.days + ' days · ' + e.updated,
    'duplicate-topic': () => [e.title, e.path, e.overlap].join(' · '),
    oversized: () => e.length + ' characters',
  }[check]?.();
  return lang => lang !== 'en' ? zh : (evidence ? evidence + ' → ' : '') + advice;
}

export function health(data, ui, csrf) {
  const {h, link, button, post} = ui;
  const {library, filters, health:report} = data;
  const {rows = [], counts = {}} = report;
  const urgent = !!(counts.error || counts.warning);
  const fields = {csrf, library, return_view:'activity'};
  for (const [key, value] of Object.entries(filters)) fields['return_' + key] = value;
  const action = (path, label, extra, style = 'ghost') => post('/' + path + '#feedback', {...fields, ...extra},
    'inline-form', button(t(label), 'btn btn-' + style + ' btn-compact'));

  function finding(item) {
    const {severity, check, verify, edit, target} = item;
    const cls = {error:'act-err', warning:'chip-warn', info:'act-meta'}[severity] || 'act-meta';
    const href = view => query({...filters, library, ...target, view}, '#detail-title');
    const actions = (verify || edit) && h('span', 'lint-actions intent-actions',
      verify && action('verify_topic', 'verify', verify),
      edit && link(href(edit), t(severity === 'error' ? 'fix' : 'edit'), 'btn btn-ghost btn-compact'));
    return h('li', 'intent-row', h('div', 'lint-row-head', h('span', null,
      link(href(), item.title, '', {title:item.path}), ' ', h('span', cls, Object.hasOwn(issues, check) ? issue(check) : check)), actions),
      h('span', 'act-meta', explanation(item)));
  }

  const list = items => h('ul', {class:'lint-list', role:'list'}, items.map(finding));
  const chips = ['error','warning','info'].filter(k => counts[k]).map(k => t(k, counts[k]));
  const summary = report.failed ? h('span', {class:'act-err', role:'alert'}, t('checkFailed'))
    : !rows.length ? h('span', 'usage-hint chip-ok', t('healthy', report.entries))
    : h('span', 'usage-hint', lang => chips.map(c => c(lang)).join(' · '),
      report.rebuild && action('rebuild_index', 'rebuild', {}, 'secondary'),
      report.upkeep && link(query({library, view:'upkeep'}), t('upkeep'), 'btn btn-ghost btn-compact'),
      urgent && link('#lint-section', t('inspect'), 'inspect-list'));
  return h('section', {id:'lint-section', class:'activity-usage' + (urgent ? ' lint-urgent' : '')},
    h('div', 'usage-head', h('h2', null, t('health')), summary),
    !!rows.length && list(rows.slice(0,8)),
    rows.length > 8 && h('details', 'lint-more', h('summary', null, t('more', rows.length - 8)), list(rows.slice(8))));
}

export function approvals({library, proposals:p}, {h, link}) {
  if (p?.failed) return h('p', {role:'alert'}, t('reviewFailed'));
  if (!p?.count) return null;
  return h('section', {class:'activity-usage lint-urgent', 'aria-label':t('proposals')},
    h('div', 'usage-head', h('h2', null, t('pending')),
      h('span', 'usage-hint', t('pendingCount', p.count), ' ',
        link(query({library, view:'l0_review'}), t('diff'), 'btn btn-primary btn-compact'))),
    h('p', 'act-meta', t('waiting', lang => p.titles.join(lang === 'en' ? ', ' : '、'))));
}
