(() => {
  const { one, glyph } = window.__umemUi.controls;

  const reader = one('.wb-reader');
  // Small local illustrations for onboarding, searches and completed queues.
  // All shapes are constants. No remote graphics, fonts or injected document text.
  function drawing(mark) {
    const ns='http://www.w3.org/2000/svg';
    function shape(type,attrs,parent) {
      const el=document.createElementNS(ns,type);
      for(const [key,val] of Object.entries(attrs))el.setAttribute(key,val);
      if(parent)parent.append(el);
      return el;
    }
    const pic=shape('svg',{viewBox:'0 0 200 126',class:'art',width:186,height:118,'aria-hidden':true});
    shape('ellipse',{cx:100,cy:109,rx:54,ry:10,class:'art-shadow'},pic);
    shape('path',{d:'M40 95C-20 67 72 35 156 38C234 42 136 91 82 95Q55 96 40 95Z',fill:'none',stroke:'currentColor','stroke-dasharray':'3 6',opacity:'.48'},pic);
    const stack=shape('g',{class:'art-stack'},pic);
    for(let i=2;i>=0;i--){
      const layer=shape('g',{transform:'translate(0 '+i*13+')'},stack);
      shape('path',{d:'M49 55L96 34Q100 32 104 34L151 55V62Q151 65 147 67L105 88Q100 91 95 88L53 67Q49 65 49 62Z',fill:['#9dace3','#7282bc','#364374'][i]},layer);
      shape('path',{d:'M52 52L96 31Q100 29 104 31L148 52Q155 56 148 60L104 81Q100 83 96 81L52 60Q45 56 52 52Z',fill:['#e8edfc','#bbc7ea','#869ada'][i],stroke:['#b6c2eb','#a0aede','#697bc2'][i]},layer);
    }
    const sheet=shape('g',{class:'art-sheet'},pic);
    shape('path',{d:'M77 22Q77 17 83 17H110L126 33V68L101 80L77 68Z',fill:'#fff',stroke:'#bdc7e9','stroke-width':1.6},sheet);
    shape('path',{d:'M110 17V30Q110 33 113 33H126',fill:'#e1e6fc',stroke:'#bdc7e9','stroke-width':1.5},sheet);
    shape('path',{d:'M87 31H99M87 41H114M87 51H109M87 61H98',fill:'none',stroke:'#94a4d5','stroke-width':3.5,'stroke-linecap':'round'},sheet);
    const badge=shape('g',{class:'art-seal'},pic);
    shape('circle',{cx:132,cy:70,r:20,fill:'#fff'},badge);
    shape('circle',{cx:132,cy:70,r:17.8,fill:mark==='check'?'#4354ad':'#404d90'},badge);
    const icon=glyph(mark,22);
    icon.setAttribute('x',121);icon.setAttribute('y',59);icon.setAttribute('stroke','#fff');
    badge.append(icon);
    shape('path',{d:'M42 25q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9M155 12q0 8 8 8-8 0-8 8 0-8-8-8 8 0 8-8',fill:'#8696c5',class:'art-star'},pic);
    shape('circle',{cx:165,cy:86,r:3,fill:'#9baee4'},pic);
    shape('circle',{cx:61,cy:20,r:2,fill:'#949eb7'},pic);
    return pic;
  }
  function decorateEmpty(area,mark) {
    if(!area||one('.art',area))return;
    area.classList.add('illustrated');
    area.prepend(drawing(mark));
  }
  function emptyLibrary(){
    const result=one('.library-empty');
    const hint=one('.wb-placeholder');
    if(!result)return;
    const icon=one('.wb-starters')?'plus':one('.memory-search input')?.value?'search':'check';
    decorateEmpty(hint,icon);
    decorateEmpty(result,icon);
  }
  if(reader){
    const emptyObserver=new MutationObserver(emptyLibrary);
    emptyObserver.observe(reader,{childList:true});
    emptyObserver.observe(one('.wb-list'),{childList:true});
    emptyLibrary();
  }
  decorateEmpty(one('.empty-state-card'),'check');
  decorateEmpty(one('.skills-collection>.empty'),'search');
  decorateEmpty(one('.activity-empty'),'pulse');
  decorateEmpty(one('.import-queue>.empty'),'folder');
  const screen=one('.app-bar')?.dataset.screen;
  if(screen==='upkeep' && !one('.review-card'))decorateEmpty(one('.l0-review-panel'),'check');
  if(screen==='l0_review' && !one('.review-card'))decorateEmpty(one('main .activity-usage'),'shield');
  if(screen==='quotas')decorateEmpty(one('.quota-intro-card>.ops-callout-head'),'pulse');
})();
