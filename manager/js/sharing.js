(() => {
  const { one, all, node, glyph, addIcon, action } = window.__umemUi.controls;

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
