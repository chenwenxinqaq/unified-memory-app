import { labels } from '../shared/i18n.js';

const t = labels({
  format:['Markdown 格式','Markdown formatting'], heading:['小节标题','Heading'], bold:['加粗','Bold'],
  inline:['行内代码','Inline code'], list:['无序列表','Bulleted list'], quote:['引用','Quote'],
  block:['代码块','Code block'], link:['链接','Link'], text:['加粗文字','Bold text'], code:['代码','Code'],
  item:['列表项','List item'], excerpt:['引用内容','Quoted text'], name:['链接文字','Link text'],
  limit:['超出字数上限','Character limit exceeded'],
});
const formats = [
  ['heading','H₂','## ','','heading',true], ['bold','B','**','**','text'],
  ['inline',null,'`','`','code'], ['list',null,'- ','','item',true], ['quote','“','> ','','excerpt',true],
  ['block','{ }','```\n','\n```','code',true], ['link',null,'[','](https://)','name'],
];
const icons = {inline:'code', list:'toc', link:'link'};

export function toolbar({h, button, glyph}) {
  return h('div', {class:'md-tools', role:'group', 'aria-label':t('format')},
    formats.map(([key, symbol]) => button(symbol || glyph(icons[key]), 'md-button icon-btn',
      {type:'button', 'data-format':key, title:t(key), 'aria-label':t(key)})),
    h('span', {class:'md-hint', role:'status', hidden:true}, t('limit')));
}

// Keep normal browser undo behavior. No autosave or persistent draft storage.
export function bindToolbar(form, ui) {
  const field = form.querySelector('textarea[name=body]');
  const hint = form.querySelector('.md-hint');
  function insert([,, left, right, placeholder, line]) {
    if (field.hidden || field.disabled || field.readOnly || form.inert) return;
    const start = field.selectionStart, end = field.selectionEnd;
    let text = field.value.slice(start,end) || ui.text(t(placeholder));
    const prefix = line && start && field.value[start-1] !== '\n' ? '\n' : '';
    const suffix = line && end < field.value.length && field.value[end] !== '\n' ? '\n' : '';
    if (line && !right && text.includes('\n')) text = text.split('\n').join('\n' + left);
    const block = prefix + left + text + right + suffix;
    const tooLong = field.maxLength !== -1 && field.value.length + block.length - (end-start) > field.maxLength;
    hint.hidden = !tooLong;
    if (tooLong) return;
    field.focus({preventScroll:true});
    field.setSelectionRange(start,end);
    if (!document.execCommand?.('insertText', false, block)) {
      field.setRangeText(block,start,end,'end');
      field.dispatchEvent(new Event('input',{bubbles:true}));
    }
    const offset = start + prefix.length + left.length;
    field.setSelectionRange(offset, offset + text.length);
  }
  for (const [index, button] of form.querySelectorAll('[data-format]').entries()) {
    button.onclick = () => insert(formats[index]);
    button.onmousedown = e => e.preventDefault();
  }
  field.addEventListener('input', () => { hint.hidden = true; });
  field.addEventListener('keydown', e => {
    if (!e.isComposing && !e.shiftKey && !e.altKey && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') {
      e.preventDefault();
      insert(formats[1]);
    }
  });
}
