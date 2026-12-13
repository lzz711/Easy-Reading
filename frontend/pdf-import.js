export const PDF_FILE_LIMIT=100*1024*1024;
const UPLOAD_CHUNK=2*1024*1024;
export async function pdfFingerprint(file){
  const sample=256*1024,encoder=new TextEncoder();
  const metadata=encoder.encode(JSON.stringify([file.name,file.size,file.lastModified]));
  const first=new Uint8Array(await file.slice(0,sample).arrayBuffer());
  const last=new Uint8Array(await file.slice(Math.max(sample,file.size-sample)).arrayBuffer());
  const bytes=new Uint8Array(metadata.length+first.length+last.length);bytes.set(metadata);bytes.set(first,metadata.length);bytes.set(last,metadata.length+first.length);
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))].map(value=>value.toString(16).padStart(2,'0')).join('');
}
function base64(bytes){let result='';for(let i=0;i<bytes.length;i+=32768)result+=String.fromCharCode(...bytes.subarray(i,i+32768));return btoa(result);}
export function parseReadingUnits(text,pageCount){
  const rows=text.split(/\r?\n/).filter(line=>line.trim()).map(line=>{const match=line.match(/^\s*(\d+)\s*[|｜]\s*(.+?)\s*$/);if(!match)throw new Error('目录请按“PDF 页码 | 标题”逐行填写。');return {page:Number(match[1]),title:match[2]};});
  if(!rows.length||rows[0].page!==1)throw new Error('目录须从 PDF 第 1 页开始，可添加“1 | 封面与开篇”。');
  let previous=0;for(const row of rows){if(!Number.isSafeInteger(row.page)||row.page<=previous||row.page>pageCount||row.title.length>140)throw new Error('目录页码须递增且不重复，标题最多140字。');previous=row.page;}
  return rows;
}
export function installPDFImport({api,toast,onImported}){
  const $=selector=>document.querySelector(selector);
  const dialog=$('#pdf-import-dialog');
  let job=null,pages=[],generation=null,index=0,timer=null,working=false,request=0,storageWarning=false,unsavedEdits={},uploadBusy=false;
  const saveId=id=>{try{if(id)localStorage.setItem('educator-pdf-import',id);else localStorage.removeItem('educator-pdf-import');}catch{}};
  const draftKey=id=>`educator-pdf-draft:${id}`;
  const clearDraft=id=>{try{localStorage.removeItem(draftKey(id));}catch{}};
  function readDraft(){
    try{const draft=JSON.parse(localStorage.getItem(draftKey(job.id)));return draft?.generation===job.generation&&draft.edits&&typeof draft.edits==='object'?draft:null;}catch{return null;}
  }
  function saveDraft(changedPage){
    if(job?.status!=='review'||generation!==job.generation)return;
    try{
      if(changedPage)unsavedEdits[changedPage.number]=changedPage.text;
      const edits={...readDraft()?.edits,...unsavedEdits};
      localStorage.setItem(draftKey(job.id),JSON.stringify({generation,index,edits,
        outlineMode:$('#pdf-reading-mode').value,outlineText:$('#pdf-outline-text').value,bookTitle:$('#pdf-book-title').value}));
      unsavedEdits={};
      $('#pdf-draft-status').textContent='校对草稿已保存在本机，刷新后可继续；确认后加入书架。';
      storageWarning=false;
    }catch{
      $('#pdf-draft-status').textContent='校对草稿未能保存到本机，请保持本页打开，并尽快确认或复制备份。';
      if(!storageWarning)toast('本机草稿空间不足或不可用，校对修改暂时只保留在本页。');storageWarning=true;
    }
  }
  function savePage(){const page=pages[index];if(page&&page.text!==$('#pdf-page-text').value){page.text=$('#pdf-page-text').value;saveDraft(page);}}
  function outlineControls(reset=false){
    const mode=$('#pdf-reading-mode').value,editor=$('#pdf-outline-text');
    $('#pdf-outline-editor').hidden=mode==='pages';
    if(reset&&mode!=='pages'&&!(mode==='manual'&&editor.value.trim()))editor.value=(job.reading_options?.[mode]||[{page:1,title:'开篇'}]).map(row=>`${row.page} | ${row.title}`).join('\n');
    const source={pdf_bookmarks:'PDF 自带目录书签',text_headings:'页面标题候选，可能有误，请核对',none:'未识别到目录，可自定义或按页阅读'}[job.outline_source||'none'];
    $('#pdf-outline-note').textContent=`${source} · 共 ${pages.length} 页。目录使用 PDF 文件页码，不是印刷页码；确认后按此划分阅读和问答范围。`;
  }
  function showPage(){
    const page=pages[index];if(!page)return;
    $('#pdf-page-picker').value=String(index);
    $('#pdf-page-text').value=page.text;
    $('#pdf-page-image').src=`/api/import-jobs/${job.id}/pages/${page.number}.png?v=${generation}`;
    $('#pdf-page-image').alt=`原 PDF 第 ${page.number} 页`;
    $('#pdf-page-method').textContent=`第 ${page.number} 页 · ${page.method==='ocr'?'本地 OCR':'提取文字层'}${page.low_confidence_lines?` · ${page.low_confidence_lines} 行低置信度，建议重点校对`:!page.text?' · 未识别到文字，请核对原页':''}`;
    $('#pdf-page-previous').disabled=index===0;$('#pdf-page-next').disabled=index===pages.length-1;
    $('#pdf-page-preview').scrollTop=0;$('#pdf-page-text').scrollTop=0;
    saveDraft();
  }
  function render(){
    if(!job)return;
    const processing=job.status==='processing',uploading=job.status==='uploading',review=job.status==='review',failed=['failed','cancelled'].includes(job.status);
    $('#pdf-import-name').textContent=job.filename;
    $('#pdf-import-message').textContent=job.message;
    $('#pdf-processing').hidden=!processing&&!uploading;$('#pdf-review').hidden=!review;
    $('#pdf-import-upload').hidden=!uploading||uploadBusy;
    $('#pdf-import-retry').hidden=!failed;$('#pdf-import-reprocess').hidden=!review;
    $('#pdf-import-confirm').hidden=!review;
    $('#pdf-import-cancel').hidden=!['processing','review'].includes(job.status);
    $('#pdf-import-cancel').disabled=working;$('#pdf-import-confirm').disabled=working;
    $('#pdf-import-retry').disabled=working;$('#pdf-import-reprocess').disabled=working;
    $('#pdf-page-text').disabled=working;$('#pdf-page-picker').disabled=working;
    $('#pdf-import-cancel').hidden=!['uploading','processing','review','failed'].includes(job.status);
    $('#pdf-import-status').textContent=uploading?'分片上传':processing?'本地处理':review?'校对与目录确认':job.status==='cancelled'?'已取消':'处理未完成';
    const bar=$('#pdf-import-progress');
    if(uploading){bar.max=job.size;bar.value=job.uploaded_bytes||0;}else if(job.total){bar.max=job.total;bar.value=job.done||0;}else bar.removeAttribute('value');
    $('#pdf-import-count').textContent=uploading?`${((job.uploaded_bytes||0)/1024/1024).toFixed(1)} / ${(job.size/1024/1024).toFixed(1)} MB`:job.total?`${job.done||0} / ${job.total} 页${job.reused_pages?` · 复用 ${job.reused_pages} 页`:''}`:'正在读取页数…';
    $('#pdf-import-task').hidden=job.status==='complete';
    $('#pdf-import-task').textContent=uploading?'PDF 上传未完成 · 继续':processing?`PDF 处理中${job.total?` · ${job.done||0}/${job.total} 页`:''}`:review?'PDF 已就绪 · 校对与目录':'PDF 导入未完成 · 查看';
    if(review&&generation!==job.generation){
      generation=job.generation;pages=job.pages.map(page=>({...page}));index=0;unsavedEdits={};
      const draft=readDraft();
      if(draft){for(const page of pages)if(typeof draft.edits[page.number]==='string')page.text=draft.edits[page.number];if(Number.isInteger(draft.index)&&draft.index>=0&&draft.index<pages.length)index=draft.index;}
      $('#pdf-book-title').value=draft?.bookTitle??(job.suggested_title||job.filename.replace(/\.pdf$/i,'').slice(0,140));
      $('#pdf-reading-mode').value=draft?.outlineMode||(job.reading_options?.sections?.length?'sections':'pages');
      for(const name of ['sections','chapters'])$(`#pdf-reading-mode option[value="${name}"]`).disabled=!job.reading_options?.[name]?.length;
      outlineControls(true);if(typeof draft?.outlineText==='string')$('#pdf-outline-text').value=draft.outlineText;
      const picker=$('#pdf-page-picker');picker.replaceChildren(...pages.map((p,i)=>{const option=document.createElement('option');option.value=String(i);option.textContent=`第 ${p.number} 页${p.method==='ocr'?' · OCR':''}${p.low_confidence_lines?' · 待核对':''}`;return option;}));
      showPage();
    }
  }
  function open(){if(!job)return;render();if(!dialog.open)dialog.showModal();}
  async function poll(){
    if(!job)return;
    const identity=job.id,token=request;
    try{
      const result=await api(`/api/import-jobs/${identity}`);
      if(token!==request)return;
      job=result;render();
      if(job.status==='review'&&dialog.open)showPage();
      if(job.status==='processing')timer=setTimeout(poll,1000);
    }catch(error){
      if(token!==request)return;
      $('#pdf-import-message').textContent='暂时连不上本地服务，稍后自动重试。任务编号已保留。';
      timer=setTimeout(poll,3000);
    }
  }
  async function action(name,payload={}){
    if(!job||working)return;
    savePage();working=true;if(name==='cancel'){request++;uploadBusy=false;}render();
    try{
      const result=await api(`/api/import-jobs/${job.id}/${name}`,payload);
      if(name==='confirm'||(name==='retry'&&result.generation!==job.generation))clearDraft(job.id);
      job=result;render();
      clearTimeout(timer);request++;
      if(name==='confirm'){
        saveId(null);$('#pdf-import-task').hidden=true;dialog.close();
        await onImported(result.book,result.id);toast('书籍已加入书架，可以开始阅读与学习。');
      }else if(job.status==='processing')timer=setTimeout(poll,300);
    }catch(error){toast(error.message);}
    finally{working=false;if(job?.status!=='complete')render();}
  }
  $('#pdf-import-task').addEventListener('click',open);
  $('#pdf-import-close').addEventListener('click',()=>{savePage();dialog.close();});
  dialog.addEventListener('cancel',savePage);
  $('#pdf-page-text').addEventListener('input',savePage);
  $('#pdf-page-picker').addEventListener('change',()=>{savePage();index=Number($('#pdf-page-picker').value);showPage();});
  $('#pdf-page-previous').addEventListener('click',()=>{savePage();index=Math.max(0,index-1);showPage();});
  $('#pdf-page-next').addEventListener('click',()=>{savePage();index=Math.min(pages.length-1,index+1);showPage();});
  $('#pdf-import-cancel').addEventListener('click',()=>action('cancel'));
  $('#pdf-import-retry').addEventListener('click',()=>action('retry'));
  $('#pdf-import-reprocess').addEventListener('click',()=>action('retry',{force_ocr:true}));
  const resumeUpload=$('#resume-pdf-upload');
  $('#pdf-import-upload').addEventListener('click',()=>resumeUpload.click());
  resumeUpload.addEventListener('change',async ()=>{
    const file=resumeUpload.files[0];resumeUpload.value='';
    if(file)try{await controller.startFile(file,job?.generation_mode);}catch(error){toast(error.message);}
  });
  $('#pdf-reading-mode').addEventListener('change',()=>{outlineControls(true);saveDraft();});
  for(const id of ['pdf-outline-text','pdf-book-title'])$(`#${id}`).addEventListener('input',()=>saveDraft());
  $('#pdf-import-confirm').addEventListener('click',()=>{try{savePage();const payload={pages:pages.map(page=>page.text),title:$('#pdf-book-title').value};if($('#pdf-reading-mode').value!=='pages')payload.reading_units=parseReadingUnits($('#pdf-outline-text').value,pages.length);action('confirm',payload);}catch(error){toast(error.message);}});
  const controller={
    async startFile(file,generationMode='manual',onJob){
      if(!file.size||file.size>PDF_FILE_LIMIT)throw new Error('PDF 最大为 100 MB，文件不能为空。');
      if(uploadBusy){open();return;}
      const fingerprint=await pdfFingerprint(file),key=`educator-pdf-upload:${fingerprint}`;
      let identity;try{identity=localStorage.getItem(key);}catch{}
      if(job&&!['complete','cancelled'].includes(job.status)&&job.fingerprint!==fingerprint){open();toast('请先确认或取消当前 PDF，再选择新文件。');return;}
      let resumed=null;
      if(identity){try{resumed=await api(`/api/import-jobs/${identity}`);}catch(error){if(![400,404].includes(error.status))throw error;}}
      if(resumed?.status==='complete')resumed=null;
      if(resumed?.status==='cancelled')resumed=await api(`/api/import-jobs/${identity}/retry`,{});
      job=resumed||await api('/api/pdf-uploads',{filename:file.name,size:file.size,fingerprint,generation_mode:generationMode});
      onJob?.(job.id);
      try{localStorage.setItem(key,job.id);}catch{}saveId(job.id);clearTimeout(timer);const token=++request;generation=null;pages=[];
      if(job.status!=='uploading'){open();if(job.status==='processing')timer=setTimeout(poll,300);return;}
      uploadBusy=true;open();
      try{
        let offset=job.uploaded_bytes||0;
        while(offset<file.size){
          const bytes=new Uint8Array(await file.slice(offset,offset+UPLOAD_CHUNK).arrayBuffer());
          if(token!==request)return;
          const result=await api(`/api/import-jobs/${job.id}/upload`,{offset,content_base64:base64(bytes)});
          if(token!==request)return;job=result;offset=result.uploaded_bytes;render();
        }
        const result=await api(`/api/import-jobs/${job.id}/finish-upload`,{});
        if(token!==request)return;job=result;render();timer=setTimeout(poll,300);
      }catch(error){if(token===request){job.message='上传中断，已完成分片保留；请重新选择同一文件继续。';render();toast(error.message);}}
      finally{if(token===request){uploadBusy=false;render();}}
    },
    async start(payload){
      if(job&&!['complete','cancelled'].includes(job.status)){open();toast('还有一份 PDF 导入未完成，请先确认或取消，再选择新文件。');return;}
      const result=await api('/api/import-jobs',payload);
      clearTimeout(timer);request++;job=result;generation=null;pages=[];saveId(job.id);open();timer=setTimeout(poll,300);
    },
    async resume(){
      let id;try{id=localStorage.getItem('educator-pdf-import');}catch{}
      if(!id)return;
      try{job=await api(`/api/import-jobs/${id}`);if(job.status==='complete'){clearDraft(id);saveId(null);return;}render();if(job.status==='processing')timer=setTimeout(poll,300);}
      catch(error){if([400,404].includes(error.status)){saveId(null);return;}toast('暂时无法恢复 PDF 任务，任务编号和校对草稿已保留，稍后自动重试。');clearTimeout(timer);timer=setTimeout(()=>this.resume(),3000);}
    }
  };
  return controller;
}
