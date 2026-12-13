const readable = '.chapter-brief, .brief-existing, .study-lesson, .study-lesson-existing';

export function installReadingSelection({root, scroller, toolbar, enabled, onAction}) {
  let selected = null, frame = 0, dragging = false;

  function reset() {
    cancelAnimationFrame(frame);
    frame = 0;
    selected = null;
    toolbar.hidden = true;
  }

  function update() {
    const selection = window.getSelection();
    if (!enabled() || !selection?.rangeCount || selection.isCollapsed) return reset();
    const range = selection.getRangeAt(0);
    const start = range.startContainer.parentElement;
    const end = range.endContainer.parentElement;
    const material = start?.closest(readable);
    if (!material || !root.contains(material) || material !== end?.closest(readable)) return reset();
    const text = selection.toString().trim();
    if (!text) return reset();

    const viewport = scroller.getBoundingClientRect();
    const visible = [...range.getClientRects()].filter(rect => rect.width && rect.height &&
      rect.bottom > viewport.top && rect.top < viewport.bottom);
    if (!visible.length) return reset();
    const first = visible[0], last = visible.at(-1);
    const group = start.closest('[data-reading-evidence]');
    selected = {text, evidenceId: group && group === end.closest('[data-reading-evidence]') ? group.dataset.readingEvidence : ''};
    toolbar.hidden = false;
    const {offsetWidth: width, offsetHeight: height} = toolbar;
    const above = first.top - height - 8;
    const below = last.bottom + 8;
    const preferBelow = window.matchMedia('(pointer: coarse)').matches;
    const top = above >= viewport.top + 8 && (!preferBelow || below + height > viewport.bottom)
      ? above : Math.min(below, viewport.bottom - height - 8);
    const left = Math.max(8, Math.min(first.left, document.documentElement.clientWidth - width - 8));
    toolbar.style.left = `${left}px`;
    toolbar.style.top = `${top}px`;
  }

  function schedule() {
    if (dragging || frame) return;
    frame = requestAnimationFrame(() => { frame = 0; update(); });
  }

  document.addEventListener('selectionchange', schedule);
  document.addEventListener('pointerdown', event => {
    if (toolbar.contains(event.target)) return;
    reset();
    dragging = event.pointerType === 'mouse' && event.button === 0 && root.contains(event.target);
  }, true);
  function finishDrag() {
    if (!dragging) return;
    dragging = false;
    schedule();
  }
  document.addEventListener('pointerup', finishDrag, true);
  document.addEventListener('pointercancel', finishDrag, true);
  scroller.addEventListener('scroll', () => { if (selected) schedule(); }, {passive: true});
  const observer = new ResizeObserver(() => { if (selected) schedule(); });
  observer.observe(scroller);

  toolbar.addEventListener('mousedown', event => event.preventDefault());
  toolbar.addEventListener('click', event => {
    const action = event.target.closest('[data-selection-action]')?.dataset.selectionAction;
    if (!action || !selected || !enabled()) return;
    const excerpt = selected;
    reset();
    window.getSelection()?.removeAllRanges();
    onAction(action, excerpt);
  });
  document.addEventListener('keydown', event => {
    if (toolbar.hidden) return;
    if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
      event.preventDefault();
      toolbar.querySelector('button').focus({preventScroll: true});
    } else if (event.key === 'Escape') {
      event.preventDefault();
      if (toolbar.contains(document.activeElement)) scroller.focus({preventScroll: true});
      reset();
    }
  });
  return reset;
}
