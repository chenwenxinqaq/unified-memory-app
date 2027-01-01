// The chart's selection, keyboard cursor and resize observer belong to this mount.
import { node as make, icon, svg, choiceGroup } from './controls.js';
import { exact, tokens } from './format.js';

export function createCharts(main, wrap) {
  const one = selector => main.querySelector(selector);
  const compact = n => {
    for (const [scale, suffix] of [[1e9,'B'],[1e6,'M'],[1e3,'K']])
      if (n >= scale) return Number((n / scale).toFixed(2)) + suffix;
    return String(n);
  };
  let selected = '', previous = '', observer, inspected, chartKind='line';
  try {if(localStorage.getItem('umem-quota-kind')==='bars')chartKind='bars';}catch{}
  const shortName = id => ({codex:'Codex',antigravity:'Antigravity',claude:'Claude Code',deepseek:'DeepSeek'})[id] || id;
  function linkRows() {
    for (const row of main.querySelectorAll('[data-quota-row]')) {
      row.classList.toggle('is-linked', row.dataset.quotaRow === selected);
    }
  }
  function draw(state, fmt) {
    const { t } = fmt;
    const rows = state.period_trend || state.daily_trend || [];
    const monthly = Array.isArray(state.period_trend) && !state.config.lookback_days;
    const agents = state.providers.filter(a => a.enabled).map(a => ({id:a.provider, count:a.period.total_tokens || 0}));
    const days = state.config.lookback_days;
    const key = JSON.stringify([rows, agents, days, fmt.language]);
    if (previous) one('#quota-summary').classList.add('has-loaded');
    if (key === previous) {
      linkRows();
      return;
    }
    previous = key;
    const clearFocused = document.activeElement === one('.plot-clear');
    const graphFocused = document.activeElement === one('.plot-graph');
    const modeFocus = document.activeElement?.dataset.chartKind;
    const oldFocus = wrap.contains(document.activeElement) ? document.activeElement.dataset.series : null;
    if (!agents.some(a => a.id === selected)) selected = '';
    observer?.disconnect();
    const sum = agents.reduce((t,a) => t + a.count,0);
    const trend = make('section','plot-panel');
    const header = make('div','plot-header');
    const subtitle = make('span','plot-stat');
    const clear = make('button','plot-clear',t('showAll'));
    clear.type='button';
    clear.onclick = () => { select(''); graph.focus(); };
    const modes=make('div','layout-switch plot-choice');
    choiceGroup(modes);
    modes.setAttribute('aria-label',t('chartType'));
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
    const line=switcher('line',t('line'),'M3 18l6-7 4 3 8-10M3 21h18');
    const stacked=switcher('bars',t('bars'),'M4 20h3V8H4zM11 20h3V4h-3zM18 20h3V11h-3zM4 13h3m4-3h3m4 5h3');
    const heading=monthly?t('monthly'):t('trendDays', rows.length);
    header.append(make('h2','',heading),subtitle,clear,modes);
    const graph = make('div','plot-graph');
    const share = make('section','share-panel');
    const shareTitle = make('div','plot-header');
    shareTitle.append(make('h2','',t('share')),make('span','plot-stat',days ? fmt.range(days) : t('allTime')));
    const shareBody = make('div','share-body');
    const wheel = make('div','share-wheel');
    const ring = svg('svg',{viewBox:'0 0 140 140','aria-hidden':true});
    const radius=56;
    const circle = {cx:70,cy:70,r:radius,fill:'none','stroke-width':17,pathLength:100};
    ring.append(svg('circle',{...circle,class:'share-base'}));
    const info = make('div','wheel-label'), amount=make('strong'), unit=make('span');
    info.append(amount,unit);wheel.append(ring,info);
    const legend = make('div','share-legend');
    choiceGroup(legend);
    legend.setAttribute('aria-label', t('share'));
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
      btn.title=shortName(a.id)+' · '+t('tokenCount', exact(a.count));
      btn.setAttribute('aria-description',t('filter', exact(a.count)));
      btn.append(make('i'),make('span','',shortName(a.id)),make('b','',!sum?'—':part>0 && part<0.1?'<0.1%':part.toFixed(1)+'%'));
      btn.onclick=arc.onclick=() => select(a.id===selected?'':a.id);
      const highlight = () => { amount.textContent=tokens(a.count);unit.textContent=shortName(a.id);arc.classList.add('hovering'); };
      const reset = () => { arc.classList.remove('hovering');center(); };
      for (const el of [btn,arc]) {
        el.addEventListener('pointerenter',highlight);
        el.addEventListener('pointerleave',reset);
      }
      legend.append(btn);
      items.push({a,arc,btn});
    }
    if (!items.length) legend.append(make('span','plot-stat',t('noClients')));
    shareBody.append(wheel,legend);share.append(shareTitle,shareBody);
    trend.append(header,graph);wrap.replaceChildren(trend,share);
    function center() {
      const picked = agents.find(a=>a.id===selected);
      amount.textContent = tokens(picked ? picked.count : sum);
      unit.textContent = picked ? shortName(picked.id) : t('tokenUnit');
    }
    function select(id) {
      selected=id;center();
      clear.hidden=!id;
      for (const {a,arc,btn} of items) {
        arc.classList.toggle('faded',!!id && id!==a.id);
        btn.setAttribute('aria-pressed',id===a.id);
      }
      linkRows();
      plot();
    }
    // The graph is one focusable control; a keyboard user can inspect every bucket
    // without tabbing through 30 bars. The same breakdown is available on touch.
    let active = Math.max(0,rows.findIndex(r=>r.iso_date===inspected));
    if(!inspected || !rows.some(r=>r.iso_date===inspected))active=Math.max(0,rows.length-1);
    function plot(resizing = false) {
      const values=rows.map(r=>Number(selected?r.by_provider?.[selected]||0:r.total_tokens));
      const total=values.reduce((sum,v)=>sum+v,0);
      const label=(selected?shortName(selected):t('total'))+' · '+tokens(total);
      subtitle.textContent=label;
      graph.dataset.id=selected;
      const bars=chartKind==='bars';
      line.setAttribute('aria-pressed',String(!bars));
      stacked.setAttribute('aria-pressed',String(bars));
      if(!rows.length) {
        graph.replaceChildren(make('p','graph-empty',t('noUsage')));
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
        const quantity=t('tokenCount', exact(values[i]));
        const detail=[date,quantity];
        const heading=make('div','tip-total');
        heading.append(make('span','',date),make('strong','',quantity));
        hint.replaceChildren(heading);
        for(const a of agents){
          if(selected && a.id!==selected)continue;
          const amount=exact(row.by_provider?.[a.id] ?? 0);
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
      graph.setAttribute('aria-label',t(monthly ? 'monthlyUsage' : 'dailyUsage', selected ? shortName(selected) : t('allClients')));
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
    if (clearFocused && !clear.hidden) clear.focus({preventScroll:true});
    if (graphFocused && rows.length) graph.focus({preventScroll:true});
    if(modeFocus)(modeFocus==='bars'?stacked:line).focus({preventScroll:true});
    if(oldFocus) items.find(i=>i.a.id===oldFocus)?.btn.focus({preventScroll:true});
  }
  return { draw, destroy: () => observer?.disconnect() };
}
