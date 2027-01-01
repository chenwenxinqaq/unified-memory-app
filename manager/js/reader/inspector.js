import { labels } from '../shared/i18n.js';
import { markdown } from '../shared/markdown.js';
import { expiry } from '../shared/signals.js';
import { timestamp } from '../shared/time.js';
import { confirmation } from './actions.js';

const t = labels({
  none:['暂无记录','No record'], declared:['{0} · 文件声明','{0} · Declared in file'],
  unverified:['{0} · 未核对','{0} · Unverified'], manual:['手动编辑','Manual edit'],
  upkeep:['整理工具','Upkeep'], imported:['导入','Import'],
  properties:['记忆属性','Properties'], verified:['核实日期','Verified'], source:['写入来源','Source'],
  hits:['AI 近 7 天命中','AI hits · last 7 days'], scope:['适用范围','Scope'], unknown:['来源未知','Unknown source'],
  noDate:['尚未核实','Unverified'], review:['新内容待核实 · 已生效，写入 7 天后提醒消失','New entry in use. The reminder clears after 7 days.'],
  untracked:['未统计','Not counted'], times:['{0} 次','{0} hits'], once:['1 次','1 hit'], until:['有效至','Valid until'],
  terms:['检索词 · 仅用于查找','Search terms · for retrieval only'], aliases:['别名','Aliases'], keywords:['关键词','Keywords'],
  foreign:['其他环境 · 只读','Other environment · Read-only'], local:['仅本环境','This environment only'],
  global:['跨环境通用','All environments'], archive:['历史归档','Archived'], shared:['共享库 · 共写','Shared · Read and write'],
  readonly:['共享库 · 只读','Shared · Read-only'], constraint:['操作约束需打开编辑，核对全文后修改范围','Edit and review the full constraint to change its scope.'],
  change:['适用范围：{0}，切换范围','Scope is {0}. Change scope'], ask:['改为{0}？','Change scope to {0}?'],
  current:['当前环境 ','Current environment '], hints:['内容可能包含本机路径或地址。','The text may contain local paths or addresses. '],
  promote:['同步后，其他环境的 AI 也能使用这条记忆。请确认全文在其他环境同样适用。','After sync, AI in other environments can use this memory. Confirm the full text applies there.'],
  narrow:['同步后，其他环境的 AI 将不再使用这条记忆。文件仍可随记忆库同步。','After sync, AI in other environments will stop using this memory. The file may still sync with the library.'],
  confirm:['确认改为{0}','Confirm change to {0}'], summary:['检索摘要 ','Summary '], first:['AI 先读这段','AI reads this first'],
  empty:['暂无检索摘要','No search summary'], raw:['Markdown 源码','Markdown source'], full:['完整正文','Full text'],
  dates:['文件与时间','File and dates'], written:['写入时间：','Written '], created:['首次写入：','Created '], updated:['最近更新：','Updated '],
});

export function sourceLabel(data) {
  if (data.source_kind === 'client') return data.source || t('unknown');
  const key = new Map([['手动编辑','manual'], ['整理工具','upkeep'], ['导入','imported']]).get(data.source);
  return t(data.source_kind, key ? t(key) : data.source);
}

function scope(data, ui, csrf) {
  const {h, post, button} = ui;
  const {mode, target, local_hints} = data.scope;
  const label = t(data.owner ? 'local' : 'global');
  if (mode === 'foreign') return [t('foreign'), h('small', null, data.owner)];
  if (mode !== 'change') {
    const hint = mode === 'fixed' ? data.owner : t(mode);
    return [label, hint && h('small', null, hint)];
  }
  const destination = t(target);
  return [
    button(label, 'inspector-scope', {type:'button', commandfor:'scope-dialog', command:'show-modal',
      'aria-haspopup':'dialog', 'aria-label':t('change', label)}),
    confirmation(ui, 'scope-dialog', t('ask', destination), [
      h('p', null, '《', data.title, '》', h('br'), t('current'), h('code', null, data.current)),
      h('p', 'confirm-dialog-desc', local_hints && t('hints'), t(target === 'global' ? 'promote' : 'narrow'))],
    post('/change_scope#feedback', {csrf, ...data.fields, topic:data.path, environment_id:data.current,
      raw:data.raw ? '1' : null}, 'scope-confirm',
    button(t('confirm', destination), 'btn btn-primary', {name:'memory_scope', value:target}))),
  ];
}

export function inspector(data, ui, csrf) {
  const {h, glyph} = ui;
  const {signal, until, aliases, keywords} = data;
  const field = (name, icon, value, cls) => h('div', null, h('dt', null, glyph(icon,14), t(name)), h('dd', cls, value));
  const terms = (name, values) => !!values.length && h('div', null, h('dt', null, t(name)),
    h('dd', null, lang => values.join(lang === 'en' ? ', ' : '、')));
  return h('div', 'inspector-properties',
    h('dl', {class:'inspector-grid','aria-label':t('properties')},
      field('verified', 'clock', [data.verified || t('noDate'), signal.review && h('small', null, t('review')),
        until && h('small', null, expiry(signal.expiry) || t('until'), ' ', h('time', null, until))],
      data.attention ? 'inspector-review' : null),
      field('source', 'source', sourceLabel(data)),
      field('hits', 'target', data.scope.mode === 'foreign' ? t('untracked') : [
        t(signal.hits === 1 ? 'once' : 'times', signal.hits),
        !!signal.clients.length && h('small', null, signal.clients.join('、'))]),
      field('scope', 'screen', scope(data, ui, csrf))),
    !!(aliases.length || keywords.length) && h('details', 'wb-metadata', h('summary', null, t('terms')),
      h('dl', 'review-metadata', terms('aliases', aliases), terms('keywords', keywords))));
}

export function content(data, ui) {
  const {h, glyph} = ui;
  return [
    h('section', {class:'inspector-brief','aria-labelledby':'brief-title'},
      h('h2', {id:'brief-title'}, glyph('star',16), t('summary'), h('span', null, t('first'))),
      h('p', null, data.description || t('empty'))),
    h('section', {class:'inspector-full','aria-labelledby':'body-title'},
      h('h2', {id:'body-title'}, t(data.raw ? 'raw' : 'full')), markdown(data.content, ui)),
  ];
}

export function metadata(data, ui) {
  const {h} = ui;
  return h('details', 'wb-metadata', h('summary', null, t('dates')),
    h('p', 'detail-path', h('code', null, data.path), data.dates.map(date => [' · ', h('span', 'detail-time-item',
      h('strong', null, t(date.key)), timestamp(ui, date, ''), '（', date.label, '）')])));
}
