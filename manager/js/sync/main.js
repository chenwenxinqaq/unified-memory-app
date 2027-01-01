import { mount } from '../shared/page.js';
import { t } from './i18n.js';
import { render } from './view.js';

mount(render, (root, data, {ui, signal}) => {
  function jump() {
    const section = document.getElementById(location.hash.slice(1));
    if (!root.contains(section) || !section?.matches('details.hub-collapse')) return;
    section.open = true;
    requestAnimationFrame(() => {
      if (signal.aborted) return;
      section.scrollIntoView({block:'start'});
      section.querySelector('summary').focus({preventScroll:true});
    });
  }
  root.addEventListener('click', e => {
    const link = e.target.closest('.hub-toolbar a');
    if (link?.hash && link.hash === location.hash) jump();
  }, {signal});
  window.addEventListener('hashchange', jump, {signal});
  jump();
  for (const select of root.querySelectorAll('select[name=mode]')) {
    const id = select.id + '-hint';
    const message = ui.h('p', {class:'field-hint mount-access', role:'status', id});
    select.after(message);
    select.setAttribute('aria-describedby', id);
    function mode() { message.textContent = ui.text(t(select.value === 'ro' ? 'readHint' : 'writeHint')); }
    select.addEventListener('change', mode);
    document.addEventListener('umem:languagechange', mode, {signal});
    window.addEventListener('pageshow', mode, {signal});
    mode();
  }
  root.addEventListener('invalid', event => {
    for (let node = event.target.parentElement; node && node !== root; node = node.parentElement) {
      if (node.localName === 'details') node.open = true;
    }
  }, {capture:true, signal});
});
