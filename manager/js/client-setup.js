// Edit a draft, then submit only the reviewed clients with their original file revisions.
(() => {
  const cards = [...document.querySelectorAll('.agent-item[data-setup]')];
  if (!cards.length) return;
  const base = ['mcp', 'instructions', 'skill'];
  const labels = {
    mcp: ['MCP 服务', '让客户端调用记忆搜索、读取和写入工具。'],
    instructions: ['指令规则', '告诉 Agent 何时查找和保存记忆。'],
    skill: ['同步 Skills', '同步技能库中为该客户端启用的技能。'],
    start: ['会话开始', '加载记忆摘要和使用规则。'],
    prompt: ['提问时推荐技能', '根据当前问题推荐尚未安装的技能。'],
    checkpoint: ['任务中提醒', '连续调用工具后，提醒 Agent 保存进展。'],
    quiet: ['AGY 静默复盘', '仅限 Antigravity 桌面版。在原回合内提醒，答完后不再追加一轮。'],
    stop: ['回合结束复盘', '必要时让 Agent 继续一轮，检查是否需要保存。']
  };
  const text = s => window.__umemUi.translate(s);
  const node = (tag, className = '', value = '') => {
    const el = document.createElement(tag);
    el.className = className;
    if (value) el.textContent = value;
    return el;
  };
  const action = (name, onClick, cls = 'btn btn-ghost') => {
    const b = node('button', cls, text(name));
    b.type = 'button';
    b.onclick = onClick;
    return b;
  };
  const clients = new Map(cards.map(card => {
    const id = card.dataset.agent;
    return [id, {id, ...JSON.parse(card.dataset.setup), state: card.dataset.state,
      name: card.querySelector('.agent-name-row strong').textContent,
      issue: card.querySelector('.agent-issue')?.textContent}];
  }));
  const defaultsForm = document.querySelector('form[data-defaults]');
  const initialItems = c => c.enrolled ? c.selection : c.defaults.length ? c.defaults : standard(c);
  const manual = [...clients.values()][0].paused;
  const options = items => items.filter(k => !base.includes(k));
  const hooks = items => options(items).filter(k => k !== 'quiet');
  const standard = c => c.supported.filter(k => base.includes(k));
  const same = (a,b) => a.length === b.length && a.every(k=>b.includes(k));
  const behavior = (c,k) => c.id === 'defaults' && k === 'start'
    ? ['启动摘要 / 检索','Antigravity 在调用模型前检索记忆，其他支持的客户端在会话开始时加载摘要。']
    : k === 'stop' && c.supported.includes('quiet')
    ? ['回合复盘','在符合条件的回合检查是否有值得保存的记忆。']
    : k === 'start' && c.id === 'antigravity'
    ? ['调用前检索','每次调用模型前触发，同一轮只检索一次相关记忆。'] : labels[k];
  const dialog = node('dialog','client-setup');
  dialog.setAttribute('aria-labelledby','setup-heading');
  document.body.append(dialog);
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
  function choose(c) {
    current = c;
    confirming = pending = false;
    draw();
  }
  function replace(items, focus) {
    pending = false;
    if (!items.includes('stop')) items = items.filter(k => k !== 'quiet');
    drafts.set(current.id, current.supported.filter(k => items.includes(k)));
    draw(focus);
  }
  function save() {
    const form = node('form');
    form.action = '/agent#feedback';
    form.method = 'post';
    const data = new FormData(source);
    const choices = Object.fromEntries(targetList().map(c => [c.id, {selection: chosen(c), revision: c.revision}]));
    const fields = mode === 'defaults'
      ? {op:'save-defaults', selection:JSON.stringify(chosen(current)), defaults_revision:current.revision}
      : {op:'configure', choices:JSON.stringify(choices)};
    for (const [key,value] of Object.entries({...fields, csrf:data.get('csrf'), library:data.get('library'),
                                             tab:data.get('tab') || ''})) {
      const hidden = node('input');
      hidden.type = 'hidden'; hidden.name = key; hidden.value = value;
      form.append(hidden);
    }
    document.body.append(form);
    dialog.querySelector('.btn-primary').disabled = true;
    form.submit();
  }
  function change(k, checked) {
    const draft = chosen(current);
    if (!checked && k === 'mcp' && draft.some(v => !['mcp','skill'].includes(v))) {
      pending = true;
      draw('cancel');
      return;
    }
    replace(checked ? [...draft,k] : draft.filter(v => v !== k), k);
  }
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
    let desc = text(k === 'skill' && !chosen(c).includes('mcp') ? '仅同步独立技能，跳过依赖记忆服务的技能。' : hint);
    if (events(c)[c.events[k]] === 'track') {
      desc += ' ' + text(k === 'prompt' ? '复盘仍会使用此事件计时。' : '复盘仍会使用此事件计数。');
    }
    row.append(name,node('span','',desc),input);
    return row;
  }
  const note = value => node('p','setup-note',value);
  function editor(body,c) {
    const draft = chosen(c);
    const supported = hooks(c.supported);
    if (c.blocked) { body.append(note(c.issue || text('配置待检查'))); return; }
    if (c.supported.length > 1) {
      const presets = node('div','setup-presets');
      const options = [['仅 MCP',['mcp']], [supported.length ? '标准 · 无 Hook' : '标准接入',standard(c)]];
      if (supported.length && !manual) options.push(['完整接入',c.supported.filter(k=>k!=='quiet'||draft.includes(k))]);
      for (const [title,items] of options) {
        const b = action(title,()=>replace(items,title),'setup-preset');
        b.dataset.focus = title;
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
        review.setAttribute('aria-label',text('回合复盘'));
        const parent = field(c,'stop'), child = field(c,'quiet');
        child.classList.add('setup-suboption');
        child.id = 'setup-quiet-review';
        parent.querySelector('input').setAttribute('aria-controls',child.id);
        if (!draft.includes('stop')) child.querySelector('span').textContent = text('开启回合复盘后可用。');
        review.append(parent,child);
        group.append(review);
      }
      body.append(line,group);
      return line;
    };
    section('接入组件',standard(c));
    if (pending) {
      const alert = node('div','setup-alert');
      alert.setAttribute('role','alert');
      const cancel = action('取消',()=>{pending=false;draw('mcp');});
      cancel.dataset.focus = 'cancel';
      alert.append(note(text('关闭 MCP 将一并关闭已选的规则和 Hook。独立技能可以保留。')),cancel,
        action('一起关闭',()=>replace(draft.filter(k=>k==='skill'),'mcp'),'btn btn-secondary'));
      body.append(alert);
    }
    if (supported.length) {
      const line = section('自动化 Hooks',supported);
      const plan = events(c);
      if (c.id !== 'defaults') line.append(node('small','',manual ? text('已暂停') : Object.keys(plan).length+' '+text('个事件')));
      if (hooks(draft).length) line.append(action('关闭全部 Hook',()=>replace(draft.filter(k=>base.includes(k)),'start'),'setup-link'));
      if (manual) body.append(note(text('本机为仅 skill 模式。已选 Hook 暂停，切回自动记忆后恢复。')));
      else if (!draft.includes('mcp')) body.append(note(text('指令规则与自动 Hook 需要 MCP 服务。')));
      else if (c.id === 'defaults') return;
      else if (draft.includes('stop') && draft.includes('quiet')) {
        body.append(note(text('终端仍在答复后复盘。权限确认和工具记录仍可见。')));
      } else if (draft.includes('stop')) {
        const aux = Object.entries(plan).filter(([,v])=>['guard','track'].includes(v))
          .map(([e,v])=>e+' '+text(v==='guard'?'限制复盘工具':e===c.events.prompt?'仅计时':'仅计数'));
        if (aux.length) body.append(note(text('复盘需要辅助事件')+' · '+aux.join(' / ')));
      } else if (!hooks(draft).length) body.append(note(text('不注册任何 Hook。自动记忆模式下，Agent 仍可能主动调用 MCP。')));
    } else body.append(note(text('此客户端不支持自动 Hook。')));
    if (c.issue) body.append(note(c.issue));
  }
  function diff(c) {
    const draft = chosen(c), rows = [];
    for (const k of base) {
      const was = c.selection.includes(k), next = draft.includes(k);
      if (was !== next) rows.push([next?'添加':'移除',text(labels[k][0]),c.paths[k]]);
      else if (next && k==='skill' && draft.includes('mcp')!==c.selection.includes('mcp'))
        rows.push(['更新',text('技能范围'),c.paths.skill]);
    }
    const plan = events(c);
    for (const event of new Set([...Object.keys(c.current),...Object.keys(plan)])) {
      const before = c.current[event], after = plan[event];
      if (before === after) continue;
      const key = after || before;
      let purpose;
      if (event === 'PreInvocation') {
        const quiet = key.startsWith('quiet-');
        const titles = {start:quiet?'静默检索':'调用前检索',prompt:'提问时推荐技能',review:'答复前复盘提醒'};
        purpose = key.replace(/^quiet-/, '').split('+').map(k=>text(titles[k])).join(' / ');
      } else {
        purpose = text(key==='track' ? (event===c.events.prompt?'仅计时':'仅计数') :
          key==='guard' ? '限制复盘工具' : key==='quiet-stop' ? '桌面直接结束' : behavior(c,key)[0]);
      }
      rows.push([!after?'移除':!before?'添加':'更新',event+' · '+purpose,c.paths.hooks]);
    }
    if (manual && !same(options(c.selection),options(draft))) rows.push(['更新',text('暂停期间保存的 Hook 选择'),options(draft).map(k=>text(behavior(c,k)[0])).join(', ') || text('无 Hook')]);
    return rows;
  }
  function preview(body,c) {
    const group = node('section','setup-review');
    const draft = chosen(c);
    group.append(node('h3','',c.name + (draft.length?'':' · '+text('断开'))));
    const rows = diff(c);
    for (const path of new Set(rows.map(r=>r[2]))) {
      group.append(node('code','',path));
      for (const [op,desc] of rows.filter(r=>r[2]===path)) {
        const row = node('div','setup-change');
        row.append(node('strong',op==='移除'?'setup-remove':'',text(op)),node('span','',desc));
        group.append(row);
      }
    }
    const kept = draft.filter(k=>c.selection.includes(k)).map(k=>text(behavior(c,k)[0]));
    if (kept.length) group.append(note(text('保留')+' · '+kept.join(' / ')));
    if (!rows.length || c.state==='drifted' || c.state==='partial') group.append(note(text('按所选组件检查并同步配置。')));
    if (mode==='batch') {
      const unsupported = Object.keys(labels).filter(k=>k!=='quiet' && !c.supported.includes(k));
      if (unsupported.length) group.append(note(text('不支持')+' · '+unsupported.map(k=>text(labels[k][0])).join(' / ')));
    }
    body.append(group);
  }
  function draw(focus) {
    const c = current;
    const head = node('header','setup-head');
    const title = node('h2','',text(mode==='defaults'?'编辑全局配置':confirming?'确认变更':mode==='remove'?'批量关闭 Hook':mode==='batch'?'接入所选客户端':'客户端接入'));
    title.id = 'setup-heading';
    const close = action('×',()=>dialog.close(),'setup-close');
    close.setAttribute('aria-label',text('关闭'));
    head.append(title,close);
    const grid = node('div','setup-grid');
    const body = node('div','setup-body');
    if (mode==='defaults') {
      body.append(note(text('只用于新接入的客户端。自动跳过不支持的组件，已接入的客户端保留各自设置。')));
      editor(body,c);
    } else if (confirming) {
      targetList().forEach(client=>preview(body,client));
      body.append(note(text('只调整所选客户端的受管配置，保留个人内容和第三方 Hook。应用后请重启相应客户端。')));
    } else if (mode==='remove') {
      body.append(note(text('只移除勾选客户端的 UniMem Hook，其他组件保持原样。')));
      for (const item of subjects) {
        const row = node('label','setup-pick');
        const check = node('input'); check.type='checkbox';check.checked=drafts.has(item.id);
        check.onchange=()=>{if(check.checked)drafts.set(item.id,item.selection.filter(k=>base.includes(k)));else drafts.delete(item.id);draw();};
        row.append(check,node('strong','',item.name),node('span','',item.resumeEvents.join(' / ')));
        body.append(row);
      }
    } else {
      if (subjects.length>1) {
        const rail = node('nav','setup-rail');
        rail.setAttribute('aria-label',text('客户端接入'));
        const picker = node('select','setup-picker');
        picker.setAttribute('aria-label',text('客户端接入'));
        for (const item of subjects) {
          const b = action(item.name,()=>choose(item),'setup-client');
          b.setAttribute('aria-current',String(c===item));
          b.append(node('small','',text(item.enrolled?'已接入':'未接入')));
          rail.append(b);
          const option = node('option','',item.name);option.value=item.id;option.selected=c===item;
          picker.append(option);
        }
        picker.onchange=()=>choose(clients.get(picker.value));
        grid.append(rail,picker);
      }
      const line = node('div','setup-current');
      line.append(node('h2','',c.name),node('span','',text(c.enrolled?'已接入':'未接入')));
      if (c.defaults.length && !same(chosen(c),c.defaults)) {
        line.append(action('套用全局配置',()=>replace(c.defaults),'setup-link'));
      } else if (c.defaults.length) {
        line.append(node('span','',text('与全局一致')));
      }
      if (mode==='batch') line.append(action('应用到全部所选',()=>{
        for(const item of subjects) {
          const copy = item.supported.filter(k=>chosen(c).includes(k));
          if (item.id === 'antigravity' && c !== item && copy.includes('stop') && chosen(item).includes('quiet')) copy.push('quiet');
          drafts.set(item.id,copy);
        }
        draw();
      },'setup-link'));
      body.append(line);
      editor(body,c);
    }
    grid.append(body);
    const foot = node('footer','setup-footer');
    const targets = targetList();
    const invalid = pending || !targets.length || targets.some(item=>item.blocked || (!chosen(item).length&&!item.enrolled));
    if (mode==='defaults') {
      const button = action('保存全局配置',save,'btn btn-primary');
      button.disabled = invalid || !chosen(c).length || same(chosen(c),c.selection);
      foot.append(node('span','',text('保存后可一键接入所选客户端。')),action('取消',()=>dialog.close()),button);
    } else {
      const disconnect = targets.length===1 && !chosen(targets[0]).length;
      const scope = mode==='batch'||mode==='remove' ? targets.length+' '+text('个客户端') : c.name;
      const message = node('span','',scope+' · '+(disconnect?text('断开'):targets.reduce((n,t)=>n+diff(t).length,0)+' '+text('项变更')));
      message.setAttribute('role','status');
      foot.append(message);
      if (confirming) {
        foot.append(action(mode==='disconnect'?'取消':'返回修改',()=>{if(mode==='disconnect')dialog.close();else{confirming=false;draw();}}),
          action(disconnect?'确认断开':'应用变更',save,'btn btn-primary'));
      } else {
        if (mode==='single' && !same(chosen(c),initialItems(c)))
          foot.append(action('撤销修改',()=>replace(initialItems(c))));
        const button = action('预览变更',()=>{confirming=true;draw();},'btn btn-primary');
        button.disabled = invalid;
        foot.append(button);
      }
    }
    const scroll = dialog.querySelector('.setup-body')?.scrollTop || 0;
    dialog.replaceChildren(head,grid,foot);
    if(focus) {
      body.scrollTop=scroll;
      [...dialog.querySelectorAll('[data-focus]')].find(el=>el.dataset.focus===focus)?.focus({preventScroll:true});
    }
  }
  defaultsForm?.querySelector('[data-edit-defaults]')?.addEventListener('click',()=>{
    const config = JSON.parse(defaultsForm.dataset.defaults);
    open(defaultsForm,[{...config,id:'defaults',enrolled:true,events:{}}],'defaults');
  });
  defaultsForm?.querySelector('[data-batch-editor]')?.addEventListener('click',()=>{
    const data = new FormData(defaultsForm);
    open(defaultsForm,[...clients.values()].filter(c=>data.get('include_'+c.id)==='1'),'batch');
  });
  document.addEventListener('submit',event=>{
    const form = event.target;
    if (new URL(form.action).pathname !== '/agent') return;
    const data = new FormData(form), op = data.get('op'), id = data.get('target');
    const group = [...clients.values()];
    if(op==='activation') {
      const names = group.filter(c=>c.resumeEvents.length).map(c=>c.name+' · '+c.resumeEvents.join(', '));
      const verb = manual?'以下客户端将恢复已选 Hook':'以下客户端将暂停已选 Hook';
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
    else if (op==='disconnect')open(form,[clients.get(id)],'disconnect');
    else open(form,[clients.get(id),...group.filter(c=>c.id!==id)],'single');
  },true);
  document.querySelector('[data-remove-hooks]')?.addEventListener('click',()=>{
    open(cards[0].querySelector('form[action^="/agent"]'),[...clients.values()].filter(c=>hooks(c.selection).length),'remove');
  });
})();
