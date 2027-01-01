import { t } from './i18n.js';

export function displayDialog({h, button, glyph}, modifier) {
  const group = (name, choices) => h('fieldset', null, h('legend', null, t(name)),
    h('div', 'setting-pills', choices.map(([key, icon, label, lang]) =>
      button([icon && glyph(icon,18), label || t(key)], '', {type:'button', ['data-'+name+'-choice']:key, lang}))));
  const shortcut = (key, ...tokens) => h('div', null, h('dt', null, t(key)), h('dd', null, tokens.map(k => h('kbd', null, k))));
  return h('dialog', {id:'display-dialog', class:'display-dialog', 'aria-labelledby':'display-title', translate:'no'},
    h('div', 'display-head', h('h2', {id:'display-title'}, t('display')),
      h('form', {method:'dialog'}, button(glyph('close',18), 'icon-btn', {'aria-label':t('close')}))),
    group('language', [['zh-CN',null,'简体中文','zh-CN'], ['en',null,'English','en'], ['auto',null,t('system')]]),
    group('theme', [['classic','sidebar'], ['bento','grid','Bento']]),
    group('tone', [['auto','auto'], ['light','sun'], ['dark','theme']]),
    group('density', [['regular'], ['dense']]),
    h('label', 'motion-choice', h('input', {type:'checkbox', name:'reduce-animation'}), t('motion')),
    h('h3', null, t('shortcuts')), h('dl', 'shortcut-list',
      shortcut('search',modifier,'K'), shortcut('select','↑','↓'), shortcut('save',modifier,'S'), shortcut('exit','Esc')),
    h('p', null, t('preferences')));
}

export function updateDialog({h, button}) {
  return h('dialog', {class:'confirm-dialog', id:'cli-update-dialog', translate:'no', 'aria-labelledby':'cli-update-title'},
    h('h2', {id:'cli-update-title'}, t('check')),
    h('p', {class:'confirm-dialog-desc', id:'cli-update-result', role:'status','aria-live':'polite'}),
    h('form', {method:'dialog', class:'confirm-dialog-actions'},
      button(t('close'), 'btn btn-secondary'),
      button('', 'btn btn-primary', {type:'button', id:'cli-update-install', hidden:true})));
}
