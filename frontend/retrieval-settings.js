// Retrieval controls stay in a small dialog so reading retains its space.
export function installRetrievalSettings({api,getBookId,notify}) {
  const button=document.createElement('button');button.type='button';button.className='text-button';button.id='retrieval-settings-button';button.textContent='检索设置';
  document.querySelector('#chat-retrieval-settings').append(button);
  const dialog=document.createElement('dialog');dialog.className='note-dialog retrieval-dialog';dialog.id='retrieval-dialog';
  dialog.setAttribute('aria-labelledby','retrieval-title');
  dialog.innerHTML=`<div class="dialog-heading"><h2 id="retrieval-title">本书检索</h2><button type="button" class="text-button" id="retrieval-close">关闭</button></div><p>选择问书时寻找原文的方式。练习模式仍保留本章的多轮上下文。</p><label for="retrieval-mode">问书检索方式</label><select id="retrieval-mode"><option value="bm25">关键词检索</option><option value="hybrid">关键词 + 语义检索</option><option value="hybrid_rerank">关键词 + 语义检索 + 精排</option></select><p id="retrieval-status" role="status" aria-live="polite">正在读取索引状态…</p><progress id="retrieval-progress" aria-label="本书检索准备进度" value="0" max="1"></progress><p id="retrieval-detail"></p><p class="source-retrieval-note">增强检索需要将本书原文片段发送到本地配置的向量服务。已完成片段会缓存；未就绪或连接失败时回退到关键词检索。</p><div class="dialog-actions"><button type="button" class="secondary-button" id="retrieval-cancel" hidden>停止准备</button><button type="button" class="primary-button" id="retrieval-build">准备本书语义检索</button></div>`;
  document.body.append(dialog);
  const picker=dialog.querySelector('#retrieval-mode');let mode='hybrid',timer=null,bookId=null;
  try {const saved=localStorage.getItem('educator-retrieval-mode');if(['bm25','hybrid','hybrid_rerank'].includes(saved))mode=saved;}catch{}
  picker.value=mode;
  picker.addEventListener('change',()=>{mode=picker.value;try{localStorage.setItem('educator-retrieval-mode',mode);}catch{}});
  const status=dialog.querySelector('#retrieval-status'),detail=dialog.querySelector('#retrieval-detail'),progress=dialog.querySelector('#retrieval-progress'),build=dialog.querySelector('#retrieval-build'),cancel=dialog.querySelector('#retrieval-cancel');
  function render(data){
    const running=data.job?.status==='processing',ready=data.ready===data.total&&data.total>0;
    status.textContent=!data.configured?'尚未配置向量服务，关键词检索可用。':ready?'本书语义索引已就绪。':running?(data.job?.cancel_requested?'正在停止，在途请求完成后保留缓存。':'正在后台准备，阅读可继续。'):'本书语义索引尚未准备完成。';
    progress.max=Math.max(1,data.total);progress.value=data.ready;
    detail.textContent=`已准备 ${data.ready} / ${data.total} 个片段${data.job?.message?' · '+data.job.message:''}${data.job?.stats?.usage?.total_tokens?` · 本轮向量化 ${data.job.stats.usage.total_tokens} tokens`:''}`;
    build.disabled=!data.configured||running||ready;build.textContent=ready?'本书语义索引已完成':data.ready?'继续准备本书语义检索':'准备本书语义检索';cancel.hidden=!running;cancel.disabled=Boolean(data.job?.cancel_requested);
    if(running&&dialog.open)timer=setTimeout(refresh,2500);
  }
  async function refresh(){clearTimeout(timer);const target=bookId;try{const data=await api(`/api/books/${target}/retrieval`);if(target===bookId)render(data);}catch{status.textContent='暂时无法读取索引进度，请重新打开。';}}
  button.addEventListener('click',()=>{bookId=getBookId();dialog.showModal();refresh();});
  dialog.querySelector('#retrieval-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>clearTimeout(timer));
  build.addEventListener('click',async()=>{build.disabled=true;try{render(await api('/api/retrieval/build',{book_id:bookId}));}catch{notify('索引尚未开始，请检查本地向量配置。');refresh();}});
  cancel.addEventListener('click',async()=>{cancel.disabled=true;try{render(await api('/api/retrieval/cancel',{book_id:bookId}));}catch{notify('停止请求未完成，请重新查看进度。');refresh();}});
  return {get mode(){return mode;}};
}

export function retrievalSummary(result){
  const info=result?.retrieval;if(!info)return '';
  const names={bm25:'关键词检索',hybrid:'混合检索',hybrid_rerank:'混合检索 + 精排',bm25_rerank:'关键词 + 精排'};
  const description=info.context_fallback?'本章上下文补充':names[info.actual]||'原文检索';
  return ` · ${description}${info.warnings?.length?'（部分检索未就绪，已回退）':''}`;
}
