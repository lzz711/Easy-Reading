const terrains = [
  '高山', '平原', '长河河谷', '内湖与盆地', '林地与湿地', '海洋群岛',
  '极地', '石城与港口', '花坡与园林', '荒原与沙地',
];

function terrainFor(book) {
  if (terrains.includes(book?.terrain)) return book.terrain;
  const region = book?.region || '';
  if (/极地|雪|浮冰/.test(region)) return '极地';
  if (/沙地|干旱|荒原/.test(region)) return '荒原与沙地';
  if (/内湖|盆地/.test(region)) return '内湖与盆地';
  if (/河谷|长河|河峡|河流/.test(region)) return '长河河谷';
  if (/花|园林|诗坡/.test(region)) return '花坡与园林';
  if (/林|湿地|芦荡/.test(region)) return '林地与湿地';
  if (/城|港口|商港|集镇/.test(region)) return '石城与港口';
  if (/海|岛|岬|航道/.test(region)) return '海洋群岛';
  if (/平原|田野|牧地/.test(region)) return '平原';
  return book ? '高山' : '';
}

export function installAtlasEditor({catalog, getBooks, bookArt, draftSummary, isModelConfigured, openModelSettings, onSubmit}) {
  const dialog = document.querySelector('#atlas-editor-dialog');
  const form = dialog.querySelector('form');
  const library = dialog.querySelector('#atlas-edit-library');
  const title = dialog.querySelector('#atlas-edit-title');
  const author = dialog.querySelector('#atlas-edit-author');
  const terrain = dialog.querySelector('#atlas-edit-terrain');
  const summary = dialog.querySelector('#atlas-edit-summary');
  const draft = dialog.querySelector('#atlas-draft');
  const status = dialog.querySelector('#atlas-editor-status');
  const picker = dialog.querySelector('#atlas-icon-picker');
  const iconChoice = dialog.querySelector('#atlas-icon-choice');
  const iconSearch = dialog.querySelector('#atlas-icon-query');
  const iconGrid = dialog.querySelector('#atlas-icon-grid');
  const submit = dialog.querySelector('#atlas-editor-submit');
  let original = null;
  let iconId = '';
  let request = 0;

  terrain.replaceChildren(new Option('选择地形', ''), ...terrains.map(name => new Option(name, name)));

  function setStatus(message) {
    status.textContent = message;
    status.hidden = !message;
  }

  function renderIcons() {
    const query = iconSearch.value.trim().toLowerCase();
    const matches = catalog.filter(book => [book.title, book.region, book.topic, terrainFor(book)]
      .join(' ').toLowerCase().includes(query));
    const list = matches.map(book => {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.icon = book.id;
      button.setAttribute('aria-pressed', String(book.id === iconId));
      const caption = document.createElement('span');
      caption.textContent = book.title;
      button.append(bookArt(book), caption);
      return button;
    });
    iconGrid.replaceChildren(...list);
    if (!matches.length) iconGrid.textContent = '没有找到匹配的插画。';
  }

  function updateIcon() {
    const icon = catalog.find(book => book.id === iconId);
    iconChoice.textContent = icon ? `· ${icon.title}` : '';
    for (const button of iconGrid.querySelectorAll('[data-icon]')) {
      button.setAttribute('aria-pressed', String(button.dataset.icon === iconId));
    }
  }

  iconGrid.addEventListener('click', event => {
    const button = event.target.closest('[data-icon]');
    if (!button) return;
    iconId = button.dataset.icon;
    updateIcon();
  });
  iconSearch.addEventListener('input', renderIcons);
  picker.addEventListener('toggle', () => { if (picker.open) renderIcons(); });

  library.addEventListener('change', () => {
    const edition = getBooks().find(book => book.id === library.value);
    if (!edition) return;
    title.value = edition.title;
    author.value = edition.author === '本地导入' ? '' : (edition.author || '');
    if (!author.value) author.focus();
  });

  function fields() {
    title.value = title.value.trim();
    author.value = author.value.trim();
    return {title:title.value, author:author.value, terrain:terrain.value};
  }

  draft.addEventListener('click', async () => {
    if (!isModelConfigured()) {
      openModelSettings(() => {
        draft.textContent = 'AI 起草简介';
        setStatus('模型已配置，可以起草简介。');
      });
      return;
    }
    const input = fields();
    if (!form.reportValidity()) return;
    const before = summary.value;
    const pending = ++request;
    draft.disabled = true;
    setStatus('正在起草简介…');
    try {
      const result = await draftSummary(input);
      if (pending !== request || !dialog.open) return;
      if (summary.value !== before || title.value.trim() !== input.title ||
          author.value.trim() !== input.author || terrain.value !== input.terrain) {
        setStatus('表单已修改，保留了你当前的内容。');
        return;
      }
      if (result.status === 'ready') summary.value = result.summary;
      setStatus(result.status === 'ready' ? '草稿已填入，可以继续修改。' : result.message);
    } catch (error) {
      if (pending === request && dialog.open) setStatus(error.message);
    } finally {
      if (pending === request) draft.disabled = false;
    }
  });

  dialog.addEventListener('close', () => { request++; });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const input = fields();
    if (!form.reportValidity()) return;
    const {terrain:region} = input;
    const book = {...original, ...input, iconId,
      region:original && region === terrainFor(original) ? original.region : region,
      editionId:library.value || undefined,
      summary:summary.value.trim().split(/\n\s*\n/).filter(Boolean)};
    if (onSubmit(book, original)) dialog.close();
  });

  return {open(book = null, editionId = '') {
    request++;
    original = book;
    draft.disabled = false;
    draft.textContent = isModelConfigured() ? 'AI 起草简介' : '配置 AI';
    const editions = getBooks().map(item => new Option(item.title, item.id));
    library.replaceChildren(new Option('手动填写', ''), ...editions);
    library.value = editionId;
    title.value = book?.title || '';
    author.value = book?.author || '';
    terrain.value = terrainFor(book);
    summary.value = book?.summary.join('\n\n') || '';
    iconId = book?.iconId || book?.id || 'guwen-guanzhi';
    picker.open = false;
    iconSearch.value = '';
    iconGrid.replaceChildren();
    updateIcon();
    setStatus('');
    dialog.querySelector('#atlas-editor-title').textContent = book ? '编辑书籍' : '添加书籍';
    submit.textContent = book ? '保存修改' : '选择地图落点';
    dialog.showModal();
  }};
}
