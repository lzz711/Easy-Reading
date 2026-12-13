import test from 'node:test';
import assert from 'node:assert/strict';
import {renderLesson} from '../frontend/lesson.js';
import {buildFramework,renderFramework} from '../frontend/framework.js';

const data={
  book:{id:'a',import_info:{format:'pdf'}},
  chapter:{id:1,title:'概念'},
  original:'1.1 概念\n1.1.1 原文小节\nPDF_TEXT_DO_NOT_RENDER_AS_A_LESSON',
  lesson:'',
};

test('missing and failed imported lessons show an action without leaking PDF extraction into the lesson',()=>{
  for(const walkthrough of [null,{status:'error',message:'生成未完成'}]){
    const html=renderLesson({...data,walkthrough});
    assert.match(html,/id="generate-lesson"/);
    assert.doesNotMatch(html,/PDF_TEXT_DO_NOT_RENDER_AS_A_LESSON/);
  }
  assert.doesNotMatch(renderLesson(data,{loading:true}),/id="generate-lesson"/);
  assert.doesNotMatch(renderLesson(data,{configured:false}),/id="generate-lesson"/);
});

test('the lesson stays structured and does not replace the original structure or brief map',()=>{
  const walkthrough={
    status:'ready',lead:'先看一个核心区别。',check:'如果没有标签，可以怎么做？',evidence:[],
    extension:{title:'从一个新场景想起',body:'假设你手上没有带标签的照片。'},
    questions:[{question:'如果没有标签，可以怎么做？',hint:'先看你手头有什么信息。'}],
    sections:[{title:'给概念一个名字',key_idea:'抓住区别。',paragraphs:['第一步。','<img src=x onerror=bad>作为普通文本。'],example:'打个比方，我们按颜色分组。',evidence_id:'lesson-1'}],
  };
  const material={...data,walkthrough};
  const lesson=renderLesson(material);
  assert.match(lesson,/<h2>一、给概念一个名字<\/h2>\s*<p>第一步。<\/p><p>&lt;img/);
  assert.match(lesson,/举个例子/);
  assert.match(lesson,/<section class="lesson-section" data-reading-evidence="lesson-1">/);
  assert.match(lesson,/<p class="lesson-example" data-reading-evidence="">/);
  assert.match(lesson,/data-reading-question="[^"]*如果没有标签/);
  assert.match(lesson,/data-reading-mode="socratic"/);
  assert.match(lesson,/<h2>延伸思考<\/h2><h3>从一个新场景想起/);
  assert.match(lesson,/<summary>看提示<\/summary>/);
  assert.doesNotMatch(lesson,/<img|PDF_TEXT_DO_NOT_RENDER_AS_A_LESSON/);
  const map=buildFramework(material);
  assert.equal(map.key,'original');
  assert.equal(map.roots[0].title,'原文小节');
  const withBrief={...material,brief:{status:'ready',lead:'主线',points:[{title:'给概念一个名字',body:'一句话解释。'}]}};
  const frameworkHtml=renderFramework(withBrief);
  assert.match(frameworkHtml,/追问此分支/);
  assert.match(frameworkHtml,/class="framework-leaves">\s*<li><span>一句话解释<\/span><\/li><\/ul>\s*<div class="framework-branch-body"[^>]* hidden>/);
  assert.match(frameworkHtml,/data-open-lesson data-lesson-section="lesson-1"/);
  assert.doesNotMatch(frameworkHtml,/依据深入讲解整理/);
  assert.equal(buildFramework(withBrief).key,'brief');
});
