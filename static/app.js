const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const TYPES = {1:'일반 포인트',10:'충전 포인트',40:'워크벤치',41:'버퍼 포인트',42:'저장 위치',50:'경유 포인트'};
let config = {}, data = {mapDataList:[],mapLineList:[]}, points = [], imageSize = null;
let view = {x:-2,y:-16,w:36,h:20}, drag = null, selected = null, busy = false, sample = true;
let currentMap = '', taskConfigs = [], configMap = '', configHost = '', taskSending = false, taskFinished = false, taskBlocked = false;
function stationNames(point) {
  return [...new Set((Array.isArray(point.storageList)?point.storageList:[]).filter(s=>s&&typeof s.name==='string'&&s.name.trim()).map(s=>s.name))];
}
function pointName(point) { return point.dataType===40?(stationNames(point).join(' / ')||`${point.dataCode} (이름 없음)`):point.dataCode; }
function status(message, error=false) { $('status').textContent=message; $('status').classList.toggle('error',error); }
async function api(url, options={}) {
  const response=await fetch(url,options);
  let result;
  try { result=await response.json(); } catch { throw Error(`서버 응답을 읽을 수 없습니다 (${response.status}).`); }
  if(!response.ok) throw Error(result.error || `요청 실패 (${response.status})`);
  return result;
}
async function run(fn) {
  if(busy) return;
  busy=true;
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  try { await fn(); } catch(error) { status(error.message,true); }
  finally { busy=false; document.querySelectorAll('button').forEach(b=>b.disabled=false); updateTaskControls(); }
}
function svg(tag,attrs={},parent) {
  const el=document.createElementNS(NS,tag);
  Object.entries(attrs).forEach(([key,value])=>el.setAttribute(key,String(value)));
  if(parent) parent.append(el);
  return el;
}
function setView() { $('scene').setAttribute('viewBox',`${view.x} ${view.y} ${view.w} ${view.h}`); }
function worldPosition(event) {
  const p=$('scene').createSVGPoint(); p.x=event.clientX;p.y=event.clientY;
  return p.matrixTransform($('scene').getScreenCTM().inverse());
}
function backgroundCorners() {
  if(!imageSize) return [];
  const w=imageSize.w*config.resolution,h=imageSize.h*config.resolution;
  const a=config.rotation*Math.PI/180,c=Math.cos(a),s=Math.sin(a);
  return [[0,0],[w,0],[w,h],[0,h]].map(([x,y])=>({x:config.originX+x*c-y*s,y:-(config.originY+x*s+y*c)}));
}
function fit() {
  const ext=points.map(p=>({x:p.x,y:-p.y}));
  if($('show-background').checked) ext.push(...backgroundCorners());
  if(!ext.length) { view={x:-2,y:-16,w:36,h:20};setView();return; }
  let minX=Math.min(...ext.map(p=>p.x)),maxX=Math.max(...ext.map(p=>p.x));
  let minY=Math.min(...ext.map(p=>p.y)),maxY=Math.max(...ext.map(p=>p.y));
  let w=Math.max(maxX-minX,2)*1.18,h=Math.max(maxY-minY,2)*1.18;
  const bounds=$('scene').getBoundingClientRect(),ratio=bounds.width/Math.max(bounds.height,1);
  if(w/h<ratio) w=h*ratio; else h=w/ratio;
  view={x:(minX+maxX-w)/2,y:(minY+maxY-h)/2,w,h};setView();
}
function renderBackground() {
  const layer=$('background-layer');layer.replaceChildren();
  if(imageSize) {
    const group=svg('g',{transform:`translate(${config.originX} ${-config.originY}) rotate(${-config.rotation})`},layer);
    svg('image',{href:`/api/background?v=${imageSize.version}`,x:0,y:-imageSize.h*config.resolution,width:imageSize.w*config.resolution,height:imageSize.h*config.resolution,preserveAspectRatio:'none'},group);
  }
  layers();
}
async function loadBackground() {
  if(!config.hasBackground) {imageSize=null;renderBackground();return;}
  const version=Date.now();
  const img=new Image();
  await new Promise((resolve,reject)=>{ img.onload=resolve;img.onerror=()=>reject(Error('배경 지도를 불러올 수 없습니다.'));img.src=`/api/background?v=${version}`; });
  imageSize={w:img.naturalWidth,h:img.naturalHeight,version};renderBackground();
}
function layers() {
  for(const [toggle,layer] of [['show-background','background-layer'],['show-lines','lines-layer'],['show-points','points-layer'],['show-labels','labels-layer']]) $(layer).style.display=$(toggle).checked?'':'none';
}
function detail(point,element) {
  if(taskSending) return;
  if(point.dataType===40) { chooseWorkbench(point); return; }
  if(selected) selected.classList.remove('selected');
  selected=element;selected.classList.add('selected');
  $('detail').hidden=false;$('detail-name').textContent=point.dataCode;
  const dl=$('detail-values');dl.replaceChildren();
  for(const [key,value] of [['유형',TYPES[point.dataType]||`기타 (${point.dataType})`],['X',point.x],['Y',point.y],['ID',point.dataCode]]) {
    const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=String(value);dl.append(dt,dd);
  }
}
function render() {
  if(typeof resetRobotLayer==='function') resetRobotLayer();
  resetTask(); $('task-panel').hidden=true;
  selected=null;$('detail').hidden=true;
  for(const id of ['lines-layer','points-layer','labels-layer']) $(id).replaceChildren();
  points=data.mapDataList.filter(p=>p.x!==null&&p.y!==null&&p.x!==''&&p.y!==''&&Number.isFinite(Number(p.x))&&Number.isFinite(Number(p.y))).map(p=>({...p,x:Number(p.x),y:Number(p.y),dataCode:String(p.dataCode),dataType:Number(p.dataType)}));
  const byId=new Map(points.map(p=>[p.dataCode,p]));
  const span=points.length?Math.max(Math.max(...points.map(p=>p.x))-Math.min(...points.map(p=>p.x)),Math.max(...points.map(p=>p.y))-Math.min(...points.map(p=>p.y)),1):30;
  const unit=Math.max(span/95,.06);let count=0;
  for(const line of data.mapLineList) {
    const a=byId.get(String(line.nodeStart)),b=byId.get(String(line.nodeEnd));
    if(!a||!b) continue;
    const path=svg('line',{x1:a.x,y1:-a.y,x2:b.x,y2:-b.y,stroke:'#b3c7d3','stroke-width':Math.max(unit*.15,.025),'stroke-linecap':'round'},$('lines-layer'));
    const title=svg('title',{},path);title.textContent=String(line.lineCode||'');count++;
  }
  for(const p of points) {
    const station=[10,40,41,42].includes(p.dataType);
    const fill=({10:'#eab458',40:'#21b39e',41:'#9b8ed0',42:'#6590d5'})[p.dataType]||'#93a5b5';
    const shape=station?svg('rect',{x:p.x-unit*.85,y:-p.y-unit*.85,width:unit*1.7,height:unit*1.7,rx:unit*.25}):svg('circle',{cx:p.x,cy:-p.y,r:unit*.35});
    for(const [k,v] of Object.entries({fill,stroke:station?'#ffffff':'#eef2f4','stroke-width':unit*.12,class:'point','data-code':p.dataCode,tabindex:0,role:'button','aria-label':`${pointName(p)} ${TYPES[p.dataType]||'포인트'}`})) shape.setAttribute(k,v);
    const title=svg('title',{},shape);title.textContent=`${pointName(p)} · ID: ${p.dataCode} · (${p.x}, ${p.y})`;
    shape.addEventListener('click',()=>detail(p,shape));
    shape.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();detail(p,shape);}});
    $('points-layer').append(shape);
    const label=svg('text',{x:p.x,y:-p.y+(station?unit*.14:-unit*.65),'text-anchor':'middle','font-size':unit*(station?.48:.52),fill:station?'#153d3a':'#627e90','pointer-events':'none'},$('labels-layer'));
    label.textContent=pointName(p);
  }
  $('empty').hidden=points.length>0;
  $('point-count').textContent=`${points.length} 포인트`;$('line-count').textContent=`${count} 경로`;
  if(typeof resetStorageLayer==='function') resetStorageLayer(unit);
  layers();return {skipped:data.mapDataList.length-points.length,missing:data.mapLineList.length-count};
}
function loaded(message) {
  const {skipped,missing}=render();fit();
  const warnings=[];if(skipped) warnings.push(`좌표 오류 ${skipped}개 제외`);if(missing) warnings.push(`끝점 없는 경로 ${missing}개 제외`);
  status(message+(warnings.length?` · ${warnings.join(' · ')}`:''));
}
async function loadMap() {
  const name=$('map-select').value;
  if(!name) throw Error('조회할 지도를 선택하세요.');
  status('지도 데이터를 불러오는 중입니다…');
  data=await api(`/api/map?name=${encodeURIComponent(name)}`);sample=false;currentMap=name;
  taskConfigs=[];configMap='';
  $('mode').textContent='서버 데이터';$('map-title').textContent=name;
  loaded(`조회 완료 · ${new Date().toLocaleTimeString('ko-KR')} · 연결선은 시작점과 끝점을 잇는 직선으로 표시합니다.`);
}
async function connect() {
  status('서버에서 지도 목록을 조회하는 중입니다…');
  const names=await api('/api/maps'),select=$('map-select'),previous=select.value;select.replaceChildren();
  if(!names.length) {const opt=document.createElement('option');opt.value='';opt.textContent='등록된 지도 없음';select.append(opt);throw Error('서버에 등록된 지도가 없습니다.');}
  for(const name of names) {const opt=document.createElement('option');opt.value=name;opt.textContent=name;select.append(opt);}
  if(names.includes(previous)) select.value=previous;
  await loadMap();
}
async function saveSettings(values) {config=await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)});}
async function demo() {
  data=await api('/api/demo');sample=true;currentMap='';taskConfigs=[];configMap='';$('mode').textContent='샘플 모드';$('map-title').textContent='샘플 작업장';
  loaded('샘플 데이터입니다. 실제 작업장 정보는 서버 주소를 저장하고 연결하면 표시됩니다.');
}
$('server-form').addEventListener('submit',e=>{e.preventDefault();run(async()=>{await saveSettings({host:$('host').value.trim()});await connect();});});
$('alignment-form').addEventListener('submit',e=>{e.preventDefault();run(async()=>{const values={};for(const k of ['resolution','originX','originY','rotation'])values[k]=Number($(k).value);await saveSettings(values);renderBackground();fit();status('배경 지도 배치를 저장했습니다.');});});
$('map-select').addEventListener('change',()=>run(loadMap));
$('refresh').onclick=()=>run(sample?(config.host?connect:demo):loadMap);
$('demo').onclick=()=>run(demo);
$('upload').addEventListener('change',e=>{const file=e.target.files[0];if(!file)return;run(async()=>{const form=new FormData();form.append('file',file);await api('/api/background',{method:'POST',body:form});config.hasBackground=true;await loadBackground();fit();status('배경 지도를 등록했습니다. 해상도와 원점 값을 입력해 위치를 맞추세요.');});e.target.value='';});
$('remove-bg').onclick=()=>run(async()=>{await api('/api/background',{method:'DELETE'});config.hasBackground=false;await loadBackground();fit();status('배경 지도를 삭제했습니다.');});
for(const id of ['show-background','show-lines','show-points','show-labels'])$(id).onchange=layers;
$('close-detail').onclick=()=>{$('detail').hidden=true;if(selected)selected.classList.remove('selected');};
$('fit').onclick=fit;
function zoom(factor,anchor={x:view.x+view.w/2,y:view.y+view.h/2}) {
  if(view.w*factor<.01||view.w*factor>1e7)return;
  view={x:anchor.x+(view.x-anchor.x)*factor,y:anchor.y+(view.y-anchor.y)*factor,w:view.w*factor,h:view.h*factor};setView();
}
$('zoom-in').onclick=()=>zoom(.8);$('zoom-out').onclick=()=>zoom(1.25);
$('scene').addEventListener('wheel',e=>{e.preventDefault();zoom(e.deltaY>0?1.12:1/1.12,worldPosition(e));},{passive:false});
$('scene').addEventListener('pointerdown',e=>{if(e.target.closest('.point, .robot-marker')||e.button!==0)return;drag={id:e.pointerId,start:{x:e.clientX,y:e.clientY},view:{...view}};$('scene').setPointerCapture(e.pointerId);});
$('scene').addEventListener('pointermove',e=>{
  const p=worldPosition(e);$('coordinates').textContent=`X ${p.x.toFixed(3)} · Y ${(-p.y).toFixed(3)}`;
  if(drag) {const bounds=$('scene').getBoundingClientRect();const scale=Math.min(bounds.width/view.w,bounds.height/view.h);if(!drag.start){drag.start={x:e.clientX,y:e.clientY};drag.view={...view};}view.x=drag.view.x-(e.clientX-drag.start.x)/scale;view.y=drag.view.y-(e.clientY-drag.start.y)/scale;setView();}
});
for(const ev of ['pointerup','pointercancel','lostpointercapture'])$('scene').addEventListener(ev,()=>drag=null);
new ResizeObserver(()=>{if(!drag)fit();}).observe($('canvas'));
function newTaskId() { return `WEB-${crypto.randomUUID()}`; }
function resetTask() {
  taskFinished=false;taskBlocked=false;
  $('task-pick').value='';$('task-drop').value='';$('task-id').value=newTaskId();
  $('task-result').textContent='';$('task-result').className='';
  updateTaskControls();
}
function updateTaskControls() {
  const pick=$('task-pick').value,drop=$('task-drop').value;
  $('send-task').disabled=busy||taskSending||sample||taskFinished||taskBlocked||!pick||!drop||pick===drop||!$('task-config').value;
  $('send-task').textContent=taskSending?'전송 중…':taskFinished?'전송 완료':'보내기';
  $('reset-task').disabled=busy||taskSending;
  $('close-task').disabled=taskSending;
  for(const id of ['task-pick','task-drop','task-id','task-config','task-mode','reload-configs'])$(id).disabled=taskSending||taskFinished||taskBlocked;
  $('selection-hint').textContent=sample?'샘플 모드에서는 작업을 전송할 수 없습니다.':!pick?'지도에서 워크벤치를 클릭해 Pick을 선택하세요.':!drop?'지도에서 다음 워크벤치를 클릭하면 Drop으로 선택됩니다.':pick===drop?'Pick과 Drop을 서로 다르게 선택하세요.':'지도에서 워크벤치를 클릭하면 Drop이 변경됩니다.';
  for(const shape of document.querySelectorAll('.point')) {
    const code=shape.getAttribute('data-code');
    const point=points.find(p=>p.dataCode===code),names=point?stationNames(point):[];
    shape.classList.toggle('task-pick',names.includes(pick));shape.classList.toggle('task-drop',names.includes(drop));
  }
}
function populateWorkbenches() {
  const stations=points.filter(p=>p.dataType===40);
  for(const id of ['task-pick','task-drop']) {
    const previous=$(id).value;$(id).replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='워크벤치 선택';$(id).append(empty);
    for(const p of stations) for(const name of stationNames(p)) {const option=document.createElement('option');option.value=name;option.textContent=`${name} · ID ${p.dataCode}`;$(id).append(option);}
    $(id).value=previous;
  }
}
async function loadTaskConfigs() {
  if(sample) {
    $('task-config').replaceChildren(new Option('DEF (샘플)','DEF'));updateTaskControls();return;
  }
  const map=currentMap,host=JSON.stringify([config.host,config.port,config.scheme]);
  const result=await api('/api/task-configs');
  if(sample||currentMap!==map||JSON.stringify([config.host,config.port,config.scheme])!==host) return;
  taskConfigs=result;configMap=map;configHost=host;
  const previous=$('task-config').value;$('task-config').replaceChildren(new Option('작업 설정 선택',''));
  for(const item of taskConfigs) $('task-config').append(new Option(item.name,item.name));
  $('task-config').value=taskConfigs.some(c=>c.name===previous)?previous:taskConfigs.some(c=>c.name==='DEF')?'DEF':'';
  if(!taskConfigs.length) throw Error('서버에 등록된 Task Configuration이 없습니다.');
  updateTaskControls();
}
function chooseWorkbench(point) {
  if(busy||taskSending) return;
  toggleSettings(false,false);
  $('detail').hidden=true;
  if(taskFinished||taskBlocked) resetTask();
  populateWorkbenches();
  if(typeof paintStorage==='function') paintStorage();
  const names=stationNames(point);
  if(names.length===1) {
    if(!$('task-pick').value) $('task-pick').value=names[0]; else $('task-drop').value=names[0];
    $('task-result').textContent='';$('task-result').className='';
  } else {
    $('task-result').textContent=names.length?`이 포인트에는 ${names.join(', ')}가 있습니다. 선택 상자에서 사용할 워크벤치를 지정하세요.`:`포인트 ${point.dataCode}에 워크벤치 이름이 없습니다. 서버의 storageList 설정을 확인하세요.`;
    $('task-result').className='error';
  }
  const wasHidden=$('task-panel').hidden;
  $('task-panel').hidden=false;
  if(wasHidden) $('task-panel').scrollTop=0;
  $('task-map').textContent=sample?'샘플 작업장 · 전송 비활성':`지도: ${currentMap}`;
  updateTaskControls();
  if(sample||configMap!==currentMap||configHost!==JSON.stringify([config.host,config.port,config.scheme])) {
    $('task-config').replaceChildren(new Option('불러오는 중…',''));updateTaskControls();
    loadTaskConfigs().catch(error=>{$('task-result').textContent=error.message;$('task-result').className='error';updateTaskControls();});
  }
}
for(const id of ['task-pick','task-drop','task-config'])$(id).addEventListener('change',updateTaskControls);
$('close-task').onclick=()=>{$('task-panel').hidden=true;};
$('reset-task').onclick=resetTask;
$('reload-configs').onclick=()=>run(loadTaskConfigs);
function toggleSettings(open,restoreFocus=true) {
  $('settings-panel').hidden=!open;
  $('open-settings').setAttribute('aria-expanded',String(open));
  if(open) {
    $('task-panel').hidden=true;
    $('settings-panel').scrollTop=0;
    $('close-settings').focus();
  } else if(restoreFocus) $('open-settings').focus();
}
$('open-settings').onclick=()=>toggleSettings($('settings-panel').hidden);
$('close-settings').onclick=()=>toggleSettings(false);
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!$('settings-panel').hidden) toggleSettings(false);
});
$('task-form').addEventListener('submit',async e=>{
  e.preventDefault();
  if($('send-task').disabled||busy||taskSending) return;
  const payload={sample,mapName:currentMap,pick:$('task-pick').value,drop:$('task-drop').value,configId:$('task-config').value,taskId:$('task-id').value.trim(),mode:$('task-mode').value};
  if(!payload.taskId) { $('task-result').textContent='Task Name / Task ID를 입력하세요.';return; }
  taskSending=true;
  $('task-result').textContent='Lothar로 작업을 전송하고 있습니다…';$('task-result').className='';
  // Freeze map changes and point edits until the upstream response is received.
  document.querySelectorAll('button, input, select').forEach(el=>el.disabled=true);
  try {
    const response=await api('/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    taskFinished=true;$('task-result').textContent=`작업 생성 요청이 수락되었습니다. ${response.targets[0]} → ${response.targets[1]} · Task ID: ${response.taskId}`;
    $('task-result').className='success';status(`작업 전송 완료 · ${response.taskId}`);
  } catch(error) {
    taskBlocked=true;$('task-result').textContent=error.message+' 전송한 Task ID: '+payload.taskId;
    $('task-result').className='error';status('작업 전송 결과를 확인하세요.',true);
  } finally {
    taskSending=false;document.querySelectorAll('button,input,select').forEach(el=>el.disabled=false);updateTaskControls();
  }
});
run(async()=>{
  config=await api('/api/settings');
  for(const k of ['host','resolution','originX','originY','rotation'])$(k).value=config[k];
  await loadBackground();await demo();
  if(config.host) await connect();
});
