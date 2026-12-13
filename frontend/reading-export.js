function exportEdition(data, tab) {
  if (tab === 'summary') return data.brief?.status === 'ready' ? data.brief : null;
  if (tab === 'lesson') return data.walkthrough?.status === 'ready' ? data.walkthrough : null;
  return null;
}

export function canExportReading(data, tab) {
  return Boolean(exportEdition(data, tab));
}

const singleLine = value => String(value ?? '').replace(/\s+/g,' ').trim();

function sectionName(title, index) {
  const clean = singleLine(title);
  if (/^(?:[一二三四五六七八九十]+、|\d+[、.．]\s*)/.test(clean)) return clean;
  return ('一二三四五六七八九十'[index] ?? String(index + 1)) + '、' + clean;
}

export function readingMarkdown(data, tab, {level=1, includeBook=true}={}) {
  const edition = exportEdition(data, tab);
  if (!edition) return null;
  const label = tab === 'summary' ? '通览' : '精读';
  const chapter = singleLine(data.chapter.short_title || data.chapter.title);
  const book = singleLine(data.book.title);
  const head = (depth, title) => `${'#'.repeat(level+depth)} ${title}`;
  const blocks = [head(0, includeBook ? `${chapter} · ${label}` : label), includeBook && `书籍：${book}`, edition.lead];
  const sources = new Map((edition.evidence ?? []).map(item => [item.id, item]));
  const cited = new Map();
  function cite(id) {
    if (!sources.has(id)) return;
    if (!cited.has(id)) cited.set(id, cited.size + 1);
    blocks.push(`原文依据 [${cited.get(id)}]`);
  }

  if (tab === 'summary') {
    edition.points.forEach((point, index) => {
      blocks.push(head(1,sectionName(point.title,index)), point.body);
      cite(point.evidence_id);
    });
    if (edition.takeaway) blocks.push(head(1,'小结'), edition.takeaway);
  } else {
    edition.sections.forEach((section, index) => {
      blocks.push(head(1,sectionName(section.title,index)), ...section.paragraphs);
      if (section.example) blocks.push(`**举个例子** ${section.example}`);
      cite(section.evidence_id);
    });
    if (edition.extension) {
      blocks.push(head(1,'延伸思考'), head(2,singleLine(edition.extension.title)), edition.extension.body);
    }
    const questions = edition.questions?.length ? edition.questions :
      edition.check ? [{question:edition.check}] : [];
    if (questions.length) {
      blocks.push(head(1,'思考题'), questions.map(({question,hint}, index) =>
        `${index + 1}. ${singleLine(question)}${hint ? `\n   - 提示：${singleLine(hint)}` : ''}`).join('\n'));
    }
  }
  if (cited.size) {
    blocks.push(head(1,'原文依据'));
    for (const [id, number] of cited) {
      const item = sources.get(id);
      const lines = item.start_line === item.end_line ? `第 ${item.start_line} 行` :
        `第 ${item.start_line}–${item.end_line} 行`;
      blocks.push(head(2,`[${number}] ${singleLine(item.title) || chapter}（${lines}）`));
      if (item.text) blocks.push(item.text.split(/\r?\n/).map(line => `> ${line}`).join('\n'));
    }
  }

  const safeName = Array.from(`${book} - ${chapter}`.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_'))
    .slice(0, 100).join('').trim();
  return {filename:`${safeName} - ${label}.md`, text:blocks.filter(Boolean).join('\n\n') + '\n'};
}

export function combineReading({book,chapters}, kinds) {
  const selected = chapters.filter(chapter =>
    kinds.some(tab => canExportReading(chapter,tab)));
  if (!selected.length) return null;
  if (selected.length === 1) {
    const data = {...selected[0],book};
    const editions = kinds.filter(tab=>canExportReading(data,tab));
    if (editions.length === 1) return readingMarkdown(data,editions[0]);
  }

  const title = singleLine(book.title);
  const blocks = [`# ${title} · 阅读材料`];
  if (selected.length > 1) {
    blocks.push('## 目录', selected.map((row,index)=>`${index+1}. ${singleLine(row.chapter.short_title)}`).join('\n'));
  }
  for (const row of selected) {
    blocks.push(`## ${singleLine(row.chapter.short_title)}`);
    for (const kind of kinds) {
      const edition = readingMarkdown({...row,book},kind,{level:3,includeBook:false});
      if (edition) blocks.push(edition.text.trim());
    }
  }

  const file = Array.from(title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_')).slice(0,80).join('');
  return {filename:`${file} - 阅读材料.md`,text:blocks.join('\n\n')+'\n'};
}
