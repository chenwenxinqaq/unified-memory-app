import { mount } from '../shared/page.js';
import { render } from './view.js';
import './controller.js';

mount(render, (root, data) => {
  if (!data.card && !data.cards.length) window.__umemUi.decorateEmpty(root.querySelector('.activity-usage'), 'shield');
});
