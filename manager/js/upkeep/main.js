import { decorateEmpty } from '../shared/illustrations.js';
import { mount } from '../shared/page.js';
import { render } from './view.js';
import '../review/controller.js';

mount(render, (root, data) => {
  if (!data.failed && !root.querySelector('.review-card')) decorateEmpty(root.querySelector('.l0-review-panel'), 'check');
});
