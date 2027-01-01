// Quota chart rendering. Only local aggregates supplied by the quota page.
(() => {
  const one = (selector, from = document) => from.querySelector(selector);
  const make = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const svg = (tag, attributes, value) => {
    const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, val] of Object.entries(attributes)) n.setAttribute(key, val);
    if (value != null) n.textContent = value;
    return n;
  };
  const compact = n => {
    for (const [scale, suffix] of [[1e9,'B'],[1e6,'M'],[1e3,'K']])
      if (n >= scale) return Number((n / scale).toFixed(2)) + suffix;
    return String(n);
  };
  const icon = d => {
    const i = svg('svg', {viewBox:'0 0 24 24', width:18, height:18, fill:'none', stroke:'currentColor',
      'stroke-width':1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':true});
    i.append(svg('path',{d}));
    return i;
  };
  const symbols = window.__umemUi.agentSymbols;
  for(const toggle of document.querySelectorAll('.quota-check-group input[name^=provider_]')){
    const name=toggle.name.slice(9);
    if(!symbols[name])continue;
    const mark=make('span','provider-icon');
    mark.dataset.id=name;mark.append(icon(symbols[name]));
    toggle.after(mark);
  }
  const main = one('#quotas-root[data-enabled="1"]');
  if (!main) return;
  const refresh = one('#quota-refresh-all');
  const glyphs = ['M13 2 4 14h7l-1 8 10-12h-8Z','M5 19v-7m7 7V4m7 15V8',
    'M20 10a8 8 0 1 1-4.3-5.1M21 4l-9 9-3-3','M3 17a10 10 0 1 1 18 0M12 14l5-5M9 18h6'];
  function decorate() {
    for (const row of main.querySelectorAll('[data-quota-row]')) {
      const name = one('.qr-name',row);
      if (!name || one('.provider-icon',name)) continue;
      const badge = make('span','provider-icon');
      badge.append(icon(symbols[row.dataset.quotaRow] || glyphs[1]));
      name.prepend(badge);
    }
    main.querySelectorAll('.quota-kpi').forEach((k,i) => {
      if (one('svg', k)) return;
      one('span', k).prepend(icon(glyphs[i]));
      if (k.hasAttribute('data-percent')) {
        const meter = svg('svg', {class:'kpi-meter',viewBox:'0 0 48 48','aria-hidden':true,fill:'none','stroke-width':4});
        const circle = {cx:24,cy:24,r:21,pathLength:100};
        const percent = Math.max(0, Math.min(100, Number(k.dataset.percent)));
        meter.append(svg('circle', circle));
        if (percent) meter.append(svg('circle', {...circle, 'stroke-dasharray':percent+' 100'}));
        k.append(meter);
      }
      const note = one('small', k);
      note.title = note.textContent;
      if (i === 3) note.textContent = note.title.replace('Antigravity · ', 'AGY · ').replace('Gemini Models', 'Gemini');
    });
    main.querySelectorAll('.quota-seg-btn').forEach(b => b.setAttribute('aria-pressed',b.classList.contains('is-active')));
  }
  const settings = one('#quota-settings-details');
  one('summary', settings).prepend(icon('M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0'));
  document.addEventListener('pointerdown', e => { if (!settings.contains(e.target)) settings.open = false; });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && settings.open) { settings.open = false; one('summary',settings).focus(); }
  });
  const syncIcon = () => {
    if (one('svg', refresh)) return;
    refresh.prepend(icon('M20 5v5h-5M4 19v-5h5M20 10A8 8 0 0 0 5 8m-1 6a8 8 0 0 0 15 2'));
  };
  syncIcon();
  new MutationObserver(syncIcon).observe(refresh,{childList:true});
  settings.addEventListener('focusout', e=>{
    if(e.relatedTarget&&!settings.contains(e.relatedTarget))settings.open=false;
  });
  const close=make('button','icon-btn close-settings');
  close.type='button';close.setAttribute('aria-label','收起用量设置');
  close.append(icon('M6 6l12 12M18 6 6 18'));
  close.onclick=()=>{settings.open=false;one('summary',settings).focus();};
  one('h2',settings).append(close);
  let selected = '', previous = '', observer, inspected, chartKind='line';
  try {if(localStorage.getItem('umem-quota-kind')==='bars')chartKind='bars';}catch{}
  const shortName = id => ({codex:'Codex',antigravity:'Antigravity',claude:'Claude Code',deepseek:'DeepSeek'})[id] || id;
  window.drawQuotaCharts = (wrap, state) => {
    decorate();
    const rows = state.period_trend || state.daily_trend || [];
    const monthly = Array.isArray(state.period_trend) && !state.config.lookback_days;
    const agents = state.providers.filter(a => a.enabled).map(a => ({id:a.provider, count:a.period.total_tokens || 0}));
    const days = state.config.lookback_days;
    const key = JSON.stringify([rows,agents,days]);
    if (previous) one('#quota-summary').classList.add('has-loaded');
    if (key === previous) {
      one('[data-quota-row="' + selected + '"]')?.classList.add('is-linked');
      return;
    }
    previous = key;
    const graphFocused = document.activeElement === one('.plot-graph');
    const modeFocus = document.activeElement?.dataset.chartKind;
    const oldFocus = wrap.contains(document.activeElement) ? document.activeElement.dataset.series : null;
    if (!agents.some(a => a.id === selected)) selected = '';
    observer?.disconnect();
    const sum = agents.reduce((t,a) => t + a.count,0);
    const trend = make('section','plot-panel');
    const header = make('div','plot-header');
    const subtitle = make('span','plot-stat');
    const clear = make('button','plot-clear','显示全部');
    clear.type='button';
    clear.onclick = () => { select(''); graph.focus(); };
    const modes=make('div','layout-switch plot-choice');
    modes.setAttribute('role','group');
    modes.setAttribute('aria-label','趋势图类型');
    const switcher=(kind,name,path)=>{
      const button=make('button','icon-btn');
      button.type='button';button.title=name;
      button.dataset.chartKind=kind;
      button.setAttribute('aria-label',name);
      button.append(icon(path));
      button.onclick=()=>{
        if(chartKind===kind)return;
        chartKind=kind;
        window.saveUmemAppearance?.('umem-quota-kind', kind);
        plot();
      };
      modes.append(button);return button;
    };
    const line=switcher('line','折线趋势','M3 18l6-7 4 3 8-10M3 21h18');
    const stacked=switcher('bars','分客户端堆叠柱形图','M4 20h3V8H4zM11 20h3V4h-3zM18 20h3V11h-3zM4 13h3m4-3h3m4 5h3');
    const heading=monthly?'月度趋势':'近 ' + rows.length + ' 天趋势';
    header.append(make('h2','',heading),subtitle,clear,modes);
    const graph = make('div','plot-graph');
    const share = make('section','share-panel');
    const shareTitle = make('div','plot-header');
    shareTitle.append(make('h2','','用量占比'),make('span','plot-stat',days ? '近 '+days+' 天' : '全部时间'));
    const shareBody = make('div','share-body');
    const wheel = make('div','share-wheel');
    const ring = svg('svg',{viewBox:'0 0 140 140','aria-hidden':true});
    const radius=56;
    const circle = {cx:70,cy:70,r:radius,fill:'none','stroke-width':17,pathLength:100};
    ring.append(svg('circle',{...circle,class:'share-base'}));
    const info = make('div','wheel-label'), amount=make('strong'), unit=make('span');
    info.append(amount,unit);wheel.append(ring,info);
    const legend = make('div','share-legend');
    const items=[];
    let start=0;
    for (const a of agents) {
      const part = sum ? a.count*100/sum : 0;
      const arc = svg('circle',{...circle,class:'share-arc','data-id':a.id,transform:'rotate(-90 70 70)',
        'stroke-dasharray':part+' '+(100-part),'stroke-dashoffset':-start});
      if (part > 0) ring.append(arc);
      start += part;
      const btn = make('button','share-agent');
      btn.type='button';
      btn.dataset.series=a.id;
      btn.title=shortName(a.id)+' · '+a.count.toLocaleString()+' Token';
      btn.setAttribute('aria-description',a.count.toLocaleString()+' Token，点按筛选趋势图');
      btn.append(make('i'),make('span','',shortName(a.id)),make('b','',!sum?'—':part>0 && part<0.1?'<0.1%':part.toFixed(1)+'%'));
      btn.onclick=arc.onclick=() => select(a.id===selected?'':a.id);
      const highlight = () => { amount.textContent=compact(a.count);unit.textContent=shortName(a.id);arc.classList.add('hovering'); };
      const reset = () => { arc.classList.remove('hovering');center(); };
      for (const el of [btn,arc]) {
        el.addEventListener('pointerenter',highlight);
        el.addEventListener('pointerleave',reset);
      }
      legend.append(btn);
      items.push({a,arc,btn});
    }
    if (!items.length) legend.append(make('span','plot-stat','未启用客户端'));
    shareBody.append(wheel,legend);share.append(shareTitle,shareBody);
    trend.append(header,graph);wrap.replaceChildren(trend,share);
    function center() {
      const picked = agents.find(a=>a.id===selected);
      amount.textContent = compact(picked ? picked.count : sum);
      unit.textContent = picked ? shortName(picked.id) : 'Token';
    }
    function select(id) {
      selected=id;center();
      clear.hidden=!id;
      for (const {a,arc,btn} of items) {
        arc.classList.toggle('faded',!!id && id!==a.id);
        btn.setAttribute('aria-pressed',id===a.id);
      }
      main.querySelectorAll('[data-quota-row]').forEach(row=>row.classList.toggle('is-linked',row.dataset.quotaRow===id));
      plot();
    }
    // The graph is one focusable control; a keyboard user can inspect every bucket
    // without tabbing through 30 bars. The same breakdown is available on touch.
    let active = Math.max(0,rows.findIndex(r=>r.iso_date===inspected));
    if(!inspected || !rows.some(r=>r.iso_date===inspected))active=Math.max(0,rows.length-1);
    function plot(resizing = false) {
      const values=rows.map(r=>Number(selected?r.by_provider?.[selected]||0:r.total_tokens));
      const total=values.reduce((sum,v)=>sum+v,0);
      const label=(selected?shortName(selected):'合计')+' · '+compact(total);
      subtitle.textContent=label;
      graph.dataset.id=selected;
      const bars=chartKind==='bars';
      line.setAttribute('aria-pressed',String(!bars));
      stacked.setAttribute('aria-pressed',String(bars));
      if(!rows.length) {
        graph.replaceChildren(make('p','graph-empty','暂无用量记录'));
        return;
      }
      const W=Math.max(210,graph.clientWidth),H=graph.clientHeight||172;
      const board=svg('svg',{viewBox:'0 0 '+W+' '+H,'aria-hidden':true});
      if(resizing)board.classList.add('resized');
      const max=Math.max(1,...values);
      const tick=Math.pow(10,Math.floor(Math.log10(max/4)))/2;
      const step=Math.max(1,Math.ceil(max/4/tick)*tick);
      const top=step*4;
      const axisX=compact(top).length>5?51:41;
      const end=W-(monthly?27:20), bottom=H-26;
      const pad=bars?Math.max(2,(end-axisX)/(2*rows.length)):0;
      const gap=(end-axisX-pad*2)/Math.max(1,rows.length-1);
      const X=i=>rows.length===1?(axisX+end)/2:axisX+pad+i*gap;
      const Y=v=>bottom-(H-38)*v/top;
      for(let i=0;i<=4;i++){
        const v=step*i,y=Y(v);
        board.append(svg('line',{class:'axis-grid',x1:axisX,x2:end,y1:y,y2:y}),
          svg('text',{class:'axis-label',x:0,y:y+4},compact(v)));
      }
      // Keep every day on the weekly axis. At phone widths the endpoints
      // supply the month, leaving room for each intervening day number.
      const week=!monthly && rows.length===7;
      const labels=week?7:Math.max(2, Math.min(rows.length,Math.floor((end-axisX)/(monthly?61:48))+1));
      // End points always get their own ticks, independent of viewport and bucket count.
      const ticks=new Set(Array.from({length:labels},(_,n)=>Math.round(n*(rows.length-1)/(labels-1))));
      for(const index of ticks) {
        const date=rows[index].date;
        const d=week && gap<36 && index>0 && index<rows.length-1 ? date.slice(-2) : date.replace('-','/');
        board.append(svg('text',{class:'axis-label','text-anchor':'middle',x:X(index),y:H-4},d));
      }
      const dots=[],stacks=[];
      if(bars){
        const width=Math.max(.5,Math.min(32,(end-axisX)/rows.length*.61));
        for (const [i,row] of rows.entries()){
          const group=svg('g',{class:'plot-stack'});
          let base=0;
          for(const a of agents){
            if(selected && a.id!==selected)continue;
            const v=Number(row.by_provider?.[a.id]||0);
            if(!v)continue;
            const y=Y(base+v),height=Math.max(0,Y(base)-y);
            group.append(svg('rect',{'data-id':a.id,x:X(i)-width/2,y,width,height,
              rx:Math.min(3,width/4,height/4),class:'plot-bar'}));
            base+=v;
          }
          board.append(group);stacks.push(group);
        }
      }else{
        const gradient=svg('linearGradient',{id:'inkWash',x1:0,x2:0,y1:0,y2:1});
        gradient.append(svg('stop',{offset:0,'stop-color':'currentColor','stop-opacity':.28}),
          svg('stop',{offset:1,'stop-color':'currentColor','stop-opacity':.018}));
        const defs=svg('defs',{});defs.append(gradient);board.append(defs);
        let path='M'+X(0)+' '+Y(values[0]);
        values.forEach((v,i)=>{
          if(!i)return;
          const mid=(X(i)+X(i-1))/2;
          path+=' C'+mid+' '+Y(values[i-1])+' '+mid+' '+Y(v)+' '+X(i)+' '+Y(v);
        });
        board.append(svg('path',{d:path+' V'+Y(0)+' H'+X(0)+' Z',fill:'url(#inkWash)',class:'plot-wash'}),
          svg('path',{d:path,fill:'none',stroke:'currentColor','stroke-width':2.8,pathLength:1,class:'plot-line'}));
        for(const [i,v] of values.entries()){
          const dot=svg('circle',{cx:X(i),cy:Y(v),r:rows.length>12?0:3.5,class:'plot-dot'});
          board.append(dot);dots.push(dot);
        }
      }
      const guide=svg('line',{class:'plot-guide',y1:8,y2:bottom,visibility:'hidden'});
      board.append(guide);
      const hint=make('div','chart-tip');
      hint.setAttribute('aria-hidden','true');
      graph.replaceChildren(board,hint);
      function point(index) {
        const i=Math.max(0,Math.min(index,values.length-1));
        if(!hint.hidden&&hint.dataset.index===String(i))return;
        hint.hidden=false;
        hint.dataset.index=String(i);
        active=i;
        const row=rows[i];
        inspected=row.iso_date;
        const date=row.iso_date||row.date;
        const exact=values[i].toLocaleString()+' Token';
        const detail=[date,exact];
        const heading=make('div','tip-total');
        heading.append(make('span','',date),make('strong','',exact));
        hint.replaceChildren(heading);
        for(const a of agents){
          if(selected && a.id!==selected)continue;
          const amount=Number(row.by_provider?.[a.id]||0).toLocaleString();
          const entry=make('div','tip-series');
          entry.dataset.id=a.id;
          entry.append(make('i'),make('span','',shortName(a.id)),make('b','',amount));
          hint.append(entry);detail.push(shortName(a.id)+' '+amount);
        }
        hint.classList.toggle('on-left',i>=values.length/2);
        graph.setAttribute('aria-valuenow',String(i));
        graph.setAttribute('aria-valuetext',detail.join(' · '));
        guide.setAttribute('visibility','visible');
        for(const attr of ['x1','x2'])guide.setAttribute(attr,X(i));
        dots.forEach((d,j)=>d.setAttribute('r',i===j?5.8:rows.length>12?0:3.5));
        stacks.forEach((g,j)=>g.classList.toggle('muted',i!==j));
      }
      const dismiss=()=>{
        guide.setAttribute('visibility','hidden');hint.hidden=true;
        dots.forEach(d=>d.setAttribute('r',rows.length>12?0:3.5));
        stacks.forEach(g=>g.classList.remove('muted'));
      };
      graph.tabIndex=0;
      graph.setAttribute('role','slider');
      graph.setAttribute('aria-label',(selected?shortName(selected):'全部客户端')+(monthly?' 每月用量':' 每日用量'));
      graph.setAttribute('aria-valuemin',0);
      graph.setAttribute('aria-valuemax',values.length-1);
      graph.onpointermove=e=>point(gap>0?Math.round((e.clientX-graph.getBoundingClientRect().left-X(0))/gap):0);
      graph.onpointerdown=graph.onpointermove;
      graph.onfocus=()=>point(active);
      graph.onkeydown=e=>{
        if(e.key==='Escape'){dismiss();return;}
        const dest={ArrowLeft:active-1,ArrowRight:active+1,ArrowDown:active-1,ArrowUp:active+1,Home:0,End:values.length-1}[e.key];
        if(dest!=null){e.preventDefault();point(dest);}
      };
      graph.onblur=dismiss;
      graph.onpointerleave=e=>{if(e.pointerType!=='touch')dismiss();};
      point(active);
      if(document.activeElement!==graph)dismiss();
    }
    select(selected);
    let width=graph.clientWidth;
    observer=new ResizeObserver(()=>{
      if (width!==graph.clientWidth) { width=graph.clientWidth;plot(true); }
    });
    observer.observe(graph);
    if(graphFocused)graph.focus({preventScroll:true});
    if(modeFocus)(modeFocus==='bars'?stacked:line).focus({preventScroll:true});
    if(oldFocus) items.find(i=>i.a.id===oldFocus)?.btn.focus({preventScroll:true});
  };
})();
