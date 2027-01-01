// Keep selections and file revisions in memory until the user confirms the preview.
import { t } from './setup-i18n.js';
import { editComponents } from './components.js';
import { changes } from './changes.js';

export function setupDialog(panel, data, {ui, signal}) {
  if (!data.agents.length) return;
  const base = ['mcp', 'instructions', 'skill'];
  const labels = {
    mcp: ['mcp', 'mcpHint'],
    instructions: ['instructions', 'instructionsHint'],
    skill: ['skill', 'skillHint'],
    start: ['start', 'startHint'],
    prompt: ['prompt', 'promptHint'],
    checkpoint: ['checkpoint', 'checkpointHint'],
    quiet: ['quiet', 'quietHint'],
    stop: ['stop', 'stopHint']
  };
  const text = key => ui.text(t(key));
  const node = (tag, className = '', value = '') => {
    const el = ui.h(tag);
    el.className = className;
    if (value) el.textContent = value;
    return el;
  };
  const action = (name, onClick, cls = 'btn btn-ghost') => {
    const b = node('button', cls, text(name));
    b.type = 'button';
    b.dataset.focus = name;
    b.onclick = onClick;
    return b;
  };
  const clients = new Map(data.agents.map(({id, name, editor, state, issues}) =>
    [id, {id, name, state, ...editor, issue:issues.join('；')}]));
  const defaultsForm = panel.querySelector('form.client-defaults');
  const initialItems = c => c.enrolled ? c.selection : c.defaults.length ? c.defaults : standard(c);
  const manual = data.mode === 'skill-only';
  const options = items => items.filter(k => !base.includes(k));
  const hooks = items => options(items).filter(k => k !== 'quiet');
  const standard = c => c.supported.filter(k => base.includes(k));
  const same = (a,b) => a.length === b.length && a.every(k=>b.includes(k));
  const behavior = (c,k) => c.id === 'defaults' && k === 'start'
    ? ['summary','summaryHint']
    : k === 'stop' && c.supported.includes('quiet')
    ? ['turnReview','turnReviewHint']
    : k === 'start' && c.id === 'antigravity'
    ? ['beforeCall','beforeCallHint'] : labels[k];
  const dialog = node('dialog','client-setup');
  dialog.setAttribute('aria-labelledby','setup-heading');
  dialog.setAttribute('translate', 'no');
  document.body.append(dialog);
  signal.addEventListener('abort', () => dialog.remove(), {once:true});
  const drafts = new Map();
  let source, subjects, current, mode, confirming, pending;
  const chosen = c => drafts.get(c.id);
  const targetList = () => mode === 'single' ? [current] : subjects.filter(c => drafts.has(c.id));
  const events = c => c.id === 'defaults' ? {} : c.plans[options(chosen(c)).join(',')];
  function open(form, group, kind) {
    if (!group.length) return;
    source = form;
    subjects = group;
    current = group[0];
    mode = kind;
    confirming = kind === 'disconnect';
    pending = false;
    drafts.clear();
    for (const c of group) {
      const initial = initialItems(c);
      drafts.set(c.id, kind === 'disconnect' ? [] : kind === 'remove' ? initial.filter(k=>base.includes(k)) : [...initial]);
    }
    draw();
    dialog.showModal();
  }
  function choose(c, focus) {
    current = c;
    confirming = pending = false;
    draw(focus);
  }
  function replace(items, focus) {
    pending = false;
    if (!items.includes('stop')) items = items.filter(k => k !== 'quiet');
    drafts.set(current.id, current.supported.filter(k => items.includes(k)));
    draw(focus);
  }
  function save() {
    const data = new FormData(source);
    const choices = Object.fromEntries(targetList().map(c => [c.id, {selection: chosen(c), revision: c.revision}]));
    const fields = mode === 'defaults'
      ? {op:'save-defaults', selection:JSON.stringify(chosen(current)), defaults_revision:current.revision}
      : {op:'configure', choices:JSON.stringify(choices)};
    const form = ui.post('/agent#feedback', {...fields, csrf:data.get('csrf'), library:data.get('library'),
                                             tab:data.get('tab') || ''});
    document.body.append(form);
    dialog.querySelector('.btn-primary').disabled = true;
    form.submit();
  }
  function change(k, checked) {
    const draft = chosen(current);
    if (!checked && k === 'mcp' && draft.some(v => !['mcp','skill'].includes(v))) {
      pending = true;
      draw('cancel-disable');
      return;
    }
    replace(checked ? [...draft,k] : draft.filter(v => v !== k), k);
  }
  const note = value => node('p','setup-note',value);
  const editor = (body, c) => editComponents(body, c, {
    action, behavior, base, change, chosen, events, hooks, manual, node, note, pending, replace, same, standard, text,
    cancel:() => { pending = false; draw('mcp'); },
  });
  const diff = c => changes(c, {chosen, base, options, events, manual, same, behavior, labels, text});
  function preview(body,c) {
    const group = node('section','setup-review');
    const draft = chosen(c);
    group.append(node('h3','',c.name + (draft.length?'':' · '+text('disconnect'))));
    const rows = diff(c);
    for (const path of new Set(rows.map(r=>r[2]))) {
      group.append(node('code','',path));
      for (const [op,desc] of rows.filter(r=>r[2]===path)) {
        const row = node('div','setup-change');
        row.append(node('strong',op==='remove'?'setup-remove':'',text(op)),node('span','',desc));
        group.append(row);
      }
    }
    const kept = draft.filter(k=>c.selection.includes(k)).map(k=>text(behavior(c,k)[0]));
    if (kept.length) group.append(note(text('keep')+' · '+kept.join(' / ')));
    if (!rows.length || c.state==='drifted' || c.state==='partial') group.append(note(text('syncHint')));
    if (mode==='batch') {
      const unsupported = Object.keys(labels).filter(k=>k!=='quiet' && !c.supported.includes(k));
      if (unsupported.length) group.append(note(text('unsupported')+' · '+unsupported.map(k=>text(labels[k][0])).join(' / ')));
    }
    body.append(group);
  }
  function draw(focus, step = false) {
    const active = document.activeElement;
    const previous = dialog.contains(active) ? active?.dataset?.focus : null;
    focus ||= previous;
    const c = current;
    const head = node('header','setup-head');
    const title = node('h2','',text(mode==='defaults'?'editDefaults':confirming?'reviewChanges':mode==='remove'?'removeHooks':mode==='batch'?'connectSelected':'clients'));
    title.id = 'setup-heading';
    const close = action('closeSymbol',()=>dialog.close(),'setup-close');
    close.setAttribute('aria-label',text('close'));
    head.append(title,close);
    const grid = node('div','setup-grid');
    const body = node('div','setup-body');
    if (mode==='defaults') {
      body.append(note(text('defaultsHint')));
      editor(body,c);
    } else if (confirming) {
      targetList().forEach(client=>preview(body,client));
      body.append(note(text('applyHint')));
    } else if (mode==='remove') {
      body.append(note(text('removeHint')));
      for (const item of subjects) {
        const row = node('label','setup-pick');
        const check = node('input'); check.type='checkbox';check.checked=drafts.has(item.id);
        check.dataset.focus = 'remove-' + item.id;
        check.onchange = () => {
          if (check.checked) drafts.set(item.id,item.selection.filter(k=>base.includes(k)));
          else drafts.delete(item.id);
          draw(check.dataset.focus);
        };
        row.append(check,node('strong','',item.name),node('span','',item.resumeEvents.join(' / ')));
        body.append(row);
      }
    } else {
      if (subjects.length>1) {
        const rail = node('nav','setup-rail');
        rail.setAttribute('aria-label',text('clients'));
        const picker = node('select','setup-picker');
        picker.setAttribute('aria-label',text('clients'));
        for (const item of subjects) {
          const b = node('button','setup-client',item.name);
          b.type = 'button';
          b.dataset.focus = 'client-' + item.id;
          b.onclick = () => choose(item,b.dataset.focus);
          b.setAttribute('aria-current',String(c===item));
          b.append(node('small','',text(item.enrolled?'connected':'disconnected')));
          rail.append(b);
          const option = node('option','',item.name);option.value=item.id;option.selected=c===item;
          picker.append(option);
        }
        picker.dataset.focus = 'picker';
        picker.onchange=()=>choose(clients.get(picker.value),'picker');
        grid.append(rail,picker);
      }
      const line = node('div','setup-current');
      line.append(node('h2','',c.name),node('span','',text(c.enrolled?'connected':'disconnected')));
      if (c.defaults.length && !same(chosen(c),c.defaults)) {
        line.append(action('useDefaults',()=>replace(c.defaults,'mcp'),'setup-link'));
      } else if (c.defaults.length) {
        line.append(node('span','',text('matchesDefaults')));
      }
      if (mode==='batch') line.append(action('applyToAll',()=>{
        for(const item of subjects) {
          const copy = item.supported.filter(k=>chosen(c).includes(k));
          if (item.id === 'antigravity' && c !== item && copy.includes('stop') && chosen(item).includes('quiet') && !copy.includes('quiet')) copy.push('quiet');
          drafts.set(item.id,copy);
        }
        draw('applyToAll');
      },'setup-link'));
      body.append(line);
      editor(body,c);
    }
    grid.append(body);
    const foot = node('footer','setup-footer');
    const targets = targetList();
    const invalid = pending || !targets.length || targets.some(item=>item.blocked || (!chosen(item).length&&!item.enrolled));
    if (mode==='defaults') {
      const button = action('saveDefaults',save,'btn btn-primary');
      button.disabled = invalid || !chosen(c).length || same(chosen(c),c.selection);
      foot.append(node('span','',text('afterSave')),action('cancel',()=>dialog.close()),button);
    } else {
      const disconnect = targets.length===1 && !chosen(targets[0]).length;
      const scope = mode==='batch'||mode==='remove' ? targets.length+' '+text(targets.length===1?'oneClient':'clientCount') : c.name;
      const count = targets.reduce((n,t)=>n+diff(t).length,0);
      const message = node('span','',scope+' · '+(disconnect?text('disconnect'):count+' '+text(count===1?'oneChange':'changes')));
      message.setAttribute('role','status');
      foot.append(message);
      if (confirming) {
        foot.append(action(mode==='disconnect'?'cancel':'back',()=>{if(mode==='disconnect')dialog.close();else{confirming=false;draw('previewChanges',true);}}),
          action(disconnect?'confirmDisconnect':'applyChanges',save,'btn btn-primary'));
      } else {
        if (mode==='single' && !same(chosen(c),initialItems(c)))
          foot.append(action('reset',()=>replace(initialItems(c),'mcp')));
        const button = action('previewChanges',()=>{confirming=true;draw('back',true);},'btn btn-primary');
        button.disabled = invalid;
        foot.append(button);
      }
    }
    const offset = selector => dialog.open && !step ? dialog.querySelector(selector)?.scrollTop || 0 : 0;
    const scroll = offset('.setup-body'), railScroll = offset('.setup-rail');
    dialog.replaceChildren(head,grid,foot);
    body.scrollTop = scroll;
    const rail = grid.querySelector('.setup-rail');
    if (rail) rail.scrollTop = railScroll;
    if (!dialog.open || !focus) return;
    const target = [...dialog.querySelectorAll('[data-focus]:not(:disabled)')].find(el=>el.dataset.focus===focus)
      || body.querySelector('input:not(:disabled)') || close;
    target.focus({preventScroll:true});
    if (!step && previous !== focus) target.scrollIntoView({block:'nearest'});
  }
  defaultsForm?.querySelector('[data-edit-defaults]')?.addEventListener('click',()=>{
    const config = data.defaults;
    open(defaultsForm,[{...config,id:'defaults',enrolled:true,events:{}}],'defaults');
  });
  defaultsForm?.querySelector('[data-batch-editor]')?.addEventListener('click',()=>{
    const selected = new FormData(defaultsForm);
    open(defaultsForm,[...clients.values()].filter(c=>selected.get('include_'+c.id)==='1'),'batch');
  });
  panel.addEventListener('submit',event=>{
    const form = event.target;
    if (new URL(form.action).pathname !== '/agent') return;
    const data = new FormData(form), op = data.get('op'), id = data.get('target');
    const group = [...clients.values()];
    if(op==='activation') {
      const names = group.filter(c=>c.resumeEvents.length).map(c=>c.name+' · '+c.resumeEvents.join(', '));
      const verb = manual?'resumeOn':'pauseOn';
      if (names.length && !confirm(text(verb)+'\n\n'+names.join('\n'))) event.preventDefault();
      return;
    }
    if (op === 'apply-defaults') {
      const submit = form.querySelector('[type=submit]');
      if (submit) submit.disabled = true;
      return;
    }
    if(!['connect','disconnect'].includes(op))return;
    event.preventDefault();
    if(id==='selected')open(form,group.filter(c=>data.get('include_'+c.id)==='1'),'batch');
    else if (op==='disconnect' && clients.has(id)) open(form,[clients.get(id)],'disconnect');
    else if (clients.has(id)) open(form,[clients.get(id),...group.filter(c=>c.id!==id)],'single');
  },{capture:true, signal});
  panel.querySelector('[data-remove-hooks]')?.addEventListener('click',()=>{
    open(defaultsForm,[...clients.values()].filter(c=>hooks(c.selection).length),'remove');
  });
  window.addEventListener('pageshow', () => {
    const submit = panel.querySelector('#client-defaults [type=submit]');
    if (submit) submit.disabled = false;
    if (dialog.open) draw();
  }, {signal});
  document.addEventListener('umem:languagechange', () => {
    if (dialog.open) draw();
  }, {signal});
}
