import { labels } from './i18n.js';

const t = labels({
  same:['与当前生效版本无差异。','No changes from the current version.'],
  title:['变更对比','Compare changes'], omitted:['中间有未改动的行','Unchanged lines omitted'],
  added:['新增 {0} 行','{0} lines added'], removed:['移除 {0} 行','{0} lines removed'],
});

// Unified diff lines are always rendered as text, including any embedded markup.
export function diffBox(lines, {h}, empty = t('same'), files = null) {
  let added = 0, removed = 0;
  const rows = [];
  for (const [index,line] of lines.entries()) {
    if (index < 2 && /^(?:\+\+\+ |--- )/.test(line)) {
      if (files) rows.push(h('div', 'diff-line diff-meta', line.slice(0,4), files[index]));
      continue;
    }
    if (line.startsWith('@@')) {
      if (files) rows.push(h('div', 'diff-line diff-hunk', line));
      else if (rows.length) rows.push(h('div', {class:'diff-line diff-ctx', 'aria-label':t('omitted')}, '…'));
      continue;
    }
    const kind = line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : 'ctx';
    if (kind === 'add') added++;
    if (kind === 'del') removed++;
    rows.push(h('div', 'diff-line diff-' + kind, line));
  }
  if (!rows.length) return h('p', 'field-hint', empty);
  const counts = [added && t('added', added), removed && t('removed', removed)].filter(Boolean);
  return [
    !files && h('div', 'review-diff-label', t('title'), h('span', null, lang => counts.map(f => f(lang)).join(' · '))),
    h('div', {class:'diff-view', tabindex:0, 'aria-label':t('title')}, rows),
  ];
}
