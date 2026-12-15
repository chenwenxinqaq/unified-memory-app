(() => {
  const { one, all, node, glyph, addIcon, action } = window.__umemUi.controls;

  function syncHub(root) {
    for (const card of all('.hub-card',root)) {
      const style={personal:['book',0],rw:['branch',1],ro:['shield',2]}[card.dataset.access]||['folder',3];
      const mark=node('span','panel-sign color-'+style[1]);
      mark.append(glyph(style[0],20));
      one('.hub-card-head',card).prepend(mark);
      addIcon(one('.stray-files summary',card),'folder',15);
      addIcon(one('.mount-edit-drawer summary',card),'tools',15);
      addIcon(one('.hub-card-actions form button',card),'sync',15);
    }
    addIcon(one('#personal-sync .hub-section-title',root),'sync',20);
    addIcon(one('#add-mount .hub-section-title',root),'plus',20);
    const jump=()=>{
      const section=document.getElementById(location.hash.slice(1));
      if(!section?.matches('details.hub-collapse'))return;
      section.open=true;
      requestAnimationFrame(()=>{
        section.scrollIntoView({block:'start'});
        one('summary',section).focus({preventScroll:true});
      });
    };
    root.addEventListener('click',e=>{
      const a=e.target.closest('.hub-toolbar a');
      if(a && a.hash===location.hash)jump();
    });
    window.addEventListener('hashchange',jump);
    jump();
    for (const select of all('select[name=mode]',root)) {
      const info=node('p','field-hint mount-access');
      info.setAttribute('role','status');
      select.after(info);
      function mode() {
        info.textContent=select.value==='ro'?'仅从团队库读取，不能在这里改写条目。':'允许写入所选层级，变更可同步给团队。';
      }
      select.addEventListener('change',mode);
      mode();
    }
  }
  if(one('.sync-hub'))syncHub(one('.sync-hub'));
  // Each comparison has its own view state, separate from the server's merge decision.
  for(const card of all('.conflict-card')) {
    const header=one('.conflict-card-head',card);
    const columns=one('.conflict-columns',card);
    const panes=all('.conflict-pre',columns);
    if(!columns || panes.length!==2) continue;
    const tools=node('div','comparison-tools');
    const heading=one('.conflict-subhead',card);
    const toggle=action('grid','切换双栏原文','双栏原文','btn btn-secondary btn-compact');
    const bind=action('link','联动滚动本地和远端原文','同步滚动','btn btn-secondary btn-compact');
    let connected=true;
    bind.setAttribute('aria-pressed','true');
    bind.onclick=()=>{connected=!connected;bind.setAttribute('aria-pressed',String(connected));};
    let leader=null,until=0;
    for(const [i,pre] of panes.entries()) {
      pre.addEventListener('scroll',()=>{
        if(!connected || (leader!==pre && performance.now()<until))return;
        leader=pre;until=performance.now()+100;
        const target=panes[1-i];
        const f=pre.scrollTop/(pre.scrollHeight-pre.clientHeight||1);
        target.scrollTop=f*(target.scrollHeight-target.clientHeight);
      },{passive:true});
      pre.onpointerdown=()=>{leader=pre;};
    }
    function compare(expand){
      columns.hidden=!expand;bind.hidden=!expand;
      toggle.setAttribute('aria-expanded',String(expand));
      toggle.removeAttribute('aria-label');
      toggle.lastChild.textContent=expand?'收起原文':'对比原文';
    }
    toggle.onclick=()=>compare(columns.hidden);
    compare(window.innerWidth>850);
    tools.append(heading,toggle,bind);
    header.after(tools);
    addIcon(one('.mount-edit-drawer summary',card),'edit',16);
  }
  for (const diff of all('.diff-view')) {
    if(diff.scrollHeight>diff.clientHeight)diff.tabIndex=0;
  }
})();
