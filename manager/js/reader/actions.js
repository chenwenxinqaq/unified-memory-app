import { query } from '../shared/dom.js';
import { labels } from '../shared/i18n.js';
import { expiry } from '../shared/signals.js';

const t = labels({
  cancel:['取消','Cancel'], edit:['编辑','Edit'], editAria:['编辑记忆','Edit memory'], note:['编辑手记','Edit note'],
  share:['分享','Share'], shareAria:['分享到共享库','Share to a shared library'], more:['更多','More'],
  verify:['今日核实','Verify today'], verifyNote:['标记手记为今日已核实','Verify this note today'],
  verifyTopic:['标记当前记忆为今日已核实','Verify this memory today'],
  copy:['复制','Copy'], copyAria:['复制正文','Copy text'], raw:['查看源码','View source'], read:['阅读视图','Reading view'],
  restore:['恢复','Restore'], archive:['归档','Archive'], archive_topic:['归档至 L4','Archive to L4'],
  remove:['删除','Delete'], confirm:['确认删除这条记忆？','Delete this memory?'], delete:['确认删除','Confirm deletion'],
  file:['将从主知识库目录与 MEMORY.md 索引中同步移除','Remove from the library and the MEMORY.md index'],
  personal:['将从个人手记目录 user-managed/ 中移除','Remove from the user-managed/ notes folder'],
  review:['{0} 新写入 · 请核对摘要、正文和适用范围。','Added by {0} · Check the summary, text and scope.'],
  expired:['已过期。请更新日期、明确取消期限，或归档这篇记忆。','Expired. Update or clear the expiry date, or archive this memory.'],
  expiry:['{0}，核实不会延长期限。','{0}. Verification will not extend this date.'],
  dates:['处理有效期','Review expiry'], readonly:['当前库只读，请联系维护者。','Read-only library. Contact the maintainer.'],
  suggestion:['核对归档建议','Review archive suggestion'], failed:['整理检查未完成，请刷新重试。','Upkeep check incomplete. Refresh to retry.'],
});

const compact = 'btn btn-secondary btn-compact';

export function confirmation(ui, id, heading, description, form) {
  const {h, button} = ui;
  return h('dialog', {class:'confirm-dialog', id, 'aria-labelledby':id+'-title', closedby:'any'},
    h('h2', {id:id+'-title'}, heading), description,
    h('div', 'confirm-dialog-actions',
      button(t('cancel'), 'btn btn-secondary', {type:'button', commandfor:id, command:'close', autofocus:true}), form));
}

const open = id => ({type:'button', commandfor:id, command:'show-modal', 'aria-haspopup':'dialog'});
export function actions(data, ui, csrf, source) {
  const {h, link, button, post, glyph, fields} = ui;
  const {note, target, library, filters, signal, writable, archive} = data;
  const params = {library, ...filters};
  const address = extra => query({...params, ...target, ...extra}, '#detail-title');
  const edit = address({view:note ? 'edit' : 'edit_topic'});
  const values = {csrf, ...data.fields, ...(note ? {name:target.entry} : target)};
  const verify = data.verify && h('form',
    {action:note ? '/verify_note#feedback' : '/verify_topic#feedback', method:'post',
      'aria-label':t(note ? 'verifyNote' : 'verifyTopic')},
    fields({...values, environment_id:data.current, return_review:filters.lens === 'attention' ? '1' : null}),
    button(t('verify'), compact));
  const prompt = data.attention && !data.foreign && h('aside', 'review-prompt',
    h('span', null, signal.review && [t('review', source), ' '],
      signal.expiry != null && [signal.expiry < 0 ? t('expired') : t('expiry', expiry(signal.expiry)), ' '],
      !writable && t('readonly'), data.check_failed && t('failed')),
    h('div', 'review-actions', signal.review && verify,
      writable && signal.expiry < 0 && link(edit, t('dates'), compact),
      data.suggestion && link(query({...params, upkeep:data.suggestion}), t('suggestion'), compact)));
  const copy = button(t('copy'), compact, {type:'button','data-copy-target':'copy-markdown-source','aria-label':t('copyAria')});
  const toggle = link(address({raw:data.raw ? null : '1'}), t(data.raw ? 'read' : 'raw'), writable ? 'action-menu-item' : compact);
  if (!writable) return {toolbar:[!note && copy, toggle], prompt};
  const toolbar = [
    link(edit, [glyph('edit'), t(note ? 'note' : 'edit')], 'btn wb-compose btn-compact', {'aria-label':t(note ? 'note' : 'editAria')}),
    !signal.review && verify,
    data.share && button(t('share'), compact, {...open('share-dialog'), 'aria-label':t('shareAria')}), copy,
    h('details', {class:'action-menu', 'data-safe-menu':true},
      h('summary', compact, h('span', null, t('more')), glyph('down',18)),
      h('div', 'action-menu-pop', toggle,
        archive && post('/' + archive + '#feedback', values, '', button(t(archive), 'action-menu-item')),
        button(t('remove'), 'action-menu-item action-menu-danger', open('delete-dialog')))),
  ];
  const dialog = confirmation(ui, 'delete-dialog', t('confirm'),
    h('p', 'confirm-dialog-desc', t(note ? 'personal' : 'file'), ' ', h('code', null, data.path)),
    post('/delete#feedback', {csrf, ...data.fields, scope:note ? 'user' : 'index', target:target.entry || target.topic}, '',
      button(t('delete'), 'btn btn-danger')));
  return {toolbar, prompt, dialog};
}
