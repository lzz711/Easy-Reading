import test from 'node:test';
import assert from 'node:assert/strict';
import {installSavedChats} from '../frontend/saved-chats.js';

const clone=value=>JSON.parse(JSON.stringify(value));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
function setup(){
  const elements=new Map();
  class Element{constructor(){this.listeners={};this.value='';}addEventListener(name,fn){this.listeners[name]=fn;}setAttribute(){}focus(){}}
  globalThis.document={addEventListener(){},querySelector(selector){if(!elements.has(selector))elements.set(selector,new Element());return elements.get(selector);}};
  globalThis.window={addEventListener(){}};
  const data=new Map();globalThis.localStorage={getItem:key=>data.get(key)||null,setItem:(key,v)=>data.set(key,v),removeItem:key=>data.delete(key)};
  let scope={book_id:'book',chapter_id:1};
  const session={id:'session1',...scope,title:'对话',draft:'',reference_chapter:true,edit_revision:0,turns:[]};
  const calls=[],restored=[];
  const api=async(path,payload)=>{
    calls.push([path,clone(payload??null)]);
    if(path.startsWith('/api/conversations?'))return [{id:session.id}];
    if(path.endsWith('/settings')){assert.equal(payload.edit_revision,session.edit_revision);Object.assign(session,payload,{edit_revision:session.edit_revision+1});}
    return clone(session);
  };
  const options={api,scope:()=>scope,restore:s=>restored.push(clone(s)),busy:()=>{},notify:()=>{},openChapter:()=>{}};
  return {elements,data,session,calls,restored,options,setScope:value=>{scope=value;}};
}

test('drafts and reference switch save together; leaving immediately flushes the journal',async()=>{
  const env=setup(),controller=installSavedChats(env.options);await controller.forChapter();
  controller.change({draft:'尚未发送',reference_chapter:false});
  await controller.beforeLeave();
  assert.equal(env.session.draft,'尚未发送');assert.equal(env.session.reference_chapter,false);
  assert.equal(controller.session,null);
  assert.equal(env.data.has('educator-chat-draft:session1'),false);
});

test('failed saves retain a local draft across reload without deleting server messages',async()=>{
  const env=setup(),base=env.options.api,controller=installSavedChats({...env.options,api:async(path,payload)=>{if(path.endsWith('/settings'))throw new Error('offline');return base(path,payload);}});await controller.forChapter();
  controller.change({draft:'断网时的草稿'});
  await assert.rejects(controller.flush(),/offline/);
  // Same journal is available to a fresh page, even without a successful flush.
  const second=installSavedChats(env.options);
  await second.forChapter();assert.equal(second.session.draft,'断网时的草稿');assert.equal(env.session.draft,'');
  await assert.rejects(controller.beforeLeave(),/offline/);await second.beforeLeave();
});

test('late chapter loads cannot replace the active chapter conversation',async()=>{
  const env=setup(),first=deferred();let queries=0;
  const controller=installSavedChats({...env.options,api:async path=>{if(path.includes('?')){queries++;return queries===1?first.promise:[{id:'session2'}];}return {...clone(env.session),id:'session2',chapter_id:2};}});
  const old=controller.forChapter();env.setScope({book_id:'book',chapter_id:2});await controller.forChapter();first.resolve([{id:'session1'}]);await old;
  assert.equal(controller.session.id,'session2');assert.equal(env.restored.length,1);
});

test('a late new conversation cannot replace a chapter opened while creation was pending',async()=>{
  const env=setup(),created=deferred(),entered=deferred(),base=env.options.api;
  const controller=installSavedChats({...env.options,api:async(path,payload)=>{
    if(path==='/api/conversations'){entered.resolve();return created.promise;}
    if(path.includes('chapter_id=2'))return [{id:'session2'}];
    if(path==='/api/conversations/session2')return {...clone(env.session),id:'session2',chapter_id:2};
    return base(path,payload);
  }});
  await controller.forChapter();
  const creating=env.elements.get('#saved-chat-new').listeners.click();await entered.promise;
  await controller.beforeLeave();env.setScope({book_id:'book',chapter_id:2});await controller.forChapter();
  created.resolve({...clone(env.session),id:'old-chapter-new-session'});await creating;
  assert.equal(controller.session.id,'session2');
  assert.equal(controller.session.chapter_id,2);await controller.beforeLeave();
});

test('a draft typed while the model is replying survives adoption of a stale response',async t=>{
  const env=setup(),reply=deferred(),entered=deferred();
  t.mock.method(globalThis,'fetch',async path=>{
    assert.equal(path,'/api/conversations/session1/send');
    entered.resolve();
    return Response.json(await reply.promise);
  });
  const controller=installSavedChats(env.options);
  await controller.forChapter();const sending=controller.send('问题',true,'bm25');await entered.promise;
  const stale=clone(env.session);controller.change({draft:'下一个问题'});await controller.flush();
  reply.resolve(stale);await sending;
  // The save completed before the model response: use the journal/revision
  // guard rather than allowing that old response to clear the next draft.
  assert.equal(controller.session.draft,'下一个问题');
  controller.change({draft:'再次编辑'});await controller.flush();assert.equal(env.session.draft,'再次编辑');
  await controller.beforeLeave();
});

test('restoring a pending reply polls its saved result without submitting another model request',async()=>{
  const env=setup();env.session.turns=[{status:'pending',result:null}];
  const controller=installSavedChats(env.options);await controller.forChapter();assert.equal(controller.pending,true);
  env.session.turns[0]={status:'complete',result:{status:'general',answer:'后台完成'}};
  await new Promise(resolve=>setTimeout(resolve,1900));
  assert.equal(controller.pending,false);assert.equal(controller.session.turns[0].result.answer,'后台完成');
  assert.ok(!env.calls.some(([path])=>path.endsWith('/send')));await controller.beforeLeave();
});

test('a pending reply automatically recovers after polling loses its connection',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const env=setup(),base=env.options.api;env.session.turns=[{status:'pending',result:null}];let gets=0;
  const controller=installSavedChats({...env.options,api:async(path,payload)=>{if(path==='/api/conversations/session1'&&++gets===2)throw new Error('offline');return base(path,payload);}});
  await controller.forChapter();t.mock.timers.tick(1800);await new Promise(resolve=>setImmediate(resolve));
  env.session.turns[0]={status:'complete',result:{status:'general',answer:'恢复后的回复'}};
  t.mock.timers.tick(3600);await new Promise(resolve=>setImmediate(resolve));
  assert.equal(controller.pending,false);assert.equal(controller.session.turns[0].result.answer,'恢复后的回复');
  assert.ok(!env.calls.some(([path])=>path.endsWith('/send')));await controller.beforeLeave();
});

test('a recovered stale draft cannot silently overwrite edits from another page',async()=>{
  const env=setup();env.session.edit_revision=2;env.session.draft='另一页面的新草稿';
  env.data.set('educator-chat-draft:session1',JSON.stringify({draft:'本页旧草稿',reference_chapter:true,base_revision:0}));
  const controller=installSavedChats(env.options);await controller.forChapter();
  await assert.rejects(controller.flush());assert.equal(env.session.draft,'另一页面的新草稿');assert.equal(controller.session.draft,'本页旧草稿');
  controller.change({draft:'用户重新编辑确认的草稿'});await controller.flush();assert.equal(env.session.draft,'用户重新编辑确认的草稿');await controller.beforeLeave();
});
