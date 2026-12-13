import {markdown} from './markdown.js';
import {stripChapterHeading} from './framework.js';
import {renderGenerationStatus,renderGenerationDuration} from './generation-status.js';
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export function numberedHeading(title,index) {
  const number='一二三四五六七八九十'[index]??String(index+1);
  return escape(/^(?:[一二三四五六七八九十]+、|\d+[、.．]\s*)/.test(title)?title:`${number}、${title}`);
}

export function renderBriefInfo({brief,summary}) {
  if(brief?.status==='ready'){
    const count=brief.characters,minutes=Math.max(1,Math.ceil(count/350));
    return `<details class="brief-info"><summary>材料说明</summary><p>${escape(count)} 字 · 约 ${minutes} 分钟（按 350 字/分钟估算）</p><p>摘录已在本节原文中匹配。</p><p>${escape(brief.model)} · ${escape(brief.generated_at?.slice(0,10))}</p>${brief.usage?.total_tokens?`<p>本版生成用量 ${Number(brief.usage.total_tokens).toLocaleString()} tokens</p>`:''}</details>`;
  }
  return summary?'<details class="brief-info"><summary>材料说明</summary><p>原有章节摘要，暂无逐条原文引用。</p></details>':'';
}

export function materialRefresh(id,label,{loading,configured,message,startedAt}){
  if(loading)return renderGenerationStatus(`正在更新${label}…`,startedAt);
  if(!configured)return '';
  return `<div class="material-refresh">${message?`<p role="status">${escape(message)}</p>`:''}
    <button type="button" id="${id}" class="reading-followup">更新${label}</button>
  </div>`;
}

export function renderBrief(data,{loading=false,configured=true,startedAt}={}) {
  const brief=data.brief;
  const pending=loading||brief?.status==='generating';
  const start=startedAt??brief?.started_at_ms;
  if(brief?.status==='ready') {
    return `<article class="chapter-brief">
      <p class="brief-lead">${escape(brief.lead)}</p>
      <div class="brief-points">${brief.points.map((point,index)=>`
        <section class="brief-point" data-reading-evidence="${escape(point.evidence_id)}">
          <h2>${numberedHeading(point.title,index)}</h2>
          ${markdown(point.body)}
        </section>`).join('')}</div>
      ${brief.takeaway?`<section class="brief-takeaway"><h2>小结</h2><p>${escape(brief.takeaway)}</p></section>`:''}
      ${pending?'':renderGenerationDuration(brief.generation_seconds)}
      ${brief.can_refresh?materialRefresh('brief-generate','通览',{loading,startedAt:start,configured,message:brief.refresh_error}):''}
    </article>`;
  }
  // Preserve repository-authored summaries, but never substitute the transcript.
  if(data.summary) {
    const text=stripChapterHeading(data.summary,[data.chapter.title,data.chapter.short_title]);
    return `<article class="lesson-card markdown-body brief-existing">${markdown(text)}</article>
      ${materialRefresh('brief-generate','通览',{loading:pending,startedAt:start,configured,message:brief?.message})}`;
  }
  const message=brief?.message?.replace(/简版|导读/g,'通览')||(!configured?'配置模型后可生成通览。':'本节尚无通览。');
  const retry=brief?.status==='error';
  const blocked=['too_long','insufficient','reference_only'].includes(brief?.status);
  const progress=pending?renderGenerationStatus('正在生成通览…',start):'';
  return `${progress}<section class="brief-empty">${pending?'':`<p role="status">${escape(message)}</p>`}${!pending&&!blocked?`<button type="button" class="primary-button" id="brief-generate" ${configured?'':'disabled'}>${retry?'重试生成':'生成本节通览'}</button>`:''}<button type="button" class="brief-read-original" id="brief-read-original">先看原文 ↗</button></section>`;
}

// In-flight deduplication also covers rapid tab/chapter switching in one browser.
export function createMaterialLoader(api,onChange,{field='brief',kind='brief',name='导读'}={}) {
  const pending=new Map();
  const keyFor=data=>`${data.book.id}:${data.chapter.id}`;
  return {
    loading:data=>pending.has(keyFor(data)),
    startedAt:data=>pending.get(keyFor(data))?.startedAt,
    load(data,retry=false) {
      const key=keyFor(data);
      if(pending.has(key))return pending.get(key).promise;
      if(!retry&&data[field]&&data[field].status!=='generating')return Promise.resolve(data[field]);
      const retryingPrior=retry&&data[field]?.can_refresh;
      const startedAt=data[field]?.started_at_ms??Date.now();
      const request=(async()=>{
        let result;
        try {
          do {
            result=await api('/api/materials/'+kind,{book_id:data.book.id,chapter_id:data.chapter.id,retry});
            retry=false;
            if(result.status==='generating')await new Promise(resolve=>setTimeout(resolve,1500));
          } while(result.status==='generating');
        } catch(error) {
          result={status:'error',message:`${name}请求未完成：${error.message}。可重试或先看原文。`};
        }
        const previous=data[field];
        if(retryingPrior && result.status!=='ready' && previous?.can_refresh){
          result={...previous,refresh_error:result.message||'更新未完成。'};
        }
        data[field]=result;
        pending.delete(key);
        onChange(data);
        return result;
      })();
      pending.set(key,{promise:request,startedAt});
      return request;
    }
  };
}
