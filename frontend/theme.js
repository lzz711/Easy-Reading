(() => {
  const colors={white:'#ffffff',warm:'#f8f7f3',green:'#f0f6ef',dark:'#171b19'};
  const accents=['green','blue','purple'];
  const root=document.documentElement;
  const meta=document.querySelector('meta[name="theme-color"]');
  const preferences=[
    {id:'theme-select',name:'skin',accept:value=>Object.hasOwn(colors,value),fallback:'white'},
    {id:'accent-select',name:'accent',accept:value=>accents.includes(value),fallback:'green'}
  ];
  const key=name=>'educator-'+name;
  const apply=({name,accept,fallback},value)=>{
    const selected=accept(value)?value:fallback;
    root.dataset[name]=selected;
    if(name==='skin')meta.content=colors[selected];
    return selected;
  };
  for(const preference of preferences){
    let saved;
    try {saved=localStorage.getItem(key(preference.name));} catch {}
    apply(preference,saved);
  }
  document.addEventListener('DOMContentLoaded',()=>{
    for(const preference of preferences){
      const select=document.getElementById(preference.id);
      select.value=root.dataset[preference.name];
      select.addEventListener('change',()=>{
        const selected=apply(preference,select.value);
        try {localStorage.setItem(key(preference.name),selected);} catch {}
      });
    }
    const menu=document.getElementById('appearance-menu');
    document.addEventListener('click',event=>{
      if(menu.open&&!menu.contains(event.target))menu.open=false;
    });
    menu.addEventListener('keydown',event=>{
      if(event.key==='Escape'&&menu.open){
        event.preventDefault();
        menu.open=false;
        menu.querySelector('summary').focus();
      }
    });
  });
})();
