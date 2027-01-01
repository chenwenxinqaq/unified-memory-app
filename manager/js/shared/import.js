import { labels } from './i18n.js';

const t = labels({start:['一键导入记忆','Import memories now']});

export function importButton({post, button}, csrf, client) {
  return post('/memory_import', {csrf, op:'import', client}, 'intent-secondary',
    button(t('start'), 'btn btn-ghost btn-compact'));
}
