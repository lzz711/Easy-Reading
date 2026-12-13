import test from 'node:test';
import assert from 'node:assert/strict';
import {isReferenceSection,pdfPageRange,pageForEvidence,installPDFReader} from '../frontend/pdf-reader.js';

test('reference-only sections are classified locally without misclassifying substantive titles',()=>{
  for(const title of ['封面与开篇','目录','版权页','Bibliography','Table of Contents','索引'])assert.ok(isReferenceSection({title}));
  for(const title of ['目录树的实现','索引的工作原理','前言','引言','线性代数'])assert.ok(!isReferenceSection({title}));
});
test('PDF reader range uses physical pages, with a safe legacy page fallback',()=>{
  const data={book:{import_info:{pages:797}},chapter:{id:33,pdf_start_page:174,pdf_end_page:180}};
  assert.deepEqual(pdfPageRange(data),{first:174,last:180,total:797});
  assert.deepEqual(pdfPageRange({book:{import_info:{pages:3}},chapter:{id:2}}),{first:2,last:2,total:3});
});
test('citations map to the physical PDF page rather than extracted text lines',()=>{
  const data={book:{import_info:{pages:20,page_lines:[{number:3,start_line:50,end_line:89},{number:4,start_line:90,end_line:130}]}},chapter:{pdf_start_page:3,pdf_end_page:4}};
  assert.equal(pageForEvidence(data,{start_line:95,end_line:110}),4);
  assert.equal(pageForEvidence(data,{start_line:80,end_line:100}),3);
  assert.equal(pageForEvidence(data,{start_line:1,end_line:2}),3);
});
test('missing originals show a recovery message and never silently render extracted text',()=>{
  const container={innerHTML:''};
  installPDFReader(container,{book:{id:'book',import_info:{pages:1}},chapter:{id:1},pdf_source:{available:false},original:'DO NOT DISPLAY THIS TRANSCRIPT'});
  assert.match(container.innerHTML,/重新导入/);
  assert.ok(!container.innerHTML.includes('DO NOT DISPLAY'));
});
