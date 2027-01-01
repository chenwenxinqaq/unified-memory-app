import { valueOf } from './i18n.js';

// Pass a label function for application screens and a plain string for a user's title.
let current;
function update() {
  if (current) document.title = valueOf(current, document.documentElement.lang) + ' · Unified Memory';
}
export function setTitle(title) {
  current = title;
  update();
}
document.addEventListener('umem:languagechange', update);
