// Width preferences describe desired widths; smaller windows clamp them temporarily.
export const DEFAULT_WIDTHS = {nav:220, original:440, evidence:380};
export const DOCKED_SIDE_MIN_WIDTH = 901;
const MIN_READING_WIDTH = 360;
const MIN_SIDE_WIDTH = 320;
export function fitWidths(preferences, width, sideOpen) {
  const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
  const navVisible=width>1000;
  const sideBySide=sideOpen && width>=DOCKED_SIDE_MIN_WIDTH;
  const navMax=Math.min(380,width-MIN_READING_WIDTH-(sideBySide?MIN_SIDE_WIDTH:0));
  const nav=navVisible?clamp(preferences.nav,180,navMax):0;
  const originalMax=Math.max(MIN_SIDE_WIDTH,width-nav-MIN_READING_WIDTH);
  const original=width>=DOCKED_SIDE_MIN_WIDTH?clamp(preferences.original,MIN_SIDE_WIDTH,originalMax)
    :width>700?DEFAULT_WIDTHS.original:width;
  return {nav,original,evidence:clamp(preferences.evidence,280,Math.min(800,width-24))};
}
export function installLayout(onChange) {
  let preferences={...DEFAULT_WIDTHS};
  try {
    const saved=JSON.parse(localStorage.getItem('educator-column-widths') || '{}');
    for(const key of Object.keys(preferences)) if(Number.isFinite(saved[key])) preferences[key]=saved[key];
  } catch {}
  const workspace=document.querySelector('#workspace');
  const controls={nav:document.querySelector('#nav-resizer'),original:document.querySelector('#side-resizer'),evidence:document.querySelector('#evidence-resizer')};
  let drag=null;
  const save=()=>{try{localStorage.setItem('educator-column-widths',JSON.stringify(preferences));}catch{}};
  const apply=()=>{
    const width=workspace.clientWidth;
    const fitted=fitWidths(preferences,width,workspace.classList.contains('side-open'));
    for(const [key,value] of Object.entries(fitted)) {
      const cssColumn=key==='original'?'side':key;
      workspace.style.setProperty(`--${cssColumn}-width`,`${value}px`);
      controls[key].setAttribute('aria-valuenow',Math.round(value));
      controls[key].setAttribute('aria-valuemin',key==='nav'?180:key==='original'?MIN_SIDE_WIDTH:280);
      controls[key].setAttribute('aria-valuemax',key==='nav'?380:key==='original'?Math.max(MIN_SIDE_WIDTH,width-MIN_READING_WIDTH-fitted.nav):Math.min(800,width-24));
      controls[key].setAttribute('aria-valuetext',`${Math.round(value)} 像素`);
    }
    onChange?.();
    return fitted;
  };
  const set=(key,value)=>{preferences[key]=value;const fitted=apply();preferences[key]=fitted[key];save();};
  for(const [key,control] of Object.entries(controls)) {
    control.addEventListener('pointerdown',event=>{
      if(event.button!==0)return;
      event.preventDefault();
      drag={key,id:event.pointerId,x:event.clientX,width:apply()[key]};
      control.setPointerCapture(event.pointerId);
      document.body.classList.add('resizing-columns');
    });
    control.addEventListener('pointermove',event=>{
      if(!drag || drag.id!==event.pointerId)return;
      const delta=event.clientX-drag.x;
      set(key,drag.width+(key==='nav'?delta:-delta));
    });
    const end=()=>{drag=null;document.body.classList.remove('resizing-columns');};
    control.addEventListener('pointerup',end);
    control.addEventListener('pointercancel',end);
    control.addEventListener('lostpointercapture',end);
    control.addEventListener('dblclick',()=>{preferences[key]=DEFAULT_WIDTHS[key];save();apply();});
    control.addEventListener('keydown',event=>{
      if(!['ArrowLeft','ArrowRight','Home'].includes(event.key))return;
      event.preventDefault();
      if(event.key==='Home'){preferences[key]=DEFAULT_WIDTHS[key];save();apply();return;}
      const delta=(event.key==='ArrowRight'?1:-1)*(event.shiftKey?40:16);
      set(key,apply()[key]+(key==='nav'?delta:-delta));
    });
  }
  window.addEventListener('resize',apply);
  apply();
  return {apply,reset(){preferences={...DEFAULT_WIDTHS};save();apply();}};
}
