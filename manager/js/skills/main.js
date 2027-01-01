import { setTitle } from '../shared/title.js';
import { t } from './i18n.js';
import { decorateEmpty } from '../shared/illustrations.js';
import { mount } from '../shared/page.js';
import { setupMarkdown } from '../shared/markdown.js';
import { render } from './view.js';

mount(render, (root, data, context) => {
  if (data.slug) setTitle(data.problem ? t('issue') : data.title);
  if (data.skill) setupMarkdown(root, context);
  const collection = root.querySelector('.skills-collection');
  if (!collection) return;
  decorateEmpty(collection.querySelector('.empty'), 'search');
  const buttons = Array.from(collection.querySelectorAll('[data-layout]'));
  function choose(view, save) {
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.layout === view));
    collection.classList.toggle('as-list', view === 'list');
    if (save) window.saveUmemAppearance?.('umem-skill-view', view);
  }
  for (const button of buttons) {
    button.onclick = () => choose(button.dataset.layout, true);
    button.onkeydown = e => {
      if (!['ArrowLeft','ArrowRight'].includes(e.key) || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
      e.preventDefault();
      const other = buttons.find(b => b !== button);
      other.focus();
      other.click();
    };
  }
  let saved;
  try { saved = localStorage.getItem('umem-skill-view'); } catch {}
  choose(saved === 'list' ? 'list' : 'grid', false);
});
