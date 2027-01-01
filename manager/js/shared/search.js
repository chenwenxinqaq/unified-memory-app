import { query } from './dom.js';
import { labels } from './i18n.js';

export const modifier = /Mac|iPhone|iPad/.test(globalThis.navigator?.platform) ? '⌘' : 'Ctrl';

const t = labels({
  search:['搜索','Search'], clear:['清除','Clear'], clearQuery:['清除搜索词','Clear search'],
  skills:['搜索技能','Search skills'], memory:['搜索记忆','Search memories'],
  command:['跨库快速跳转与命令面板 ({0} K)','Jump across libraries and open the command palette ({0} K)'],
  open:['打开快速跳转面板','Open the command palette'],
});

export function searchBox({h, button, fields, link, glyph}, {q, ...filters}, kind, shortcut) {
  return h('form', {role:'search', class:'memory-search', action:'/', method:'get'}, fields(filters),
    button(glyph('search', 18), 'search-submit', {'aria-label':t('search')}),
    h('input', {id:'filter-q', name:'q', type:'search', value:q, maxlength:120,
      placeholder:lang => t(kind)(lang) + '…', 'aria-label':t(kind), autocomplete:'off', spellcheck:'false'}),
    q && link(query(filters), t('clear'), 'search-clear', {'aria-label':t('clearQuery')}),
    shortcut && button(modifier+' K', 'rail-cmdk-pill', {type:'button', 'data-cmdk-trigger':true,
      title:t('command',modifier), 'aria-label':t('open')}));
}

export function highlighter({h}, query) {
  const terms = [...new Set(Array.isArray(query) ? query.filter(Boolean) : query.split(/\s+/).filter(t => t.length >= 2))];
  const escaped = terms.sort((a,b) => b.length - a.length).map(s => s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'));
  const pattern = escaped.length && new RegExp('(' + escaped.join('|') + ')', 'giu');
  const mark = text => !pattern ? text : text.split(pattern).map((s, i) => i % 2 ? h('mark', 'search-mark', s) : s);
  function snippet(text) {
    return text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map((s, i) => i % 2 === 0 ? mark(s)
      : s.startsWith('`') ? h('code', 'snippet-code', mark(s.slice(1,-1))) : h('strong', null, mark(s.slice(2,-2))));
  }
  return {mark, snippet};
}
