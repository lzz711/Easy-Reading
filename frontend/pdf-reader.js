const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export function isReferenceSection(chapter) {
  const title=(chapter.short_title||chapter.title||'').trim().replace(/\s+/g,'').toLowerCase();
  return /^(封面(?:与开篇)?|封底|扉页|版权(?:页|声明)?|出版信息|总?目录|目次|书内目录|索引|参考文献|bibliography|index|tableofcontents|contents|cover|copyright|致谢|acknowledg(?:e)?ments)$/.test(title);
}

export function pdfPageRange(data) {
  const total=Number(data.pdf_source?.pages||data.book.import_info?.pages||1);
  const first=Math.max(1,Math.min(total,Number(data.chapter.pdf_start_page||data.chapter.id||1)));
  const last=Math.max(first,Math.min(total,Number(data.chapter.pdf_end_page||first)));
  return {first,last,total};
}

export function pageForEvidence(data,evidence) {
  const {first,last}=pdfPageRange(data);
  const page=data.book.import_info?.page_lines?.find(page=>
    Number(evidence.start_line)<=page.end_line&&Number(evidence.end_line)>=page.start_line);
  return Math.max(first,Math.min(last,page?.number||first));
}

/** Faithful PDF page images are rendered locally; extracted text never enters this reader. */
export function installPDFReader(container,data) {
  const {first,last}=pdfPageRange(data);
  const fileURL=data.pdf_source?.url||`/api/books/${encodeURIComponent(data.book.id)}/original.pdf`;
  const available=data.pdf_source?.available??Boolean(data.book.import_info?.job_id);
  let page=first,zoom=100,request=0;
  if(!available) {
    container.innerHTML='<div class="pdf-reader-unavailable"><h3>暂时无法显示原 PDF</h3><p>这本旧版导入没有保留原文件，请重新导入 PDF。提取文字仍可用于检索。</p></div>';
    return {goToPage(){},destroy(){}};
  }
  const rangeLabel=`本节 PDF 第 ${first===last?first:`${first}–${last}`} 页`;
  container.innerHTML=`<div class="pdf-reader">
    <div class="pdf-reader-toolbar">
      <div class="pdf-reader-page-controls" role="group" aria-label="PDF 翻页">
        <button type="button" data-pdf-previous aria-label="PDF 上一页">‹</button>
        <select data-pdf-page aria-label="PDF 页码" title="${rangeLabel}">${Array.from({length:last-first+1},(_,i)=>`<option value="${first+i}">第 ${first+i} 页</option>`).join('')}</select>
        <button type="button" data-pdf-next aria-label="PDF 下一页">›</button>
      </div>
      <div class="pdf-reader-zoom-controls" role="group" aria-label="PDF 显示选项">
        <button type="button" data-pdf-zoom-out aria-label="缩小 PDF">−</button>
        <button type="button" data-pdf-fit data-pdf-zoom title="点击恢复适宽">100%</button>
        <button type="button" data-pdf-zoom-in aria-label="放大 PDF">+</button>
        <a data-pdf-file href="${escape(fileURL)}#page=${first}" target="_blank" rel="noopener" aria-label="打开原 PDF" title="打开原 PDF"><svg aria-hidden="true"><use href="#i-external"/></svg></a>
      </div>
    </div>
    <div class="pdf-reader-status" data-pdf-status role="status" aria-live="polite"></div>
    <div class="pdf-reader-viewport" tabindex="0" aria-label="PDF 原页阅读区"><div class="pdf-reader-page" data-pdf-canvas></div></div>
  </div>`;
  const find=selector=>container.querySelector(selector),canvas=find('[data-pdf-canvas]'),viewport=find('.pdf-reader-viewport');
  // Older running backends can render retained job pages, but cannot yet
  // stream the original PDF. Keep their page reader usable without a dead link.
  find('[data-pdf-file]').hidden=!data.pdf_source?.available;
  const status=find('[data-pdf-status]');
  function resize() {
    canvas.style.width=`${zoom}%`;
    const zoomReset=find('[data-pdf-fit]');
    zoomReset.textContent=`${zoom}%`;
    zoomReset.setAttribute('aria-label',`恢复适宽，当前 ${zoom}%`);
    find('[data-pdf-zoom-out]').disabled=zoom<=50;
    find('[data-pdf-zoom-in]').disabled=zoom>=250;
  }
  function goToPage(value) {
    const number=Number(value);
    if(!Number.isInteger(number)||number<first||number>last)return;
    page=number;const current=++request;
    find('[data-pdf-page]').value=String(page);
    find('[data-pdf-previous]').disabled=page===first;
    find('[data-pdf-next]').disabled=page===last;
    find('[data-pdf-file]').href=`${fileURL}#page=${page}`;
    status.hidden=false;status.classList.remove('error');status.textContent=`正在打开 PDF 第 ${page} 页…`;
    const image=document.createElement('img');
    image.alt=`原 PDF 第 ${page} 页`;image.decoding='async';
    image.addEventListener('load',()=>{if(current!==request)return;status.hidden=true;});
    image.addEventListener('error',()=>{if(current!==request)return;status.hidden=false;status.classList.add('error');status.textContent='原页暂未加载成功，可切换页码重试，或打开原 PDF 查看。';});
    image.src=`/api/books/${encodeURIComponent(data.book.id)}/pages/${page}.png`;
    canvas.replaceChildren(image);viewport.scrollTop=0;viewport.scrollLeft=0;
    resize();
  }
  find('[data-pdf-previous]').addEventListener('click',()=>goToPage(page-1));
  find('[data-pdf-next]').addEventListener('click',()=>goToPage(page+1));
  find('[data-pdf-page]').addEventListener('change',event=>goToPage(event.target.value));
  find('[data-pdf-zoom-out]').addEventListener('click',()=>{zoom=Math.max(50,zoom-25);resize();});
  find('[data-pdf-zoom-in]').addEventListener('click',()=>{zoom=Math.min(250,zoom+25);resize();});
  find('[data-pdf-fit]').addEventListener('click',()=>{zoom=100;resize();viewport.scrollLeft=0;});
  goToPage(first);
  return {goToPage,destroy(){request++;canvas.replaceChildren();}};
}
