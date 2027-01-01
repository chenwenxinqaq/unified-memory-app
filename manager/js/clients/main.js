import { mount } from '../shared/page.js';
import { render } from './view.js';
import { filters } from './filters.js';
import { setupDialog } from './dialog.js';

mount(render, (root, data, context) => {
  if (data.failed) return;
  const panel = root.querySelector('.ops-flat');
  setupDialog(panel, data, context);
  filters(panel, context);
});
