import test from 'node:test';
import assert from 'node:assert/strict';
import {afterClip,flatten} from '../frontend/english-reader.js';

test('repeat counts and continuous mode determine exact playback boundaries',()=>{
  assert.deepEqual(afterClip(1,4,1,3,true),{index:1,round:2});
  assert.deepEqual(afterClip(1,4,2,3,true),{index:1,round:3});
  assert.deepEqual(afterClip(1,4,3,3,true),{index:2,round:1});
  assert.equal(afterClip(1,4,3,3,false),null);
  assert.equal(afterClip(3,4,1,1,true),null);
});

test('English sentence keeps the same paragraph and original source after flattening',()=>{
  const p={id:'p1',zh:'中文',source:{start_line:6,end_line:7},sentences:[{id:'p1-s1',text:'English.'}]};
  assert.deepEqual(flatten({paragraphs:[p]}),[{...p.sentences[0],paragraph:p}]);
});
