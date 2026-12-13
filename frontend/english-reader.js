import {renderGenerationStatus,renderGenerationDuration} from './generation-status.js';

const $=(root,selector)=>root.querySelector(selector);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const modes=[['listen','听力'],['read','阅读'],['analysis','解析']];
const kinds=[['word','生词本'],['sentence','句库'],['note','笔记'],['chapter','收藏']];
const glyph=(id)=>`<svg aria-hidden="true"><use href="#i-${id}"/></svg>`;
const storage={get(key){try{return JSON.parse(localStorage.getItem(key)||'null');}catch{return null;}},set(key,value){try{localStorage.setItem(key,JSON.stringify(value));}catch{}}};

export function flatten(edition) {return edition.paragraphs.flatMap(p=>p.sentences.map(s=>({...s,paragraph:p})));}
export function afterClip(index, count, round, repeats, continuous) {
  if(round<repeats)return {index,round:round+1};
  return continuous&&index+1<count?{index:index+1,round:1}:null;
}

export function installEnglishReader({root,player,scroller,api,toast,showSource,openSaved,isConfigured}) {
  const wordDialog=$(document,'#english-word-dialog'), shelf=$(document,'#english-shelf-dialog'), note=$(document,'#english-note-dialog');
  const noteForm=$(note,'form'),noteBody=$(note,'textarea');
  let current=null, selection='', wordContext=null, noteContext=null, shelfKind='word';
  let allSaves=[], dialogSequence=0, dictionarySequence=0;
  let audio=null, utterance=null,timer=null, playback=0, playing=false, round=1;
  const media=()=>globalThis.speechSynthesis;
  const base=(view)=>`/api/books/${encodeURIComponent(view.book)}/chapters/${view.chapter}/english`;
  const progressKey=(view)=>`educator-english:${view.edition.id}`;
  const sentences=()=>current?.edition?flatten(current.edition):[];
  const selected=()=>sentences()[current?.index];
  const audioUrl=(view,id)=>`/api/english/${view.edition.id}/${id}.wav`;

  function remember() {
    if(!current?.edition)return;
    const {mode,language,index,rate,repeats,gap,continuous}=current;
    storage.set(progressKey(current),{mode,language,index,rate,repeats,gap,continuous});
  }
  function position(index,scroll=false) {
    const rows=sentences();if(!rows.length)return;
    current.index=Math.max(0,Math.min(index,rows.length-1));
    remember();updateSelection(scroll);renderPlayer();
  }
  function jump() {
    const item=selected(); if(!item)return;
    requestAnimationFrame(()=>root.querySelector(`[data-line="${item.id}"]`)?.scrollIntoView({block:'nearest'}));
  }
  function updateSelection(scroll=false) {
    const item=selected(); if(!item)return;
    for(const element of root.querySelectorAll('[data-line]')) {
      const active=element.dataset.line===item.id;
      element.classList.toggle('current',active);
      if(active)element.setAttribute('aria-current','true');else element.removeAttribute('aria-current');
    }
    const hint=$(root,'[data-current-position]');if(hint)hint.textContent=`${current.index+1} / ${sentences().length}`;
    if(scroll)jump();
  }
  function stop(reset=true) {
    playback++;
    clearTimeout(timer);timer=null;
    if(audio){audio.onended=audio.onerror=null; audio.pause();if(reset){audio.removeAttribute('src');audio.load();audio=null;}}
    if(utterance){media()?.cancel();utterance=null;}
    if(reset)round=1;
    playing=false;
  }
  function complete(sequence) {
    if(sequence!==playback||!playing||!current)return;
    const next=afterClip(current.index,sentences().length,round,current.repeats,current.continuous);
    if(!next){stop();renderPlayer();return;}
    timer=setTimeout(()=>{
      if(sequence!==playback||!playing)return;
      round=next.round; position(next.index,true); startClip();
    },current.gap*1000);
  }
  function audioError(sequence) {
    if(sequence!==playback)return;
    const item=selected(), voices=media()?.getVoices().filter(v=>/^en(-|$)/i.test(v.lang));
    if(!item||!voices?.length||typeof SpeechSynthesisUtterance==='undefined') {
      stop();renderPlayer();toast('当前设备没有可用的英文朗读语音。');return;
    }
    if(audio){audio.pause();audio.onended=audio.onerror=null;audio=null;}
    utterance=new SpeechSynthesisUtterance(item.text);utterance.lang='en-US';utterance.voice=voices.find(v=>v.localService)||voices[0];
    utterance.rate=current.rate;utterance.onend=()=>complete(sequence);
    utterance.onerror=()=>{if(sequence===playback){stop();renderPlayer();toast('朗读未能开始，请再试一次。');}};
    media().speak(utterance);
  }
  function playAudio(sequence) {
    audio.onended=()=>complete(sequence);audio.onerror=()=>audioError(sequence);
    audio.playbackRate=current.rate;
    audio.play().catch(error=>{
      if(sequence!==playback)return;
      if(error.name==='NotAllowedError'){stop(false);renderPlayer();toast('请点击播放以继续。');}
      else if(audio)audioError(sequence);
    });
  }
  function startClip() {
    const item=selected();if(!item)return;
    if(audio){audio.onended=audio.onerror=null;audio.pause();}
    const sequence=++playback;
    audio=new Audio(audioUrl(current,item.id));
    playing=true;playAudio(sequence);renderPlayer();
  }
  function togglePlayback() {
    if(!selected())return;
    if(playing){stop(false);renderPlayer();return;}
    if(audio&&!audio.ended&&audio.currentTime>0){playing=true;playAudio(++playback);renderPlayer();return;}
    startClip();
  }

  function renderPlayer() {
    const visible=!!current?.edition&&current.mode==='listen';
    player.hidden=!visible;
    if(!visible)return;
    const {index,rate,repeats,gap,continuous}=current;
    if(!$(player,'[data-play]'))player.innerHTML=`<div class="english-player-bar"><button data-step="-1" aria-label="上一句">‹</button><button data-play aria-label="播放"></button><button data-step="1" aria-label="下一句">›</button><span class="english-counter"></span><label class="english-select"><span class="sr-only">倍速</span><select data-rate>${[.65,.8,1,1.25,1.5,2].map(n=>`<option value="${n}">${n}×</option>`).join('')}</select></label><button data-settings aria-expanded="false" aria-controls="english-repeat">精听</button></div><div class="english-repeat" id="english-repeat" hidden><label>每句 <select data-repeats>${[1,2,3,4,5,6,8,10].map(n=>`<option>${n}</option>`).join('')}</select> 次</label><label>间隔 <select data-gap>${[0,1,2,3,5,8,10].map(n=>`<option>${n}</option>`).join('')}</select> 秒</label><label><input type="checkbox" data-continuous> 自动下一句</label></div>`;
    $(player,'[data-play]').innerHTML=playing?'<span aria-hidden="true">Ⅱ</span>':'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M9 5l11 7-11 7z" fill="currentColor"/></svg>';
    $(player,'[data-play]').setAttribute('aria-label',playing?'暂停':'播放');
    $(player,'[data-step="-1"]').disabled=index<=0;$(player,'[data-step="1"]').disabled=index>=sentences().length-1;
    $(player,'.english-counter').textContent=`${index+1} / ${sentences().length}`;
    $(player,'[data-rate]').value=rate;$(player,'[data-gap]').value=gap;$(player,'[data-repeats]').value=repeats;
    $(player,'[data-continuous]').checked=continuous;
  }

  function textWithKnownWords(text) {
    const words=[...new Set(allSaves.filter(item=>item.kind==='word').map(item=>item.term.toLowerCase()))]
      .filter(Boolean).sort((a,b)=>b.length-a.length);
    if(!words.length)return esc(text);
    const expression=new RegExp(`\\b(?:${words.map(value=>value.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')})\\b`,'gi');
    return [...text.matchAll(expression)].reduce((acc,match)=>{
      const {index}=match;return {html:acc.html+esc(text.slice(acc.end,index))+`<mark>${esc(match[0])}</mark>`,end:index+match[0].length};
    },{html:'',end:0});
  }
  function sentenceMarkup(sentence) {
    const marked=textWithKnownWords(sentence.text);
    const text=typeof marked==='string'?marked:marked.html+esc(sentence.text.slice(marked.end));
    return `<span lang="en" data-line="${sentence.id}" tabindex="0">${text}</span>`;
  }
  function render(options={}) {
    if(!current)return;
    const {edition,result,loading,mode,language,sourceChanged,startedAt}=current;
    if(!edition) {
      const progress=loading&&Number.isFinite(startedAt)?renderGenerationStatus('正在生成英文简读…',startedAt):'';
      const message=loading?(progress?'':'正在读取英语材料…'):result?.message||(!isConfigured()?'配置模型后可为本节生成英语材料。':'');
      root.innerHTML=`<section class="english-empty">${progress}${message?`<p role="status">${esc(message)}</p>`:''}${!loading&&result?.status!=='unavailable'?`<button class="english-primary" data-generate ${isConfigured()?'':'disabled'}>${['error','busy'].includes(result?.status)?'重试生成':'生成英文简读'}</button>`:''}<button class="english-secondary" data-shelf>我的学习</button></section>`;
      renderPlayer();return;
    }
    const listen=mode==='listen', blind=listen&&language==='none', bilingual=language==='both';
    const sample=edition.origin==='sample';
    const active=selected();
    const chapterSaved=allSaves.some(s=>s.kind==='chapter'&&s.edition===edition.id);
    const rows=edition.paragraphs.map(p=>{
      if(mode==='analysis')return `<section class="english-analysis"><h3>${esc(p.topic)}</h3><p class="english-example">${p.sentences.map(sentenceMarkup).join(' ')}</p>${p.analysis?`<p>${esc(p.analysis)}</p>`:''}<button data-source="${p.id}" ${sourceChanged?'disabled':''}>查看原文 ↗</button></section>`;
      if(listen)return `<section class="english-passage">${p.sentences.map(s=>`<p class="english-listen-line">${blind?`<button data-line="${s.id}" aria-label="播放第 ${sentences().findIndex(x=>x.id===s.id)+1} 句">第 ${sentences().findIndex(x=>x.id===s.id)+1} 句</button>`:sentenceMarkup(s)}</p>`).join('')}${bilingual?`<p class="english-translation">${esc(p.zh)}</p>`:''}</section>`;
      return `<section class="english-passage"><p class="english-prose">${p.sentences.map(sentenceMarkup).join(' ')}</p>${bilingual?`<p class="english-translation">${esc(p.zh)}</p>`:''}</section>`;
    }).join('');
    root.innerHTML=`<div class="english-reader${listen?' english-listening':''}">
      <div class="english-toolbar"><div class="english-modes" role="group" aria-label="英语学习方式">${modes.map(([id,label])=>`<button type="button" data-mode="${id}" aria-pressed="${mode===id}">${label}</button>`).join('')}</div><button class="english-shelf-toggle" data-shelf>${glyph('note')}我的学习</button></div>
      <article><div class="english-title"><h1 lang="en">${esc(edition.title)}</h1><button data-save-chapter aria-pressed="${chapterSaved}">${chapterSaved?'已收藏':'收藏本节'}</button></div>
      ${sourceChanged?'<p class="english-notice" role="status">原文已变更。可读旧版，但无法定位到现有原文。</p>':''}
      ${active?`<div class="english-actions" role="group" aria-label="当前句操作"><span data-current-position></span><button data-word>查词</button><button data-save-sentence>收藏句子</button><button data-note>记笔记</button><button data-current-source>原文</button>${mode!=='analysis'?`<label class="english-select"><span class="sr-only">正文显示</span><select data-language><option value="en">仅英文</option><option value="both">中英对照</option>${listen?'<option value="none">盲听</option>':''}</select></label>`:''}</div>`:''}
      <div class="english-lines">${rows}</div></article>
      <p class="english-origin">${sample?'示例':'英文简读'}${listen?' · 合成朗读':''}</p>
      ${renderGenerationDuration(edition.generation_seconds)}
      <div id="english-selection" hidden><button data-selected-word>查词</button></div>
    </div>`;
    if(sourceChanged&&$(root,'[data-current-source]'))$(root,'[data-current-source]').disabled=true;
    const input=$(root,'[data-language]'); if(input)input.value=language==='none'&&!listen?'en':language;
    updateSelection(options.scroll);renderPlayer();
  }

  async function load(generate=false,editionId=null,focusId=null) {
    const view=current;if(!view||view.loading)return;
    view.loading=true;view.startedAt=generate?Date.now():undefined;render();
    let result;
    const path=base(view)+(editionId?`?edition=${encodeURIComponent(editionId)}`:'');
    try {
      result=await api(path,generate?{}:undefined);
      if(current===view&&result.status==='generating'&&view.startedAt===undefined){
        view.startedAt=result.started_at_ms??Date.now();render();
      }
      while(current===view&&result.status==='generating'){
        await new Promise(resolve=>setTimeout(resolve,1500));
        if(current!==view)return;
        result=await api(path);
      }
    }
    catch(error){result={status:'error',message:error.message};}
    if(current!==view)return;
    view.loading=false;view.result=result;view.edition=result.edition;view.sourceChanged=result.source_changed;
    if(view.edition){
      const saved=storage.get(progressKey(view))||{};
      view.mode=modes.some(([k])=>k===saved.mode)?saved.mode:'read';
      view.language=['en','both','none'].includes(saved.language)?saved.language:'en';
      view.rate=[.65,.8,1,1.25,1.5,2].includes(saved.rate)?saved.rate:1;
      view.repeats=[1,2,3,4,5,6,8,10].includes(saved.repeats)?saved.repeats:1;
      view.gap=[0,1,2,3,5,8,10].includes(saved.gap)?saved.gap:0;
      view.continuous=saved.continuous!==false;
      const rows=sentences(), preferred=focusId?rows.findIndex(s=>s.id===focusId):saved.index;
      view.index=Number.isInteger(preferred)?Math.max(0,Math.min(preferred,rows.length-1)):0;
      if(focusId){view.mode='read';remember();}
    }
    render({scroll:true});
    try {const results=await api('/api/english/saves');if(current===view){allSaves=results;if(!playing)render({scroll:true});}}catch{}
  }

  function activate(data,options={}) {
    if(current?.book===data.book.id&&current?.chapter===data.chapter.id&&!options.edition)return;
    deactivate();
    current={book:data.book.id,chapter:data.chapter.id};root.hidden=false;
    load(false,options.edition,options.sentence);
  }
  function deactivate(){
    remember();stop();current=null;root.hidden=true;player.hidden=true;selection='';dictionarySequence++;dialogSequence++;
    for(const dialog of [wordDialog,shelf,note])if(dialog.open)dialog.close();
  }
  function findLine(id){return sentences().findIndex(s=>s.id===id);}
  function selectLine(id,play=false){
    const index=findLine(id);if(index<0)return;
    const keepPlaying=playing&&current.mode==='listen';stop();position(index,true);
    if(play||keepPlaying){startClip();}
  }
  async function save(kind,context={}) {
    if(!current?.edition)return;
    const owner=current;
    const payload={edition:owner.edition.id,kind,sentence_id:kind==='chapter'?null:(context.sentence?.id||selected()?.id),term:context.term,body:context.body};
    const item=await api('/api/english/saves',payload);
    allSaves=[item,...allSaves.filter(x=>x.id!==item.id)];
    if(current===owner){
      if(kind==='chapter'){const button=$(root,'[data-save-chapter]');if(button){button.textContent='已收藏';button.setAttribute('aria-pressed','true');}}
      toast(kind==='word'?'已加入生词本':kind==='note'?'笔记已保存':'已收藏');
    }
    return item;
  }

  async function lookup(term) {
    const token=++dictionarySequence;
    const display=$(wordDialog,'[data-definition]');wordContext.term=term;
    $(wordDialog,'[data-save-word]').disabled=!wordContext.sentence?.text.toLowerCase().includes(term.toLowerCase());
    display.textContent='正在查词…';
    try {
      const item=await api(`/api/english/dictionary?q=${encodeURIComponent(term)}`);
      if(token!==dictionarySequence||!wordDialog.open)return;
      display.innerHTML=item.definition?`<h3 lang="en">${esc(item.term)}</h3>${item.phonetic?`<p>${esc(item.phonetic)}</p>`:''}<p class="english-definition">${esc(item.definition)}</p><p class="english-dictionary-source">${esc(item.source)}</p>`:'<p>词库未收录该词或短语。</p>';
    } catch(error){if(token===dictionarySequence)display.textContent=error.message;}
  }
  function openWord(term='') {
    stop(false);renderPlayer();
    const item=selected();if(!item)return;
    wordContext={sentence:item,edition:current.edition.id,term:''};
    $(wordDialog,'blockquote').textContent=item.text;
    $(wordDialog,'input').value=term;
    $(wordDialog,'[data-definition]').textContent='';$(wordDialog,'[data-save-word]').disabled=true;
    wordDialog.showModal();if(term)lookup(term);else $(wordDialog,'input').focus();
  }
  function openNote() {
    const item=selected();if(!item)return;
    noteContext={sentence:item};$(note,'blockquote').textContent=item.text;
    noteBody.value=allSaves.find(x=>x.edition===current.edition.id&&x.kind==='note'&&x.sentence_id===item.id)?.body||'';
    note.showModal();noteBody.focus();
  }
  function drawShelf() {
    $(shelf,'[data-shelf-kinds]').innerHTML=kinds.map(([id,label])=>`<button data-kind="${id}" aria-pressed="${id===shelfKind}">${label}</button>`).join('');
    const items=allSaves.filter(x=>x.kind===shelfKind);
    $(shelf,'[data-shelf-list]').innerHTML=items.map(item=>`<section class="english-saved-item"><button data-open-save="${item.id}"><strong>${esc(item.term||item.body||item.sentence||item.chapter_title)}</strong>${item.term?`<p lang="en">${esc(item.sentence)}</p>`:''}<span>${esc(item.chapter_title)}</span></button><button data-remove-save="${item.id}" aria-label="移除保存项">×</button></section>`).join('')||'<p>还没有保存内容。</p>';
  }
  async function showShelf() {drawShelf();shelf.showModal();try{allSaves=await api('/api/english/saves');if(shelf.open)drawShelf();}catch(error){toast(error.message);}}
  function trackSelection(){
    if(!current?.edition||root.hidden)return;
    const sel=getSelection(),a=sel?.anchorNode?.parentElement?.closest('[data-line]'),b=sel?.focusNode?.parentElement?.closest('[data-line]');
    const text=sel?.toString().trim().replace(/[“”".,;:!?]+$/,'')||'';
    const toolbar=$(root,'#english-selection');
    if(!toolbar)return;
    if(!a||a!==b||!root.contains(a)||!text||text.length>80||!/[a-z]/i.test(text)){selection='';toolbar.hidden=true;return;}
    selection=text;toolbar.dataset.sentence=a.dataset.line;
    const rect=sel.getRangeAt(0).getBoundingClientRect();
    toolbar.style.left=`${Math.max(8,Math.min(innerWidth-84,rect.left))}px`;
    toolbar.style.top=`${Math.max(8,rect.top-48)}px`;
    toolbar.hidden=false;
  }
  document.addEventListener('selectionchange',trackSelection);
  root.addEventListener('pointerdown',event=>{if(event.target.closest('[data-selected-word]'))event.preventDefault();});
  root.addEventListener('click',async event=>{
    const target=event.target.closest('button,[data-line]');if(!target||!current)return;
    try {
      if(target.hasAttribute('data-generate'))return load(true);
      if(target.hasAttribute('data-shelf'))return showShelf();
      if(!current.edition)return;
      if(target.dataset.mode){if(current.mode!==target.dataset.mode){if(target.dataset.mode!=='listen')stop(false);current.mode=target.dataset.mode;remember();render({scroll:true});$(root,`[data-mode="${current.mode}"]`)?.focus({preventScroll:true});}return;}
      if(target.dataset.line){if(!getSelection()?.toString().trim())selectLine(target.dataset.line,current.mode==='listen');return;}
      if(target.hasAttribute('data-selected-word')){const term=selection,id=target.parentElement.dataset.sentence; if(term){stop(false);position(findLine(id));openWord(term);}return;}
      if(target.hasAttribute('data-word'))return openWord();
      if(target.hasAttribute('data-note'))return openNote();
      if(target.hasAttribute('data-save-chapter'))return await save('chapter');
      if(target.hasAttribute('data-save-sentence'))return await save('sentence');
      if(target.dataset.source||target.hasAttribute('data-current-source')){
        const item=target.dataset.source?current.edition.paragraphs.find(p=>p.id===target.dataset.source):selected()?.paragraph;
        if(item&&!current.sourceChanged)showSource(item.source);
      }
    }catch(error){toast(error.message);}
  });
  root.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)&&event.target.matches('[data-line]')&&!event.target.matches('button')){event.preventDefault();selectLine(event.target.dataset.line,current.mode==='listen');}});
  root.addEventListener('change',event=>{if(event.target.matches('[data-language]')){current.language=event.target.value;remember();render({scroll:true});}});
  player.addEventListener('click',event=>{
    const target=event.target.closest('button');if(!target||!current?.edition)return;
    if(target.hasAttribute('data-play'))togglePlayback();
    if(target.dataset.step){const index=current.index+Number(target.dataset.step),was=playing;stop();position(index,true);if(was)startClip();}
    if(target.hasAttribute('data-settings')){const box=$(player,'#english-repeat');box.hidden=!box.hidden;target.setAttribute('aria-expanded',String(!box.hidden));}
  });
  player.addEventListener('change',event=>{
    if(!current)return;
    for(const key of ['rate','gap','repeats'])if(event.target.matches(`[data-${key}]`)){current[key]=Number(event.target.value);if(key==='rate'&&audio)audio.playbackRate=current.rate;}
    if(event.target.matches('[data-continuous]'))current.continuous=event.target.checked;
    remember();
  });
  wordDialog.addEventListener('close',()=>{dictionarySequence++;wordContext=null;});
  $(wordDialog,'form').addEventListener('submit',event=>{event.preventDefault();const term=$(wordDialog,'input').value.trim();if(term&&wordContext)lookup(term);});
  $(wordDialog,'[data-save-word]').addEventListener('click',async()=>{if(!wordContext?.term)return;try{await save('word',wordContext);wordDialog.close();render({scroll:true});}catch(error){toast(error.message);}});
  $(wordDialog,'[data-speak-word]').addEventListener('click',()=>{
    const term=$(wordDialog,'input').value.trim(),engine=media();if(!term||!engine)return;
    const voice=engine.getVoices().find(v=>/^en(-|$)/i.test(v.lang));
    if(!voice){toast('当前浏览器没有可用的英文语音。');return;}
    const word=new SpeechSynthesisUtterance(term);word.lang='en-US';word.voice=voice;engine.cancel();engine.speak(word);
  });
  $(wordDialog,'[data-word-context]').addEventListener('click',()=>{
    const identity=wordContext?.sentence?.id;if(!identity||!current?.edition)return;
    wordDialog.close();current.mode='analysis';position(findLine(identity));remember();render({scroll:true});
  });
  noteForm.addEventListener('submit',async event=>{event.preventDefault();try{await save('note',{...noteContext,body:noteBody.value});note.close();}catch(error){toast(error.message);}});
  shelf.addEventListener('click',async event=>{
    const button=event.target.closest('button');if(!button)return;
    if(button.dataset.kind){shelfKind=button.dataset.kind;drawShelf();return;}
    const item=allSaves.find(x=>x.id===(button.dataset.openSave||button.dataset.removeSave));if(!item)return;
    if(button.dataset.removeSave){try{await api('/api/english/saves/remove',{id:item.id});allSaves=allSaves.filter(x=>x.id!==item.id);drawShelf();render({scroll:true});}catch(error){toast(error.message);}return;}
    const ticket=++dialogSequence;shelf.close();
    if(current?.edition?.id===item.edition){stop();current.mode='read';position(findLine(item.sentence_id));render({scroll:true});}
    else if(ticket===dialogSequence)openSaved(item);
  });
  scroller.addEventListener('scroll',()=>{const bar=$(root,'#english-selection');if(bar)bar.hidden=true;},{passive:true});
  window.addEventListener('pagehide',remember);
  return {activate,deactivate};
}
