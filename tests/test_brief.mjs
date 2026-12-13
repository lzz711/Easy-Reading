import test from 'node:test';
import assert from 'node:assert/strict';
import {renderBrief,renderBriefInfo,createMaterialLoader} from '../frontend/brief.js';
const chapter=()=>({book:{id:'a'},chapter:{id:1,title:'title'},original:'RAW TRANSCRIPT MUST NEVER BE A BRIEF'});

test('missing and failed briefs never fall back to the source transcript',()=>{
  const data=chapter();
  for(const brief of [null,{status:'error',message:'未完成'},{status:'too_long',message:'请分节'}]){
    const html=renderBrief({...data,brief});
    assert.ok(!html.includes(data.original));
  }
  assert.match(renderBrief(data,{loading:true}),/正在生成通览/);
  assert.match(renderBrief({...data,brief:{status:'error'}}),/重试生成/);
});
test('brief content is escaped and renders without per-paragraph source buttons',()=>{
  const data={...chapter(),brief:{status:'ready',characters:500,lead:'<script>bad</script>',points:[{title:'<b>test</b>',body:'<img onerror=bad>\n\n- **重点**\n- 例子',evidence_id:'brief-1'}],model:'test',generated_at:'2026-11-04'}};
  const html=renderBrief(data);
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('<img'));
  assert.match(html,/<h2>一、&lt;b&gt;test&lt;\/b&gt;<\/h2>/);
  assert.match(html,/<p>&lt;img onerror=bad&gt;<\/p>/);
  assert.match(html,/<ul>\s*<li><strong>重点<\/strong><\/li>\s*<li>例子<\/li>\s*<\/ul>/);
  assert.doesNotMatch(html,/data-brief-source|<button/);
  assert.doesNotMatch(html,/材料说明/);
  assert.match(renderBriefInfo(data),/350 字/);
});
test('chapter switches deduplicate requests and retain result on its own chapter',async()=>{
  let resolve,calls=0,changed=[];
  const api=(path,payload)=>{assert.equal(path,'/api/materials/brief');assert.deepEqual(payload,{book_id:'a',chapter_id:1,retry:false});calls++;return new Promise(r=>resolve=r);};
  const loader=createMaterialLoader(api,data=>changed.push(data));
  const first=chapter(),reopened=chapter(),second={...chapter(),chapter:{id:2}};
  const request=loader.load(first);
  assert.equal(loader.load(reopened),request);
  assert.ok(loader.loading(reopened));
  resolve({status:'ready',lead:'only first'});
  await request;
  assert.equal(calls,1);
  assert.equal(first.brief.lead,'only first');
  assert.equal(second.brief,undefined);
  assert.deepEqual(changed,[first]);
});
test('request failures show an explicit error and require a retry',async()=>{
  let calls=0;
  const loader=createMaterialLoader(async()=>{calls++;throw Error('network');},()=>{});
  const data=chapter();
  await loader.load(data);
  assert.equal(data.brief.status,'error');
  assert.ok(!loader.loading(data));
  await loader.load(data);
  assert.equal(calls,1);
});
