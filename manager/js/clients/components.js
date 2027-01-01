// Component switches share the exact event plans used by the change preview.
export function editComponents(body, c, {
  action, behavior, base, change, chosen, events, hooks, manual, node, note, pending, replace, same, standard, text,
  cancel:cancelChange,
}) {
  function field(c,k) {
    const row = node('label','setup-row');
    const [title,hint] = behavior(c,k);
    const name = node('strong','',text(title));
    if (c.events[k]) name.append(node('code','', k === 'stop' && chosen(c).includes('quiet') ? 'PreInvocation' : c.events[k]));
    const input = node('input');
    input.type = 'checkbox'; input.dataset.focus = k;
    input.setAttribute('role','switch');
    input.setAttribute('aria-label',text(title));
    input.checked = chosen(c).includes(k);
    input.disabled = (k === 'quiet' && !chosen(c).includes('stop')) || (!chosen(c).includes('mcp') && !['mcp','skill'].includes(k)) ||
      (manual && !base.includes(k) && !input.checked && !c.selection.includes(k));
    input.onchange = () => change(k,input.checked);
    let desc = text(k === 'skill' && !chosen(c).includes('mcp') ? 'standaloneSkill' : hint);
    if (events(c)[c.events[k]] === 'track') {
      desc += ' ' + text(k === 'prompt' ? 'reviewTiming' : 'reviewCount');
    }
    row.append(name,node('span','',desc),input);
    return row;
  }
  const draft = chosen(c);
  const supported = hooks(c.supported);
  if (c.blocked) { body.append(note(c.issue || text('needsReview'))); return; }
  if (c.supported.length > 1) {
    const presets = node('div','setup-presets');
    const options = [['mcpOnly',['mcp']], [supported.length ? 'noHooksPreset' : 'standard',standard(c)]];
    if (supported.length && !manual) options.push(['full',c.supported.filter(k=>k!=='quiet'||draft.includes(k))]);
    for (const [title,items] of options) {
      const b = action(title,()=>replace(items,title),'setup-preset');
      b.setAttribute('aria-pressed',String(same(items,draft)));
      presets.append(b);
    }
    body.append(presets);
  }
  const section = (title,keys) => {
    const line = node('div','setup-line');
    line.append(node('h3','',text(title)));
    const group = node('div','setup-group');
    for (const k of keys) {
      if (k !== 'stop' || !c.supported.includes('quiet')) {
        group.append(field(c,k));
        continue;
      }
      const review = node('div','setup-review-options');
      review.setAttribute('role','group');
      review.setAttribute('aria-label',text('turnReview'));
      const parent = field(c,'stop'), child = field(c,'quiet');
      child.classList.add('setup-suboption');
      child.id = 'setup-quiet-review';
      parent.querySelector('input').setAttribute('aria-controls',child.id);
      if (!draft.includes('stop')) child.querySelector('span').textContent = text('requiresReview');
      review.append(parent,child);
      group.append(review);
    }
    body.append(line,group);
    return line;
  };
  section('components',standard(c));
  if (pending) {
    const alert = node('div','setup-alert');
    alert.setAttribute('role','alert');
    const cancel = action('cancel',cancelChange);
    cancel.dataset.focus = 'cancel-disable';
    alert.append(note(text('disableWarning')),cancel,
      action('disableTogether',()=>replace(draft.filter(k=>k==='skill'),'mcp'),'btn btn-secondary'));
    body.append(alert);
  }
  if (supported.length) {
    const line = section('automation',supported);
    const plan = events(c);
    const count = Object.keys(plan).length;
    if (c.id !== 'defaults') line.append(node('small','',manual ? text('paused') : count+' '+text(count===1?'oneEvent':'events')));
    if (hooks(draft).length) line.append(action('disableHooks',()=>replace(draft.filter(k=>base.includes(k)),'start'),'setup-link'));
    if (manual) body.append(note(text('pausedHint')));
    else if (!draft.includes('mcp')) body.append(note(text('requiresMcp')));
    else if (c.id === 'defaults') return;
    else if (draft.includes('stop') && draft.includes('quiet')) {
      body.append(note(text('terminalHint')));
    } else if (draft.includes('stop')) {
      const aux = Object.entries(plan).filter(([,v])=>['guard','track'].includes(v))
        .map(([e,v])=>e+' '+text(v==='guard'?'guard':e===c.events.prompt?'timing':'counting'));
      if (aux.length) body.append(note(text('auxiliary')+' · '+aux.join(' / ')));
    } else if (!hooks(draft).length) body.append(note(text('noHooksHint')));
  } else body.append(note(text('unsupportedHooks')));
  if (c.issue) body.append(note(c.issue));
}
