import test from 'node:test';
import assert from 'node:assert/strict';
import {composeReadingDraft,normalMessages,conversationKey,conversationReply,contextSummary} from '../frontend/chat-context.js';

test('reading presets replace each other and preserve manual drafts',()=>{
  const manual='我想先弄清这里的输入和输出。';
  const first='请结合原文提出一个讨论问题。';
  const second='我在本节通览里读到这段：\n“数据决定模型的行为。”\n\n请用通俗的话解释一下。';
  const draft=composeReadingDraft(manual,first);
  assert.equal(composeReadingDraft(draft,first,first),draft);
  assert.equal(composeReadingDraft(draft,second,first),`${manual}\n\n${second}`);
  assert.equal(composeReadingDraft(`${manual}\n\n${first}尽量只用中文。`,second,first),`${manual}\n\n${first}尽量只用中文。\n\n${second}`);
});

test('a new reading preset collapses old stacked suggestions at the end of a saved draft',()=>{
  const manual='我的问题：训练怎么停？';
  const old='我读完了本节通览。请用一个生活中的例子讲清这节最容易混淆的概念，并说说这个类比的边界。';
  const lecture='我读完本节讲解，想讨论这个问题：“如果设计一个模型，怎么判断训练可以停止？” 请先引导我想一想。';
  const branch='我想弄懂框架导图里的“参数、模型与模型族是什么关系”这一分支（参数是旋钮）。请先用通俗的话说明，再举一个具体例子。';
  const question='请结合原文提出一个讨论问题。';
  assert.equal(composeReadingDraft([manual,lecture,old,branch,old,old].join('\n\n'),question),`${manual}\n\n${question}`);
});

test('turning retrieval on or off preserves the same conversation',()=>{
  assert.equal(conversationKey('ask',true),conversationKey('ask',false));
  assert.equal(conversationKey('feynman',false),'feynman');
});
test('normal chat preserves more than five rounds for server memory management',()=>{
  const history=Array.from({length:14},(_,i)=>({role:i%2?'assistant':'user',content:String(i)}));
  const messages=normalMessages(history,'new');
  assert.equal(messages.length,15);
  assert.deepEqual(messages[0],{role:'user',content:'0'});
  assert.deepEqual(messages.at(-1),{role:'user',content:'new'});
  assert.equal(history.length,14);
});
test('frontend retains old text without forwarding internal metadata',()=>{
  const history=[{role:'user',content:'x'.repeat(2000),evidence:['private']},{role:'assistant',content:'y'.repeat(12000)},
                 {role:'user',content:'z'.repeat(2000)},{role:'assistant',content:'a'.repeat(12000)}];
  const messages=normalMessages(history,'q');
  assert.equal(messages.length,5);
  assert.equal(messages[0].content,'x'.repeat(2000));
  assert.ok(messages.every(m=>Object.keys(m).length===2));
});

test('context disclosure shows actual coverage and failure warnings',()=>{
  const label=contextSummary({recent_rounds:8,older_rounds:5,summarized_rounds:3,recalled_rounds:1,estimated_tokens:1234,counter:'cl100k_base_estimate',warnings:['2轮未纳入']});
  assert.match(label,/近期原话 8 轮/);
  assert.match(label,/旧对话摘要 3 轮/);
  assert.match(label,/找回原话 1 轮/);
  assert.match(label,/2轮未纳入/);
});
test('a source-based answer becomes shared chat context without retrieval metadata or old citation IDs',()=>{
  const result={status:'verified',claims:[{text:'分工减少切换时间。',evidence_ids:['old-id']}],evidence:[{text:'raw private book chunk'}],follow_up:''};
  const history=[{role:'user',content:'分工有什么作用？'},{role:'assistant',content:conversationReply(result)}];
  const messages=normalMessages(history,'把刚才的解释说得通俗一点。');
  assert.equal(messages[1].content,'分工减少切换时间。');
  assert.ok(!JSON.stringify(messages).includes('old-id'));
  assert.ok(!JSON.stringify(messages).includes('raw private book chunk'));
});
test('a completed refusal preserves the topic for a follow-up, while model errors do not advance context',()=>{
  assert.ok(conversationReply({status:'insufficient_evidence',claims:[]}));
  assert.equal(conversationReply({status:'model_error'}),null);
  assert.equal(conversationReply({status:'general',answer:'自由解释'}),'自由解释');
});
