const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const TYPES = {1:'일반 포인트',10:'충전 포인트',40:'워크벤치',41:'버퍼 포인트',42:'저장 위치',50:'경유 포인트'};
let config = {}, data = {mapDataList:[],mapLineList:[]}, points = [], imageSize = null;
let mapAreas=[];
let view = {x:-2,y:-16,w:36,h:20}, drag = null, selected = null, busy = false, sample = false;
let currentMap = '', taskConfigs = [], configMap = '', configHost = '', taskSending = false, taskFinished = false, taskBlocked = false;
let nextTaskSlot='pick';
let selectionError='';
function stationNames(point) {
  return [...new Set((Array.isArray(point.storageList)?point.storageList:[]).filter(s=>s&&typeof s.name==='string'&&s.name.trim()).map(s=>s.name))];
}
function pointName(point) { return point.dataType===40?(stationNames(point).join(' / ')||`${point.dataCode} (이름 없음)`):point.dataCode; }
function taskAreaNames() { return [...new Set((Array.isArray(data.mapAreaList)?data.mapAreaList:[]).filter(a=>a&&typeof a.areaName==='string'&&a.areaName&&!a.isDoor).map(a=>a.areaName))]; }
function targetKind(name) {
  if(!name)return null;
  const bench=points.some(p=>p.dataType===40&&stationNames(p).includes(name)),area=taskAreaNames().includes(name);
  return bench&&area?'ambiguous':bench?'workbench':area?'area':null;
}
function blockedTargetPair(pick,drop) { return targetKind(pick)==='area'&&targetKind(drop)==='workbench'; }
function workbenchScale(point,stations) {
  // Reference layout: symbols occupy about 62% of the nearest grid spacing.
  let side=1;
  for(const other of stations) {
    if(other===point)continue;
    const gap=Math.max(Math.abs(point.x-other.x),Math.abs(point.y-other.y));
    if(gap>1e-6)side=Math.min(side,gap*.62);
  }
  return side/1.7;
}
function chargerAngle(point,lines,byId) {
  const candidates=[];
  for(const line of lines) {
    if(line.isDelete===true)continue;
    const incoming=String(line.nodeEnd)===point.dataCode,outgoing=String(line.nodeStart)===point.dataCode;
    if(!incoming&&!outgoing)continue;
    const neighbour=byId.get(String(incoming?line.nodeStart:line.nodeEnd));
    if(!neighbour||neighbour.dataType===10)continue;
    let tangent=neighbour;
    if(Array.isArray(line.controlPoints)) {
      const controls=incoming?[...line.controlPoints].reverse():line.controlPoints;
      const control=controls.find(p=>p&&['x','y'].every(k=>p[k]!==null&&p[k]!==''&&typeof p[k]!=='boolean'&&Number.isFinite(Number(p[k])))&&Math.hypot(Number(p.x)-point.x,Number(p.y)-point.y)>1e-6);
      if(control)tangent={x:Number(control.x),y:Number(control.y)};
    }
    const dx=tangent.x-point.x,dy=tangent.y-point.y;
    if(Math.hypot(dx,dy)<1e-6)continue;
    candidates.push({incoming,dx,dy,distance:Math.hypot(neighbour.x-point.x,neighbour.y-point.y)});
  }
  candidates.sort((a,b)=>Number(b.incoming)-Number(a.incoming)||a.distance-b.distance);
  if(!candidates.length)return 0;
  const {dx,dy}=candidates[0];
  return ((Math.atan2(-dy,dx)*180/Math.PI+90)%180+180)%180;
}
function chargerSymbol(point,lines=[],byId=new Map()) {
  const angle=chargerAngle(point,lines,byId);
  const group=svg('g',{class:'charger-marker',transform:`translate(${point.x} ${-point.y}) rotate(${angle}) scale(.65)`});
  svg('rect',{x:-1.1,y:-.43,width:2.2,height:.86,rx:.08,class:'charger-base'},group);
  svg('circle',{cx:0,cy:0,r:.33,class:'charger-disc'},group);
  svg('path',{d:'M -.12 -.12 V -.24 M .12 -.12 V -.24 M -.17 -.1 H .17 V .04 Q .17 .19 0 .19 Q -.17 .19 -.17 .04 Z M 0 .19 V .28',class:'charger-plug'},group);
  return group;
}
function mapLineGeometry(line,a,b) {
  const start=`M ${a.x} ${-a.y}`,end=`${b.x} ${-b.y}`;
  const straight={d:`${start} L ${end}`,curved:false,invalid:false};
  const controls=line.controlPoints;
  if(controls==null||(Array.isArray(controls)&&!controls.length))return straight;
  if(!Array.isArray(controls)||![1,2].includes(controls.length)||controls.some(p=>!p||['x','y'].some(k=>p[k]===null||p[k]===''||typeof p[k]==='boolean'||!Number.isFinite(Number(p[k])))))return {...straight,invalid:true};
  const cp=controls.map(p=>`${Number(p.x)} ${-Number(p.y)}`).join(' ');
  return {d:`${start} ${controls.length===2?'C':'Q'} ${cp} ${end}`,curved:true,invalid:false};
}
function areaLayer() {
  let layer=$('areas-layer');
  if(!layer){layer=svg('g',{id:'areas-layer','pointer-events':'none'});$('world').insertBefore(layer,$('lines-layer'));}
  return layer;
}
function parseAreas(items) {
  if(!Array.isArray(items))return [];
  return items.flatMap(area=>{
    if(!area||!Array.isArray(area.vertices))return [];
    const vertices=area.vertices;
    if(vertices.some(p=>!p||['x','y'].some(k=>p[k]===null||p[k]===''||typeof p[k]==='boolean'||!Number.isFinite(Number(p[k])))))return [];
    const coords=vertices.map(p=>({x:Number(p.x),y:Number(p.y)}));
    if(new Set(coords.map(p=>`${p.x},${p.y}`)).size<3)return [];
    const signedArea=coords.reduce((sum,p,i)=>{const q=coords[(i+1)%coords.length];return sum+p.x*q.y-q.x*p.y;},0);
    if(Math.abs(signedArea)<1e-10)return [];
    return [{name:typeof area.areaName==='string'?area.areaName:'',code:String(area.areaCode??''),vertices:coords,selectable:!area.isDoor&&Boolean(area.areaName)}];
  });
}
function renderAreas(unit) {
  mapAreas=parseAreas(data.mapAreaList);
  const layer=areaLayer();layer.replaceChildren();
  for(const area of mapAreas) {
    const group=svg('g',{'data-area-code':area.code,'data-area-name':area.name,class:'map-area','pointer-events':area.selectable?'all':'none'},layer);
    svg('polygon',{points:area.vertices.map(p=>`${p.x},${-p.y}`).join(' '),class:'map-area-border'},group);
    if(area.selectable) {
      group.setAttribute('role','button');group.setAttribute('tabindex','0');group.setAttribute('aria-label',`Area ${area.name}`);
      group.addEventListener('click',()=>chooseWorkbench({dataType:'AREA',areaName:area.name}));
      group.addEventListener('contextmenu',event=>{if(typeof openStockMenu==='function')openStockMenu(event,'area',[area.name]);});
      group.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();chooseWorkbench({dataType:'AREA',areaName:area.name});}});
    }
    if(area.name) {
      const x=Math.min(...area.vertices.map(p=>p.x)),top=-Math.max(...area.vertices.map(p=>p.y));
      const label=svg('text',{x:x+unit*.1,y:top-unit*.35,'font-size':unit*.65,class:'map-area-label'},group);
      label.textContent=area.name;
    }
  }
}
function status(message, error=false) { $('status').textContent=message; $('status').classList.toggle('error',error); $('status').hidden=!error; }
async function api(url, options={}) {
  const response=await fetch(url,options);
  let result;
  try { result=await response.json(); } catch {
    const error=Error(`서버 응답을 읽을 수 없습니다 (${response.status}).`);error.httpStatus=response.status;throw error;
  }
  if(!response.ok) {
    const error=Error(result.error || `요청 실패 (${response.status})`);
    error.httpStatus=response.status;
    error.submitted=result.submitted;error.retryable=result.retryable;
    throw error;
  }
  return result;
}
async function run(fn) {
  if(busy) return;
  busy=true;
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  try { await fn(); } catch(error) { status(error.message,true); }
  finally { busy=false; document.querySelectorAll('button').forEach(b=>b.disabled=false); updateTaskControls(); if(typeof updateStockMenu==='function')updateStockMenu(); }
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
function backgroundOrigin() {
  return {x:(config.baseOriginX||0)+config.originX,y:(config.baseOriginY||0)+config.originY};
}
function backgroundCorners() {
  if(!imageSize) return [];
  const w=imageSize.w*config.resolution,h=imageSize.h*config.resolution;
  const a=config.rotation*Math.PI/180,c=Math.cos(a),s=Math.sin(a);
  const origin=backgroundOrigin();
  return [[0,0],[w,0],[w,h],[0,h]].map(([x,y])=>({x:origin.x+x*c-y*s,y:-(origin.y+x*s+y*c)}));
}
function fit() {
  const ext=points.map(p=>({x:p.x,y:-p.y}));
  if(!$('show-areas')||$('show-areas').checked)for(const area of mapAreas)ext.push(...area.vertices.map(p=>({x:p.x,y:-p.y})));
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
    const origin=backgroundOrigin();
    const group=svg('g',{transform:`translate(${origin.x} ${-origin.y}) rotate(${-config.rotation})`},layer);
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
  areaLayer().style.display=!$('show-areas')||$('show-areas').checked?'':'none';
  for(const label of areaLayer().querySelectorAll('.map-area-label'))label.style.display=$('show-labels').checked?'':'none';
}
function detail(point,element) {
  if(taskSending||(typeof moveSending!=='undefined'&&moveSending)) return;
  if(typeof selectRobot==='function')selectRobot(null);
  if(typeof chooseWaypointPoint==='function'&&chooseWaypointPoint(point))return;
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
  if(typeof resetMoveContext==='function')resetMoveContext();
  if(typeof resetTaskOverview==='function') resetTaskOverview();
  if(typeof resetRobotLayer==='function') resetRobotLayer();
  resetTask(); $('task-panel').hidden=true;
  selected=null;$('detail').hidden=true;
  for(const id of ['lines-layer','points-layer','labels-layer']) $(id).replaceChildren();
  points=data.mapDataList.filter(p=>p.x!==null&&p.y!==null&&p.x!==''&&p.y!==''&&Number.isFinite(Number(p.x))&&Number.isFinite(Number(p.y))).map(p=>({...p,x:Number(p.x),y:Number(p.y),dataCode:String(p.dataCode),dataType:Number(p.dataType)}));
  const byId=new Map(points.map(p=>[p.dataCode,p]));
  const span=points.length?Math.max(Math.max(...points.map(p=>p.x))-Math.min(...points.map(p=>p.x)),Math.max(...points.map(p=>p.y))-Math.min(...points.map(p=>p.y)),1):30;
  const unit=Math.max(span/95,.06);let count=0,curves=0,invalidCurves=0;
  const workbenches=points.filter(p=>p.dataType===40);
  for(const p of workbenches)p.symbolUnit=workbenchScale(p,workbenches);
  renderAreas(unit);
  for(const line of data.mapLineList) {
    const a=byId.get(String(line.nodeStart)),b=byId.get(String(line.nodeEnd));
    if(!a||!b) continue;
    const geometry=mapLineGeometry(line,a,b);
    if(geometry.curved)curves++;
    if(geometry.invalid)invalidCurves++;
    const path=svg('path',{d:geometry.d,fill:'none',stroke:'#b3c7d3','stroke-width':Math.max(unit*.15,.025),'stroke-linecap':'round'},$('lines-layer'));
    const title=svg('title',{},path);title.textContent=String(line.lineCode||'');count++;
  }
  for(const p of points) {
    const symbolUnit=p.dataType===40?p.symbolUnit:unit;
    const station=[10,40,41,42].includes(p.dataType);
    const fill=({10:'#eab458',40:'#21b39e',41:'#9b8ed0',42:'#6590d5'})[p.dataType]||'#93a5b5';
    const shape=p.dataType===10?chargerSymbol(p,data.mapLineList,byId):station?svg('rect',{x:p.x-symbolUnit*.85,y:-p.y-symbolUnit*.85,width:symbolUnit*1.7,height:symbolUnit*1.7,rx:symbolUnit*.12}):svg('circle',{cx:p.x,cy:-p.y,r:unit*.35});
    for(const [k,v] of Object.entries({fill,stroke:station?'#ffffff':'#eef2f4','stroke-width':unit*.12,class:p.dataType===10?'point charger-marker':'point','data-code':p.dataCode,tabindex:0,role:'button','aria-label':`${pointName(p)} ${TYPES[p.dataType]||'포인트'}`})) shape.setAttribute(k,v);
    if(![1,50].includes(p.dataType)) {
      const title=svg('title',{},shape);title.textContent=`${pointName(p)} · ID: ${p.dataCode} · (${p.x}, ${p.y})`;
    }
    shape.addEventListener('click',()=>detail(p,shape));
    shape.addEventListener('contextmenu',event=>{if(typeof openStockMenu==='function')openStockMenu(event,p.dataType===40?'workbench':'point',p.dataType===40?stationNames(p):[],p);});
    shape.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();detail(p,shape);}});
    $('points-layer').append(shape);
    if(![1,10,50].includes(p.dataType)) {
      const label=svg('text',{'data-code':p.dataCode,x:p.x,y:-p.y+(station?symbolUnit*.14:-unit*.65),'text-anchor':'middle','font-size':symbolUnit*(station?.42:.52),fill:station?'#153d3a':'#627e90','pointer-events':'none'},$('labels-layer'));
      label.textContent=pointName(p);
    }
  }
  $('empty').hidden=points.length>0;
  $('point-count').textContent=`${points.length} 포인트`;$('line-count').textContent=`${count} 경로`;
  if(typeof resetStorageLayer==='function') resetStorageLayer(unit);
  layers();return {skipped:data.mapDataList.length-points.length,missing:data.mapLineList.length-count,curves,invalidCurves};
}
function loaded(message) {
  const {skipped,missing,curves,invalidCurves}=render();fit();
  const warnings=[];if(skipped) warnings.push(`좌표 오류 ${skipped}개 제외`);if(missing) warnings.push(`끝점 없는 경로 ${missing}개 제외`);
  if(curves)warnings.push(`곡선 ${curves}개 반영`);
  if(invalidCurves)warnings.push(`제어점 오류 ${invalidCurves}개는 직선 표시`);
  status(message+(warnings.length?` · ${warnings.join(' · ')}`:''));
}
async function loadMap() {
  const name=$('map-select').value;
  if(!name) throw Error('조회할 지도를 선택하세요.');
  status('지도 데이터를 불러오는 중입니다…');
  data=await api(`/api/map?name=${encodeURIComponent(name)}`);sample=false;currentMap=name;
  if(typeof invalidateP2GContainerTypes==='function')invalidateP2GContainerTypes();
  taskConfigs=[];configMap='';
  $('mode').textContent='서버 데이터';$('map-title').textContent=name;
  loaded(`조회 완료 · ${new Date().toLocaleTimeString('ko-KR')} · 지도에 설정된 직선·곡선 경로를 표시합니다.`);
}
async function connect() {
  if(!config.host){disconnected();return;}
  try {
  status('서버에서 지도 목록을 조회하는 중입니다…');
  const names=await api('/api/maps'),select=$('map-select'),previous=select.value;select.replaceChildren();
  if(!names.length) {const opt=document.createElement('option');opt.value='';opt.textContent='등록된 지도 없음';select.append(opt);throw Error('서버에 등록된 지도가 없습니다.');}
  for(const name of names) {const opt=document.createElement('option');opt.value=name;opt.textContent=name;select.append(opt);}
  if(names.includes(previous)) select.value=previous;
  await loadMap();
  } catch(error) {disconnected();throw error;}
}
function disconnected() {
  if(typeof invalidateP2GContainerTypes==='function')invalidateP2GContainerTypes();
  sample=false;currentMap='';data={mapDataList:[],mapLineList:[],mapAreaList:[]};taskConfigs=[];configMap='';
  $('mode').textContent='서버 연결 없음';$('map-title').textContent='서버 연결 없음';
  $('map-select').replaceChildren(new Option('서버 연결 없음',''));
  loaded('서버 연결 없음');
}
async function saveSettings(values) {config=await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)});if(typeof invalidateP2GContainerTypes==='function')invalidateP2GContainerTypes();if(typeof refreshLotharAuth==='function')refreshLotharAuth();}
async function demo() {
  if(typeof invalidateP2GContainerTypes==='function')invalidateP2GContainerTypes();
  if(config.sampleEnabled===false){disconnected();return;}
  data=await api('/api/demo');sample=true;currentMap='';taskConfigs=[];configMap='';$('mode').textContent='샘플 모드';$('map-title').textContent='샘플 작업장';
  loaded('샘플 데이터입니다. 실제 작업장 정보는 서버 주소를 저장하고 연결하면 표시됩니다.');
}
$('server-form').addEventListener('submit',e=>{e.preventDefault();run(async()=>{await saveSettings({host:$('host').value.trim()});await connect();});});
$('alignment-form').addEventListener('submit',e=>{e.preventDefault();run(async()=>{const values={};for(const k of ['resolution','originX','originY','rotation'])values[k]=Number($(k).value);await saveSettings(values);renderBackground();fit();status('배경 지도 배치를 저장했습니다.');});});
$('open-background-settings').onclick=()=>$('background-settings-dialog').showModal();
$('close-background-settings').onclick=()=>$('background-settings-dialog').close();
$('map-select').addEventListener('change',()=>run(loadMap));
$('refresh').onclick=()=>run(config.host?connect:config.sampleEnabled===false?disconnected:demo);
if($('demo'))$('demo').onclick=()=>run(demo);
$('upload').addEventListener('change',e=>{const file=e.target.files[0];if(!file)return;run(async()=>{const form=new FormData();form.append('file',file);const result=await api('/api/background',{method:'POST',body:form});config=result.settings||{...config,hasBackground:true};for(const k of ['resolution','originX','originY','rotation'])$(k).value=config[k];await loadBackground();fit();status(result.mapInfo?'SLAM ZIP을 변환해 배경에 적용했습니다.':'배경 지도를 등록했습니다.');});e.target.value='';});
$('remove-bg').onclick=()=>run(async()=>{await api('/api/background',{method:'DELETE'});config.hasBackground=false;await loadBackground();fit();status('배경 지도를 삭제했습니다.');});
for(const id of ['show-background','show-lines','show-points','show-labels'])$(id).onchange=layers;
if($('show-areas'))$('show-areas').onchange=()=>{layers();fit();};
$('close-detail').onclick=()=>{$('detail').hidden=true;if(selected)selected.classList.remove('selected');if(typeof selectRobot==='function')selectRobot(null);};
$('fit').onclick=fit;
function zoom(factor,anchor={x:view.x+view.w/2,y:view.y+view.h/2}) {
  if(view.w*factor<.01||view.w*factor>1e7)return;
  view={x:anchor.x+(view.x-anchor.x)*factor,y:anchor.y+(view.y-anchor.y)*factor,w:view.w*factor,h:view.h*factor};setView();
}
$('zoom-in').onclick=()=>zoom(.8);$('zoom-out').onclick=()=>zoom(1.25);
$('scene').addEventListener('wheel',e=>{e.preventDefault();zoom(e.deltaY>0?1.12:1/1.12,worldPosition(e));},{passive:false});
$('scene').addEventListener('pointerdown',e=>{if(e.target.closest('.point, .robot-marker, .map-area[role="button"]')||e.button!==0)return;drag={id:e.pointerId,start:{x:e.clientX,y:e.clientY},view:{...view}};$('scene').setPointerCapture(e.pointerId);});
$('scene').addEventListener('pointermove',e=>{
  const p=worldPosition(e);$('coordinates').textContent=`X ${p.x.toFixed(3)} · Y ${(-p.y).toFixed(3)}`;
  if(drag) {const bounds=$('scene').getBoundingClientRect();const scale=Math.min(bounds.width/view.w,bounds.height/view.h);if(!drag.start){drag.start={x:e.clientX,y:e.clientY};drag.view={...view};}view.x=drag.view.x-(e.clientX-drag.start.x)/scale;view.y=drag.view.y-(e.clientY-drag.start.y)/scale;setView();}
});
for(const ev of ['pointerup','pointercancel','lostpointercapture'])$('scene').addEventListener(ev,()=>drag=null);
new ResizeObserver(()=>{if(!drag)fit();}).observe($('canvas'));
function newTaskId() {
  const random=globalThis.crypto;
  if(typeof random?.randomUUID==='function') return `WEB-${random.randomUUID()}`;
  // randomUUID requires a secure context; getRandomValues also works over LAN HTTP.
  if(typeof random?.getRandomValues!=='function') throw Error('작업 ID를 생성할 수 없습니다. 최신 브라우저를 사용하세요.');
  const bytes=random.getRandomValues(new Uint8Array(16));
  bytes[6]=(bytes[6]&0x0f)|0x40;
  bytes[8]=(bytes[8]&0x3f)|0x80;
  const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
  return `WEB-${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
}
function resetTask() {
  selectionError='';
  nextTaskSlot='pick';
  taskFinished=false;taskBlocked=false;
  $('task-mode').value='single';
  $('task-pick').value='';$('task-drop').value='';$('task-id').value=newTaskId();
  if(typeof resetWaypoints==='function')resetWaypoints();
  if(typeof resetP2GContainerSelection==='function')resetP2GContainerSelection();
  if(typeof resetTargetSearch==='function')resetTargetSearch();
  $('task-result').textContent='';$('task-result').className='';
  updateTaskControls();
}
function clearTaskSlot(slot) {
  if(busy||taskSending||taskFinished||taskBlocked)return;
  if(typeof clearActiveWaypoint==='function')clearActiveWaypoint();
  $(`task-${slot}`).value='';nextTaskSlot=slot;
  if(typeof resetTargetSearch==='function')resetTargetSearch(slot);
  $('task-result').textContent='';$('task-result').className='';
  updateTaskControls();
}
function assignWorkbench(names) {
  if(typeof assignWaypoint==='function'&&assignWaypoint(names))return true;
  const pick=$('task-pick').value,drop=$('task-drop').value;
  if(pick&&names.includes(pick)){clearTaskSlot('pick');return true;}
  if(drop&&names.includes(drop)){clearTaskSlot('drop');return true;}
  if(names.length!==1)return false;
  const slot=!$(`task-${nextTaskSlot}`).value?nextTaskSlot:!pick?'pick':!drop?'drop':'drop';
  const nextPick=slot==='pick'?names[0]:pick,nextDrop=slot==='drop'?names[0]:drop;
  if(blockedTargetPair(nextPick,nextDrop)||targetKind(names[0])==='ambiguous') {
    selectionError='Area → Workbench는 선택할 수 없습니다. 대상을 취소하거나 Area를 선택하세요.';
    return true;
  }
  $(`task-${slot}`).value=names[0];
  nextTaskSlot=!$('task-pick').value?'pick':!$('task-drop').value?'drop':'drop';
  return true;
}
function closeTaskPanel() {
  if(taskSending)return;
  resetTask();$('task-panel').hidden=true;
  if(typeof invalidateP2GContainerTypes==='function')invalidateP2GContainerTypes();
}
function updateTaskControls() {
  const pick=$('task-pick').value,drop=$('task-drop').value;
  const invalidPair=blockedTargetPair(pick,drop),ambiguous=[pick,drop].some(n=>targetKind(n)==='ambiguous');
  $('send-task').disabled=busy||taskSending||sample||taskFinished||taskBlocked||!pick||!drop||pick===drop||invalidPair||ambiguous||!$('task-config').value||(typeof targetSearchPending==='function'&&targetSearchPending());
  $('send-task').textContent=taskSending?'전송 중…':taskFinished?'전송 완료':'보내기';
  $('reset-task').disabled=busy||taskSending;
  $('close-task').disabled=taskSending;
  for(const id of ['task-pick','task-drop','task-id','task-config','task-mode'])$(id).disabled=taskSending||taskFinished||taskBlocked;
  for(const slot of ['pick','drop'])if($(`clear-task-${slot}`))$(`clear-task-${slot}`).disabled=busy||taskSending||taskFinished||taskBlocked||!$(`task-${slot}`).value;
  for(const slot of ['pick','drop'])for(const option of $(`task-${slot}`).options)option.disabled=targetKind(option.value)==='ambiguous'||(slot==='drop'?blockedTargetPair(pick,option.value):blockedTargetPair(option.value,drop));
  for(const area of document.querySelectorAll('.map-area')){
    const name=area.getAttribute('data-area-name');area.classList.toggle('task-pick',name===pick);area.classList.toggle('task-drop',name===drop);
  }
  for(const shape of document.querySelectorAll('.point')) {
    const code=shape.getAttribute('data-code');
    const point=points.find(p=>p.dataCode===code),names=point?stationNames(point):[];
    shape.classList.toggle('task-pick',names.includes(pick));shape.classList.toggle('task-drop',names.includes(drop));
  }
  if(typeof syncTargetSearches==='function')syncTargetSearches();
  if(typeof updateWaypointControls==='function')updateWaypointControls();
}
function populateWorkbenches() {
  const stations=points.filter(p=>p.dataType===40);
  for(const id of ['task-pick','task-drop']) {
    const previous=$(id).value;$(id).replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='대상 선택';$(id).append(empty);
    const benchGroup=document.createElement('optgroup');benchGroup.label='Workbench';$(id).append(benchGroup);
    for(const p of stations) for(const name of stationNames(p)) {const option=document.createElement('option');option.value=name;option.textContent=name;benchGroup.append(option);}
    const areaGroup=document.createElement('optgroup');areaGroup.label='Area';$(id).append(areaGroup);
    for(const name of taskAreaNames()){const option=document.createElement('option');option.value=name;option.textContent=name;areaGroup.append(option);}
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
  if(typeof selectP2GPickConfig==='function')selectP2GPickConfig();
  if(!taskConfigs.length) throw Error('서버에 등록된 Task Configuration이 없습니다.');
  updateTaskControls();
}
function chooseWorkbench(point) {
  if(busy||taskSending) return;
  if(typeof selectRobot==='function')selectRobot(null);
  toggleSettings(false,false);
  $('detail').hidden=true;
  if(taskFinished||taskBlocked) resetTask();
  populateWorkbenches();
  if(typeof paintStorage==='function') paintStorage();
  const names=point.dataType==='AREA'?[point.areaName]:stationNames(point);
  selectionError='';
  if(assignWorkbench(names)) {
    $('task-result').textContent=selectionError;$('task-result').className=selectionError?'error':'';
  } else {
    $('task-result').textContent=names.length?`이 포인트에는 ${names.join(', ')}가 있습니다. 선택 상자에서 사용할 워크벤치를 지정하세요.`:`포인트 ${point.dataCode}에 워크벤치 이름이 없습니다. 서버의 storageList 설정을 확인하세요.`;
    $('task-result').className='error';
  }
  const wasHidden=$('task-panel').hidden;
  $('task-panel').hidden=false;
  if(wasHidden) $('task-panel').scrollTop=0;
  $('task-map').textContent=sample?'샘플 작업장 · 전송 비활성':`지도: ${currentMap}`;
  if(wasHidden&&typeof pToG==='function'&&pToG())loadP2GContainerTypes();
  updateTaskControls();
  if(sample||configMap!==currentMap||configHost!==JSON.stringify([config.host,config.port,config.scheme])) {
    $('task-config').replaceChildren(new Option('불러오는 중…',''));updateTaskControls();
    loadTaskConfigs().catch(error=>{$('task-result').textContent=error.message;$('task-result').className='error';updateTaskControls();});
  }
}
for(const slot of ['pick','drop']) {
  $(`task-${slot}`).addEventListener('change',()=>{
    nextTaskSlot=!$(`task-${slot}`).value?slot:!$('task-pick').value?'pick':!$('task-drop').value?'drop':'drop';
    updateTaskControls();
  });
  if($(`clear-task-${slot}`))$(`clear-task-${slot}`).onclick=()=>clearTaskSlot(slot);
}
$('task-config').addEventListener('change',updateTaskControls);
$('task-mode').addEventListener('change',updateTaskControls);
$('close-task').onclick=closeTaskPanel;
$('reset-task').onclick=resetTask;
function toggleSettings(open,restoreFocus=true) {
  $('settings-panel').hidden=!open;
  $('open-settings').setAttribute('aria-expanded',String(open));
  if(open) {
    $('task-panel').hidden=true;
    $('settings-panel').scrollTop=0;
    $('close-settings').focus();
    if(typeof refreshLotharAuth==='function')refreshLotharAuth();
  } else {
    if(typeof clearLotharPassword==='function')clearLotharPassword();
    if(restoreFocus)$('open-settings').focus();
  }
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
  if(typeof waypointPayload==='function')Object.assign(payload,waypointPayload());
  if(!payload.taskId) { payload.taskId=newTaskId();$('task-id').value=payload.taskId; }
  taskSending=true;
  $('task-result').textContent='최신 화물·빈자리·잠금 상태를 확인한 뒤 작업을 전송합니다…';$('task-result').className='';
  // Freeze map changes and point edits until the upstream response is received.
  document.querySelectorAll('button, input, select').forEach(el=>el.disabled=true);
  try {
    const response=await api(payload.deliveryMode==='p2g'?'/api/tasks/p2g':'/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    taskFinished=true;$('task-result').textContent=`${response.warehouseRequest?'창고 비우기 요청이 수락되었습니다.':'작업 생성 요청이 수락되었습니다.'} ${response.targets.join(' → ')} · ${response.warehouseRequest?'요청 이름':'Task ID'}: ${response.taskId}`;
    $('task-result').className='success';status(`${response.routePending||response.warehouseRequest?response.message:'작업 전송 완료'} · ${response.taskId}`);
  } catch(error) {
    taskBlocked=!(error.submitted===false&&error.retryable===true);
    $('task-result').textContent=error.message+(error.submitted===false?'':(payload.mode==='clear'?' 요청 이름: ':' Task ID: ')+payload.taskId);
    $('task-result').className='error';status(error.submitted===false?'작업 전송이 차단되었습니다. 사유를 확인하세요.':'작업 전송 결과를 확인하세요.',true);
  } finally {
    taskSending=false;document.querySelectorAll('button,input,select').forEach(el=>el.disabled=false);updateTaskControls();if(typeof updateStockMenu==='function')updateStockMenu();
    if(taskFinished) {closeTaskPanel();if(typeof pollTaskOverview==='function')pollTaskOverview();}
  }
});
async function initializeWorkspace() {
  config=await api('/api/settings');
  for(const k of ['host','resolution','originX','originY','rotation'])$(k).value=config[k];
  $('server-form').hidden=config.hostManaged===true;
  sample=!config.host&&config.sampleEnabled!==false;
  if(typeof resetTaskOverview==='function')resetTaskOverview();
  await loadBackground();
  if(config.host)await connect();
  else if(config.sampleEnabled!==false)await demo();
  else disconnected();
}
run(initializeWorkspace);
