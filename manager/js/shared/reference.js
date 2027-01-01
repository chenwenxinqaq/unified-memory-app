import { query } from './dom.js';

// Only carry search and environment filters across links within this library.
export function referenceLink(link, row, library, filters, label = row.title, cls = '') {
  const params = row.library === library ? filters : {};
  return link(query({...params, library:row.library, ...row.target}, '#detail-title'),
    label, cls, {title:row.path});
}
