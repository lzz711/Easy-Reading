const escape=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function inline(source) {
  return source.split(/(`[^`]+`)/g).map(part=>part.startsWith('`') && part.endsWith('`')?`<code>${escape(part.slice(1,-1))}</code>`:escape(part).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/(?<!\*)\*([^*]+)\*(?!\*)/g,'<em>$1</em>')).join('');
}
function headingContent(source) {
  const prefix=source.match(/^((?:第[零一二三四五六七八九十百\d]+卷\s*)?第[零一二三四五六七八九十百\d]+章[：:]\s*)(.*)$/);
  return prefix?`<span class="chapter-prefix">${inline(prefix[1])}</span>${inline(prefix[2])}`:inline(source);
}
export function markdown(source,depth=0,fullHeadings=false) {
  if(depth>6)return `<p>${escape(source)}</p>`;
  const lines=source.split(/\r?\n/),output=[];
  let paragraph=[],list=null,code=null;
  const flush=()=>{if(paragraph.length){output.push(`<p>${inline(paragraph.join(' '))}</p>`);paragraph=[];}if(list){output.push(`</${list}>`);list=null;}};
  for(let index=0;index<lines.length;index++) {
    const line=lines[index];
    if(/^\s*```/.test(line)){if(code!==null){output.push(`<pre><code>${escape(code.join('\n'))}</code></pre>`);code=null;}else{flush();code=[];}continue;}
    if(code!==null){code.push(line);continue;}
    if(!line.trim()){
      const next=lines.slice(index+1).find(value=>value.trim());
      if(list && next && (list==='ol'?/^\s*\d+\.\s+/:/^\s*[-*]\s+/).test(next))continue;
      flush();continue;
    }
    const heading=line.match(/^(#{1,6})\s+(.+)$/);
    if(heading){flush();const level=fullHeadings?heading[1].length:Math.min(4,heading[1].length+1);output.push(`<h${level}>${headingContent(heading[2])}</h${level}>`);continue;}
    if(/^---+$/.test(line.trim())){flush();output.push('<hr>');continue;}
    if(/^>\s?/.test(line)){
      flush();const quoted=[];
      while(index<lines.length && /^>\s?/.test(lines[index]))quoted.push(lines[index++].replace(/^>\s?/,''));
      index--;output.push(`<blockquote>${markdown(quoted.join('\n'),depth+1,fullHeadings)}</blockquote>`);continue;
    }
    if(line.includes('|') && index+1<lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[index+1])){
      flush();const cells=row=>row.trim().replace(/^\||\|$/g,'').split('|').map(cell=>inline(cell.trim()));
      const headers=cells(line);index+=2;const rows=[];
      while(index<lines.length && lines[index].includes('|'))rows.push(cells(lines[index++]));
      index--;output.push(`<div class="table-wrap"><table><thead><tr>${headers.map(cell=>`<th>${cell}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(cell=>`<td>${cell}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);continue;
    }
    const bullet=line.match(/^\s*(?:([-*])\s+|(\d+)\.\s+)(.*)$/);
    if(bullet){
      if(paragraph.length){output.push(`<p>${inline(paragraph.join(' '))}</p>`);paragraph=[];}
      const type=bullet[2]?'ol':'ul';
      if(list!==type){if(list)output.push(`</${list}>`);list=type;output.push(`<${type}>`);}
      output.push(`<li${type==='ol'?` value="${Number(bullet[2])}"`:''}>${inline(bullet[3])}</li>`);continue;
    }
    if(list){output.push(`</${list}>`);list=null;}
    paragraph.push(line);
  }
  flush();if(code!==null)output.push(`<pre><code>${escape(code.join('\n'))}</code></pre>`);
  return output.join('\n');
}
