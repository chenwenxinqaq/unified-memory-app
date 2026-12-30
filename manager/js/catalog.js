(() => {
  const { one, all, node, glyph, addIcon, action } = window.__umemUi.controls;

  function collectionView(collection) {
    if(!one('.entry-list',collection))return;
    const styles=node('div','layout-switch');
    styles.setAttribute('role','group');
    styles.setAttribute('aria-label','技能布局');
    const grid=action('grid','卡片视图'),list=action('toc','列表视图');
    styles.append(grid,list);
    one('.result-count',collection).append(styles);
    function change(compact,store){
      grid.setAttribute('aria-pressed',String(!compact));
      list.setAttribute('aria-pressed',String(compact));
      collection.classList.toggle('as-list',compact);
      if(store)window.saveUmemAppearance?.('umem-skill-view',compact?'list':'grid');
    }
    let compact=false;
    try{compact=localStorage.getItem('umem-skill-view')==='list';}catch{}
    grid.onclick=()=>change(false,true);
    list.onclick=()=>change(true,true);
    change(compact,false);
  }
  const skills=one('.skills-collection');
  if(skills)collectionView(skills);
  const guide=one('.skill-guide');
  if(guide)addIcon(one('.doc-summary-banner',guide),'star',17);

  // Client filters only affect visibility. Batch submissions always expose every selected name.
  function clients(panel) {
    const cards=all('.agent-item',panel);
    const list=one('.agents-cards',panel);
    if(!list)return;
    const extra=one('.clients-uninstalled',panel);
    const batch=one('#connect-selected',panel);
    for(const card of cards){
      const id=card.dataset.agent;
      const wrapper=node('span','client-mark');
      const symbol=glyph('cube',24);
      const d=window.__umemUi.agentSymbols[id];
      if(d)one('path',symbol).setAttribute('d',d);
      wrapper.append(symbol);
      one('.agent-name-row',card).prepend(wrapper);
      addIcon(one('.stray-files summary',card),'tools',14);
      addIcon(one('a[href*="memory_import"]',card),'folder',14);
    }
    const filters=node('div','client-filter');
    const sets=node('div','state-filters');
    sets.setAttribute('role','group');sets.setAttribute('aria-label','客户端状态');
    const keyword=node('label','small-search');
    const search=node('input');
    search.type='search';search.placeholder='查找客户端';
    search.setAttribute('aria-label','按名称查找客户端');
    keyword.append(glyph('search'),search);
    filters.append(sets,keyword);
    const msg=node('p','filter-empty','没有匹配的客户端。');
    msg.setAttribute('role','status');
    (list.closest('.clients-uninstalled')||list).before(filters,msg);
    const states=[
      ['全部',()=>true],
      ['已配置',c=>c.dataset.state==='managed'],
      ['待检查',c=>['partial','drifted'].includes(c.dataset.state)],
      ['未接入',c=>!['managed','partial','drifted'].includes(c.dataset.state)],
      ['有待确认项',c=>Number(c.dataset.pending)>0],
    ];
    let current=0;
    let wasOpen=Boolean(extra?.open),filtering=false;
    const tags=[];
    function update() {
      const key=search.value.trim().toLowerCase();
      for(const [tag,index] of tags)tag.setAttribute('aria-pressed',String(index===current));
      for(const c of cards){
        const name=one('.agent-name-row strong',c).textContent.toLowerCase();
        c.hidden=!states[current][1](c)||!(name+' '+c.dataset.agent).includes(key);
      }
      const active=Boolean(key||current);
      if(extra){
        if(!filtering && active)wasOpen=extra.open;
        extra.hidden=!one('.agent-item:not([hidden])',extra);
        if(active&&!extra.hidden)extra.open=true;
        if(!active&&filtering)extra.open=wasOpen;
      }
      if(list.parentElement===panel)list.hidden=!one('.agent-item:not([hidden])',list);
      msg.hidden=cards.some(c=>!c.hidden);
      filtering=active;
    }
    states.forEach(([label,match],i)=>{
      const total=cards.filter(match).length;
      if(total===0&&i!==1)return;
      const tag=action(null,label,label,'state-choice');
      tag.append(node('span','',String(total)));
      tag.setAttribute('aria-label',label+' '+total);
      sets.append(tag);tags.push([tag,i]);
      tag.onclick=()=>{current=i;if(!i)search.value='';update();};
    });
    search.oninput=update;update();
    addIcon(one('.agents-global-actions button',panel),'tools',15);
    addIcon(one('.activation-head strong',panel),'bolt',17);
    all('.mode-card-top strong',panel).forEach((el,i)=>addIcon(el,i?'star':'sync',17));
    if(!batch)return;
    const toggles=all('input[form="connect-selected"]',panel);
    const chosen=node('div','batch-selection');
    const allToggle=action(null,'','取消全选','batch-select');
    const selection=node('span');
    selection.setAttribute('role','status');
    chosen.append(selection,allToggle);
    one('div',batch).append(chosen);
    const submit=one('button[type=submit]',batch);
    function count() {
      const names=toggles.filter(t=>t.checked).map(t=>one('strong',t.closest('label')).textContent);
      const full=names.length===toggles.length;
      allToggle.textContent=full?'取消全选':'全部勾选';
      allToggle.setAttribute('aria-label',allToggle.textContent);
      selection.textContent=names.length?'已选 '+names.length+' 个 · '+names.join('、'):'未勾选客户端';
      submit.disabled=!names.length;
      const preview = one('[data-batch-editor]',batch);
      if(preview)preview.disabled=!names.length;
    }
    allToggle.onclick=()=>{
      const check=toggles.some(t=>!t.checked);
      for(const toggle of toggles)toggle.checked=check;
      count();
    };
    for(const toggle of toggles)toggle.addEventListener('change',count);
    window.addEventListener('pageshow',count);count();
  }
  const ops=one('.ops-flat');
  if(ops)clients(ops);
  const inbox=one('.import-review');
  if(inbox){
    addIcon(one('.import-workspace summary',inbox),'upload',18);
    addIcon(one('.import-queue h2',inbox),'folder',18);
    addIcon(one('.import-workspace>form.edit-form h2',inbox),'check',18);
    for(const a of all('.import-queue li a',inbox))a.append(glyph('arrow',15));
    const form=one('.import-workspace>form.edit-form',inbox);
    if(form)form.classList.add('confirm-import');
  }
})();
