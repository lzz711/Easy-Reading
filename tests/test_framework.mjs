import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {buildFramework,renderFramework,stripChapterHeading} from '../frontend/framework.js';

const chapter={title:'第四卷 第8章：论重商主义的结论',short_title:'论重商主义的结论'};
const book={id:'wealth',title:'国富论'};

test('real chapter framework retains its eight branches and existing source material',()=>{
  const summary=fs.readFileSync(new URL('../examples/the-wealth-of-nations/summaries/第四卷 第8章：论重商主义的结论.md',import.meta.url),'utf8');
  const model=buildFramework({book,chapter,summary,original:'unrelated original'});
  assert.equal(model.key,'summary');assert.equal(model.roots.length,8);
  assert.match(model.roots[0].title,/原料/);
  assert.equal(model.roots[0].children.length,4);
  assert.match(model.roots[0].body,/梳毛机/);
  assert.match(model.intro,/消费者利益/);
  assert.match(model.roots.at(-1).body,/消费者/);
});

test('nested Markdown headings become nested nodes, code headings do not',()=>{
  const summary='## '+chapter.title+'\n\n导言。\n### 核心概念\n解释。\n#### 边界\n细节。\n~~~python\n# 代码标题\n~~~\n### 应用\n- **例子**：资料';
  const model=buildFramework({book,chapter,summary});
  assert.deepEqual(model.roots.map(n=>n.title),['核心概念','应用']);
  assert.equal(model.roots[0].children[0].title,'边界');
  assert.equal(model.roots[1].children[0].title,'例子');
  assert.ok(!JSON.stringify(model).includes('"title":"代码标题"'));
});

test('PDF framework uses numbered subheadings rather than page titles and Python comments',()=>{
  const original='4.6 暂退法\n开篇。\n4.6.1 原理\n正文。\n## 第 175 页\n4.6.2 实现\n# Python 注释\n代码。\n小结\n• 仅训练使用。\n练习\n1. 问题';
  const model=buildFramework({book:{import_info:{format:'pdf'}},chapter:{title:'暂退法',short_title:'暂退法'},original});
  assert.deepEqual(model.roots.map(n=>n.title),['原理','实现','小结','练习']);
  assert.equal(model.roots[2].children[0].title,'仅训练使用。');
  assert.equal(model.key,'original');
  assert.equal(model.label,'原文结构');
});

test('unstructured text leaves the original outline empty',()=>{
  const model=buildFramework({book,chapter,original:'第一段原文。\n\n第二段原文。'});
  assert.equal(model.label,'原文结构');
  assert.deepEqual(model.roots,[]);
});

test('PDF sections with no printed chapter heading retain sibling subheadings',()=>{
  const original='1.3.1 监督学习\n需要标签。\n1.3.2 无监督学习\n发现数据的结构。';
  const model=buildFramework({book:{import_info:{format:'pdf'}},chapter:{title:'机器学习问题'},original});
  assert.deepEqual(model.roots.map(node=>node.title),['监督学习','无监督学习']);
});

test('a ready brief uses its main idea and preserves each complete relationship',()=>{
  const material={book,chapter,original:'### 原文小节\n原文。',brief:{status:'ready',lead:'先看学习信号来自哪里。',
    points:[{title:'监督学习',body:'如果数据已有标签，模型就能学习如何预测标签。额外的例子。'}]}};
  const model=buildFramework(material);
  assert.equal(model.label,'框架导图');
  assert.equal(model.key,'brief');
  assert.deepEqual(model.roots.map(node=>node.title),['监督学习']);
  const html=renderFramework(material,model);
  assert.match(html,/<h2>先看学习信号来自哪里。<\/h2>/);
  assert.match(html,/<li><span>如果数据已有标签，模型就能学习如何预测标签<\/span><\/li>/);
});

test('framework labels and related material safely escape untrusted content',()=>{
  const html=renderFramework({book,chapter,summary:'### <img src=x onerror=bad()>\n<script>bad()</script>\n- **<iframe>**：text'});
  assert.ok(!html.includes('<img '));assert.ok(!html.includes('<script>'));assert.ok(!html.includes('<iframe>'));
  assert.match(html,/&lt;img/);assert.match(html,/aria-label="本节框架导图"/);
});

test('repeated chapter heading is removed without dropping a different content heading',()=>{
  assert.equal(stripChapterHeading('## '+chapter.title+'\n\n正文。',[chapter.title]),'正文。');
  assert.equal(stripChapterHeading('## 第一种机制\n正文。',[chapter.title]),'## 第一种机制\n正文。');
  const model=buildFramework({book,chapter,original:''});
  assert.equal(model.roots.length,0);
});
