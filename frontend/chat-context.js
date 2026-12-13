// Retrieval is a per-turn choice; both choices share one visible conversation.
export function normalMessages(history,question){
  const pairs=history.map(message=>({role:message.role,content:message.content}));
  return [...pairs,{role:'user',content:question}];
}

export function conversationKey(mode){
  return mode;
}

const olderReadingPrompts=[
  /^我读完了本节(?:简版|导读|通览)。请用一个生活中的例子讲清这节最容易混淆的概念，并说说这个类比的边界。$/,
  /^我读完本节讲解，想讨论这个问题：“[^\n]+” 请先引导我想一想。$/,
  /^我想讨论：“[^\n]+” 请先引导我想一想。$/,
  /^我想弄懂框架导图里的“[^\n]+”这一分支(?:（[^\n]+）)?。请先用通俗的话说明，再举一个具体例子。$/,
];

export function composeReadingDraft(draft,question,previous=''){
  let text=draft.trimEnd();
  while(text){
    const matched=[previous,question].find(prompt=>prompt&&(text===prompt||text.endsWith(`\n\n${prompt}`)));
    if(matched){text=text.slice(0,-matched.length).trimEnd();continue;}
    const boundary=text.lastIndexOf('\n\n');
    const last=boundary<0?text:text.slice(boundary+2);
    if(!olderReadingPrompts.some(pattern=>pattern.test(last)))break;
    text=boundary<0?'':text.slice(0,boundary).trimEnd();
  }
  return text?`${text}\n\n${question}`:question;
}

export function conversationReply(result){
  if(result.status==='model_error'||result.status==='clarification')return null;
  if(['general','greeting','study_plan'].includes(result.status))return result.answer;
  if(['verified','unverified'].includes(result.status)&&result.claims?.length){
    return (result.claims.map(claim=>claim.text).join('\n')+(result.follow_up?'\n继续思考：'+result.follow_up:'')).slice(0,12000);
  }
  return result.message||(result.status==='retrieval_only'?'本轮只检索原文，尚未生成讲解。':'本轮原文依据不足，暂未给出讲解。');
}

export function contextSummary(context){
  if(!context)return '';
  const parts=[`近期原话 ${context.recent_rounds} 轮`];
  if(context.older_rounds)parts.push(`旧对话摘要 ${context.summarized_rounds} 轮`,`找回原话 ${context.recalled_rounds} 轮`);
  parts.push(`上下文约 ${context.estimated_tokens} ${context.counter==='utf8_bytes_conservative'?'字节（保守估算）':'tokens（估算）'}`);
  return parts.join(' · ')+(context.warnings?.length?'。'+context.warnings.join('；'):'');
}
