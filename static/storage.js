const storageStates=new Map();
let storageScope='',storageStamp=0,storageError='',storageTimer=0,storagePolling=false;
function activeStorageScope() { return `${sample?'sample':config.host}|${currentMap}`; }
function cargoState(storage) {
  if(!storage||storage.known===false||!Object.hasOwn(storage,'carrierId')) return 'unknown';
  return storage.carrierId===null||storage.carrierId===''?'empty':'full';
}
function resetStorageLayer(unit) {
  storageScope=activeStorageScope();storageStates.clear();storageError='';storageStamp=Date.now();
  for(const p of points.filter(p=>p.dataType===40)) {
    for(const s of p.storageList||[]) if(s&&typeof s.name==='string') storageStates.set(s.name,s);
    svg('rect',{x:p.x-unit*.57,y:-p.y-unit*.57,width:unit*1.14,height:unit*1.14,rx:unit*.13,class:'cargo-indicator','data-code':p.dataCode,'pointer-events':'none'},$('points-layer'));
  }
  paintStorage();
  clearTimeout(storageTimer);storageTimer=setTimeout(pollStorage,0);
}
function benchState(point) {
  const names=stationNames(point);
  if(!names.length||storageError||Date.now()-storageStamp>12000) return 'unknown';
  const states=names.map(name=>cargoState(storageStates.get(name)));
  return states.includes('full')?'full':states.includes('unknown')?'unknown':'empty';
}
function paintStorage() {
  let full=0,empty=0,unknown=0;
  const byCode=new Map(points.map(p=>[p.dataCode,p]));
  for(const shape of document.querySelectorAll('#points-layer .point')) {
    const p=byCode.get(shape.getAttribute('data-code'));if(!p||p.dataType!==40)continue;
    const state=benchState(p);
    shape.classList.toggle('bench-empty-point',state==='empty');
    shape.classList.toggle('bench-full-point',state==='full');
    shape.classList.toggle('bench-unknown-point',state==='unknown');
    const text=state==='full'?'화물 있음':state==='empty'?'비어 있음':'상태 미확인';
    shape.setAttribute('aria-label',`${pointName(p)} 워크벤치 · ${text}`);
    shape.querySelector('title').textContent=`${pointName(p)} · ${text} · ID ${p.dataCode}`;
    if(state==='full')full++;else if(state==='empty')empty++;else unknown++;
  }
  for(const inner of document.querySelectorAll('.cargo-indicator')) {
    const p=byCode.get(inner.getAttribute('data-code'));
    inner.style.display=p&&benchState(p)==='full'?'':'none';
  }
  for(const id of ['task-pick','task-drop']) for(const option of $(id).options) {
    if(!option.value)continue;
    const point=points.find(p=>stationNames(p).includes(option.value));
    const state=!point||storageError||Date.now()-storageStamp>12000?'unknown':cargoState(storageStates.get(option.value));
    option.textContent=`${option.value} · ${state==='full'?'화물 있음':state==='empty'?'비어 있음':'미확인'} · ID ${point?.dataCode||'—'}`;
  }
  $('storage-status').textContent=`${sample?'샘플 · ':''}빈 곳 ${empty} · 화물 ${full}${unknown?' · 미확인 '+unknown:''}`;
  $('storage-status').title=storageError||'저장 위치 상태를 3초 간격으로 확인합니다. 색상은 상태 안내이며 작업 전송 가능 여부를 보장하지 않습니다.';
  $('storage-status').classList.toggle('delayed',Boolean(storageError));
}
async function pollStorage() {
  if(storagePolling)return;
  clearTimeout(storageTimer);storagePolling=true;
  try {
    const scope=activeStorageScope();
    if(sample) {storageStamp=Date.now();paintStorage();}
    if(!document.hidden&&!sample&&config.host&&currentMap) {
      const packet=await api(`/api/storage?name=${encodeURIComponent(currentMap)}`);
      if(scope!==activeStorageScope())return;
      storageStamp=packet.receivedAt;storageError=packet.error||'';storageStates.clear();
      for(const s of packet.storages)storageStates.set(s.name,s);
      paintStorage();
    }
  } catch(error) {storageError=error.message;paintStorage();}
  finally {storagePolling=false;storageTimer=setTimeout(pollStorage,3000);}
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden){paintStorage();pollStorage();}});
// A workbench panel may open between status polls; decorate its choices immediately.
for(const id of ['task-pick','task-drop'])$(id).addEventListener('focus',paintStorage);
