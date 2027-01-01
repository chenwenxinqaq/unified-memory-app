import { t } from './i18n.js';

export function filters(panel, {ui, signal}) {
  const { one, all, node, glyph, addIcon } = window.__umemUi.controls;
  const { h, button } = ui;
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
  const sets=h('div', {class:'state-filters', role:'group', 'aria-label':t('status')});
  const keyword=node('label','small-search');
  const search=h('input', {type:'search', placeholder:t('find'), 'aria-label':t('byName')});
  keyword.append(glyph('search'),search);
  filters.append(sets,keyword);
  const msg=h('p','filter-empty',t('empty'));
  msg.setAttribute('role','status');
  (list.closest('.clients-uninstalled')||list).before(filters,msg);
  const states=[
    ['all',()=>true],
    ['managed',c=>c.dataset.state==='managed'],
    ['check',c=>['partial','drifted'].includes(c.dataset.state)],
    ['unmanaged',c=>!['managed','partial','drifted'].includes(c.dataset.state)],
    ['pending',c=>Number(c.dataset.pending)>0],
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
    const tag=button(t(label), 'state-choice', {type:'button', title:t(label),
      'aria-label':lang => t(label)(lang) + ' ' + total});
    tag.append(node('span','',String(total)));
    sets.append(tag);tags.push([tag,i]);
    tag.onkeydown=e=>{
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const at=tags.findIndex(([el])=>el===tag);
      const next={ArrowLeft:at-1,ArrowRight:at+1,Home:0,End:tags.length-1}[e.key];
      if(next==null)return;
      e.preventDefault();
      const [choice]=tags[(next+tags.length)%tags.length];
      choice.focus();
      choice.click();
    };
    tag.onclick=()=>{current=i;if(!i)search.value='';update();};
  });
  search.oninput=update;update();
  addIcon(one('.agents-global-actions button',panel),'tools',15);
  addIcon(one('.activation-head strong',panel),'bolt',17);
  all('.mode-card-top strong',panel).forEach((el,i)=>addIcon(el,i?'star':'sync',17));
  if(!batch)return;
  const toggles=all('input[form="connect-selected"]',panel);
  const chosen=node('div','batch-selection');
  const allToggle=button('', 'batch-select', {type:'button'});
  const selection=node('span');
  selection.setAttribute('role','status');
  chosen.append(selection,allToggle);
  one('div',batch).append(chosen);
  const submit=one('button[type=submit]',batch);
  function count() {
    const names=toggles.filter(t=>t.checked).map(t=>one('strong',t.closest('label')).textContent);
    const full=names.length===toggles.length;
    allToggle.textContent=ui.text(t(full?'none':'selectAll'));
    allToggle.setAttribute('aria-label',allToggle.textContent);
    selection.textContent=ui.text(names.length ? t('chosen',names.length,lang => names.join(lang === 'en' ? ', ' : '、')) : t('choose'));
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
  window.addEventListener('pageshow',count,{signal});
  document.addEventListener('umem:languagechange',count,{signal});
  count();
}
