import {markdown} from './markdown.js';
import {stripChapterHeading} from './framework.js';
import {materialRefresh,numberedHeading} from './brief.js';
import {renderGenerationStatus,renderGenerationDuration} from './generation-status.js';

const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export function followupButton(label, question, mode='ask') {
  return `<button class="reading-followup" type="button" data-reading-mode="${escape(mode)}" data-reading-question="${escape(question)}">${escape(label)}</button>`;
}

function practiceQuestions(questions) {
  if(!questions.length)return '';
  return `<section class="lesson-practice">
    <h2>试着想一想</h2>
    <ol>${questions.map(({question,hint})=>`<li>
      <p>${escape(question)}</p>
      ${hint?`<details class="lesson-hint"><summary>看提示</summary><p>${escape(hint)}</p></details>`:''}
      ${followupButton('引导我思考', `我读完了本节精读，想讨论：“${question}” 请结合本章原文，一次只问我一个问题。`, 'socratic')}
    </li>`).join('')}</ol>
  </section>`;
}

export function renderLesson(data,{loading=false,configured=true,startedAt}={}) {
  const {walkthrough,lesson,chapter,overview}=data;
  const pending=loading||walkthrough?.status==='generating';
  const start=startedAt??walkthrough?.started_at_ms;
  if(walkthrough?.status==='ready') {
    const {extension,questions,check}=walkthrough;
    const sections=walkthrough.sections.map((section,index)=>`
      <section class="lesson-section" data-reading-evidence="${escape(section.evidence_id)}">
        <h2>${numberedHeading(section.title,index)}</h2>
        ${section.paragraphs.map(markdownBlock=>markdown(markdownBlock)).join('')}
        ${section.example?`<p class="lesson-example" data-reading-evidence=""><strong>举个例子</strong> ${escape(section.example)}</p>`:''}
      </section>`).join('');
    const sources=walkthrough.evidence.map(item=>`<li><button class="reading-followup" type="button" data-lesson-evidence="${escape(item.id)}">${escape(item.title)} ↗</button></li>`).join('');
    return `<article class="study-lesson">
      <p class="brief-lead">${escape(walkthrough.lead)}</p>
      ${sections}
      ${extension?`<section class="lesson-extension"><h2>延伸思考</h2><h3>${escape(extension.title)}</h3><p>${escape(extension.body)}</p></section>`:''}
      ${practiceQuestions(questions?.length?questions:check?[{question:check}]:[])}
      ${pending?'':renderGenerationDuration(walkthrough.generation_seconds)}
      <details class="brief-info"><summary>讲解依据</summary><ul class="lesson-sources">${sources}</ul></details>
      ${walkthrough.can_refresh?materialRefresh('generate-lesson','精读',{loading,startedAt:start,configured,message:walkthrough.refresh_error}):''}
    </article>`;
  }
  if(lesson||overview) {
    const body=stripChapterHeading(lesson,[chapter.title,chapter.short_title,overview?.english_title].filter(Boolean));
    const guide=overview?`<div class="study-lesson">
      <p class="brief-lead">${escape(overview.lead)}</p>
      ${overview.cards.map((item,index)=>`<section class="lesson-section" data-reading-evidence="${escape(item.evidence_id)}"><h2>${escape(item.title)}</h2><p>${escape(item.text)} <button type="button" class="citation" data-citation="${escape(item.evidence_id)}" aria-label="查看第 ${index+1} 条原文证据">[${index+1}]</button></p></section>`).join('')}
      ${overview.question?practiceQuestions([{question:overview.question}]):''}
    </div>`:'';
    const material=`<article class="lesson-card markdown-body study-lesson-existing">${markdown(body)}</article>`;
    const existing=body?material+(guide?`<details class="brief-info"><summary>要点与原文</summary>${guide}</details>`:''):guide;
    return existing+materialRefresh('generate-lesson','精读',{loading:pending,startedAt:start,configured,message:walkthrough?.message});
  }
  if(pending)return renderGenerationStatus('正在生成精读…',start);
  const blocked=['too_long','insufficient','reference_only'].includes(walkthrough?.status);
  const message=walkthrough?.message
    ||(blocked?'请直接阅读本节原文。':configured?'生成后可按概念阅读讲解、例子和思考题。':'配置模型后可生成精读讲解。');
  return `<section class="lesson-unavailable">
    <p role="status">${escape(message)}</p>
    ${!blocked&&configured?`<button type="button" class="primary-button" id="generate-lesson">${walkthrough?.status==='error'?'重试生成':'生成精读讲解'}</button>`:''}
  </section>`;
}
