// UI geometry only; mounted in the parent realm so it survives Streamlit reruns.
(() => {
  const win=window,doc=win.document,version=3;
  const storageKey='chatbox.agent-window.geometry.v2';
  if(win.__chatboxFloatController?.version===version){win.__chatboxFloatController.refresh();return}
  win.__chatboxFloatController?.destroy?.();
  const controller=new win.AbortController(),signal=controller.signal;
  let panel=null,rect=null,active=null,queued=false;
  const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
  const saved=()=>{try{return JSON.parse(win.localStorage.getItem(storageKey))}catch(_){return null}};
  function bounds(v){
    const maxW=Math.max(200,win.innerWidth-16),maxH=Math.max(200,win.innerHeight-24);
    const width=clamp(Number(v?.width)||640,Math.min(360,maxW),maxW);
    const height=clamp(Number(v?.height)||520,Math.min(400,maxH),maxH);
    return {width,height,left:clamp(Number.isFinite(v?.left)?v.left:win.innerWidth-width-24,8,win.innerWidth-width-8),top:clamp(Number.isFinite(v?.top)?v.top:win.innerHeight-height-20,12,win.innerHeight-height-12)};
  }
  function fitHistory(){
    const history=panel?.querySelector('.st-key-agent-history');if(!history)return;
    const wrapper=history.parentElement;
    for(const [k,v] of Object.entries({flex:'1 1 0',height:'0','min-height':'80px',overflow:'hidden'}))wrapper.style.setProperty(k,v,'important');
    for(const [k,v] of Object.entries({height:'100%','min-height':'0',overflow:'auto'}))history.style.setProperty(k,v,'important');
    const messages=history.querySelectorAll('[data-testid="stChatMessage"]');
    const tail=messages[messages.length-1]?.textContent||'';
    if(history.__chatTail!==tail){history.__chatTail=tail;win.requestAnimationFrame(()=>{history.scrollTop=history.scrollHeight})}
  }
  function apply(value,persist=false){
    rect=bounds(value);if(!panel)return;
    for(const k of ['left','top','width','height'])panel.style.setProperty(k,rect[k]+'px','important');
    for(const [k,v] of Object.entries({right:'auto',bottom:'auto','max-width':'none',overflow:'hidden'}))panel.style.setProperty(k,v,'important');
    fitHistory();
    if(persist)try{win.localStorage.setItem(storageKey,JSON.stringify(rect))}catch(_){}
  }
  function refresh(){
    const next=doc.querySelector('.st-key-agent-float');
    if(!next){panel=null;stop();return}panel=next;
    const header=panel.querySelector('[data-float-drag]');
    if(header){header.style.cursor='grab';header.style.touchAction='none';header.style.userSelect='none';header.title='拖动标题栏移动；双击恢复默认位置'}
    if(!panel.querySelector('[data-float-resize]')){
      const handle=doc.createElement('div');handle.dataset.floatResize='true';handle.setAttribute('role','button');handle.setAttribute('aria-label','调整 Agent 窗口大小');handle.tabIndex=0;handle.title='拖动右下角缩放';
      handle.style.cssText='position:absolute;right:1px;bottom:1px;width:26px;height:26px;cursor:nwse-resize;touch-action:none;z-index:2;border-radius:0 0 16px 0;background:repeating-linear-gradient(135deg,transparent 0,transparent 4px,#9aa6bd 4px,#9aa6bd 6px,transparent 6px,transparent 9px);clip-path:polygon(100% 0,100% 100%,0 100%);';
      panel.appendChild(handle);
    }
    if(!active)apply(rect||saved());
  }
  doc.addEventListener('pointerdown',e=>{
    const target=e.target.closest?.('[data-float-drag],[data-float-resize]');
    if(e.button!==0||!target||!panel?.contains(target))return;
    e.preventDefault();e.stopPropagation();
    // Snapshot the visible box rather than keeping an iframe-owned stale geometry.
    const box=panel.getBoundingClientRect();
    active={kind:target.hasAttribute('data-float-resize')?'resize':'move',x:e.clientX,y:e.clientY,left:box.left,top:box.top,width:box.width,height:box.height,pointerId:e.pointerId};
    try{target.setPointerCapture(e.pointerId)}catch(_){}
    doc.body.style.userSelect='none';doc.body.style.cursor=active.kind==='move'?'grabbing':'nwse-resize';
  },{capture:true,signal});
  doc.addEventListener('pointermove',e=>{
    if(!active||e.pointerId!==active.pointerId)return;
    e.preventDefault();const dx=e.clientX-active.x,dy=e.clientY-active.y;
    apply(active.kind==='move'?{...active,left:active.left+dx,top:active.top+dy}:{...active,width:active.width+dx,height:active.height+dy});
  },{capture:true,signal});
  function stop(){if(!active)return;active=null;doc.body.style.userSelect='';doc.body.style.cursor='';apply(rect,true)}
  doc.addEventListener('pointerup',stop,{capture:true,signal});doc.addEventListener('pointercancel',stop,{capture:true,signal});win.addEventListener('blur',stop,{signal});
  doc.addEventListener('dblclick',e=>{if(e.target.closest?.('[data-float-drag]')&&panel?.contains(e.target))apply({},true)},{signal});
  doc.addEventListener('keydown',e=>{if(!e.target.matches?.('[data-float-resize]')||!['ArrowRight','ArrowDown','ArrowLeft','ArrowUp'].includes(e.key))return;e.preventDefault();apply({...rect,width:rect.width+(e.key==='ArrowRight'?20:e.key==='ArrowLeft'?-20:0),height:rect.height+(e.key==='ArrowDown'?20:e.key==='ArrowUp'?-20:0)},true)},{signal});
  win.addEventListener('resize',()=>apply(rect||saved(),true),{signal});
  const observer=new win.MutationObserver(()=>{if(queued)return;queued=true;win.requestAnimationFrame(()=>{queued=false;if(!signal.aborted)refresh()})});
  observer.observe(doc.body,{childList:true,subtree:true});
  win.__chatboxFloatController={version,refresh,destroy(){stop();controller.abort();observer.disconnect()}};
  refresh();
})();
