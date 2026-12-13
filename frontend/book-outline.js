import {renderGenerationStatus,renderGenerationDuration} from './generation-status.js';

const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const chapterButton=chapter=>`<button type="button" class="book-outline-chapter" data-outline-chapter="${Number(chapter.id)}">${escape(chapter.short_title||chapter.title)} <span aria-hidden="true">→</span></button>`;

export function renderBookOutline({chapters,overview},{configured=true,pending=false,startedAt,error=''}={}) {
  const byId=new Map(chapters.map(chapter=>[chapter.id,chapter]));
  const ready=overview?.status==='ready';
  const mayGenerate=configured&&!ready&&overview?.status!=='unavailable'&&chapters.length>0;
  const progress=pending&&Number.isFinite(startedAt)?renderGenerationStatus('正在整理全书脉络…',startedAt):'';
  const notice=pending?(progress?'':'正在读取全书脉络…'):error||(!ready&&(overview?.message||(!configured?'配置模型后可整理全书脉络。':'根据目录和代表性章节材料整理。')));
  const catalog=`<details class="book-outline-catalog"${!ready&&chapters.length<=18?' open':''}>
    <summary>本书目录 <span>${chapters.length} 节</span></summary>
    <ol>${chapters.map(chapter=>`<li>${chapterButton(chapter)}</li>`).join('')}</ol>
  </details>`;
  const threads=ready?`<p class="book-outline-lead">${escape(overview.lead)}</p>
    <ol class="book-outline-threads">${overview.threads.map(thread=>`<li class="book-outline-thread">
      <div><h2>${escape(thread.title)}</h2><p>${escape(thread.body)}</p>
      <div class="book-outline-links">${thread.chapter_ids.map(id=>byId.get(id)).filter(Boolean).map(chapterButton).join('')}</div></div>
    </li>`).join('')}</ol>
    ${overview.origin==='model'?`<p class="book-outline-coverage">参考 ${Number(overview.catalog_chapters)} 个目录项和 ${Number(overview.sampled_chapters)} 个阅读单元的代表材料。</p>`:''}
    ${renderGenerationDuration(overview.generation_seconds)}`:'';
  const retry=overview?.status==='error'||Boolean(error);
  return `${progress}${threads}${notice?`<p class="book-outline-notice" role="status">${escape(notice)}</p>`:''}
    ${mayGenerate&&!pending?`<button type="button" class="primary-button" data-outline-generate="${retry}">${retry?'重试整理':'生成全书脉络'}</button>`:''}${catalog}`;
}

export function renderBookGuide({chapters,overview},{configured,pending,startedAt,error}){
  if(pending)return Number.isFinite(startedAt)?renderGenerationStatus('正在写全书导读…',startedAt):'<p role="status" class="book-outline-notice">正在读取全书导读…</p>';
  if(overview.status!=='ready'){
    const retry=Boolean(error)||overview.status==='error';
    const message=error||overview.message||(configured?'用几分钟了解这本书讲什么、值得从哪一章读起。':'配置模型后可生成全书导读。');
    return `<p class="book-outline-notice" role="status">${escape(message)}</p>
      ${configured&&overview.status!=='unavailable'?`<button type="button" class="primary-button" data-outline-generate="${retry}">${retry?'重试生成':'生成全书导读'}</button>`:''}`;
  }
  const byId=new Map(chapters.map(chapter=>[chapter.id,chapter]));
  const start=byId.get(overview.start_chapter_id);
  const length=[overview.hook,overview.closing,...overview.sections.map(section=>section.body)].join('').replace(/\s/g,'').length;
  const minutes=Math.max(1,Math.round(length/300));
  return `<article class="book-guide">
    <p class="book-guide-reading-time">约 ${minutes} 分钟阅读</p>
    <p class="book-outline-lead">${escape(overview.hook)}</p>
    ${overview.sections.map(section=>`<section>
      <h2>${escape(section.title)}</h2>
      ${section.body.split(/\n\s*\n/).map(paragraph=>`<p>${escape(paragraph)}</p>`).join('')}
      <div class="book-outline-links" aria-label="相关章节">${section.chapter_ids.map(id=>byId.get(id)).filter(Boolean).map(chapterButton).join('')}</div>
    </section>`).join('')}
    <section><h2>从哪一章读起</h2><p>${escape(overview.closing)}</p>${start?chapterButton(start):''}</section>
    ${overview.origin==='model'?`<p class="book-outline-coverage">根据 ${Number(overview.sampled_chapters)} 个阅读单元的代表材料整理。</p>`:''}
    ${renderGenerationDuration(overview.generation_seconds)}
  </article>`;
}

export function installBookOutline({root,api,isActive,isConfigured,openChapter,back}) {
  const content=root.querySelector('#book-outline-content');
  let view;
  function draw(active,pending=false,error='') {
    const catalog=content.querySelector('.book-outline-catalog');
    const catalogOpen=catalog?.open;
    const render=active.mode==='guide'?renderBookGuide:renderBookOutline;
    content.innerHTML=render(active.data,{configured:isConfigured(),pending,startedAt:active.startedAt,error});
    const nextCatalog=content.querySelector('.book-outline-catalog');
    if(catalogOpen!==undefined&&nextCatalog)nextCatalog.open=catalogOpen;
  }
  async function load(active,payload) {
    const path=`/api/books/${encodeURIComponent(active.id)}/${active.mode}`;
    const current=()=>view===active&&isActive(active.id);
    active.loading=true;
    active.startedAt=payload===undefined?undefined:Date.now();
    draw(active,true);
    try {
      let data=await api(path,payload);
      if(current()&&data.overview.status==='generating'&&active.startedAt===undefined){
        active.startedAt=data.overview.started_at_ms??Date.now();
        draw(active,true);
      }
      while(current()&&data.overview.status==='generating'){
        await new Promise(resolve=>setTimeout(resolve,1500));
        if(!current())return;
        data=await api(path);
      }
      if(!current())return;
      active.data=data;
      draw(active);
    } catch(error) {
      if(current())draw(active,false,error.message);
    } finally { active.loading=false; }
  }
  root.querySelector('#book-outline-back').addEventListener('click',back);
  const buttons=[...root.querySelectorAll('[data-book-material]')];
  function showMode(book,chapters,mode){
    view={id:book.id,mode,data:{book,chapters,overview:{status:'empty'}}};
    const title=mode==='guide'?'几分钟读懂':'全书脉络';
    root.querySelector('#book-outline-title').textContent=title;
    for(const button of buttons)button.setAttribute('aria-pressed',String(button.dataset.bookMaterial===mode));
    root.scrollTop=0;
    document.title=`${title} · ${book.title} · Easy-Reading`;
    content.replaceChildren();
    load(view);
  }
  for(const button of buttons)button.addEventListener('click',()=>{
    if(view&&button.dataset.bookMaterial!==view.mode)showMode(view.data.book,view.data.chapters,button.dataset.bookMaterial);
  });
  content.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if(!button||!view||!isActive(view.id))return;
    if(button.dataset.outlineChapter)openChapter(view.id,Number(button.dataset.outlineChapter));
    else if(button.hasAttribute('data-outline-generate')&&!view.loading){
      load(view,{retry:button.dataset.outlineGenerate==='true'});
    }
  });
  return {show(book,chapters,mode='outline'){
    root.querySelector('#book-outline-book').textContent=book.title;
    showMode(book,chapters,mode);
    root.querySelector('#book-outline-title').focus({preventScroll:true});
  }};
}
