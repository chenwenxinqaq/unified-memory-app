// Minimal DOM for exercising the shipped render functions in contract tests.
// Interaction, accessibility tree and layout tests run in real Chromium.
import { readFileSync } from 'node:fs';
import { createView } from '../manager/js/shared/dom.js';

const escape = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const serialize = node => node instanceof Element ? node.html() : escape(node?.data ?? node);
class Element {
  constructor(tag, namespaceURI) {
    this.tag = tag;
    this.namespaceURI = namespaceURI;
    this.attrs = new Map();
    this.children = [];
  }
  setAttribute(key, value) { this.attrs.set(key, String(value)); }
  append(...nodes) { this.children.push(...nodes); }
  html() {
    const attrs = Array.from(this.attrs, ([k,v]) => ' ' + k + '="' + escape(v).replaceAll('"','&quot;') + '"').join('');
    const open = '<' + this.tag + attrs + '>';
    if (['input','hr','br','img','wbr'].includes(this.tag)) return open;
    return open + this.children.map(serialize).join('') + '</' + this.tag + '>';
  }
}
globalThis.document = {
  createElement: tag => new Element(tag),
  createElementNS: (ns, tag) => new Element(tag, ns),
  createTextNode: data => ({data}),
};

globalThis.window = {__umemUi:{}};

const {page, data, csrf, lang, part} = JSON.parse(readFileSync(0, 'utf8'));
if (!/^[a-z_]+$/.test(page)) throw new Error('Unknown page');
const view = await import('../manager/js/' + page + '/view.js');
// The palette filters localized text, so its controller rebuilds on a language change.
const ui = createView(page === 'commands' ? lang : 'zh-CN');
const tree = view[part](data, ui, csrf);
ui.localize(lang);
process.stdout.write([tree].flat(Infinity).filter(Boolean).map(serialize).join(''));
