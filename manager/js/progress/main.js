import { mount } from '../shared/page.js';
import { render } from './view.js';
import { t } from './i18n.js';

mount(render, (_, data, {ui}) => {
  document.title = ui.text(t(data.action)) + ' · Unified Memory';
});
