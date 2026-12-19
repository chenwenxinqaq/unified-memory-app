(() => {
  const { one, all, node, paths, addIcon, action } = window.__umemUi.controls;

  // Toolbar commands go through the native input pipeline. No autosave or local draft cache.
  function markdownTools(form) {
    const field=one('textarea[name=body]',form);
    const title = one('input#title', form);
    const heading = one('.detail-header #detail-title');
    // The editable title is already immediately below the page heading.
    if (title && heading && /^(编辑手记|编辑记忆) · /.test(heading.textContent))
      heading.textContent = heading.textContent.split(' · ')[0];
    const tools=node('div','md-tools');
    tools.setAttribute('role','group');
    tools.setAttribute('aria-label','Markdown 格式');
    const note=node('span','md-hint');
    note.setAttribute('role','status');
    const buttons=[
      ['小节标题','H₂','## ','','小节标题',true],
      ['加粗','B','**','**','加粗文字'],
      ['行内代码','code','`','`','代码'],
      ['无序列表','toc','- ','','列表项',true],
      ['引用','“','> ','','引用内容',true],
      ['代码块','{ }','```\n','\n```','代码',true],
      ['链接','link','[','](https://)','链接文字'],
    ];
    function insert([title,symbol,left,right,placeholder,line]) {
      if(field.hidden || field.disabled || field.readOnly)return;
      const start=field.selectionStart,end=field.selectionEnd;
      let text=field.value.slice(start,end)||window.__umemUi.translate(placeholder);
      const prefix=line&&start&&field.value[start-1]!=='\n'?'\n':'';
      const suffix=line&&end<field.value.length&&field.value[end]!=='\n'?'\n':'';
      if(line && !right && text.includes('\n'))text=text.split('\n').join('\n'+left);
      const block=prefix+left+text+right+suffix;
      if(field.maxLength!==-1 && field.value.length+block.length-(end-start)>field.maxLength){
        note.textContent='超出字数上限';return;
      }
      note.textContent='';
      field.focus({preventScroll:true});
      field.setSelectionRange(start,end);
      // Where possible keep the browser's undo group for a single toolbar click.
      if(!document.execCommand('insertText',false,block)){
        field.setRangeText(block,start,end,'end');
        field.dispatchEvent(new Event('input',{bubbles:true}));
      }
      const offset=start+prefix.length+left.length;
      field.setSelectionRange(offset,offset+text.length);
    }
    for(const spec of buttons) {
      const [title,symbol]=spec;
      const icon=paths[symbol]?symbol:null;
      const button=action(icon,title,icon?'':symbol,'md-button icon-btn');
      button.onclick=()=>insert(spec);
      button.onmousedown=e=>e.preventDefault();
      tools.append(button);
    }
    tools.append(note);
    field.before(tools);
    field.addEventListener('keydown',e=>{
      if(!e.isComposing && !e.shiftKey && !e.altKey && (e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='b'){
        e.preventDefault();insert(buttons[1]);
      }
    });
    addIcon(one('.editor-location',form),'folder',17);
    addIcon(one('#properties-title',form),'tools',18);
    addIcon(one('[data-editor-tab=write]',form),'edit',15);
    addIcon(one('[data-editor-tab=preview]',form),'book',15);
    addIcon(one('[data-editor-tab=split]',form),'split',15);
    const properties = one('.writing-properties', form);
    if (properties && one('[data-editor-tab=split]', form)) {
      const jump = action('tools', '跳到记忆属性', '记忆属性', '');
      jump.dataset.jumpProperties = '';
      jump.onclick = () => {
        properties.scrollIntoView({block:'center'});
        one('select, input:not([type=hidden]), summary',properties)?.focus({preventScroll:true});
      };
      one('.editor-actions',form).prepend(jump);
    }
    const hint=node('span','unsaved-status');
    hint.hidden=true;
    hint.textContent='未保存';
    one('.editor-location',form).append(hint);
    let timer;
    function dirty(){
      clearTimeout(timer);
      timer=setTimeout(()=>{hint.hidden=!window.__umemUi.hasDraft?.();},300);
    }
    form.addEventListener('input',dirty);
    form.addEventListener('change',dirty);
    dirty();
  }
  const editor=one('#memory-editor');
  if(editor)markdownTools(editor);
  if(one('[data-screen=index]')){
    const toc=one('.doc-toc'),article=one('article.prose,pre.markdown-raw');
    if(article){
      const section=node('section','rule-reader');
      section.setAttribute('aria-label','全库规则和索引');
      article.before(section);
      if(toc) {
        const jump=one('.toc-jump',toc);
        const query=matchMedia('(min-width:1110px)');
        function sizeMenu() {
          if((jump.getAttribute('aria-expanded')==='true')!==query.matches)jump.click();
        }
        sizeMenu();query.addEventListener('change',sizeMenu);
        section.append(toc);
        const heads=all('h2[id],h3[id]',article);
        const links=new Map(all('.doc-toc-link',toc).map(a=>[a.hash,a]));
        let frame=0,current;
        function position(){
          if(frame)return;
          frame=requestAnimationFrame(()=>{
            frame=0;
            const match=heads.filter(h=>h.getBoundingClientRect().top<=130).at(-1)||heads[0];
            const next=links.get('#'+match?.id);
            if(!next || current===next)return;
            current?.removeAttribute('aria-current');
            current=next;
            current.setAttribute('aria-current','location');
            const menu=one('.doc-toc-links',toc);
            if(query.matches && (current.offsetTop<menu.scrollTop||current.offsetTop+current.offsetHeight>menu.scrollTop+menu.clientHeight))
              menu.scrollTop=Math.max(0,current.offsetTop-38);
          });
        }
        window.addEventListener('scroll',position,{passive:true});position();
      }
      section.prepend(article);
    }
  }
})();
