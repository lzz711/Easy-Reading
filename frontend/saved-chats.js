// Server-owned transcripts; local storage is only a recovery journal for drafts.
async function sendWithProgress(path,payload,onStep,api){
  if(!globalThis.TextDecoderStream)return api(path,payload);
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/x-ndjson'},body:JSON.stringify(payload)});
  if(!response.ok||!response.headers.get('Content-Type')?.includes('application/x-ndjson')){
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||'操作未完成，请重试');
    return data;
  }
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer='';
  try{
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      buffer+=value;
      const lines=buffer.split('\n');
      buffer=lines.pop();
      for(const line of lines){
        if(!line)continue;
        const event=JSON.parse(line);
        if(event.type==='step')onStep?.(event.value);
        else if(event.type==='result')return event.value;
        else if(event.type==='error')throw new Error(event.value);
      }
    }
    throw new Error('进度连接中断，正在恢复本轮结果。');
  }finally{
    await reader.cancel().catch(()=>{});
    reader.releaseLock();
  }
}

export function installSavedChats({api,scope,restore,busy,notify,openChapter,chapterLabel=id=>`目录 ${String(id).padStart(2,'0')}`}){
  const $=selector=>document.querySelector(selector);
  let active=null,generation=0,timer,poll,queue=Promise.resolve(),loading=false,enabled=true,lastDeleted=null;
  const revisions=new Map();
  const activeKey=()=>`educator-chat-active:${scope().book_id}:${scope().chapter_id}`;
  const journalKey=id=>`educator-chat-draft:${id}`;
  const read=key=>{try{return JSON.parse(localStorage.getItem(key));}catch{return null;}};
  const write=(key,value)=>{try{if(value===null)localStorage.removeItem(key);else localStorage.setItem(key,JSON.stringify(value));}catch{}};
  const pending=()=>Boolean(active?.turns.some(turn=>turn.status==='pending'));
  function controls(message){
    $('#saved-chat-toolbar').hidden=!enabled;
    $('#saved-chat-title').textContent=active?.title||'新对话';
    $('#saved-chat-toggle').title=active?.title||'打开会话列表';
    $('#saved-chat-status').textContent=enabled?(message||(loading?'正在恢复会话…':pending()?'回复中 · 已保存问题':active&&read(journalKey(active.id))?'本页草稿等待同步':'')):'';
    $('#saved-chat-toggle').disabled=loading;
    $('#saved-chat-new').disabled=loading||pending();
    $('#saved-chat-list-new').disabled=loading||pending();
  }
  function journal(session=active){if(session)write(journalKey(session.id),{draft:session.draft,reference_chapter:session.reference_chapter,base_revision:session.edit_revision});}
  function change(patch){
    if(!active||!enabled)return;
    Object.assign(active,patch);journal();controls('正在保存…');clearTimeout(timer);
    timer=setTimeout(()=>flush().catch(error=>{controls('未同步 · 草稿保留在本页');notify(error.message);}),450);
  }
  function flush(){
    clearTimeout(timer);const session=active;if(!session)return queue;
    const task=async()=>{
      const saved=read(journalKey(session.id));if(!saved)return;
      const snapshot={draft:saved.draft,reference_chapter:saved.reference_chapter,edit_revision:saved.base_revision};
      const response=await api(`/api/conversations/${session.id}/settings`,snapshot);
      session.edit_revision=response.edit_revision;session.updated_at=response.updated_at;
      revisions.set(session.id,response.edit_revision);
      const current=active?.id===session.id?active:session;current.edit_revision=response.edit_revision;
      if(current.draft===snapshot.draft&&current.reference_chapter===snapshot.reference_chapter){write(journalKey(session.id),null);if(active===current)controls();}
      else journal(current);
    };
    const operation=queue.catch(()=>{}).then(task);queue=operation;return operation;
  }
  function schedulePoll(identity,token,delay=1800){
    poll=setTimeout(async()=>{
      try{const value=await api(`/api/conversations/${identity}`);if(token===generation&&active?.id===identity)adopt(value);}
      catch{if(token===generation&&active?.id===identity){controls('连接中断 · 问题已保存，正在自动重连');schedulePoll(identity,token,Math.min(delay*2,15000));}}
    },delay);
  }
  function adopt(session,recentRequest){
    const pendingTurn=active?.id===session.id&&active.turns.find(turn=>turn.status==='pending');
    const liveRequest=recentRequest||pendingTurn?.request_id;
    if(active?.id===session.id&&active.edit_revision>session.edit_revision){session.draft=active.draft;session.reference_chapter=active.reference_chapter;}
    session.edit_revision=Math.max(session.edit_revision,revisions.get(session.id)||0);revisions.set(session.id,session.edit_revision);
    const local=read(journalKey(session.id));
    if(local){if(local.draft===session.draft&&local.reference_chapter===session.reference_chapter)write(journalKey(session.id),null);else{session.draft=local.draft;session.reference_chapter=local.reference_chapter;}}
    active=session;write(activeKey(),session.id);controls(local?'已找回本页草稿':'');restore(session,liveRequest);busy(pending()||loading);clearTimeout(poll);
    if(local&&local.base_revision===session.edit_revision){clearTimeout(timer);timer=setTimeout(()=>flush().catch(error=>{controls('未同步 · 本页草稿已保留');notify(error.message);}),450);}
    if(pending()){
      const identity=session.id,token=generation;
      schedulePoll(identity,token);
    }
  }
  async function load(identity){
    const previous=generation;await flush();if(previous!==generation)return;const token=++generation;loading=true;controls();busy(true);
    try{
      const session=await api(`/api/conversations/${identity}`);if(token!==generation)return;
      if(session.book_id!==scope().book_id||session.chapter_id!==scope().chapter_id){$('#saved-chat-list-panel').hidden=true;$('#saved-chat-toggle').setAttribute('aria-expanded','false');await openChapter(session.book_id,session.chapter_id,session.id);return;}
      adopt(session);$('#saved-chat-list-panel').hidden=true;$('#saved-chat-toggle').setAttribute('aria-expanded','false');
    }finally{if(token===generation){loading=false;controls();busy(pending());}}
  }
  async function forChapter(preferred){
    const token=++generation;clearTimeout(poll);active=null;loading=true;controls();busy(true);const current=scope();
    $('#saved-chat-list-panel').hidden=true;$('#saved-chat-toggle').setAttribute('aria-expanded','false');
    try{
      const sessions=await api(`/api/conversations?book_id=${encodeURIComponent(current.book_id)}&chapter_id=${current.chapter_id}`);if(token!==generation)return;
      const chosen=preferred||read(activeKey());const identity=sessions.find(s=>s.id===chosen)?.id||sessions[0]?.id;
      const session=identity?await api(`/api/conversations/${identity}`):await api('/api/conversations',current);
      if(token===generation)adopt(session);
    }catch(error){if(token===generation){notify(error.message);controls('恢复失败 · 请重新打开本章');busy(false);}}
    finally{if(token===generation){loading=false;controls();busy(pending());}}
  }
  async function create(){
    if(loading||pending())return;const previous=generation,current=scope();await flush();if(previous!==generation)return;const token=++generation;loading=true;controls();busy(true);
    try{const session=await api('/api/conversations',current);if(token!==generation)return;adopt(session);$('#saved-chat-list-panel').hidden=true;$('#saved-chat-toggle').setAttribute('aria-expanded','false');$('#question-input').focus();}
    finally{if(token===generation){loading=false;controls();busy(pending());}}
  }
  async function list(){
    const panel=$('#saved-chat-list-panel');panel.hidden=false;$('#saved-chat-toggle').setAttribute('aria-expanded','true');
    const rows=$('#saved-chat-list');rows.replaceChildren();const message=document.createElement('p');message.textContent='正在打开会话…';rows.append(message);
    try{
      const sessions=await api(`/api/conversations?book_id=${encodeURIComponent(scope().book_id)}`);rows.replaceChildren();
      for(const session of sessions){
        const row=document.createElement('article');row.className='saved-chat-row';row.classList.toggle('selected',session.id===active?.id);
        const open=document.createElement('button');open.type='button';open.className='saved-chat-open';open.dataset.sessionId=session.id;
        open.setAttribute('aria-current',session.id===active?.id?'true':'false');
        const title=document.createElement('strong');title.textContent=session.title;const caption=document.createElement('small');caption.textContent=`${chapterLabel(session.chapter_id)} · ${session.turn_count} 轮 · ${new Date(session.updated_at).toLocaleDateString('zh-CN')}`;
        open.append(title,caption);open.addEventListener('click',()=>load(session.id).catch(error=>notify(error.message)));
        const actions=document.createElement('div');actions.className='saved-chat-row-actions';
        for(const [label,action] of [['重命名',()=>rename(session)],['删除',()=>remove(session)]]){const button=document.createElement('button');button.type='button';button.textContent=label;button.setAttribute('aria-label',`${label}会话：${session.title}`);button.disabled=pending();button.addEventListener('click',()=>action().catch(error=>notify(error.message)));actions.append(button);}
        row.append(open,actions);rows.append(row);
      }
      if(!sessions.length){message.textContent='还没有会话，点击“新建”开始。';rows.append(message);}
    }catch(error){message.textContent=error.message;rows.replaceChildren(message);}
  }
  let renaming=null;
  async function rename(session){await flush();renaming=await api(`/api/conversations/${session.id}`);$('#saved-chat-name').value=renaming.title;$('#saved-chat-rename').showModal();$('#saved-chat-name').select();}
  async function remove(session){
    await flush();await api(`/api/conversations/${session.id}/delete`,{});write(journalKey(session.id),null);lastDeleted=session.id;$('#saved-chat-undo').hidden=false;
    if(active?.id===session.id)await forChapter();await list();
  }
  $('#saved-chat-name-form').addEventListener('submit',async event=>{
    event.preventDefault();const button=$('#saved-chat-name-submit');button.disabled=true;
    try{const result=await api(`/api/conversations/${renaming.id}/settings`,{title:$('#saved-chat-name').value,edit_revision:renaming.edit_revision});revisions.set(result.id,result.edit_revision);if(active?.id===result.id){active.title=result.title;active.edit_revision=result.edit_revision;controls();}$('#saved-chat-rename').close();await list();}
    catch(error){notify(error.message);}finally{button.disabled=false;}
  });
  $('#saved-chat-rename-close').addEventListener('click',()=>$('#saved-chat-rename').close());
  $('#saved-chat-undo').addEventListener('click',async()=>{if(!lastDeleted)return;try{await api(`/api/conversations/${lastDeleted}/restore`,{});lastDeleted=null;$('#saved-chat-undo').hidden=true;await list();}catch(error){notify(error.message);}});
  $('#saved-chat-toggle').addEventListener('click',()=>list());
  $('#saved-chat-list-close').addEventListener('click',()=>{$('#saved-chat-list-panel').hidden=true;$('#saved-chat-toggle').setAttribute('aria-expanded','false');$('#saved-chat-toggle').focus();});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('#saved-chat-list-panel').hidden&&!document.querySelector('dialog[open]')){event.preventDefault();$('#saved-chat-list-close').click();}});
  $('#saved-chat-new').addEventListener('click',()=>create().catch(error=>notify(error.message)));
  $('#saved-chat-list-new').addEventListener('click',()=>create().catch(error=>notify(error.message)));
  window.addEventListener('pagehide',()=>{if(active)journal();});
  return {
    forChapter,flush,change,get ready(){return Boolean(active)&&!loading;},get pending(){return pending();},get session(){return active;},
    enabled(value){enabled=value;controls();},
    beforeLeave(){clearTimeout(timer);clearTimeout(poll);if(active)journal();const saving=flush();active=null;generation++;return saving;},
    async send(question,reference,retrievalMode,onStep){
      if(!active||loading)throw new Error('会话尚未恢复，请稍候。');await flush();
      const identity=active.id,request_id=crypto.randomUUID(),expected_turns=active.turns.length;
      try{const response=await sendWithProgress(`/api/conversations/${identity}/send`,{question,reference_chapter:reference,retrieval_mode:retrievalMode,request_id,expected_turns},onStep,api);if(active?.id===identity)adopt(response,request_id);return response;}
      catch(error){try{const response=await api(`/api/conversations/${identity}`);if(active?.id===identity)adopt(response,request_id);if(response.turns.some(t=>t.request_id===request_id))return response;}catch{}throw error;}
    }
  };
}
