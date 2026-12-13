import {inline,markdown} from './markdown.js';

const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const plain=value=>String(value).replace(/\[([^\]]+)\]\([^)]*\)/g,'$1').replace(/[*`]/g,'').trim();
const normalize=value=>plain(value).replace(/\s/g,'').toLowerCase();
const short=(text,max=62)=>Array.from(text).length>max?Array.from(text).slice(0,max).join('')+'…':text;
const pageHeading=text=>/^第\s*\d+\s*页$/.test(text.trim());

export function stripChapterHeading(source,titles=[]) {
  const lines=String(source||'').split(/\r?\n/);
  const first=lines.findIndex(line=>line.trim());
  if(first<0)return '';
  const heading=lines[first].match(/^#{1,6}\s+(.+?)\s*#*$/);
  if(heading&&titles.some(title=>normalize(title)===normalize(heading[1])))lines.splice(first,1);
  return lines.join('\n').trim();
}

function preview(body) {
  let fenced=false;
  const lines=[];
  for(const line of body.split('\n')) {
    if(/^\s*(`{3,}|~{3,})/.test(line)){fenced=!fenced;continue;}
    if(fenced||!line.trim()||/^\s*(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|[|]|https?:|\(continues|\(continued)/.test(line))continue;
    lines.push(plain(line.replace(/^>\s*/,'')));
    if(lines.join('').length>150)break;
  }
  return short(lines.join(' ').replace(/\s+/g,' '),160);
}

function parseOutline(source,{pdf=false,titles=[]}={}) {
  source=stripChapterHeading(source,titles);
  const roots=[],stack=[],intro=[];
  let current=null,fence=null;
  const numberedHeadings=pdf?[...source.matchAll(/^(\d+(?:\.\d+)+)[ \t]+(.+)$/gm)]:[];
  const chapterNumber=numberedHeadings.find(([,number,label])=>titles.some(title=>
    normalize(title)===normalize(label)||normalize(title)===normalize(`${number} ${label}`)
  ))?.[1];
  const prefix=chapterNumber||numberedHeadings[0]?.[1].split('.').slice(0,2).join('.');
  const baseDepth=prefix?.split('.').length||2;
  for(const line of source.split(/\r?\n/)) {
    const marker=line.match(/^\s*(`{3,}|~{3,})/);
    if(marker) {
      if(!fence)fence=marker[1];
      else if(marker[1][0]===fence[0]&&marker[1].length>=fence.length)fence=null;
      if(current)current.lines.push(line);
      continue;
    }
    let heading=null;
    if(!fence) {
      if(pdf) {
        const numbered=line.match(/^(\d+(?:\.\d+){2,})\s+([^\n]{2,100})$/);
        if(numbered&&(!prefix||numbered[1].startsWith(prefix+'.')))
          heading={level:Math.max(1,numbered[1].split('.').length-baseDepth),title:numbered[2]};
        else if(/^(小结|练习|本节小结|总结)$/.test(line.trim()))heading={level:1,title:line.trim()};
      } else {
        const match=line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
        if(match&&!pageHeading(match[2]))heading={level:match[1].length,title:match[2]};
      }
    }
    if(heading) {
      const node={title:plain(heading.title),children:[],lines:[],level:heading.level};
      while(stack.length&&stack.at(-1).level>=node.level)stack.pop();
      if(stack.length)stack.at(-1).children.push(node);else roots.push(node);
      stack.push(node);current=node;
    } else if(current)current.lines.push(line);
    else intro.push(line);
  }
  const finalize=node=>{
    node.body=node.lines.join('\n').trim();node.preview=preview(node.body);delete node.lines;
    if(!node.children.length) {
      let fence=null;
      for(const line of node.body.split('\n')) {
        const marker=line.match(/^\s*(`{3,}|~{3,})/);
        if(marker){if(!fence)fence=marker[1];else if(marker[1][0]===fence[0]&&marker[1].length>=fence.length)fence=null;continue;}
        if(fence)continue;
        const bullet=line.match(/^\s*(?:[-*+•]|\d+[.)、])\s+(.+)$/);
        if(!bullet)continue;
        const label=bullet[1].match(/^\*\*([^*]+)\*\*/)?.[1]||plain(bullet[1]).split(/[：:—]/)[0];
        node.children.push({title:short(plain(label)),body:bullet[1],preview:'',children:[],listItem:true});
        if(node.children.length===12)break;
      }
    } else node.children.forEach(finalize);
    return node;
  };
  roots.forEach(finalize);
  const introduction=intro.join('\n');
  const mainIdea=introduction.match(/\*\*([^*\n]{8,140})\*\*/)?.[1];
  return {roots,intro:mainIdea?plain(mainIdea):preview(introduction)};
}

export function buildFramework(data) {
  const titles=[data.chapter.title,data.chapter.short_title,data.overview?.english_title].filter(Boolean);
  const brief=data.brief?.status==='ready'?data.brief:null;
  const sections=data.walkthrough?.status==='ready'?data.walkthrough.sections:[];
  let selected;
  if(brief) {
    const roots=brief.points.map(point=>({
      title:point.title,preview:preview(point.body),paragraphs:[point.body],children:[],
      evidenceId:sections.find(section=>normalize(section.title)===normalize(point.title))?.evidence_id
    }));
    selected={roots,intro:brief.lead,key:'brief',generated:true};
  } else if(data.summary?.trim()) {
    const summary=parseOutline(data.summary,{titles});
    if(summary.roots.length)selected={...summary,key:'summary'};
  }
  selected ||= {...parseOutline(data.original,{pdf:data.book.import_info?.format==='pdf',titles}),key:'original'};
  let count=0;
  const assign=node=>{node.id=`framework-node-${++count}`;node.children.forEach(assign);};
  selected.roots.forEach(assign);
  const label=selected.key==='original'?'原文结构':'框架导图';
  return {...selected,label,title:data.chapter.short_title||data.chapter.title,nodeCount:count};
}

function descendants(node) {
  return node.children.map(child=>`<li><span>${inline(child.title)}</span>${child.children.length?`<ul>${descendants(child)}</ul>`:''}</li>`).join('');
}
function branchLeaves(node,format,generated) {
  if(node.children.length)return descendants(node);
  const sentence=node.preview.split(/[。！？]/)[0].trim();
  if(generated)return sentence&&normalize(sentence)!==normalize(node.title)?`<li><span>${format(sentence)}</span></li>`:'';
  return sentence.split('，').map(part=>part.trim()).filter(part=>part&&normalize(part)!==normalize(node.title))
    .slice(0,2).map(part=>`<li><span>${format(short(part,36))}</span></li>`).join('');
}
function fullMaterial(node) {
  if(node.paragraphs) {
    return node.paragraphs.map(paragraph=>markdown(paragraph)).join('');
  }
  return `${node.body?markdown(node.body):''}${node.children.filter(child=>!child.listItem).map(child=>`<h3>${inline(child.title)}</h3>${fullMaterial(child)}`).join('')}`;
}

export function renderFramework(data,model=buildFramework(data)) {
  if(!model.roots.length)return '<section class="framework-empty"><h2>本节还没有可整理的内容</h2><p>导入正文后，可以在这里查看章节框架。</p></section>';
  const format=model.generated?escape:inline;
  const branches=model.roots.map(node=>{
    const leaves=branchLeaves(node,format,model.generated);
    return `<li class="framework-row${leaves?' has-leaves':''}">
      <button type="button" class="framework-branch" aria-expanded="false" aria-controls="${node.id}">
        <span>${format(node.title)}</span>
        <svg class="framework-chevron" aria-hidden="true"><use href="#i-chevron"/></svg>
      </button>
      ${leaves?`<ul class="framework-leaves">${leaves}</ul>`:''}
      <div class="framework-branch-body" id="${node.id}" hidden>
        ${node.preview?`<p>${format(node.preview)}</p>`:''}
        <button type="button" class="reading-followup" data-open-lesson${node.evidenceId?` data-lesson-section="${escape(node.evidenceId)}"`:''}>进入精读 →</button>
        <button type="button" class="reading-followup" data-framework-ask="${node.id}">追问此分支</button>
        ${node.evidenceId?'':`<button type="button" class="reading-followup" data-framework-read="${node.id}">查看详情</button>`}
      </div>
    </li>`;
  }).join('');
  return `<section class="framework" aria-label="本节${model.label}">
    <div class="framework-tree">
      <div class="framework-lines" aria-hidden="true"></div>
      <div class="framework-root"><h2>${format(model.generated&&model.intro||model.title)}</h2></div>
      <ul class="framework-branches">${branches}</ul>
    </div>
    <dialog class="framework-dialog" id="framework-dialog" aria-labelledby="framework-detail-title">
      <header><h2 id="framework-detail-title"></h2><button type="button" class="icon-button" data-framework-close aria-label="关闭相关材料"><svg aria-hidden="true"><use href="#i-close"/></svg></button></header>
      <div class="framework-detail markdown-body"></div>
    </dialog>
  </section>`;
}

function alignTree(tree) {
  const bounds=tree.getBoundingClientRect();
  if(!bounds.width)return;
  const root=tree.querySelector('.framework-root');
  const rows=[...tree.querySelectorAll('.framework-row')];
  const branches=rows.map(row=>row.querySelector('.framework-branch').getBoundingClientRect());
  const wide=getComputedStyle(tree).getPropertyValue('--tree-direction').trim()==='horizontal';
  const center=box=>(box.top+box.bottom)/2;
  const first=branches[0], last=branches.at(-1);
  const rootTop=bounds.top+root.offsetTop;
  const offset=wide?Math.max(0,(center(first)+center(last))/2-rootTop-root.offsetHeight/2):0;
  root.style.translate=`0 ${offset}px`;
  const topic=root.getBoundingClientRect();
  const lines=document.createDocumentFragment();
  function line(x1,y1,x2,y2) {
    if(x1===x2&&y1===y2)return;
    const segment=document.createElement('span');
    segment.style.left=`${Math.min(x1,x2)-bounds.left}px`;
    segment.style.top=`${Math.min(y1,y2)-bounds.top}px`;
    segment.style.width=`${Math.max(1,Math.abs(x2-x1))}px`;
    segment.style.height=`${Math.max(1,Math.abs(y2-y1))}px`;
    lines.append(segment);
  }
  function connect(stem,origin,targets) {
    const centers=targets.map(center);
    line(stem,Math.min(origin,...centers),stem,Math.max(origin,...centers));
    targets.forEach((target,i)=>line(stem,centers[i],target.left,centers[i]));
  }
  const rootStem=tree.querySelector('.framework-branches').getBoundingClientRect().left;
  if(wide){
    line(topic.right,center(topic),rootStem,center(topic));
    connect(rootStem,center(topic),branches);
  } else connect(rootStem,topic.bottom,branches);

  function connectLeaves(list,origin,inline) {
    const nodes=[...list.children];
    const boxes=nodes.map(node=>node.firstElementChild.getBoundingClientRect());
    const stem=list.getBoundingClientRect().left;
    if(inline)line(origin.right,center(origin),stem,center(origin));
    connect(stem,inline?center(origin):origin.bottom,boxes);
    nodes.forEach((node,i)=>{
      const children=node.querySelector(':scope > ul');
      if(children)connectLeaves(children,boxes[i],false);
    });
  }
  rows.forEach((row,i)=>{
    const leaves=row.querySelector('.framework-leaves');
    if(leaves)connectLeaves(leaves,branches[i],wide);
  });
  tree.querySelector('.framework-lines').replaceChildren(lines);
}

export function bindFramework(container,model,ask) {
  const dialog=container.querySelector('#framework-dialog');
  if(!dialog)return;
  const tree=container.querySelector('.framework-tree');
  const observer=new ResizeObserver(()=>alignTree(tree));
  observer.observe(tree);
  tree.querySelectorAll('.framework-root, .framework-row, .framework-leaves li > span').forEach(node=>observer.observe(node));
  container.querySelectorAll('.framework-branch').forEach(button=>button.addEventListener('click',()=>{
    const details=button.parentElement.querySelector('.framework-branch-body');
    details.hidden=!details.hidden;
    button.setAttribute('aria-expanded',String(!details.hidden));
  }));
  container.querySelector('[data-framework-close]').addEventListener('click',()=>dialog.close());
  container.querySelectorAll('[data-framework-ask]').forEach(button=>button.addEventListener('click',()=>{
    const node=model.roots.find(node=>node.id===button.dataset.frameworkAsk);
    if(!node)return;
    const topic=node.preview?`“${node.title}”这一分支（${short(node.preview,80)}）`:`“${node.title}”这一分支`;
    ask(`我想弄懂${model.label}里的${topic}。请先用通俗的话说明，再举一个具体例子。`);
  }));
  container.querySelectorAll('[data-framework-read]').forEach(button=>button.addEventListener('click',()=>{
    const node=model.roots.find(node=>node.id===button.dataset.frameworkRead);
    if(!node)return;
    dialog.querySelector('#framework-detail-title').textContent=node.title;
    dialog.querySelector('.framework-detail').innerHTML=fullMaterial(node)||'<p>本节点只包含结构标题，请结合原文继续阅读。</p>';
    dialog.showModal();dialog.querySelector('.framework-detail').scrollTop=0;
  }));
  return ()=>observer.disconnect();
}
