import { docked as wide } from './platform.js';
import { t } from './i18n.js';
// Workbench controls. The desktop bridge mirrors the enumerated display choices.
(() => {
  const {documentElement: html, body} = document;
  const rail = document.getElementById('wb-rail');
  const one = (s, node=document) => node.querySelector(s);
  const all = (s, node=document) => Array.from(node.querySelectorAll(s));
  const system = matchMedia('(prefers-color-scheme: dark)');
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const brand = 'umem-ui-';
  const read = (key) => {
    try {return localStorage.getItem(brand+key);} catch {return null;}
  };
  function write(key, value) {
    window.saveUmemAppearance?.(brand+key, value);
  }
  let theme = window.umemTheme(read('theme'));
  let tone = read('tone') || 'auto';
  let density = read('density') === 'dense' ? 'dense' : 'regular';
  let reduce = read('reduce') === '1';
  let narrow = read('rail') === 'small';
  function render() {
    const dark = tone === 'dark' || (tone === 'auto' && system.matches);
    html.dataset.theme = theme;
    html.dataset.tone = dark ? 'dark' : 'light';
    html.dataset.density = density;
    html.dataset.calm = reduce || calm.matches ? 'yes' : 'no';
    html.dataset.rail = narrow ? 'small' : 'full';
    const toneSwitch = one('.theme-switch');
    if (!toneSwitch) return;
    toneSwitch.title = t(dark ? 'lightMode' : 'darkMode')(html.lang);
    toneSwitch.setAttribute('aria-label', toneSwitch.title);
    for (const b of all('[data-theme-choice]')) b.setAttribute('aria-pressed', String(b.dataset.themeChoice === theme));
    for (const b of all('[data-tone-choice]')) b.setAttribute('aria-pressed', String(b.dataset.toneChoice === tone));
    for (const b of all('[data-density-choice]')) b.setAttribute('aria-pressed', String(b.dataset.densityChoice === density));
    const motion = one('input[name="reduce-animation"]');
    if (motion) {motion.checked=reduce || calm.matches;motion.disabled=calm.matches;}
    const toggle = one('.nav-trigger');
    toggle.setAttribute('aria-expanded', String(wide.matches ? !narrow : body.classList.contains('wb-open')));
    toggle.title = t(wide.matches && !narrow ? 'hideRail' : 'openRail')(html.lang);
    toggle.setAttribute('aria-label',toggle.title);
  }
  render();
  if (!rail) return;
  requestAnimationFrame(()=>requestAnimationFrame(()=>html.classList.add('ui-live')));
  const dialog = one('#display-dialog');
  document.addEventListener('umem:languagechange', () => {
    render();
    // Let the active document finish applying its own localized defaults.
    queueMicrotask(() => {
      if (body.classList.contains('reader-wide')) focusReader(true);
    });
  });
  one('.view-options').addEventListener('click', () => dialog.showModal());
  dialog.addEventListener('click', e => {
    if (e.target===dialog) {
      const rect=dialog.getBoundingClientRect();
      if (e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom) dialog.close();
    }
    const button=e.target.closest('button');
    if (button?.dataset.themeChoice) {
      theme=window.umemTheme(button.dataset.themeChoice);write('theme',theme);render();
    }
    if (button?.dataset.toneChoice) {
      tone=button.dataset.toneChoice;write('tone',tone);render();
    }
    if (button?.dataset.densityChoice) {
      density=button.dataset.densityChoice;write('density',density);render();
    }
  });
  one('input[name="reduce-animation"]').onchange = e => {
    reduce=e.target.checked;write('reduce', reduce?'1':'0');render();
  };
  one('.theme-switch').onclick=()=>{
    tone = html.dataset.tone==='dark'?'light':'dark';
    write('tone',tone);render();
  };
  system.addEventListener('change',render);
  calm.addEventListener('change',render);
  window.addEventListener('storage', e=>{
    if (e.key !== null && !e.key.startsWith(brand)) return;
    theme=window.umemTheme(read('theme'));
    tone=read('tone')||'auto';
    density=read('density')||'regular';
    reduce=read('reduce')==='1';
    narrow=read('rail')==='small';
    render();
  });

  // The same navigation is a dockable sidebar on desktop and a modal sheet on small screens.
  const navToggle = one('.nav-trigger');
  const dockToggle = one('.portable-nav button');
  let opener=null;
  const backgrounds=new Set();
  function drawer(open, trigger) {
    body.classList.toggle('wb-open',open);
    dockToggle.setAttribute('aria-expanded',String(open));
    if (open) {
      opener=trigger;rail.setAttribute('role','dialog');rail.setAttribute('aria-modal','true');
      for (const node of body.children) {
        if (node===rail || node.inert || node.matches('.wb-scrim,dialog,script,noscript')) continue;
        backgrounds.add(node);node.inert=true;
      }
      rail.dispatchEvent(new Event('railshown'));
      one('.rail-close',rail).focus({preventScroll:true});
    } else {
      rail.removeAttribute('role');rail.removeAttribute('aria-modal');
      for(const el of backgrounds) el.inert=false;
      backgrounds.clear();
      for (const details of all('details[open]',rail)) details.open=false;
      opener?.focus({preventScroll:true});opener=null;
    }
    render();
  }
  navToggle.onclick=()=>{
    if (wide.matches) {
      narrow=!narrow;write('rail',narrow?'small':'full');render();
      rail.dispatchEvent(new Event('railshown'));
    } else drawer(true,navToggle);
  };
  dockToggle.onclick=()=>drawer(true,dockToggle);
  one('.rail-close').onclick=one('.wb-scrim').onclick=()=>drawer(false);
  wide.addEventListener('change',()=>{
    drawer(false);
    if (!wide.matches) focusReader(false);
  });
  window.addEventListener('pageshow',()=>{if(body.classList.contains('wb-open'))drawer(false);});
  rail.addEventListener('click',e=>{
    if(e.target.closest('#cli-update-check') && body.classList.contains('wb-open')) drawer(false);
  });
  document.addEventListener('keydown', e=>{
    if(e.defaultPrevented||e.isComposing||one('dialog[open]'))return;
    if (body.classList.contains('wb-open')) {
      if (e.key==='Escape' && !one('.library-pop[open]',rail)) {e.preventDefault();drawer(false);}
      if(e.key==='Tab'){
        const items=all('a[href],summary,button:not([disabled]),[tabindex="0"]',rail).filter(n=>n.getClientRects().length);
        const first=items[0],last=items.at(-1);
        if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
        else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
      }
      return;
    }
    if(e.key==='Escape' && body.classList.contains('reader-wide') && !one('details.library-pop[open],details.action-menu[open],details.reading-outline[open]')){
      focusReader(false);
    }
  });
  const railActive=one('.wb-rail-scroll a[aria-current]',rail);
  if (railActive) {
    // Compact mode changes both section headings and the footer height. Keep
    // the selected link inside the scrollable part without moving the page.
    const scroller=railActive.closest('.wb-rail-scroll');
    function revealCurrent() {
      // Labels briefly wrap mid-transition. Measure at the final width only.
      if (!scroller.clientHeight || rail.getAnimations().some(a=>a.transitionProperty==='width')) return;
      const bounds=scroller.getBoundingClientRect();
      const link=railActive.getBoundingClientRect();
      if (link.bottom>bounds.bottom) scroller.scrollTop+=Math.ceil(link.bottom-bounds.bottom);
      else if (link.top<bounds.top) scroller.scrollTop-=Math.ceil(bounds.top-link.top);
    }
    rail.addEventListener('railshown',revealCurrent);
    rail.addEventListener('transitionend',event=>{
      if (event.target===rail && event.propertyName==='width') revealCurrent();
    });
    const layout=new ResizeObserver(revealCurrent);
    layout.observe(scroller);
    for (const group of all('nav',scroller)) layout.observe(group);
  }
  // Keep an orientation cue when the page title scrolls under the sticky bar.
  const crumbs = one('.app-bar .trail');
  if (crumbs) {
    let heading;
    const marker = new IntersectionObserver(([entry]) => {
      if (entry.target !== heading) return;
      const above = entry.boundingClientRect.bottom < (entry.rootBounds?.top || 54);
      crumbs.classList.toggle('past-heading', above && !crumbs.contains(document.activeElement));
    }, { rootMargin: '-54px 0px 0px' });
    function trackHeading() {
      const next = body.classList.contains('wb-reading')
        ? one('.wb-reader #detail-title') : one('.detail-header h1, .wb-list-head h1');
      if (next === heading) return;
      heading = next;
      marker.disconnect();
      marker.takeRecords();
      crumbs.classList.remove('past-heading');
      if (heading) marker.observe(heading);
    }
    // List and reader replace their children independently. Back can switch panes without a render.
    const changes = new MutationObserver(trackHeading);
    const panes = all('.wb-list, .wb-reader');
    for (const root of panes.length ? panes : all('#page-root')) changes.observe(root, {childList:true});
    if (panes.length) changes.observe(body, {attributes:true, attributeFilter:['class']});
    trackHeading();
  }
  const reader=one('.wb-reader');
  function focusReader(enabled) {
    body.classList.toggle('reader-wide',enabled);
    const button=one('.reader-zoom');
    if(!button)return;
    button.setAttribute('aria-pressed', String(enabled));
    button.title=t(enabled ? 'unzoom' : 'zoom')(html.lang);
    button.setAttribute('aria-label',button.title);
    one('path',button).setAttribute('d',enabled?'M4 9h5V4m6 0v5h5m-5 11v-5h5M4 15h5v5':'M9 4H4v5m11-5h5v5m0 6v5h-5M4 15v5h5');
  }
  if (reader) {
    reader.addEventListener('click', e=>{
      if(e.target.closest('.reader-zoom'))focusReader(!body.classList.contains('reader-wide'));
    });
    let frame;
    const update=()=>{
      if(frame)return;
      frame=requestAnimationFrame(()=>{
        frame=0;
        const progress=one('.reading-progress progress',reader);
        if(!progress)return;
        const range=reader.scrollHeight-reader.clientHeight;
        progress.value=range>0 ? Math.min(100,100*reader.scrollTop/range) : 0;
      });
    };
    reader.addEventListener('scroll',update,{passive:true});
    const size=new ResizeObserver(update);
    function reading() {
      size.disconnect();
      const doc=one('.wb-document',reader);
      if (!doc?.dataset.selected) focusReader(false);
      else if (body.classList.contains('reader-wide')) focusReader(true);
      if(doc)size.observe(doc);
      update();
    }
    new MutationObserver(reading).observe(reader,{childList:true});
    reading();
  }
})();
