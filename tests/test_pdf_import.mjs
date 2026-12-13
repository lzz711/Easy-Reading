import test from 'node:test';
import assert from 'node:assert/strict';
import {installPDFImport,parseReadingUnits,pdfFingerprint} from '../frontend/pdf-import.js';

const clone=value=>JSON.parse(JSON.stringify(value));
function setup(){
  const elements=new Map(),storage=new Map(),warnings=[];
  class Element{
    constructor(){this.listeners={};this.value='';this.open=false;this.textContent='';}
    addEventListener(name,fn){this.listeners[name]=fn;}
    replaceChildren(){} removeAttribute(){} showModal(){this.open=true;} close(){this.open=false;}
  }
  globalThis.document={querySelector(selector){if(!elements.has(selector))elements.set(selector,new Element());return elements.get(selector);},createElement:()=>new Element()};
  globalThis.window={addEventListener(){}};
  globalThis.localStorage={getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)};
  storage.set('educator-pdf-import','job1');
  const job={id:'job1',generation:'generation1',filename:'scan.pdf',status:'review',message:'请校对',pages:[{number:1,text:'原始识别',method:'ocr'},{number:2,text:'第二页',method:'ocr'}]};
  const options={api:async()=>clone(job),toast:message=>warnings.push(message),onImported:async()=>{}};
  return {elements,storage,warnings,job,options};
}

test('PDF corrections and current page recover after refresh before confirmation',async()=>{
  const env=setup();await installPDFImport(env.options).resume();
  const text=env.elements.get('#pdf-page-text');text.value='已经人工校正的名字';text.listeners.input();
  const picker=env.elements.get('#pdf-page-picker');picker.value='1';picker.listeners.change();
  text.value='第二页也已校正';text.listeners.input();
  await installPDFImport(env.options).resume();
  assert.equal(picker.value,'1');assert.equal(text.value,'第二页也已校正');
  picker.value='0';picker.listeners.change();assert.equal(text.value,'已经人工校正的名字');
});

test('PDF corrections from a previous OCR generation are not applied to new text',async()=>{
  const env=setup();await installPDFImport(env.options).resume();
  const text=env.elements.get('#pdf-page-text');text.value='旧校对稿';text.listeners.input();
  env.job.generation='generation2';env.job.pages[0].text='重新识别的新内容';
  await installPDFImport(env.options).resume();assert.equal(text.value,'重新识别的新内容');
});

test('PDF draft storage failures remain visible instead of claiming successful autosave',async()=>{
  const env=setup();await installPDFImport(env.options).resume();
  globalThis.localStorage.setItem=()=>{throw new Error('quota exceeded');};
  const text=env.elements.get('#pdf-page-text');text.value='仍在当前页面的校对稿';text.listeners.input();
  assert.equal(text.value,'仍在当前页面的校对稿');
  assert.match(env.elements.get('#pdf-draft-status').textContent,/未.*保存|无法.*保存/);
  assert.ok(env.warnings.length);
});

test('a temporary connection failure preserves the PDF task and retries recovery',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const env=setup();let attempts=0;
  const controller=installPDFImport({...env.options,api:async()=>{if(++attempts===1)throw new Error('offline');return clone(env.job);}});
  await controller.resume();assert.equal(env.storage.get('educator-pdf-import'),'job1');
  t.mock.timers.tick(3000);await new Promise(resolve=>setImmediate(resolve));
  assert.equal(env.elements.get('#pdf-page-text').value,'原始识别');assert.equal(attempts,2);
});

test('reading directories use ordered PDF pages and reject missing opening text',()=>{
  assert.deepEqual(parseReadingUnits('1 | 封面\n19 | 前言\n35 | 第一章',797),[{page:1,title:'封面'},{page:19,title:'前言'},{page:35,title:'第一章'}]);
  for(const text of ['2 | 第一章','1 | a\n1 | b','1 | a\n99 | b','wrong'])assert.throws(()=>parseReadingUnits(text,10));
});

test('PDF upload resumes acknowledged server bytes after a lost response',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const env=setup();env.storage.clear();
  const bytes=new Uint8Array(2*1024*1024+50);bytes.set(new TextEncoder().encode('%PDF-1.7'));
  const file=new File([bytes],'long.pdf',{lastModified:123});let server=null,drop=true;const offsets=[];
  const api=async(path,payload)=>{
    if(path==='/api/pdf-uploads'){server={...clone(env.job),...payload,id:'upload1',status:'uploading',uploaded_bytes:0};return clone(server);}
    if(path.endsWith('/upload')){offsets.push(payload.offset);server.uploaded_bytes+=Buffer.from(payload.content_base64,'base64').length;if(drop){drop=false;throw new Error('lost response');}return clone(server);}
    if(path.endsWith('/finish-upload')){server.status='processing';return clone(server);}
    return clone(server);
  };
  await installPDFImport({...env.options,api}).startFile(file);assert.equal(server.uploaded_bytes,2*1024*1024);
  await installPDFImport({...env.options,api}).startFile(file);
  assert.deepEqual(offsets,[0,2*1024*1024]);assert.equal(server.uploaded_bytes,file.size);
  assert.equal(server.status,'processing');
  assert.equal((await pdfFingerprint(file)).length,64);
});
