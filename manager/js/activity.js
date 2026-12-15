(() => {
  const { one, all, node, glyph, addIcon } = window.__umemUi.controls;

  function analytics(panel) {
    const pages=one('.activity-pages',panel);
    if(!pages)return;
    const top=one('#activity-overview',pages);
    const lint=one('#lint-section',panel);
    const urgent=lint?.classList.contains('lint-urgent');
    const usage=one('#usage-heading',panel)?.closest('section');
    const agents=one('#activity-agents',pages);
    if(!top)return;
    for(const s of all('.activity-cols>section[data-mark]',panel))addIcon(one('h3',s),s.dataset.mark,17);
    addIcon(one('#trend-heading',panel),'pulse',19);
    addIcon(one('#usage-heading',panel),'bolt',19);
    addIcon(one('#layer-usage-heading',panel),'cube',17);
    addIcon(one('#lint-section h2',panel),'shield',18);
    addIcon(one('#activity-agents h2',panel),'screen',18);
    addIcon(one('.lint-urgent:not(#lint-section) h2',panel),'shield',18);
    if (usage)usage.id='activity-analysis';
    const panes=[
      [top,'概览','grid'], [usage,'上下文用量','bolt'],
      [lint,'记忆库体检','shield'], [agents,'客户端','screen'],
    ].filter(x=>x[0]);
    const tabs=node('nav','activity-tabs');
    tabs.setAttribute('aria-label','动态视图');
    const entries=panes.map(([page,label,icon])=>{
      const a=node('a','activity-tab');
      a.href='#'+page.id;
      a.append(glyph(icon,16),document.createTextNode(label));
      if(page===lint && all('li',page).length)a.append(node('span',urgent?'attention':'',String(all('li',page).length)));
      tabs.append(a);
      return {a,page};
    });
    pages.before(tabs);
    if(urgent) {
      // The warning and severity counts stay visible even when the list is not selected.
      const inspect=node('a','inspect-list','查看问题');
      inspect.href='#'+lint.id;one('.usage-hint',lint).append(inspect);
    }
    function activate(hash) {
      const target=document.getElementById(hash.slice(1));
      const active=entries.find(({page})=>target&&page.contains(target))?.page||top;
      for(const {a,page} of entries){
        if(active===page)a.setAttribute('aria-current','location');
        else a.removeAttribute('aria-current');
        if(page===lint&&urgent){
          lint.classList.toggle('condensed',page!==active);
          if(page===active)pages.prepend(lint);
          else {if(tabs.previousElementSibling!==lint)tabs.before(lint);}
        }else page.hidden=page!==active;
      }
    }
    function select(e){
      const link=e.target.closest('a.activity-tab,a.inspect-list');
      if(!link||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
      e.preventDefault();
      if(location.hash!==link.hash)history.pushState(null,'',link.hash);
      activate(link.hash);
      if(link.matches('.inspect-list'))one('.activity-tab[aria-current]',tabs).focus({preventScroll:true});
      if(tabs.getBoundingClientRect().top<60 || link.matches('.inspect-list'))tabs.scrollIntoView({block:'start'});
    }
    panel.addEventListener('click',select);
    window.addEventListener('hashchange',()=>activate(location.hash));
    activate(location.hash);
    for(const table of all('.usage-table',panel)){
      const wrap=node('div','analysis-table');
      wrap.tabIndex=0;
      table.replaceWith(wrap);wrap.append(table);
    }
    for(const chart of all('.daily-trend',panel)){
      const days=all('.trend-col',chart);
      if(!days.length)continue;
      const info=node('div','trend-selection');
      info.setAttribute('aria-live','polite');
      const get=(d,k)=>Math.max(0,Number(d.dataset[k])||0);
      const max=Math.max(1,...days.flatMap(d=>[get(d,'reads'),get(d,'writes')]));
      const choose=(el)=>{
        for(const day of days){
          day.setAttribute('aria-pressed',String(day===el));
          day.tabIndex=day===el?0:-1;
        }
        info.textContent=el.dataset.readout;
      };
      for(const [i,day] of days.entries()){
        day.dataset.readout=day.title;
        day.setAttribute('aria-description',day.title);day.removeAttribute('title');
        day.setAttribute('role','button');
        for(const [i,key] of ['reads','writes'].entries()){
          // Each SVG bar shares the same true peak. The text remains a full fallback.
          const value=get(day,key);
          const bar=all('.trend-bars>*',day)[i];
          const pic=document.createElementNS('http://www.w3.org/2000/svg','svg');
          pic.setAttribute('aria-hidden','true');
          pic.setAttribute('class','trend-stick '+key);
          const rect=document.createElementNS(pic.namespaceURI,'rect');
          rect.setAttribute('fill','currentColor');rect.setAttribute('width','100%');
          rect.setAttribute('rx',5);
          rect.setAttribute('height',value/max*100+'%');rect.setAttribute('y',(1-value/max)*100+'%');
          pic.append(rect);bar.replaceWith(pic);
        }
        day.onfocus=day.onclick=()=>choose(day);
        day.onkeydown=e=>{
          if(['Enter',' '].includes(e.key)){e.preventDefault();choose(day);return;}
          const target={ArrowLeft:i-1,ArrowRight:i+1,Home:0,End:days.length-1}[e.key];
          if(target===undefined)return;
          e.preventDefault();days[(target+days.length)%days.length].focus();
        };
      }
      chart.after(info);choose(days.at(-1));
    }
  }
  const activity=one('.activity-panel');
  if(activity)analytics(activity);
})();
