import {installReadingExports} from './reading-export-dialog.js';
import {markdown} from './markdown.js';
import {DOCKED_SIDE_MIN_WIDTH,installLayout} from './layout.js';
import {installPDFImport,PDF_FILE_LIMIT} from './pdf-import.js';
import {installRetrievalSettings} from './retrieval-settings.js';
import {composeReadingDraft,conversationReply,conversationKey as chatConversationKey} from './chat-context.js';
import {installSavedChats} from './saved-chats.js';
import {buildFramework,renderFramework,bindFramework} from './framework.js';
import {installPDFReader,isReferenceSection,pageForEvidence} from './pdf-reader.js';
import {renderBrief,renderBriefInfo,createMaterialLoader} from './brief.js';
import {followupButton,renderLesson} from './lesson.js';
import {installEnglishReader} from './english-reader.js';
import {installReadingSelection} from './reading-selection.js';
import {installBookOutline} from './book-outline.js';
import {installAtlas} from './atlas.js';
import {installModelSettings} from './model-settings.js';
const $ = (selector) => document.querySelector(selector);
const icon = (name) => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const escape = (value = '') => String(value).replace(/[&<>"']/g, character => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));
const state = {books:[], status:{}, bookId:'wealth', chapterId:2, chapters:[], content:null, tab:'summary', mode:'chinese', view:'study', request:0, busy:false, answer:null,loadingChapter:false};
let beforeOutlineScroll=0;
const bookOutline=installBookOutline({root:$('#outline-view'),api,
  isActive:id=>state.view==='outline'&&state.bookId===id,
  isConfigured:()=>state.status.model_configured,
  openChapter:(bookId,chapterId)=>openBook(bookId,chapterId),
  back:()=>{
    showView('study');
    $('#reading-scroll').scrollTop=beforeOutlineScroll;
    $('#book-outline-open').focus({preventScroll:true});
  }});
const modelSettings=installModelSettings({api,getStatus:()=>state.status,onSaved(status){
  updateModelStatus(status);
  if(state.view==='study'&&state.content){renderReading();syncSidePane();}
}});
const atlas=installAtlas({
  notify:toast, continueReading:()=>resumeBook(state.bookId), findEdition:findAtlasEdition,
  openReading:resumeBook, importBook:openImportDialog, getBooks:()=>state.books,
  draftSummary:fields=>api('/api/atlas/summary',fields),
  isModelConfigured:()=>state.status.model_configured,
  openModelSettings:modelSettings.open
});
const englishReader=installEnglishReader({root:$('#english-content'),player:$('#english-player'),scroller:$('#reading-scroll'),api,toast,
  isConfigured:()=>state.status.model_configured,showSource:evidence=>showOriginal(evidence,true),
  openSaved:item=>{state.mode='english';openBook(item.book_id,item.chapter_id,undefined,{edition:item.edition,sentence:item.sentence_id});}});
function saveReading(){try{localStorage.setItem('educator-reading',JSON.stringify({bookId:state.bookId,chapterId:state.chapterId,mode:state.mode}));}catch{}}
const readingScroll=$('#reading-scroll');
let readingPositionTimer;
function saveReadingPosition() {
  clearTimeout(readingPositionTimer);
  if(state.view!=='study'||state.loadingChapter||!state.content)return;
  const {book,chapter}=state.content;
  const position={chapterId:chapter.id,tab:state.tab,mode:state.mode,scrollTop:readingScroll.scrollTop};
  try{localStorage.setItem(`educator-reading-position:${book.id}`,JSON.stringify(position));}catch{}
}
readingScroll.addEventListener('scroll',()=>{
  if(state.view!=='study'||state.loadingChapter)return;
  clearTimeout(readingPositionTimer);
  readingPositionTimer=setTimeout(saveReadingPosition,150);
},{passive:true});
window.addEventListener('pagehide',saveReadingPosition);
function resumeBook(bookId) {
  saveReadingPosition();
  let position;
  try{
    position=JSON.parse(localStorage.getItem(`educator-reading-position:${bookId}`));
    if(!position){
      const previous=JSON.parse(localStorage.getItem('educator-reading'));
      if(previous?.bookId===bookId)position=previous;
    }
  }catch{}
  return openBook(bookId,position?.chapterId,undefined,undefined,position||{});
}
function findAtlasEdition(book) {
  let linkedId;
  try{linkedId=localStorage.getItem(`educator-atlas-edition:${book.id}`);}catch{}
  return state.books.find(item=>item.id===(linkedId||book.editionId||book.id))
    ||state.books.find(item=>item.title.replace(/[《》]/g,'').trim()===book.title);
}
function materialChanged(data,field,visibleTabs) {
  const active=state.content;
  if(active?.book.id!==data.book.id||active?.chapter.id!==data.chapter.id||active.original!==data.original)return;
  active[field]=data[field];
  if(state.mode==='chinese'&&visibleTabs.includes(state.tab))renderReading();
}
const briefLoader=createMaterialLoader(api,data=>materialChanged(data,'brief',['summary']));
const lessonLoader=createMaterialLoader(api,data=>materialChanged(data,'walkthrough',['lesson','summary']),
  {field:'walkthrough',kind:'lesson',name:'讲解'});
let releaseFramework;
function updateTitleToggle() {
  const title=$('#chapter-title'),toggle=$('#chapter-title-toggle'),expanded=title.classList.contains('expanded');
  toggle.hidden=!expanded&&title.scrollHeight<=title.clientHeight+1;
  toggle.textContent=expanded?'收起标题':'展开完整标题';toggle.setAttribute('aria-expanded',String(expanded));
}
const titleObserver=new ResizeObserver(updateTitleToggle);
titleObserver.observe($('#chapter-title'));
$('#chapter-title-toggle').addEventListener('click',()=>{$('#chapter-title').classList.toggle('expanded');updateTitleToggle();});
const retrievalSettings=installRetrievalSettings({api,getBookId:()=>state.bookId,notify:message=>toast(message)});
const learningModes={
  ask:{name:'问书',intro:'挑一个还没读懂的概念，或写下你的理解。',placeholder:'关于这一章，你想弄清楚什么？'},
  socratic:{name:'引导思考',intro:'选一个本章概念，我一次问一个问题，陪你把理由想清楚。',steps:['澄清概念','寻找依据','检验边界','形成结论'],placeholder:'想弄清哪个概念？也可以直接开始本章引导…'},
  feynman:{name:'我来讲',intro:'用自己的话讲给初学者听。我会从你的解释里找一个值得再想想的地方。',steps:['自己的解释','补上缺口','迁移应用','重新讲述'],placeholder:'我想解释的概念是…我的理解是…'},
  debate:{name:'辩一辩',intro:'说一个你同意或质疑的观点，再告诉我理由。',steps:['明确立场','质疑与举证','检验边界','修订观点'],placeholder:'我的立场是…因为…'}
};
let learningMode='ask',referenceChapter=true,modeConversations={};
function currentConversation(){return modeConversations[chatConversationKey(learningMode,referenceChapter)] ||= {nodes:[],draft:'',answer:null,session:null,progress:null,history:[]};}
const savedChats=installSavedChats({api,scope:()=>({book_id:state.bookId,chapter_id:state.chapterId}),restore:restoreSavedChat,
  chapterLabel:id=>state.chapters.find(chapter=>chapter.id===id)?.short_title||`目录 ${String(id).padStart(2,'0')}`,
  busy:value=>{if(learningMode==='ask'){state.busy=value;learningControls();}},notify:toast,
  openChapter:(book,chapter,session)=>openBook(book,chapter,session)});
function restoreSavedChat(session,liveRequest){
  const scroll=$('#chat-scroll'),previousScroll=scroll.scrollTop;
  const conversation={nodes:[],draft:session.draft,answer:null,session:null,progress:null,history:[]};
  let liveReply;
  for(const turn of session.turns){
    const item=renderSavedTurn(turn,session.source_changed);
    conversation.nodes.push(item);
    if(liveRequest===turn.request_id&&turn.result&&turn.status==='complete')liveReply=item;
    if(turn.result){conversation.answer=turn.result;const reply=conversationReply(turn.result);if(reply&&turn.status==='complete')conversation.history.push({role:'user',content:turn.question},{role:'assistant',content:reply});}
  }
  modeConversations.ask=conversation;
  if(learningMode!=='ask')return;
  referenceChapter=session.reference_chapter;state.answer=conversation.answer;
  $('#conversation').replaceChildren(...conversation.nodes);$('#question-input').value=conversation.draft;
  const last=session.turns.at(-1),result=last?.result;
  renderEvidence(result?.evidence||(last?[]:state.content?.evidence||[]),last&&!last.reference_chapter?'general':result?.claims?.length?'answer':'chapter');
  renderCheck(result||(!referenceChapter?{mode:'general'}:undefined));learningControls();
  if(liveRequest){
    scroll.scrollTop=previousScroll;
    if(liveReply&&!$('#chat-panel').hidden)revealChatAnswer(liveReply.querySelector('.answer-card'));
  }else if($('#chat-panel').hidden)chatNeedsEnd=true;
  else showChatTurnStart(conversation.nodes.at(-1));
}
function learningControls(){
  savedChats.enabled(learningMode==='ask');
  const general=learningMode==='ask'&&!referenceChapter;
  const mode=general?{...learningModes.ask,intro:'自由提问，或接着上一轮继续讨论。',placeholder:'输入你的问题…'}:learningModes[learningMode],conversation=currentConversation(),p=conversation.progress;
  $('#chat-reference-controls').hidden=learningMode!=='ask';$('#reference-chapter').checked=referenceChapter;$('#reference-chapter').disabled=state.busy;
  $('#retrieval-settings-button').hidden=general;$('#retrieval-settings-button').disabled=state.busy;
  $('[data-learning-mode="ask"]').textContent='对话';
  $('#show-sources-button').hidden=general;$('#show-sources-button').nextElementSibling.hidden=general;
  const context=$('#chat-context');
  context.textContent=state.content?.chapter.short_title||'正在打开章节…';
  context.title=state.content?`${state.content.book.title} / ${state.content.chapter.short_title}`:context.textContent;
  document.querySelectorAll('[data-learning-mode]').forEach(button=>{button.setAttribute('aria-pressed',String(button.dataset.learningMode===learningMode));button.disabled=state.busy;});
  $('#learning-progress').hidden=learningMode==='ask'||!p?.responses;$('#learning-actions').hidden=learningMode==='ask'||(!p?.responses&&!$('#conversation').childElementCount);
  if(learningMode!=='ask'){
    $('#learning-progress').innerHTML=`<div class="learning-steps">${mode.steps.map((step,i)=>`<span class="${p&&!p.closed&&p.step===i?'current':''}" ${p&&!p.closed&&p.step===i?'aria-current="step"':''}><b>${i+1}</b>${step}</span>`).join('')}</div>`;
    document.querySelectorAll('[data-learning-action]').forEach(button=>{const help=button.dataset.learningAction!=='finish';button.disabled=state.busy||!p?.responses||p.closed||(help&&p.assistance>=3);});
    $('#learning-reset').disabled=state.busy;
  }
  $('#send-button').disabled=state.busy||(!general&&!state.content)||Boolean(p?.closed)||(learningMode==='ask'&&!savedChats.ready);
  $('#conversation').querySelectorAll('.learning-retry[data-revision]').forEach(button=>{button.disabled=state.busy||Boolean(p?.closed)||Number(button.dataset.revision)!==(p?.revision||0);});
  $('#conversation').querySelectorAll('.retry-question').forEach(button=>{button.disabled=state.busy;});
  $('#question-input').disabled=Boolean(p?.closed);
  $('#question-input').placeholder=p?.closed?'本次练习已结束':p?.responses?'写下你的想法…':mode.placeholder;
  document.querySelector('label[for="question-input"]').textContent=general?'你的问题':'关于本章的问题或你的回答';
  $('#chat-title').textContent=learningMode==='ask'?'AI 学习助手':mode.name;
  const modelNote=$('#model-note');
  modelNote.textContent=state.status.test_fixture?'流程测试 · 脚本响应':conversation.answer?.status==='model_error'
    ?'回复未完成，可重试':!state.status.model_configured?'AI 模型待配置':'';
  modelNote.hidden=!modelNote.textContent;
  $('#chat-welcome').hidden=state.busy||$('#conversation').childElementCount>0;
  $('#chat-welcome').innerHTML=`<p>${mode.intro}</p>${learningMode==='socratic'?'<button type="button" class="secondary-button" id="learning-start">开始本章引导</button>':''}`;
  $('#learning-start')?.addEventListener('click',()=>learn(`我想理解本章“${state.content?.chapter.short_title}”中的一个核心概念，请先问我一个问题。`));
}
function switchLearningMode(mode){
  if(state.busy||!learningModes[mode])return;
  const previous=currentConversation();previous.nodes=[...$('#conversation').childNodes];previous.draft=$('#question-input').value;previous.answer=state.answer;
  learningMode=mode;const next=currentConversation();$('#conversation').replaceChildren(...next.nodes);$('#question-input').value=next.draft;$('#question-input').style.height='';state.answer=next.answer;
  const general=learningMode==='ask'&&!referenceChapter;
  learningControls();renderEvidence(general?[]:next.answer?.evidence||state.content?.evidence||[],general?'general':next.answer?.claims?.length?'answer':'chapter');renderCheck(next.answer||(general?{mode:'general'}:undefined));if(next.nodes.length)scrollChatToEnd();else $('#chat-scroll').scrollTop=0;
}
let sourceFocus=null;
const columns=installLayout();
const dockedSidePane=window.matchMedia(`(min-width: ${DOCKED_SIDE_MIN_WIDTH}px)`);
const pdfImport=installPDFImport({api,toast,onImported:async (book,jobId)=>{
  let atlasId;
  try{
    atlasId=localStorage.getItem(`educator-atlas-pdf:${jobId}`);
    localStorage.removeItem(`educator-atlas-pdf:${jobId}`);
  }catch{}
  await finishBookImport(book,atlasId);
}});
let chatNeedsEnd=false;
let requestedSidePane;
let activeSidePane=null;
let lastSidePane='chat';
let originalFirst=false;
try{originalFirst=localStorage.getItem('educator-original-first')==='true';}catch{}
function syncPanelInteraction() {
  const sourcesOpen=$('#workspace').classList.contains('sources-open');
  const sideOverlay=Boolean(activeSidePane&&!dockedSidePane.matches);
  if(sourcesOpen||sideOverlay)resetReadingSelection();
  $('#study-side-backdrop').hidden=!sideOverlay;
  $('#main-panel').inert=sourcesOpen||sideOverlay;
  $('#sidebar').inert=sourcesOpen||sideOverlay;
  $('.topbar').inert=sourcesOpen||sideOverlay;
  $('#study-side-panel').inert=sourcesOpen;
}
function syncSidePane() {
  activeSidePane=state.view==='study'
    ? (requestedSidePane===undefined?(dockedSidePane.matches?'chat':null):requestedSidePane)
    : null;
  const chatOpen=activeSidePane==='chat',originalOpen=activeSidePane==='original';
  $('#workspace').classList.toggle('side-open',Boolean(activeSidePane));
  $('#workspace').classList.toggle('compare-open',originalOpen);
  $('#workspace').classList.toggle('original-first',originalOpen&&dockedSidePane.matches&&originalFirst);
  $('#swap-reading-columns').hidden=!dockedSidePane.matches;
  $('#swap-reading-columns').setAttribute('aria-pressed',String(originalFirst));
  $('#study-side-panel').hidden=!activeSidePane;
  $('#chat-panel').hidden=!chatOpen;
  $('#original-panel').hidden=!originalOpen;
  const toggle=$('#study-side-toggle');
  toggle.setAttribute('aria-expanded',String(Boolean(activeSidePane)));
  toggle.title=activeSidePane?'收起侧栏':'打开侧栏';
  for(const button of document.querySelectorAll('[data-side-pane]')){
    button.setAttribute('aria-pressed',String(button.dataset.sidePane===activeSidePane));
  }
  if(chatOpen){
    $('#chat-notification').hidden=true;
    if(chatNeedsEnd)scrollChatToEnd();
  }
  if(originalOpen)renderOriginalPane();
  columns.apply();
  syncPanelInteraction();
}
function swapReadingColumns(){
  if(!state.content||state.view!=='study'||!dockedSidePane.matches||$('#main-panel').inert)return;
  originalFirst=!originalFirst;
  try{localStorage.setItem('educator-original-first',String(originalFirst));}catch{}
  selectSidePane('original');
  toast(originalFirst?'原文已移到左侧。':'原文已移回右侧。');
}
$('#swap-reading-columns').addEventListener('click',swapReadingColumns);
document.addEventListener('keydown',event=>{
  if(event.defaultPrevented||event.repeat||event.isComposing||!event.altKey||!event.shiftKey||event.ctrlKey||event.metaKey||event.code!=='KeyX')return;
  if(!dockedSidePane.matches||state.view!=='study'||!state.content||$('#main-panel').inert||document.querySelector('dialog[open]'))return;
  if(event.target.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'))return;
  event.preventDefault();swapReadingColumns();
});
function selectSidePane(pane) {
  requestedSidePane=pane;
  if(pane){
    lastSidePane=pane;
    $('#workspace').classList.remove('menu-open');
  }
  syncSidePane();
}
function closeSidePane() {
  selectSidePane(null);
  $('#study-side-toggle').focus({preventScroll:true});
}
function toggleSidePane() {
  if(activeSidePane){closeSidePane();return;}
  selectSidePane(lastSidePane);
  if(!dockedSidePane.matches)$('[data-side-pane="'+lastSidePane+'"]').focus({preventScroll:true});
}
function openChat() {
  selectSidePane('chat');
  $('#question-input').focus({preventScroll:true});
}
dockedSidePane.addEventListener('change',syncSidePane);
let readingPreset;
function draftReadingQuestion(question, mode='ask') {
  openChat();
  if(state.busy||(mode==='ask'&&!savedChats.ready)){
    toast('当前对话正在处理，请稍后再追问。');
    return;
  }
  if(learningMode!==mode)switchLearningMode(mode);
  const input=$('#question-input');
  const conversation=currentConversation();
  if(conversation.progress?.closed){
    toast('这轮引导已结束，请点击「新开练习」再继续。');
    return;
  }
  const sessionId=mode==='ask'?savedChats.session.id:null;
  const key=sessionId?`educator-reading-preset:${sessionId}`:null;
  let previous=key?(readingPreset?.sessionId===sessionId?readingPreset.question:''):conversation.readingPreset;
  if(key)try{previous ||= sessionStorage.getItem(key)||'';}catch{}
  const draft=composeReadingDraft(input.value,question,previous);
  if(draft.length>input.maxLength){
    toast('当前草稿接近长度上限，可以先发送或编辑草稿。');
    return;
  }
  if(key){
    readingPreset={sessionId,question};
    try{sessionStorage.setItem(key,question);}catch{}
  }else conversation.readingPreset=question;
  if(input.value===draft){input.setSelectionRange(draft.length,draft.length);return;}
  input.value=draft;
  input.dispatchEvent(new Event('input',{bubbles:true}));
  input.focus({preventScroll:true});
  input.setSelectionRange(draft.length,draft.length);
}
function scrollChatToEnd() {
  chatNeedsEnd=$('#chat-panel').hidden;
  if(!chatNeedsEnd)$('#chat-scroll').scrollTop=$('#chat-scroll').scrollHeight;
}
function showChatTurnStart(turn) {
  if(!turn)return;
  const scroll=$('#chat-scroll');
  scroll.scrollTop+=turn.getBoundingClientRect().top-scroll.getBoundingClientRect().top-10;
}
function revealChatAnswer(card) {
  if(!card||matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  const blocks=[...card.children].flatMap(element=>element.classList.contains('general-answer')
    ?[...element.children].flatMap(block=>block.matches('ul,ol')?[...block.children]:[block])
    :[element]);
  const interval=Math.min(90,600/Math.max(1,blocks.length-1));
  blocks.forEach((block,index)=>block.animate(
    [{opacity:0,transform:'translateY(3px)'},{opacity:1,transform:'translateY(0)'}],
    {delay:index*interval,duration:135,easing:'ease-out',fill:'backwards'}
  ));
}
function setSources(open) {
  const workspace=$('#workspace');
  if(workspace.classList.contains('sources-open')===open)return;
  if(open)sourceFocus=document.activeElement;
  workspace.classList.toggle('sources-open',open);
  $('#evidence-panel').hidden=!open;
  $('#drawer-backdrop').hidden=!open;
  $('#evidence-resizer').hidden=!open;
  syncPanelInteraction();
  if(open)$('#evidence-close').focus();
  else if(sourceFocus?.isConnected)sourceFocus.focus();
}
let originalPDFReader=null,referencePDFReader=null,originalContent=null;
const originalPanel=$('#original-panel');
for(const option of ['theme','font']){
  const control=$('#original-'+option),key='educator-original-'+option;
  try {
    const value=localStorage.getItem(key);
    if([...control.options].some(item=>item.value===value))control.value=value;
  } catch {}
  originalPanel.dataset[option]=control.value;
  control.addEventListener('change',()=>{
    originalPanel.dataset[option]=control.value;
    try{localStorage.setItem(key,control.value);}catch{}
  });
}
function renderOriginalPane() {
  if(!state.content||state.content===originalContent)return;
  originalContent=state.content;
  const {book,chapter,original}=originalContent;
  originalPDFReader?.destroy();originalPDFReader=null;
  const isPDF=book.import_info?.format==='pdf';
  $('#original-panel').classList.toggle('pdf-original',isPDF);
  $('#original-font-control').hidden=isPDF;
  const context=$('#comparison-context');
  context.hidden=isPDF;
  $('#original-pane-scroll').setAttribute('aria-label',isPDF?'PDF 原页':'章节完整原文');
  if(isPDF) {
    originalPDFReader=installPDFReader($('#original-pane-scroll'),state.content);
    return;
  }
  context.textContent=`${book.title} / ${chapter.short_title} · 第 ${chapter.start_line}–${chapter.end_line} 行`;
  $('#original-pane-scroll').innerHTML=original.split('\n').map((line,index)=>{
    if(!line.trim())return '';
    const number=chapter.start_line+index,heading=/^#{1,6}\s+/.test(line);
    return `<${heading?'h3':'p'} class="original-line ${heading?'heading':''}" data-source-line="${number}">${escape(line.replace(/^#{1,6}\s+/,''))}</${heading?'h3':'p'}>`;
  }).join('');
  $('#original-pane-scroll').scrollTop=0;
}
try { const saved = JSON.parse(localStorage.getItem('educator-reading') || 'null'); if(saved) { state.bookId=saved.bookId; state.chapterId=saved.chapterId;state.mode=saved.mode==='english'?'english':'chinese'; } } catch {}
let toastTimer;
function toast(message) { $('#toast').textContent=message; $('#toast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>$('#toast').hidden=true,4200); }
async function api(path, payload) {
  const response=await fetch(path,payload===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const data=await response.json();
  if(!response.ok){const error=new Error(data.error || '操作未完成，请重试');error.status=response.status;throw error;}
  return data;
}
function showView(view) {
  if(view!=='study')saveReadingPosition();
  resetReadingSelection();
  state.view=view;
  if(view!=='study')englishReader.deactivate();
  for(const name of ['home','study','library','notes','activity','outline']) $(`#${name}-view`).hidden=name!==view;
  const navView=view==='outline'?'study':view;
  document.querySelectorAll('[data-view]').forEach(button=>{button.classList.toggle('active',button.dataset.view===navView);button.setAttribute('aria-current',button.dataset.view===navView?'page':'false');});
  $('#workspace').classList.toggle('wide-view',view!=='study');
  $('#workspace').classList.toggle('atlas-open',view==='home');
  $('.topbar').hidden=view==='home';
  $('#workspace').classList.remove('menu-open');setSources(false);syncSidePane();
  if(view==='library') renderLibrary();
  if(view==='home'){document.title='阅读地图 · Easy-Reading';atlas.show();}
  if(view==='notes') renderNotes().catch(error=>toast(error.message));
  if(view==='activity') renderActivity().catch(error=>toast(error.message));
  if(view==='study'&&state.content)renderReading();
}
async function refreshState() {
  const data=await api('/api/state');state.books=data.books;updateModelStatus(data.status);
  if(state.view==='home')atlas.show();
  $('#book-count').textContent=state.books.length;
}
function updateModelStatus(status) {
  state.status=status;
  $('#question-input').placeholder=state.status.model_configured?'关于这一章，你想弄清楚什么？':'提出一个问题，先从本章原文寻找线索…';
}
async function openBook(bookId, chapterId, savedSession, englishOptions, position) {
  saveReadingPosition();
  const request=++state.request;
  resetReadingSelection();
  releaseFramework?.();
  englishReader.deactivate();
  await savedChats.beforeLeave().catch(error=>toast(error.message));
  if(request!==state.request)return;
  state.busy=false;
  state.chineseScroll=0;
  state.bookId=bookId;state.answer=null;state.content=null;state.loadingChapter=true;state.tab='summary';
  if(position)state.mode=position.mode==='english'?'english':'chinese';
  renderChapterNavigation();
  showView('study');
  $('#study-mode').hidden=true;$('#reading-content').hidden=false;
  $('#reading-content').innerHTML='<div class="skeleton"><span></span><span></span><span></span></div>';
  $('#comparison-context').hidden=true;$('#original-pane-scroll').textContent='正在打开本章原文…';
  $('#conversation').innerHTML='';
  modeConversations={};learningControls();
  $('#chat-scroll').scrollTop=0;
  $('#chat-welcome').hidden=false;$('#chat-notification').hidden=true;
  $('#chat-context').textContent='正在打开章节…';
  $('#question-input').value='';$('#question-input').style.height='';$('#send-button').disabled=true;
  try {
    const chapters=await api(`/api/books/${encodeURIComponent(bookId)}/chapters`);
    if(request!==state.request)return;
    state.chapters=chapters;
    state.chapterId=chapters.some(chapter=>chapter.id===chapterId)?chapterId:chapters[0].id;
    renderSidebar();
    const content=await api(`/api/books/${encodeURIComponent(bookId)}/chapters/${state.chapterId}`);
    if(request!==state.request)return;
    state.content=content;
    const restoring=position&&state.chapterId===position.chapterId;
    if(restoring&&position.tab==='lesson')state.tab='lesson';
    state.loadingChapter=false;
    if(activeSidePane==='original')renderOriginalPane();
    saveReading();
    renderReading(englishOptions);
    renderChapterNavigation();
    learningControls();
    readingScroll.scrollTop=restoring&&Number.isFinite(position.scrollTop)?position.scrollTop:0;
    saveReadingPosition();
    await savedChats.forChapter(savedSession);
  } catch(error) {if(request!==state.request)return;state.loadingChapter=false;renderChapterNavigation();$('#reading-content').innerHTML=`<div class="empty-state"><h3>暂时没有打开这页。</h3><p>${escape(error.message)}</p></div>`;toast(error.message);}
}
function renderChapterNavigation() {
  const index=state.chapters.findIndex(chapter=>chapter.id===state.chapterId);
  const ready=!state.loadingChapter && Boolean(state.content);
  $('#book-outline-open').disabled=!ready;
  $('#previous-chapter').disabled=!ready || index<=0;
  $('#next-chapter').disabled=!ready || index<0 || index>=state.chapters.length-1;
  $('#chapter-picker').disabled=state.loadingChapter || !state.chapters.length;
  $('#chapter-picker').innerHTML=state.chapters.length?state.chapters.map(chapter=>`<option value="${chapter.id}" ${chapter.id===state.chapterId?'selected':''}>${escape(chapter.title)}</option>`).join(''):'<option>正在打开目录…</option>';
  $('#chapter-navigation').setAttribute('aria-busy',String(state.loadingChapter));
  $('#chapter-navigation-status').textContent=state.loadingChapter?'正在打开章节…':state.content?`已打开：${state.content.chapter.title}`:'章节尚未打开，可从目录重新选择。';
}
function navigateChapter(offset) {
  if(state.loadingChapter || !state.content || state.view!=='study')return;
  const index=state.chapters.findIndex(chapter=>chapter.id===state.chapterId);
  const next=state.chapters[index+offset];
  if(index>=0 && next)openBook(state.bookId,next.id);
}
function renderSidebar() {
  const book=state.books.find(book=>book.id===state.bookId);
  if(!book)return;
  $('#sidebar-book-title').textContent=book.id==='wealth'?book.english_title:book.title;
  $('#sidebar-author').textContent=book.author;
  $('#chapter-count').textContent=`${state.chapters.length} ${book.import_info?.format==='pdf'?(book.import_info.reading_mode==='outline'?'单元':'页'):'章'}`;
  $('#chapter-list').innerHTML=state.chapters.map(chapter=>`<button class="chapter-item ${chapter.id===state.chapterId?'active':''}" data-chapter="${chapter.id}" ${chapter.id===state.chapterId?'aria-current="page"':''}><span class="chapter-number">${String(chapter.id).padStart(2,'0')}</span><span>${escape(chapter.short_title)}</span></button>`).join('');
  $('#chapter-list').querySelectorAll('[data-chapter]').forEach(button=>button.addEventListener('click',()=>openBook(state.bookId,Number(button.dataset.chapter))));
  $('#chapter-list .chapter-item.active')?.scrollIntoView({block:'nearest'});
}
installReadingExports(api,()=>state);
function renderReading(englishOptions) {
  const data=state.content;if(!data)return;
  if(state.view!=='study')return;
  resetReadingSelection();
  releaseFramework?.();
  releaseFramework=undefined;
  const book=data.book,chapter=data.chapter,overview=data.overview;
  const originalChapter=book.id==='wealth'?chapter.title.match(/^(第\S+卷)\s+第(\d+)章/):null;
  const chapterLabel=book.import_info?.format==='pdf'?(chapter.pdf_start_page?`PDF ${chapter.pdf_start_page}–${chapter.pdf_end_page} 页`:`PDF 第 ${chapter.id} 页`):originalChapter?`${originalChapter[1]} · 第${originalChapter[2]}章`:book.id==='wealth'?chapter.short_title:`CHAPTER ${String(chapter.id).padStart(2,'0')}`;
  $('#breadcrumb').innerHTML=`<span class="breadcrumb-book">${escape(book.id==='wealth'?book.english_title:book.title)}</span><span aria-hidden="true">/</span><span class="breadcrumb-chapter">${escape(chapterLabel)}</span>`;
  $('#breadcrumb').title=`${book.title} / ${chapterLabel}`;
  $('#chapter-title').textContent=chapter.short_title;
  $('#chapter-title').classList.remove('expanded');
  $('#chapter-title').classList.toggle('long-title',Array.from($('#chapter-title').textContent).length>18);
  updateTitleToggle();
  document.title=`${chapter.short_title} · Easy-Reading`;
  document.querySelectorAll('[data-tab]').forEach(button=>{button.classList.toggle('active',button.dataset.tab===state.tab);button.setAttribute('aria-selected',String(button.dataset.tab===state.tab));});
  referencePDFReader?.destroy();referencePDFReader=null;
  const referenceOnly=isReferenceSection(chapter), referencePdf=referenceOnly&&book.import_info?.format==='pdf';
  const english=state.mode==='english'&&!referenceOnly;
  $('#study-mode').hidden=referenceOnly;
  for(const button of document.querySelectorAll('[data-study-mode]'))button.setAttribute('aria-pressed',String(button.dataset.studyMode===(english?'english':'chinese')));
  $('#workspace').classList.toggle('english-study',english);
  $('#workspace').classList.toggle('brief-study',!english&&!referencePdf&&state.tab==='summary');
  $('.tabs').hidden=referencePdf||english;
  $('#reading-export').hidden=english;
  $('#reading-content').hidden=english;
  if(english){englishReader.activate(data,englishOptions);return;}
  englishReader.deactivate();
  if(referencePdf) {
    $('#reading-content').innerHTML='<div class="reference-pdf-reader" id="reference-pdf-reader"></div><p class="reference-side-note">原 PDF 已在对照栏打开。</p>';
    referencePDFReader=installPDFReader($('#reference-pdf-reader'),data);
  } else if(state.tab==='summary') {
    const materialPending=data.brief?.status==='generating';
    const shouldGenerate=!data.brief&&book.import_info?.generation_mode==='on_open';
    if(!referenceOnly&&(materialPending||(!data.summary&&shouldGenerate))&&state.status.model_configured&&!briefLoader.loading(data))briefLoader.load(data);
    const container=$('#reading-content');
    const framework=referenceOnly?null:buildFramework(data);
    const previousMap=container.querySelector('.guide-map');
    const mapOpen=previousMap?.dataset.kind!==framework?.key||previousMap?.open;
    const map=framework?.roots.length?`<details class="guide-map" data-kind="${framework.key}"${mapOpen?' open':''}>
      <summary><strong>${framework.label}</strong>${icon('chevron')}</summary>
      ${renderFramework(data,framework)}
    </details>`:'';
    const brief=renderBrief(data,{loading:briefLoader.loading(data),startedAt:briefLoader.startedAt(data),configured:state.status.model_configured});
    const actions=data.brief?.status==='ready'||data.summary ? `<section class="reading-next" aria-label="读完再想一步">
      <button type="button" class="reading-followup" data-open-lesson>进入精读 →</button>
      ${followupButton('与 AI 探讨','我读完了本节通览。请结合原文提出一个值得深入讨论的问题，先给我一点线索，引导我想一想。')}
    </section>` : '';
    container.innerHTML=brief+map+actions+renderBriefInfo(data);
    if(map)releaseFramework=bindFramework(container,framework,draftReadingQuestion);
    $('#brief-generate')?.addEventListener('click',()=>{briefLoader.load(data,true);renderReading();});
    $('#brief-read-original')?.addEventListener('click',()=>showOriginal());
  } else {
    if(!referenceOnly&&data.walkthrough?.status==='generating'&&!lessonLoader.loading(data))lessonLoader.load(data);
    const options={loading:lessonLoader.loading(data),startedAt:lessonLoader.startedAt(data),configured:state.status.model_configured};
    $('#reading-content').innerHTML=renderLesson(data,options);
    $('#generate-lesson')?.addEventListener('click',()=>{lessonLoader.load(data,true);renderReading();});
    bindCitations($('#reading-content'));
  }
  renderEvidence(data.evidence,state.tab==='lesson' && overview?'guide':'chapter');
  renderCheck();
}
function renderEvidence(evidence,mode='chapter') {
  const linked=mode==='answer' || mode==='guide' || mode==='claim';
  const title={chapter:'章节原文',guide:'导读引用',answer:'回答引用证据',claim:'本段引用',retrieval:'检索到的原文',general:'普通 AI 对话'}[mode];
  $('.evidence-top h2').textContent=title;
  $('#evidence-panel').setAttribute('aria-label',title);
  $('#source-mobile-button').setAttribute('aria-label',`查看${title}`);
  $('#show-sources-button span').textContent=(mode==='answer'||mode==='claim')?'引用与核验':mode==='guide'?'导读引用':'材料说明';
  const caption=$('.evidence-caption');
  caption.textContent=mode==='guide'?'编号对应导读引用。':'';
  caption.hidden=!caption.textContent;
  $('#evidence-list').innerHTML=evidence.length?evidence.map((item,index)=>`<details class="evidence-card" data-evidence-id="${escape(item.id)}" ${index===0?'open':''}><summary><span class="evidence-number">${mode==='guide'?index+1:icon('book')}</span><span class="evidence-heading"><strong>${escape(linked?(item.title.length>65?'引用原文':item.title):'原文片段')}</strong><span>原文 · 第 ${item.start_line}${item.start_line===item.end_line?'':'–'+item.end_line} 行</span></span>${icon('chevron')}</summary><div class="evidence-text">${escape(item.text.replace(/^#{1,6}\s+/gm,'').trim())}</div><button class="evidence-link" data-original="${index}">查看原文 ${icon('arrow')}</button></details>`).join(''):`<div class="empty-state"><p>当前没有可展示的原文片段。</p></div>`;
  $('#evidence-list').querySelectorAll('[data-original]').forEach(button=>{button.innerHTML=`在原文中定位 ${icon('arrow')}`;button.addEventListener('click',()=>showOriginal(evidence[Number(button.dataset.original)]));});
}
function renderCheck(result) {
  if(result?.mode==='general'){
    $('#answer-check').innerHTML=`<h3>本轮未检索原文</h3><div class="check-status warning">${icon('info')}<span>${result.status==='model_error'?'本次回复未完成':'未新增检索 · 未做原文核验'}</span></div><div class="agent-explainer"><p>根据已有聊天上下文回答，其中可能包含之前讨论过的书中观点。勾选“参考本章原文”可为下一轮重新检索和核验。</p></div>`;
    return;
  }
  if(result?.progress){
    const ok=result.status==='verified';
    $('#answer-check').innerHTML=`<h3>本轮内容检查</h3><div class="check-status ${ok?'':'warning'}">${icon(ok?'check':'info')}<span>${ok?'本轮内容已通过 AI 检查':'本轮未完成 · 进度保留'}</span></div><div class="agent-explainer"><strong>原文依据 + 表达反馈</strong><p>检查覆盖原文论断的引用、追问的前提、假设情境的标注，以及反馈是否针对你的实际表达。引用检查由模型完成，仍可能有误。</p><p>教学反馈为 AI 判断；流程进度不代表掌握程度或学习效果。</p></div>`;
    return;
  }
  const status=result?.status || 'existing_material';
  const verified=status==='verified',retrieved=state.content?.evidence?.length>0 || result?.evidence?.length>0;
  const explained=verified || status==='unverified' || status==='partially_verified' || status==='application_only';
  const pending=state.busy && !result;
  if(!result && !pending) {
    const guide=state.tab==='lesson' && state.content?.overview;
    $('#answer-check').innerHTML=`<h3>材料说明</h3><div class="check-status warning">${icon('info')}<span>${guide?'人工导读 · 未经 AI 核验':'已有材料 · 尚未建立逐条引用'}</span></div><div class="agent-explainer"><p>${guide?'导读中的引用可定位到原文。完整教案尚未经过当前核验流程。':'章节原文供你对照阅读，不代表摘要中的每个观点都已找到对应出处。'}打开 AI 学习助手提问后，可查看回答的引用与核验状态。</p></div>`;
    return;
  }
  let message='原文已关联 · 当前教案未核验',kind='warning';
  if(verified){message='讲解已通过原文核验';kind='';}
  else if(status==='retrieval_only'){message='仅原文检索 · 尚未生成讲解';kind='warning';}
  else if(status==='unverified'){message='讲解已生成 · 核验未启用';kind='warning';}
  else if(status==='partially_verified'){message='已核验部分原文观点';kind='warning';}
  else if(status==='application_only'){message='本轮仅提供延伸分析，缺少可核验的原文观点';kind='warning';}
  else if(status==='verification_failed'){message='核验未通过 · 讲解已隐藏';kind='failed';}
  else if(status==='model_error'){message='模型暂不可用 · 请稍后重试';kind='failed';}
  else if(status==='insufficient_evidence'){message='依据不足 · 需要更多原文';kind='warning';}
  if(pending){message=state.status.model_configured?'正在讲解与核验…':'正在寻找本章原文…';kind='';}
  $('#answer-check').innerHTML=`<h3>回答核验</h3><div class="check-steps">${[['原文检索',retrieved],['AI 讲解',explained],['原文核验',verified]].map(([label,done],index)=>`<div class="check-step ${done?'done':''}"><span class="step-dot">${done?icon('check'):index+1}</span><span>${label}</span></div>`).join('')}</div><div class="check-status ${kind}">${icon(verified?'check':'info')}<span>${message}</span></div><div class="agent-explainer"><strong>Teacher + Verifier</strong><p>讲解 Agent 负责解释，核验 Agent 检查原文是否支持每一个论断。依据不足时，保留问题。</p></div>`;
}
function renderAnswerClaims(claims,evidence) {
  const available=new Set(evidence.map(item=>item.id));
  return claims.map(claim=>{
    const ids=[...new Set(claim.evidence_ids ?? [])].filter(id=>available.has(id));
    const citation=ids.length?` <button type="button" class="claim-citation" data-claim-citations="${escape(JSON.stringify(ids))}" aria-controls="evidence-panel" aria-label="查看本段引用的 ${ids.length} 处原文">${icon('book')}原文</button>`:'';
    return `<div class="answer-claim">${escape(claim.text)}${citation}</div>`;
  }).join('');
}
function bindCitations(element,evidence,result) {
  element.querySelectorAll('[data-citation]').forEach(button=>button.addEventListener('click',()=>{
    renderEvidence(evidence || state.content.evidence,evidence?'answer':'guide');
    renderCheck(result);
    setSources(true);
    const detail=[...$('#evidence-list').querySelectorAll('details')].find(item=>item.dataset.evidenceId===button.dataset.citation);
    if(detail){detail.open=true;detail.scrollIntoView({block:'nearest',behavior:'smooth'});}
  }));
  element.querySelectorAll('[data-claim-citations]').forEach(button=>button.addEventListener('click',()=>{
    const ids=new Set(JSON.parse(button.dataset.claimCitations));
    const cited=evidence.filter(item=>ids.has(item.id));
    renderEvidence(cited,'claim');
    renderCheck(result);
    setSources(true);
    $('#evidence-list .evidence-card')?.scrollIntoView({block:'nearest'});
  }));
}
function showOriginal(evidence, currentMaterial=false) {
  if(!state.content)return;
  if(evidence&&!currentMaterial&&savedChats.session?.source_changed){toast('原书已变更，历史引用保留旧证据，请在当前原文中重新查找。');return;}
  setSources(false);selectSidePane('original');
  if(originalPDFReader) {
    if(evidence)originalPDFReader.goToPage(pageForEvidence(state.content,evidence));
    $('#original-pane-scroll').focus({preventScroll:true});
    return;
  }
  $('#original-pane-scroll').querySelectorAll('.highlighted').forEach(line=>line.classList.remove('highlighted'));
  if(evidence) {
    const lines=[...$('#original-pane-scroll').querySelectorAll('[data-source-line]')];
    const matched=lines.filter(line=>Number(line.dataset.sourceLine)>=evidence.start_line && Number(line.dataset.sourceLine)<=evidence.end_line);
    matched.forEach(line=>line.classList.add('highlighted'));
    matched[0]?.scrollIntoView({block:'start',behavior:'smooth'});
  }
  $('#original-pane-scroll').focus({preventScroll:true});
}
function renderSavedTurn(turn,sourceChanged=false){
  const {question,reference_chapter:withChapter,result}=turn,request=state.request;
  const item=document.createElement('div');item.className='conversation-item';
  item.innerHTML=`<div class="question-bubble"><span>${escape(question)}</span></div><div class="answer-card"></div>`;
  if(!result){item.querySelector('.answer-card').innerHTML='<div class="loading-answer"><span class="spinner" aria-hidden="true"></span>正在处理</div><ol class="answer-progress" role="log"></ol>';return item;}
    if(result.status==='greeting'||result.status==='clarification'){
      item.querySelector('.answer-card').innerHTML=`<p>${escape(result.answer)}</p>`;
      return item;
    }
    const general=result.status==='general';
    const plan=result.status==='study_plan';
    const hasSources=withChapter&&result.evidence.length>0;
    let body='';
    if(general||plan)body=`<div class="markdown-body general-answer">${markdown(result.answer)}</div>`;
    else if(result.claims.length) body=renderAnswerClaims(result.claims,result.evidence);
    else body=`<p class="source-retrieval-note">${escape(result.message || '当前材料不足以支持这个回答。')}</p>${result.status==='retrieval_only'&&result.evidence.length?`<div class="retrieved-preview">${escape(result.evidence[0].text)}</div>`:''}`;
    if(result.status==='partially_verified'&&result.message)body+=`<p class="source-retrieval-note">${escape(result.message)}</p>`;
    if(result.application)body+=`<div class="learning-label">AI 延伸</div><div class="markdown-body general-answer">${markdown(result.application)}</div>`;
    item.querySelector('.answer-card').innerHTML=`${body}${result.follow_up?`<p>${escape(result.follow_up)}</p>`:''}${hasSources?`<button class="answer-status-button" type="button">${icon('source')}查看依据</button>`:''}`;
    item.querySelector('.answer-status-button')?.addEventListener('click',()=>{renderEvidence(result.evidence,result.claims.length?'answer':'retrieval');renderCheck(result);setSources(true);});
    if(result.steps?.length){
      const detail=document.createElement('details');detail.className='answer-meta';
      const summary=document.createElement('summary');summary.textContent='执行步骤';
      const steps=document.createElement('ol');steps.className='answer-progress';
      for(const step of result.steps)appendAnswerStep(steps,step);
      detail.append(summary,steps);item.querySelector('.answer-card').append(detail);
    }
    if(result.status==='model_error'){
      const retry=document.createElement('button');retry.type='button';retry.className='retry-question learning-retry';retry.textContent='重新发送这个问题';
      retry.addEventListener('click',()=>{if(state.busy||request!==state.request||learningMode!=='ask'||referenceChapter!==withChapter)return;retry.disabled=true;ask(question);});
      item.querySelector('.answer-card').append(retry);
    }

  if(sourceChanged&&result.evidence.length){const warning=document.createElement('p');warning.className='saved-chat-source-warning';warning.textContent='原书已变更：以下引用为历史证据，请新建会话继续。';item.querySelector('.answer-card').prepend(warning);}
  bindCitations(item,result.evidence,result);return item;
}
function appendAnswerStep(list,step){
  const row=document.createElement('li');row.textContent=step.label;list.append(row);
}
async function ask(question) {
  if(state.busy||!state.content)return;
  question=question.trim();if(!question)return;
  if(learningMode!=='ask')return learn(question);
  if(savedChats.session?.source_changed){$('#question-input').value=question;toast('原书已变更，请新建会话再提问。');return;}
  openChat();$('#chat-welcome').hidden=true;
  const request=state.request,withChapter=referenceChapter;
  savedChats.change({draft:'',reference_chapter:withChapter});
  state.busy=true;state.answer=null;learningControls();
  const item=renderSavedTurn({question,reference_chapter:withChapter,result:null});$('#conversation').append(item);showChatTurnStart(item);
  try{await savedChats.send(question,withChapter,retrievalSettings.mode,step=>{
    if(item.isConnected)appendAnswerStep(item.querySelector('.answer-progress'),step);
  });}
  catch(error){if(request===state.request){$('#question-input').value=question;savedChats.change({draft:question});toast(error.message);}}
  finally{if(request===state.request){state.busy=savedChats.pending;learningControls();if($('#chat-panel').hidden)$('#chat-notification').hidden=false;}}
}
async function learn(text='',action='respond',retry=null){
  if(state.busy||!state.content||learningMode==='ask')return;
  const conversation=currentConversation();if(conversation.progress?.closed)return;
  text=text.trim();if(action==='respond'&&!text)return;
  openChat();$('#chat-welcome').hidden=true;
  const scope=state.request,mode=learningMode;
  const payload=retry||{book_id:state.bookId,chapter_id:state.chapterId,mode,action,text,session_id:conversation.session,revision:conversation.progress?.revision||0,request_id:crypto.randomUUID()};
  state.busy=true;state.answer=null;learningControls();$('#chat-welcome').hidden=true;
  const item=document.createElement('div');item.className='conversation-item';
  item.innerHTML=`<div class="question-bubble"><span>${escape(action==='respond'?text:{hint:'给点提示',explain:'这一步直接讲解',finish:'结束并复盘'}[action])}</span></div><div class="answer-card"><div class="loading-answer"><span class="spinner"></span>正在结合原文，准备${action==='finish'?'复盘':'下一步'}并检查依据…</div></div>`;
  $('#conversation').append(item);showChatTurnStart(item);
  function retryButton(){const button=document.createElement('button');button.className='learning-retry';button.textContent='重试这一轮';button.dataset.revision=String(payload.revision);button.addEventListener('click',()=>{if(!state.busy&&currentConversation()===conversation&&(conversation.progress?.revision||0)===payload.revision){button.disabled=true;learn(text,action,{...payload,session_id:conversation.session});}});item.querySelector('.answer-card').append(button);}
  try{
    const result=await api('/api/learn',payload);
    if(scope!==state.request||mode!==learningMode)return;
    conversation.session=result.session_id;conversation.progress=result.progress;conversation.answer=result;state.answer=result;
    const card=item.querySelector('.answer-card');
    if(result.status!=='verified'){
      card.innerHTML=`<p>${escape(result.message || '这轮尚未完成。')}</p>`;retryButton();
    }else{
      const facts=renderAnswerClaims(result.claims,result.evidence);
      const feedback=result.feedback.map(f=>`<div class="learning-feedback"><blockquote>你说：“${escape(f.quote)}”</blockquote><p>${escape(f.note)}</p></div>`).join('');
      const recap=result.recap?`<div class="learning-recap"><h4>${mode==='debate'?'观点修订卡':'本次练习复盘'}</h4><dl><dt>${mode==='debate'?'最初的立场':'最初的表达'}</dt><dd>${escape(result.recap.initial)}</dd>${result.recap.answers>1?`<dt>最后一次表达</dt><dd>${escape(result.recap.latest)}</dd>`:''}</dl></div>`:'';
      card.innerHTML=`${feedback}${facts}${result.scenario?`<div class="learning-scenario"><small>假设情境</small>${escape(result.scenario)}</div>`:''}${result.question?`<div class="learning-question">${escape(result.question)}</div>`:''}${recap}<button type="button" class="answer-status-button">${icon('source')}查看依据</button>`;
      card.querySelector('.answer-status-button').addEventListener('click',()=>{renderEvidence(result.evidence,result.claims.length?'answer':'chapter');renderCheck(result);setSources(true);});
      bindCitations(item,result.evidence,result);
    }
    renderEvidence(result.evidence,result.claims.length?'answer':'retrieval');renderCheck(result);
    if(!$('#chat-panel').hidden)revealChatAnswer(card);
  }catch(error){if(scope===state.request&&mode===learningMode){item.querySelector('.answer-card').textContent=error.message;retryButton();toast(error.message);}}
  finally{if(scope===state.request){state.busy=false;learningControls();if($('#chat-panel').hidden)$('#chat-notification').hidden=false;}}
}
function renderLibrary() {
  $('#library-summary').textContent=`${state.books.length} 本书`;
  $('#book-grid').innerHTML=state.books.map(book=>`<button class="book-card ${escape(book.color)}" data-book="${escape(book.id)}"><div class="book-details"><h3>${escape(book.title)}</h3><p>${escape(book.author)}</p><div class="book-bottom"><span>${book.chapter_count} ${book.import_info?.format==='pdf'?'个阅读单元':'个章节'}</span>${icon('arrow')}</div></div></button>`).join('');
  $('#book-grid').querySelectorAll('[data-book]').forEach(button=>button.addEventListener('click',()=>openBook(button.dataset.book,button.dataset.book==='wealth'?2:1)));
}
const dateText=value=>new Date(value).toLocaleString('zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
async function renderNotes() {
  const notes=await api('/api/notes');$('#note-count').textContent=notes.length || '';
  $('#notes-list').innerHTML=notes.length?notes.map(note=>`<article class="note-card"><h3>${escape(note.title)}</h3><p>${escape(note.body)}</p><footer><span>${dateText(note.created_at)}</span><button data-note-book="${escape(note.book_id)}" data-note-chapter="${note.chapter_id}">回到这一章 →</button></footer></article>`).join(''):`<div class="empty-state">${icon('note')}<h3>第一条笔记，留给一个好想法。</h3><p>在学习空间点击“记一笔”，写下自己的理解。</p></div>`;
  $('#notes-list').querySelectorAll('[data-note-book]').forEach(button=>button.addEventListener('click',()=>openBook(button.dataset.noteBook,Number(button.dataset.noteChapter))));
}
async function renderActivity() {
  const rows=await api('/api/activity');
  const kinds={import:'导入书籍',note:'保存笔记',search:'原文检索',ask:'AI 问答',learn:'交互练习'};
  const statusNames={retrieval_only:'仅检索原文',verified:'讲解已核验',unverified:'讲解未核验',insufficient_evidence:'依据不足',verification_failed:'核验未通过',model_error:'生成未完成'};
  $('#activity-list').innerHTML=rows.length?rows.map(row=>`<div class="activity-row"><span class="activity-icon">${icon(row.kind==='note'?'note':row.kind==='import'?'upload':'search')}</span><div><h3>${escape(row.title)}</h3><p>${kinds[row.kind] || '学习活动'}${row.detail?' · '+escape(statusNames[row.detail] || row.detail):''}</p></div><time datetime="${escape(row.created_at)}">${dateText(row.created_at)}</time></div>`).join(''):`<div class="empty-state">${icon('activity')}<h3>从一个问题开始。</h3><p>你的原文检索、提问与笔记会真实地记录在这里。</p></div>`;
}
function openNote(excerpt='') {
  if(!state.content)return;
  $('#note-context').textContent=`${state.content.book.title} / ${state.content.chapter.short_title}`;
  const input=$('#note-input');
  const quote=excerpt?`阅读摘录\n${excerpt}\n\n`:'';
  if(quote.length>input.maxLength)return toast('选中的文字太长，请缩短选区后再记笔记。');
  input.value=quote||(state.answer?.recap?`${learningModes[learningMode].name} · 练习复盘\n\n最初表达：${state.answer.recap.initial}\n\n最后表达：${state.answer.recap.latest}\n\n${state.answer.feedback.map(f=>`关于“${f.quote}”：${f.note}`).join('\n')}\n\n${state.answer.claims.map(c=>c.text).join('\n')}\n\n练习记录，不代表掌握评定。`:state.answer?.claims?.map(claim=>claim.text).join('\n\n') || '');
  $('#note-dialog').showModal();input.focus();
  if(excerpt)input.setSelectionRange(input.value.length,input.value.length);
}
const resetReadingSelection=installReadingSelection({
  root:$('#reading-content'),scroller:$('#reading-scroll'),toolbar:$('#reading-selection'),
  enabled:()=>state.view==='study'&&Boolean(state.content)&&!$('#reading-content').hidden
    &&!$('#main-panel').inert&&!document.querySelector('dialog[open]'),
  onAction:(action,{text,evidenceId})=>{
    if(action==='ask'){
      const material=state.tab==='summary'?'本节通览':'本节精读';
      const question=`我在${material}里读到这段：\n“${text}”\n\n请用通俗的话解释一下。`;
      if(question.length>$('#question-input').maxLength)return toast('选中的文字太长，请缩短选区后再提问。');
      draftReadingQuestion(question);
    } else if(action==='note')openNote(text);
    else {
      const data=state.content;
      const sources=state.tab==='summary'?data.brief?.evidence:data.walkthrough?.status==='ready'?data.walkthrough.evidence:data.evidence;
      const evidence=evidenceId?sources?.find(item=>item.id===evidenceId):undefined;
      showOriginal(evidence,true);
      if(!evidence)toast('已打开本章原文，所选文字暂无可定位的出处。');
    }
  }
});
let searchRequest=0;
async function performSearch(query) {
  if(!query.trim())return;
  const request=++searchRequest,bookId=state.bookId;
  $('#search-title').textContent=`“${query}” 的线索`;
  $('#search-results').innerHTML='<div class="loading-answer"><span class="spinner"></span>正在查找书籍与原文…</div>';
  $('#search-dialog').showModal();
  try {
    const matchingBooks=state.books.filter(book=>(book.title+' '+book.english_title+' '+book.author).toLowerCase().includes(query.toLowerCase()));
    const matchingChapters=state.chapters.filter(chapter=>chapter.title.includes(query));
    const results=await api('/api/search',{book_id:bookId,query});
    if(request!==searchRequest||!$('#search-dialog').open)return;
    $('#search-results').innerHTML=matchingBooks.map(book=>`<div class="search-result"><h3>${escape(book.title)}</h3><p>${escape(book.author)}</p><button data-search-book="${escape(book.id)}">打开这本书 →</button></div>`).join('')+matchingChapters.map(chapter=>`<div class="search-result"><h3>${escape(chapter.title)}</h3><button data-search-chapter="${chapter.id}">打开这一章 →</button></div>`).join('')+results.evidence.map(item=>`<div class="search-result"><h3>${escape(item.title)} · 第 ${item.start_line}–${item.end_line} 行</h3><p>${escape(item.text)}</p></div>`).join('');
    if(!$('#search-results').innerHTML)$('#search-results').innerHTML='<div class="empty-state"><h3>还没有找到这条线索。</h3><p>试试书名、章节名，或原文中的关键词。</p></div>';
    $('#search-results').querySelectorAll('[data-search-book]').forEach(button=>button.addEventListener('click',()=>{$('#search-dialog').close();openBook(button.dataset.searchBook,button.dataset.searchBook==='wealth'?2:1);}));
    $('#search-results').querySelectorAll('[data-search-chapter]').forEach(button=>button.addEventListener('click',()=>{$('#search-dialog').close();openBook(bookId,Number(button.dataset.searchChapter));}));
  }catch(error){if(request===searchRequest&&$('#search-dialog').open)$('#search-results').textContent=error.message;}
}
$('#atlas-home-link').addEventListener('click',event=>{
  if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  event.preventDefault();
  showView('home');
  $('#atlas-title').focus();
});
document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>{
  if(button.dataset.view==='study'&&!state.content){openBook(state.bookId,state.chapterId);return;}
  showView(button.dataset.view);
}));
function openBookOverview(mode='outline'){
  if(!state.content||state.loadingChapter)return;
  beforeOutlineScroll=$('#reading-scroll').scrollTop;
  showView('outline');
  bookOutline.show(state.content.book,state.chapters,mode);
}
$('#book-outline-open').addEventListener('click',()=>openBookOverview());
$('#previous-chapter').addEventListener('click',()=>navigateChapter(-1));
$('#next-chapter').addEventListener('click',()=>navigateChapter(1));
$('#chapter-picker').addEventListener('change',event=>{if(!state.loadingChapter)openBook(state.bookId,Number(event.target.value));});
document.addEventListener('keydown',event=>{
  if(event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey)return;
  if(event.key!=='[' && event.key!==']')return;
  if(state.view!=='study' || state.loadingChapter || !state.content || document.querySelector('dialog[open]') || $('#main-panel').inert)return;
  if(event.target.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'))return;
  event.preventDefault();navigateChapter(event.key==='['?-1:1);
});
function openReadingTab(tab) {
  state.tab=tab;
  renderReading();
  $('#reading-scroll').scrollTop=0;
}
document.querySelectorAll('[data-tab]').forEach(button=>button.addEventListener('click',()=>openReadingTab(button.dataset.tab)));
$('#reading-content').addEventListener('click',event=>{
  const button=event.target.closest('button');
  if(!button)return;
  if(button.dataset.readingQuestion)draftReadingQuestion(button.dataset.readingQuestion,button.dataset.readingMode==='socratic'?'socratic':'ask');
  else if(button.hasAttribute('data-open-lesson')){
    openReadingTab('lesson');
    const evidence=button.dataset.lessonSection;
    const lesson=evidence&&[...$('#reading-content').querySelectorAll('.lesson-section[data-reading-evidence]')]
      .find(section=>section.dataset.readingEvidence===evidence);
    const heading=lesson&&lesson.querySelector('h2');
    if(heading){
      heading.tabIndex=-1;
      heading.focus({preventScroll:true});
      heading.scrollIntoView({block:'start'});
    } else $('[data-tab="lesson"]').focus({preventScroll:true});
  } else if(button.dataset.lessonEvidence) {
    const evidence=state.content?.walkthrough?.evidence.find(item=>item.id===button.dataset.lessonEvidence);
    if(evidence)showOriginal(evidence,true);
  }
});
document.querySelectorAll('[data-study-mode]').forEach(button=>button.addEventListener('click',()=>{
  if(state.loadingChapter||!state.content||button.dataset.studyMode===state.mode)return;
  const scroll=$('#reading-scroll');
  if(state.mode==='chinese')state.chineseScroll=scroll.scrollTop;
  state.mode=button.dataset.studyMode;saveReading();renderReading();
  scroll.scrollTop=state.mode==='chinese'?(state.chineseScroll||0):0;
}));
document.querySelectorAll('[data-close]').forEach(button=>button.addEventListener('click',()=>document.getElementById(button.dataset.close).close()));
const bookStudyMenu=$('#book-study-menu');
bookStudyMenu.addEventListener('toggle',()=>{
  if(bookStudyMenu.open)return;
  $('#book-study-instructions').hidden=true;
  $('#book-study-status').hidden=true;
});
document.addEventListener('click',event=>{
  if(bookStudyMenu.open&&!bookStudyMenu.contains(event.target))bookStudyMenu.open=false;
});
bookStudyMenu.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||!bookStudyMenu.open)return;
  event.preventDefault();
  bookStudyMenu.open=false;
  $('#book-study-open').focus();
});
$('#book-study-copy').addEventListener('click',async ()=>{
  const url=$('#book-study-download').href;
  const instructions=`请为当前项目安装 Easy-Reading 的 book-study Skill。优先使用我附上的 book-study.zip；如果没有附件，请从 ${url} 获取。若该地址在你的环境不可访问，请让我上传 ZIP。

请解压并保留 book-study 文件夹的完整结构，包括 SKILL.md 和 references/。安装到当前客户端支持的项目级 Skill 目录。可以用这句开始：「用 book-study 读我上传的这一章，先做通览，再用『我来讲』检查我的理解。」`;
  const status=$('#book-study-status');
  try{
    await navigator.clipboard.writeText(instructions);
    if(!bookStudyMenu.open)return;
    status.textContent='已复制安装指令。';
  }catch{
    if(!bookStudyMenu.open)return;
    const field=$('#book-study-instructions');
    field.value=instructions;
    field.hidden=false;
    field.focus();
    field.select();
    status.textContent='请手动复制选中的安装指令。';
  }
  status.hidden=false;
});
document.querySelectorAll('dialog').forEach(dialog=>dialog.addEventListener('click',event=>{if(event.target===dialog&&dialog.getAttribute('aria-busy')!=='true'){const bounds=dialog.getBoundingClientRect();if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)dialog.close();}}));
$('#menu-button').addEventListener('click',()=>$('#workspace').classList.toggle('menu-open'));
$('#source-mobile-button').addEventListener('click',()=>setSources(true));
$('#evidence-close').addEventListener('click',()=>setSources(false));
$('#drawer-backdrop').addEventListener('click',()=>setSources(false));
$('#show-sources-button').addEventListener('click',()=>{if(state.view!=='study')showView('study');setSources(!$('#workspace').classList.contains('sources-open'));$('#evidence-panel').scrollTop=0;});
$('#study-side-toggle').addEventListener('click',toggleSidePane);
document.querySelectorAll('[data-side-pane]').forEach(button=>button.addEventListener('click',()=>selectSidePane(button.dataset.sidePane)));
$('#study-side-close').addEventListener('click',closeSidePane);
$('#study-side-backdrop').addEventListener('click',closeSidePane);
$('#reset-widths-button').addEventListener('click',()=>{columns.reset();toast('栏宽已恢复默认。');});
document.addEventListener('keydown',event=>{
  if(event.defaultPrevented || event.key!=='Escape' || document.querySelector('dialog[open]'))return;
  if($('#workspace').classList.contains('sources-open'))setSources(false);
  else if(activeSidePane&&(!dockedSidePane.matches||$('#study-side-panel').contains(document.activeElement)))closeSidePane();
});
$('#save-note-button').addEventListener('click',()=>openNote());
document.querySelectorAll('[data-learning-mode]').forEach(button=>button.addEventListener('click',()=>switchLearningMode(button.dataset.learningMode)));
$('#reference-chapter').addEventListener('change',event=>{if(state.busy)return;referenceChapter=event.target.checked;savedChats.change({reference_chapter:referenceChapter});learningControls();});
document.querySelectorAll('[data-learning-action]').forEach(button=>button.addEventListener('click',()=>learn('',button.dataset.learningAction)));
$('#learning-reset').addEventListener('click',()=>{if(state.busy)return;modeConversations[chatConversationKey(learningMode,referenceChapter)]={nodes:[],draft:'',answer:null,session:null,progress:null,history:[]};$('#conversation').replaceChildren();$('#question-input').value='';state.answer=null;learningControls();$('#chat-scroll').scrollTop=0;$('#question-input').focus();renderEvidence(state.content?.evidence||[],'chapter');renderCheck();});
$('#ask-form').addEventListener('submit',event=>{event.preventDefault();if(state.busy || ((learningMode!=='ask'||referenceChapter)&&!state.content))return;const input=$('#question-input');const question=input.value;input.value='';input.style.height='';ask(question);});
$('#question-input').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();$('#ask-form').requestSubmit();}});
$('#question-input').addEventListener('input',event=>{if(learningMode==='ask')savedChats.change({draft:event.target.value});event.target.style.height='auto';event.target.style.height=Math.min(100,event.target.scrollHeight)+'px';});
$('#search-form').addEventListener('submit',event=>{event.preventDefault();performSearch($('#library-search').value.trim());});
$('#note-form').addEventListener('submit',async event=>{event.preventDefault();const body=$('#note-input').value;const button=$('#note-submit');button.disabled=true;try{await api('/api/notes',{book_id:state.bookId,chapter_id:state.chapterId,body});$('#note-dialog').close();toast('笔记已保存在本地。');await renderNotes();}catch(error){toast(error.message);}finally{button.disabled=false;}});
const importDialog=$('#book-import-dialog'),importForm=$('#book-import-form'),bookUpload=$('#book-upload');
const importFeedback=$('#book-import-feedback'),importConfirm=$('#book-import-confirm');
const importQuery=$('#import-book-query'),zlibraryLink=$('#import-book-zlibrary');
function updateImportSearch() {
  const title=importQuery.value.trim();
  zlibraryLink.href=title?new URL(`/s/${encodeURIComponent(title)}`,zlibraryLink.href).href:new URL('/',zlibraryLink.href).href;
}
importQuery.addEventListener('input',updateImportSearch);
$('#import-book-weread').addEventListener('click',()=>openWereadSearch(importQuery.value.trim()));
let importingBook=false, importAtlasId;
function openImportDialog(book) {
  if(importingBook||importDialog.open)return;
  importAtlasId=book?.id;
  importForm.reset();
  importQuery.value=book?.title||'';
  updateImportSearch();
  importFeedback.textContent=book?`导入《${book.title}》的本地文件，即可开始阅读。`:'';
  importConfirm.disabled=true;
  importDialog.showModal();
}
for(const id of ['import-button','library-import-button'])$(`#${id}`).addEventListener('click',()=>openImportDialog());
async function finishBookImport(book, atlasId) {
  if(atlasId){
    try{localStorage.setItem(`educator-atlas-edition:${atlasId}`,book.id);}catch{toast('书籍已导入，地图关联未能保存。');}
  }
  await refreshState();
  await openBook(book.id,undefined,undefined,undefined,{});
}
function checkBookFile(file){
  if(!file)return '';
  const isPDF=/\.pdf$/i.test(file.name);
  if(!/\.(md|txt|pdf|epub|docx)$/i.test(file.name))return '请选择 MD、TXT、PDF、EPUB 或 DOCX。';
  if(!file.size)return '所选文件为空。';
  if(file.size>(isPDF?PDF_FILE_LIMIT:25*1024*1024))return isPDF?'PDF 最大为 100 MB。':'文件最大为 25 MB。';
  return '';
}
bookUpload.addEventListener('change',()=>{
  importFeedback.textContent=checkBookFile(bookUpload.files[0]);
  importConfirm.disabled=importingBook||!bookUpload.files.length||Boolean(importFeedback.textContent);
});
importDialog.addEventListener('cancel',event=>{if(importingBook)event.preventDefault();});
importForm.addEventListener('submit',async event=>{
  event.preventDefault();
  const file=bookUpload.files[0];
  if(importingBook||!file)return;
  const error=checkBookFile(file);
  if(error){importFeedback.textContent=error;return;}
  const isPDF=/\.pdf$/i.test(file.name);
  const atlasId=importAtlasId;
  const generationMode=new FormData(importForm).get('generation_mode');
  const controls=[bookUpload,$('#book-generation-options'),importConfirm,...importDialog.querySelectorAll('[data-close]')];
  importingBook=true;
  importDialog.setAttribute('aria-busy','true');
  controls.forEach(control=>control.disabled=true);
  importFeedback.textContent='正在导入…';
  try{
    if(isPDF){
      importDialog.close();
      await pdfImport.startFile(file,generationMode,atlasId?jobId=>{
        try{localStorage.setItem(`educator-atlas-pdf:${jobId}`,atlasId);}catch{}
      }:undefined);
      return;
    }
    const bytes=new Uint8Array(await file.arrayBuffer());let binary='';
    for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));
    const payload={filename:file.name,content_base64:btoa(binary),generation_mode:generationMode};
    const book=await api('/api/books',payload);
    importDialog.close();
    await finishBookImport(book,atlasId);
    toast(book.import_info?.warnings?.length?'已导入，部分内容未提取；请查看正文上方的提示。':'书籍已导入，可以开始阅读与检索。');
  }catch(error){if(importDialog.open)importFeedback.textContent=error.message;else toast(error.message);}
  finally{importingBook=false;importDialog.removeAttribute('aria-busy');controls.forEach(control=>control.disabled=false);}
});
const wereadDialog=$('#weread-dialog'),wereadStatus=$('#weread-status'),wereadResults=$('#weread-results');
const wereadSettings=$('#weread-settings'),wereadKey=$('#weread-key'),wereadSave=$('#weread-save-key');
const wereadSettingsStatus=$('#weread-settings-status');
let wereadRequest=0;
function openWereadSearch(title) {
  $('#weread-query').value=title;
  $('#weread-search').disabled=false;wereadStatus.textContent='';wereadResults.replaceChildren();
  wereadSettings.open=false;wereadSettingsStatus.hidden=true;wereadKey.value='';
  wereadDialog.showModal();
}
$('#weread-open').addEventListener('click',()=>{
  if(state.content)openWereadSearch(state.content.book.title);
});
wereadDialog.addEventListener('close',()=>{wereadRequest++;wereadKey.value='';});
$('#weread-settings-form').addEventListener('submit',async event=>{
  event.preventDefault();
  if(wereadSave.disabled)return;
  wereadSave.disabled=true;wereadSettingsStatus.hidden=true;
  const pending=api('/api/weread/settings',{api_key:wereadKey.value.trim()});
  wereadKey.value='';
  try{
    await pending;
    wereadSettings.open=false;
    wereadStatus.textContent='密钥已保存，可以搜索。';
  }catch(error){
    wereadSettingsStatus.textContent=error.message;
    wereadSettingsStatus.hidden=false;
  }finally{wereadSave.disabled=false;}
});
$('#weread-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const query=$('#weread-query').value.trim();if(!query)return;
  const request=++wereadRequest,search=$('#weread-search');
  search.disabled=true;wereadResults.replaceChildren();wereadStatus.textContent='正在搜索…';
  try{
    const result=await api('/api/weread/search',{query});
    if(request!==wereadRequest)return;
    if(result.status==='unconfigured'||result.status==='unauthorized'){
      wereadSettings.open=true;
      wereadStatus.textContent=result.status==='unauthorized'?'微信读书拒绝授权，请检查或更换密钥。':'保存微信读书 API Key 后即可搜索。';
    }else if(result.status!=='ok')wereadStatus.textContent='微信读书暂时无法返回结果，请稍后重试。';
    else {
      wereadStatus.textContent=result.books.length?'选择对应版本，在微信读书打开。':'没有找到对应书籍。';
      for(const book of result.books){
        const item=document.createElement('li'),link=document.createElement('a');
        link.href=book.url;link.target='_blank';link.rel='noopener noreferrer';
        link.textContent=[book.title,book.author].filter(Boolean).join(' · ');item.append(link);wereadResults.append(item);
      }
    }
  }catch(error){if(request===wereadRequest)wereadStatus.textContent=error.message;}
  finally{if(request===wereadRequest)search.disabled=false;}
});
async function init() {
  showView('home');
  try {await refreshState();if(!state.books.some(book=>book.id===state.bookId)){state.bookId='wealth';state.chapterId=2;}await renderNotes();await pdfImport.resume();}
  catch(error){toast('本地服务暂不可用，请刷新页面。');$('#reading-content').innerHTML=`<div class="empty-state"><h3>学习空间正在等待连接。</h3><p>${escape(error.message)}</p></div>`;}
}
init();
