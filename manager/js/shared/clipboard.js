import { labels } from './i18n.js';

const t = labels({copied:['已复制','Copied'], failed:['复制失败','Copy failed']});

// Keep the bound label nodes so localization still works during and after feedback.
let next = 0;
export function bindCopy(root, {ui, signal}) {
  for (const button of root.querySelectorAll('[data-copy-target], [data-copy-code]')) {
    let timer, result, busy;
    const children = [...button.childNodes];
    const previous = button.getAttribute('aria-labelledby');
    const status = ui.h('span', {id:'copy-status-' + ++next, role:'status'});
    const localize = () => { if (result) status.textContent = ui.text(t(result)); };
    document.addEventListener('umem:languagechange', localize, {signal});
    signal.addEventListener('abort', () => clearTimeout(timer), {once:true});
    button.addEventListener('click', async event => {
      if (button.hasAttribute('data-copy-code')) event.stopPropagation();
      const source = button.dataset.copyTarget ? document.getElementById(button.dataset.copyTarget)
        : button.closest('.code-wrap')?.querySelector('pre code');
      if (busy || !source) return;
      clearTimeout(timer);
      busy = true;
      try {
        await window.__umemUi.copyText(source.value ?? source.textContent);
        result = 'copied';
      } catch { result = 'failed'; }
      busy = false;
      if (signal.aborted) return;
      localize();
      button.replaceChildren(status);
      button.setAttribute('aria-labelledby', status.id);
      timer = setTimeout(() => {
        result = '';
        button.replaceChildren(...children);
        if (previous == null) button.removeAttribute('aria-labelledby');
        else button.setAttribute('aria-labelledby', previous);
      }, 1500);
    }, {signal});
  }
}
