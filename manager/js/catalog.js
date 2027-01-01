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
})();
