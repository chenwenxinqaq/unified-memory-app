export function changes(c, {chosen, base, options, events, manual, same, behavior, labels, text}) {
  const draft = chosen(c), rows = [];
  for (const k of base) {
    const was = c.selection.includes(k), next = draft.includes(k);
    if (was !== next) rows.push([next?'add':'remove',text(labels[k][0]),c.paths[k]]);
    else if (next && k==='skill' && draft.includes('mcp')!==c.selection.includes('mcp'))
      rows.push(['update',text('skillScope'),c.paths.skill]);
  }
  const plan = events(c);
  for (const event of new Set([...Object.keys(c.current),...Object.keys(plan)])) {
    const before = c.current[event], after = plan[event];
    if (before === after) continue;
    const key = after || before;
    let purpose;
    if (event === 'PreInvocation') {
      const quiet = key.startsWith('quiet-');
      const titles = {start:quiet?'quietRecall':'beforeCall',prompt:'prompt',review:'reviewReminder'};
      purpose = key.replace(/^quiet-/, '').split('+').map(k=>text(titles[k])).join(' / ');
    } else {
      purpose = text(key==='track' ? (event===c.events.prompt?'timing':'counting') :
        key==='guard' ? 'guard' : key==='quiet-stop' ? 'finish' : behavior(c,key)[0]);
    }
    rows.push([!after?'remove':!before?'add':'update',event+' · '+purpose,c.paths.hooks]);
  }
  if (manual && !same(options(c.selection),options(draft))) rows.push(['update',text('resumeHooks'),options(draft).map(k=>text(behavior(c,k)[0])).join(', ') || text('noHooks')]);
  return rows;
}
