const storageStates=new Map();
let storageScope='',storageStamp=0,storageError='',storageTimer=0,storagePolling=false;
function activeStorageScope() { return `${sample?'sample':config.host}|${currentMap}`; }
function cargoState(storage) {
  if(!storage||storage.known===false||!Object.hasOwn(storage,'carrierId')) return 'unknown';
  return storage.carrierId===null||storage.carrierId===''?'empty':'full';
}
function lockState(storage) {
  const value=typeof storage?.lockStatus==='string'?storage.lockStatus.trim().toLowerCase():'';
  return ['lock','locked'].includes(value)?'locked':['unlock','unlocked'].includes(value)?'unlocked':'unknown';
}
function benchLock(point) {
  const states=stationNames(point).map(name=>lockState(storageStates.get(name)));
  return states.includes('locked')?'locked':states.length&&states.every(s=>s==='unlocked')?'unlocked':'unknown';
}
function applyDemoCargo(phase) {
  if(!sample)return;
  storageStates.set('a1',{...storageStates.get('a1'),name:'a1',carrierId:phase===0?'DEMO-BOX':null});
  storageStates.set('b1',{...storageStates.get('b1'),name:'b1',carrierId:phase===2?'DEMO-BOX':null});
  storageStamp=Date.now();paintStorage();
}
function resetStorageLayer(unit) {
  if(typeof closeStockMenu==='function')closeStockMenu();
  storageScope=activeStorageScope();storageStates.clear();storageError='';storageStamp=Date.now();
  for(const p of points.filter(p=>p.dataType===40)) {
    for(const s of p.storageList||[]) if(s&&typeof s.name==='string') storageStates.set(s.name,s);
    const box=svg('g',{class:'cargo-indicator','data-code':p.dataCode,'pointer-events':'none',transform:`translate(${p.x} ${-p.y}) scale(${p.symbolUnit??unit})`},$('points-layer'));
    svg('rect',{x:-.64,y:-.64,width:1.28,height:1.28,rx:.09,class:'cargo-box'},box);
    svg('path',{d:'M -.64 0 H .64 M 0 -.64 V .64',class:'cargo-tape'},box);
    const u=p.symbolUnit??unit;
    const lock=svg('g',{class:'bench-lock','data-code':p.dataCode,'pointer-events':'none',transform:`translate(${p.x} ${-p.y}) scale(${u})`,style:'display:none'},$('points-layer'));
    svg('circle',{r:.45,class:'lock-badge'},lock);
    svg('path',{d:'M -.16 -.03 V -.19 A .16 .16 0 0 1 .16 -.19 V -.03',class:'lock-shackle'},lock);
    svg('rect',{x:-.23,y:-.04,width:.46,height:.35,rx:.04,class:'lock-body'},lock);
    svg('path',{d:'M 0 .08 V .2',class:'lock-keyhole'},lock);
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
    const locked=benchLock(p),lockText=locked==='locked'?'잠김':locked==='unlocked'?'잠금 해제':'잠금 상태 미확인';
    shape.setAttribute('aria-label',`${pointName(p)} 워크벤치 · ${text} · ${lockText}`);
    shape.querySelector('title').textContent=`${pointName(p)} · ${text} · ${lockText} · ID ${p.dataCode}`;
    if(state==='full')full++;else if(state==='empty')empty++;else unknown++;
  }
  for(const inner of document.querySelectorAll('.cargo-indicator')) {
    const p=byCode.get(inner.getAttribute('data-code'));
    inner.style.display=p&&benchState(p)==='full'?'':'none';
  }
  for(const icon of document.querySelectorAll('.bench-lock')) {
    const p=byCode.get(icon.getAttribute('data-code'));
    icon.style.display=p&&benchLock(p)==='locked'?'':'none';
    icon.classList.toggle('lock-stale',Boolean(storageError)||Date.now()-storageStamp>12000);
  }
  for(const label of document.querySelectorAll('#labels-layer text[data-code]')) {
    const p=byCode.get(label.getAttribute('data-code'));
    label.style.visibility=p&&p.dataType===40&&benchLock(p)==='locked'?'hidden':'visible';
  }
  for(const id of ['task-pick','task-drop']) for(const option of $(id).options) {
    if(!option.value)continue;
    option.textContent=option.value;
  }
  $('storage-status').textContent=`${sample?'샘플 · ':''}빈 곳 ${empty} · 화물 ${full}${unknown?' · 미확인 '+unknown:''}`;
  $('storage-status').title=storageError||'저장 위치 상태를 3초 간격으로 확인합니다. 색상은 상태 안내이며 작업 전송 가능 여부를 보장하지 않습니다.';
  $('storage-status').classList.toggle('delayed',Boolean(storageError));
  if(typeof updateStockMenu==='function')updateStockMenu();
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

// Context actions are independent of the Pick/Drop selection draft.
let stockContext=null,stockSending=false;
const stockMenu=document.createElement('section');
stockMenu.id='stock-menu';stockMenu.hidden=true;
stockMenu.setAttribute('role','dialog');stockMenu.setAttribute('aria-label','워크벤치 상태 관리');
stockMenu.innerHTML='<div class="stock-heading"><strong id="stock-heading"></strong><button type="button" id="stock-close" aria-label="화물 메뉴 닫기">×</button></div><select id="stock-name" aria-label="화물 변경 대상"></select><p id="stock-scope"></p><button type="button" id="stock-in">＋ Stock In · 화물 등록</button><button type="button" id="stock-out">− Stock Out · 화물 제거</button><button type="button" id="stock-lock">Lock · 잠금</button><button type="button" id="stock-unlock">Unlock · 잠금 해제</button><p id="stock-result" role="status" aria-live="polite"></p>';
document.body.append(stockMenu);
const moveMenuButton=document.createElement('button');moveMenuButton.type='button';moveMenuButton.id='point-move';moveMenuButton.textContent='＋ 이동';moveMenuButton.hidden=true;
stockMenu.insertBefore(moveMenuButton,$('stock-name'));
const moveMenuHint=document.createElement('p');moveMenuHint.id='point-move-hint';moveMenuHint.hidden=true;stockMenu.insertBefore(moveMenuHint,$('stock-name'));
function closeStockMenu() {if(!stockSending){stockContext=null;stockMenu.hidden=true;}}
function updateStockMenu() {
  if(!stockContext)return;
  const isPoint=stockContext.kind==='point';
  for(const id of ['stock-name','stock-scope','stock-in','stock-out'])$(id).hidden=isPoint;
  const name=$('stock-name').value,known=!storageError&&Date.now()-storageStamp<=12000;
  const state=known?cargoState(storageStates.get(name)):'unknown';
  const locked=busy||taskSending||stockSending||sample||!name||stockContext.incomplete||stockContext.scope!==activeStorageScope();
  const auth=typeof lotharAuthPacket!=='undefined'&&lotharAuthPacket?.loggedIn===true;
  const lock=known?lockState(storageStates.get(name)):'unknown';
  for(const action of ['lock','unlock']) {
    const button=$(`stock-${action}`);button.hidden=stockContext.kind!=='workbench';
    button.disabled=locked||!known||!auth||lock==='unknown'||lock===(action==='lock'?'locked':'unlocked');
    button.title=!auth?'Lothar 로그인이 필요합니다.':'';
  }
  $('stock-in').disabled=locked||(stockContext.kind==='workbench'&&state!=='empty')||(stockContext.kind==='area'&&!known);
  $('stock-out').disabled=locked||(stockContext.kind==='workbench'&&state!=='full')||(stockContext.kind==='area'&&!known);
  $('stock-name').disabled=stockSending;$('stock-close').disabled=stockSending;
  $('stock-heading').textContent=isPoint?'포인트 · '+stockContext.point.dataCode:stockContext.kind==='area'?'Area · 전체 화물 변경':'Workbench · 상태 관리';
  $('stock-scope').textContent=sample?'샘플 모드 · 실제 변경 비활성':stockContext.incomplete?'일부 처리 결과를 확인하세요. 자동 재전송하지 않습니다.':!known?'상태 수신 대기 · 변경 비활성':stockContext.kind==='area'?'영역 안 워크벤치마다 한 번씩 순서대로 변경합니다.':state==='full'?'현재 화물 있음':state==='empty'?'현재 비어 있음':'상태 미확인 · 변경 비활성';
  if(typeof updateMoveMenu==='function')updateMoveMenu();
}
function openStockMenu(event,kind,names,point=null) {
  event.preventDefault();event.stopPropagation();
  if(stockSending||busy||taskSending||(typeof moveSending!=='undefined'&&moveSending))return;
  stockContext={kind,point,scope:activeStorageScope(),mapName:currentMap};
  $('stock-name').replaceChildren();
  for(const name of names){const option=document.createElement('option');option.value=name;option.textContent=name;$('stock-name').append(option);}
  $('stock-result').textContent='';stockMenu.hidden=false;updateStockMenu();
  if(kind==='workbench'&&typeof refreshLotharAuth==='function')refreshLotharAuth();
  const bounds=stockMenu.getBoundingClientRect();
  stockMenu.style.left=`${Math.max(10,Math.min(event.clientX,window.innerWidth-bounds.width-10))}px`;
  stockMenu.style.top=`${Math.max(10,Math.min(event.clientY,window.innerHeight-bounds.height-10))}px`;
  if(kind==='point')$('stock-close').focus({preventScroll:true});else $('stock-name').focus({preventScroll:true});
}
async function sendStock(action) {
  updateStockMenu();
  if(!stockContext||$(`stock-${action}`).disabled)return;
  const context={...stockContext},name=$('stock-name').value;
  await run(async()=>{
    stockSending=true;updateStockMenu();$('stock-result').textContent='변경 요청 중…';
    try {
      const result=await api('/api/storage/modify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sample:false,mapName:context.mapName,name,kind:context.kind,action})});
      if(!result.ok) {
        if(stockContext)stockContext.incomplete=true;
        $('stock-result').textContent=result.message||result.error;status(result.message||result.error,true);
        if(context.scope===activeStorageScope())await pollStorage();
        return;
      }
      status(`${result.message} · 실제 상태를 다시 조회합니다.`);
      stockSending=false;closeStockMenu();
      if(context.scope===activeStorageScope())await pollStorage();
    } catch(error) {
      if(stockContext)stockContext.incomplete=true;
      $('stock-result').textContent=error.message;status(error.message,true);
      if(context.scope===activeStorageScope())await pollStorage();
    } finally {stockSending=false;}
  });
  updateStockMenu();
}
$('stock-in').onclick=()=>sendStock('in');$('stock-out').onclick=()=>sendStock('out');
$('stock-name').onchange=()=>{$('stock-result').textContent='';updateStockMenu();};
$('stock-close').onclick=closeStockMenu;
document.addEventListener('pointerdown',e=>{if(!stockMenu.contains(e.target))closeStockMenu();});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeStockMenu();});
window.addEventListener('resize',closeStockMenu);window.addEventListener('scroll',closeStockMenu);

async function sendStorageLock(action) {
  updateStockMenu();
  if(!stockContext||!['lock','unlock'].includes(action)||$(`stock-${action}`).disabled)return;
  const context={...stockContext},name=$('stock-name').value;
  if(!confirm(`${name} 워크벤치를 ${action==='lock'?'잠금':'잠금 해제'}할까요?`))return;
  await run(async()=>{
    stockSending=true;updateStockMenu();$('stock-result').textContent='최신 상태를 확인하고 변경하는 중…';
    try {
      const result=await api('/api/storage/lock',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sample:false,mapName:context.mapName,name,kind:'workbench',action})});
      status(result.message);
      stockSending=false;closeStockMenu();
    } catch(error) {
      if(stockContext)stockContext.incomplete=true;
      $('stock-result').textContent=error.message;status(error.message,true);
    } finally {
      stockSending=false;
      if(context.scope===activeStorageScope())await pollStorage();
    }
  });
  updateStockMenu();
}
$('stock-lock').onclick=()=>sendStorageLock('lock');
$('stock-unlock').onclick=()=>sendStorageLock('unlock');
