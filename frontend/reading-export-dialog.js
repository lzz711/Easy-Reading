import {combineReading} from './reading-export.js';
import {markdown} from './markdown.js';

const fields={summary:'brief',lesson:'walkthrough'};
const captions={brief:'通览',walkthrough:'精读'};

function download(content, filename, type) {
  const url=URL.createObjectURL(new Blob([content],{type}));
  const link=document.createElement('a');
  link.download=filename;
  link.href=url;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export function printMarkup(text) {
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Easy-Reading</title><style>
    @font-face{font-family:ReadingSerif;src:url('/fonts/SourceHanSerifCN-VF.otf.woff2') format('woff2');font-weight:200 900}
    @page{size:A4;margin:18mm 19mm}
    body{font:11.5pt/1.65 ReadingSerif,"Songti SC",SimSun,serif;color:#213528;margin:0;overflow-wrap:anywhere}
    h1,h2,h3,h4,h5,h6{line-height:1.35;break-after:avoid;margin:1em 0 .35em}
    h1{font-size:23pt}h2{font-size:17pt}h3{font-size:14pt}h4,h5,h6{font-size:12pt}
    p,ol,ul{margin:.25em 0 .75em}
    p,li{orphans:2;widows:2}
    blockquote{margin:.8em 0;padding:.15em 0 .15em 1em;border-left:2px solid #9bb19b;color:#435948}
    table{width:100%;border-collapse:collapse}th,td{border:1px solid #c8d3c8;padding:.25em .45em}
    pre{white-space:pre-wrap}
    </style><body>${markdown(text,0,true)}</body></html>`;
}

function printPdf(file) {
  const frame=document.createElement('iframe');
  frame.title='PDF 打印预览';
  frame.style.cssText='position:fixed;left:-10000px;top:0;width:210mm;height:297mm;border:0';
  frame.onload=async ()=>{
    const view=frame.contentWindow;
    try {
      await view.document.fonts.ready;
      view.addEventListener('afterprint',()=>frame.remove(),{once:true});
      view.focus();
      view.print();
    } catch {
      frame.remove();
    }
  };
  frame.srcdoc=printMarkup(file.text);
  document.body.append(frame);
}

export function installReadingExports(api,getState) {
  const dialog=document.getElementById('reading-export-dialog');
  const form=document.getElementById('reading-export-form');
  const list=document.getElementById('reading-export-chapters');
  const status=document.getElementById('reading-export-status');
  const submit=document.getElementById('reading-export-submit');
  let source=null,catalog=[],loading=false;

  function selection() {
    const values=new FormData(form);
    const scope=values.get('scope');
    const ids=scope==='selected' ? values.getAll('chapter').map(Number) : [source.chapterId];
    return {scope, kinds:values.getAll('kinds'), format:values.get('format'),
      chapters:scope==='all'?null:ids};
  }

  function refresh() {
    if (!source) return;
    const {chapters,kinds,scope,format}=selection();
    list.hidden=scope!=='selected';
    const rows=catalog.filter(row=>chapters===null||chapters.includes(row.chapter.id));
    const ready=rows.map(row=>kinds.filter(kind=>row.available.includes(fields[kind])).length);
    const count=ready.reduce((total,n)=>total+n,0);
    submit.disabled=loading||!count;
    submit.textContent=loading?'处理中…':format==='pdf'?'打开打印预览':'导出';
    if (loading) return;
    const missing=ready.length*kinds.length-count;
    status.textContent=!kinds.length ? '请选择通览或精读。' : count ?
      `将导出 ${ready.filter(Boolean).length} 个章节、${count} 篇材料${missing ? `，跳过 ${missing} 篇未生成内容` : ''}。` :
      '当前范围内没有可导出的已生成材料。';
  }

  document.getElementById('reading-export').addEventListener('click',async ()=>{
    if (loading) return;
    const {bookId,chapterId,tab}=getState();
    source={bookId,chapterId};
    form.reset();
    form.querySelector(`input[name="kinds"][value="${tab==='lesson'?'lesson':'summary'}"]`).checked=true;
    list.replaceChildren();
    catalog=[];
    loading=true;
    dialog.showModal();
    status.textContent='正在读取已生成材料…';
    refresh();
    try {
      const result=await api(`/api/books/${bookId}/reading-export`);
      catalog=result.chapters;
      for (const row of catalog) {
        const label=document.createElement('label');
        const box=document.createElement('input');
        box.type='checkbox';box.name='chapter';box.value=row.chapter.id;
        box.disabled=!row.available.length;
        box.checked=row.chapter.id===chapterId&&!box.disabled;
        const detail=row.available.map(field=>captions[field]).join(' / ')||'尚未生成';
        label.append(box,document.createTextNode(` ${row.chapter.short_title}（${detail}）`));
        list.append(label);
      }
      loading=false;
      refresh();
    } catch (error) {
      loading=false;
      status.textContent=error.message;
      submit.disabled=true;
      submit.textContent='导出';
    }
  });
  form.addEventListener('change',refresh);
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if (loading||submit.disabled) return;
    const {chapters,kinds,format}=selection();
    loading=true;
    status.textContent='正在整理导出文件…';
    refresh();
    try {
      const rows=await api(`/api/books/${source.bookId}/reading-export`,{chapters,kinds});
      const file=combineReading(rows,kinds);
      if (!file) throw new Error('所选材料暂无可导出的版本。');
      if (format==='docx') {
        const response=await fetch('/api/reading-export/docx',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({markdown:file.text})});
        if (!response.ok) throw new Error((await response.json()).error || 'Word 导出失败。');
        download(await response.blob(),file.filename.replace(/\.md$/,'.docx'));
      } else if (format==='pdf') {
        printPdf(file);
      } else {
        download(file.text,file.filename,'text/markdown;charset=utf-8');
      }
      dialog.close();
      loading=false;
    } catch (error) {
      loading=false;
      refresh();
      status.textContent=error.message;
    }
  });
}
