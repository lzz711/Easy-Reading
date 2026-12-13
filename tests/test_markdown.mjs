import test from 'node:test';
import assert from 'node:assert/strict';
import {markdown,inline} from '../frontend/markdown.js';

test('consecutive quoted paragraphs and lists share one quote box',()=>{
  const html=markdown('> **观点**\n>\n> - 第一条\n> - 第二条');
  assert.equal((html.match(/<blockquote>/g)||[]).length,1);
  assert.equal((html.match(/<li>/g)||[]).length,2);
  assert.ok(!html.includes('<blockquote></blockquote>'));
});
test('blank lines do not reset numbered items',()=>{
  const html=markdown('3. 第三点\n\n4. 第四点\n\n5. 第五点');
  assert.equal((html.match(/<ol>/g)||[]).length,1);
  for(const value of [3,4,5])assert.ok(html.includes(`<li value="${value}">`));
});
test('code preserves stars and escapes executable HTML',()=>{
  assert.equal(inline('`**literal**`'),'<code>**literal**</code>');
  const html=markdown('<img src=x onerror=alert(1)>\n\n```\n<script>bad()</script>\n```');
  assert.ok(!html.includes('<img '));assert.ok(!html.includes('<script>'));
  assert.ok(html.includes('&lt;script&gt;bad()&lt;/script&gt;'));
});
test('long chapter headings keep their original text and group the prefix',()=>{
  const html=markdown('# 第一卷 第5章：论商品的真实价格与名义价格');
  assert.ok(html.includes('<span class="chapter-prefix">第一卷 第5章：</span>'));
  assert.ok(html.includes('论商品的真实价格与名义价格'));
});
