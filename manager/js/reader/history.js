import { labels } from '../shared/i18n.js';
import { diffBox } from '../shared/diff.js';

const t = labels({
  title:['历史版本（{0}）','Versions ({0})'], hint:['展开对比差异或一键恢复 ▾','Compare or restore a version ▾'],
  compare:['展开对比差异 ▾','Compare versions ▾'], update:['编辑前备份','Before edit'], archive:['归档前备份','Before archive'],
  'layer-change':['换层前备份','Before layer change'], backup:['备份','Backup'], chars:['{0} 字','{0} characters'],
  restore:['恢复此版本','Restore version'], restoreAria:['恢复 {0} 的版本','Restore the {0} version'],
  diff:['对比差异','Compare'], hide:['收起差异','Hide changes'], loading:['加载中…','Loading…'],
  failed:['无法加载版本差异。','Unable to compare versions.'], retry:['重试对比','Retry comparison'],
  same:['该历史备份与当前正文内容完全一致。','The backup matches the current text.'],
  added:['当前新增 +{0} 行','+{0} lines in current version'], removed:['当前删去 -{0} 行','−{0} lines in current version'],
  verified:['备份核实日期 {0}','Backup verified {0}'], until:['备份有效期 {0}','Backup valid until {0}'],
  truncated:['差异较长，仅展示前 300 行。','Only the first 300 lines are shown.'],
  saved:['历史备份 ({0})','Backup ({0})'], current:['当前版本 ({0})','Current version ({0})'],
});

export function versions(data, ui, csrf) {
  const {h, fields, button, glyph} = ui;
  if (!data.versions?.length) return null;
  const compact = 'btn btn-ghost btn-compact';
  function row({saved_at, reason, chars, version}, i) {
    const saved = (saved_at || '').replace('T', ' ');
    const id = 'version-diff-' + i;
    const action = data.writable && h('form',
      {method:'post', action:'/restore_version#feedback', 'aria-label':t('restoreAria', saved)},
      fields({csrf, library:data.library, ...data.fields, version, slug:data.slug}), button(t('restore'), compact));
    return h('li', 'intent-row',
      h('div', 'version-row-head', h('span', 'version-when', saved),
        h('span', 'meta-chip', t(['update','archive','layer-change'].includes(reason) ? reason : 'backup')),
        h('span', 'version-size', t('chars', chars || 0)),
        h('div', 'version-actions intent-actions',
          button(t('diff'), compact, {type:'button', 'data-version-diff':true, 'data-library':data.library,
            'data-version':version, 'aria-controls':id, 'aria-expanded':'false'}), action)),
      h('div', {class:'version-diff-slot', id, hidden:true, 'aria-live':'polite'}));
  }
  return h('section', {class:'detail-block', 'aria-labelledby':'versions-title'},
    h('details', 'detail-collapse', h('summary', {id:'versions-title'},
      h('span', 'block-title', glyph('history'), t('title', data.versions.length)),
      h('span', 'detail-collapse-hint', t(data.writable ? 'hint' : 'compare'))),
    h('ul', 'version-list', data.versions.map(row))));
}

function difference(data, ui, path) {
  const {h} = ui;
  if (data.identical) return h('p', 'field-hint', t('same'));
  const stats = [data.added && t('added', data.added), data.removed && t('removed', data.removed),
    data.verified_at && t('verified', data.verified_at), data.valid_until && t('until', data.valid_until)].filter(Boolean);
  return h('div', null,
    h('div', 'version-diff-meta', lang => stats.map(f => f(lang)).join(' · ')),
    diffBox(data.diff_lines, ui, t('same'), [t('saved', data.version), t('current', path)]),
    data.truncated && h('p', 'field-hint', t('truncated')));
}

export function setupHistory(root, {library, path}, {ui, signal}) {
  for (const button of root.querySelectorAll('[data-version-diff]')) {
    const slot = button.closest('li').querySelector('.version-diff-slot');
    const {version} = button.dataset;
    let key = 'diff', loaded = false;
    const label = () => { button.textContent = ui.text(t(key)); };
    document.addEventListener('umem:languagechange', label, {signal});
    button.addEventListener('click', async () => {
      if (button.disabled) return;
      if (!loaded) {
        key = 'loading';
        button.disabled = true;
        label();
        try {
          const response = await fetch('/version_diff?' + new URLSearchParams({library, version}),
            {cache:'no-store', redirect:'error', signal});
          if (!response.ok) throw Error('Version unavailable');
          const diff = await response.json();
          if (signal.aborted) return;
          if (diff.version !== version || !Array.isArray(diff.diff_lines)) throw Error('Version changed');
          slot.replaceChildren(difference(diff, ui, path));
          loaded = true;
        } catch {
          if (signal.aborted) return;
          slot.replaceChildren(ui.h('p', 'field-hint', t('failed')));
        }
        button.disabled = false;
        slot.hidden = false;
      } else slot.hidden = !slot.hidden;
      button.setAttribute('aria-expanded', String(!slot.hidden));
      key = !loaded ? 'retry' : slot.hidden ? 'diff' : 'hide';
      label();
    }, {signal});
  }
}
