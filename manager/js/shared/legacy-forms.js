// Adapter for the editor and merge forms until their page modules take over.
import { guardDrafts } from './drafts.js';
import { createView } from './dom.js';

const ui = createView();
document.addEventListener('umem:languagechange', () => ui.localize(document.documentElement.lang));
guardDrafts(document, {ui});
