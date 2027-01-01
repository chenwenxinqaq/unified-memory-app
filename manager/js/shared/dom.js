import { valueOf } from './i18n.js';

// Native nodes only, no HTML parser or string event handlers. A view owns its
// bindings and releases them when it is replaced.
export function createView(language = document.documentElement.lang) {
  const bindings = [];
  function bind(value, apply) {
    if (typeof value === 'function') bindings.push(lang => apply(value(lang)));
    apply(valueOf(value, language));
  }
  function append(parent, children) {
    for (const child of children) {
      if (child == null || typeof child === 'boolean') continue;
      if (Array.isArray(child)) append(parent, child);
      else if (typeof child === 'function') {
        const text = document.createTextNode('');
        bind(child, value => { text.data = value; });
        parent.append(text);
      } else parent.append(typeof child === 'number' ? String(child) : child);
    }
    return parent;
  }
  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    if (typeof props === 'string') props = {class:props};
    for (const [name, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (/^(on|style$|srcdoc$)/i.test(name)) throw new TypeError('Unsafe attribute');
      bind(value, v => {
        if (/^(href|action|formaction|src)$/i.test(name) &&
            (!/^(?:\/(?![\/\\])|#)/.test(v) || /[\u0000-\u001f]/.test(v))) {
          throw new TypeError('Expected a local destination');
        }
        el.setAttribute(name, v === true ? '' : String(v));
      });
    }
    return append(el, children);
  }
  function localize(next) {
    if (next === language) return;
    language = next;
    for (const update of bindings) update(next);
  }
  function fields(data) {
    return Object.entries(data).flatMap(([name, value]) => (Array.isArray(value) ? value : [value])
      .filter(v => v != null).map(v => h('input', {type:'hidden', name, value:String(v)})));
  }
  const post = (action, data, cls, ...body) =>
    h('form', {class:cls || null, action, method:'post'}, fields(data), body);
  const link = (href, label, cls, attrs) => h('a', {class:cls || null, href, ...attrs}, label);
  const button = (label, cls, attrs) => h('button', {class:cls, type:'submit', ...attrs}, label);
  const glyph = (...args) => window.__umemUi.controls.glyph(...args);
  return {h, fields, post, button, link, glyph, localize, text: value => valueOf(value, language)};
}

export function query(fields, hash = '') {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(fields)) {
    if (value != null && value !== '') params.set(key, value);
  }
  const encoded = params.toString();
  return '/' + (encoded ? '?' + encoded : '') + hash;
}
