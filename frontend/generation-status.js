export function elapsedLabel(seconds) {
  const total=Math.max(0,Math.floor(seconds));
  return total<60 ? `${total} 秒` : `${Math.floor(total/60)} 分 ${total%60} 秒`;
}

export function renderGenerationStatus(label,startedAt=Date.now()) {
  const start=Number.isFinite(startedAt)?startedAt:Date.now();
  return `<div class="generation-status">
    <div class="generation-heading">
      <span role="status">${label}</span>
      <generation-timer data-started-at="${start}">已用 ${elapsedLabel((Date.now()-start)/1000)}</generation-timer>
    </div>
    <div class="generation-lines" aria-hidden="true"><span></span><span></span><span></span></div>
  </div>`;
}

export function renderGenerationDuration(seconds) {
  if(!Number.isFinite(seconds)||seconds<0)return '';
  return `<p class="generation-duration">生成用时 ${seconds<1?'不到 1 秒':elapsedLabel(seconds)}</p>`;
}

if(globalThis.customElements) {
  class GenerationTimer extends HTMLElement {
    connectedCallback() {
      const update=()=>{
        const label='已用 '+elapsedLabel((Date.now()-Number(this.dataset.startedAt))/1000);
        if(this.textContent!==label)this.textContent=label;
      };
      update();
      this.visibility=new IntersectionObserver(([entry])=>{
        clearInterval(this.timer);
        if(entry.isIntersecting){
          update();
          this.timer=setInterval(update,500);
        }
      });
      this.visibility.observe(this);
    }
    disconnectedCallback() {
      this.visibility.disconnect();
      clearInterval(this.timer);
    }
  }
  customElements.define('generation-timer',GenerationTimer);
}
