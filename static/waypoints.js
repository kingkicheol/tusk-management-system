// P-to-G is a route policy, separate from the Lothar task configuration.
let waypointRows=[],waypointSerial=0,activeWaypoint=null;
let p2gContainerTypes=[],p2gContainerScope='',p2gContainerLoading=false,p2gContainerError='',p2gContainerRequest=0;
function pToG(){return $('delivery-mode').value==='p2g';}
function selectP2GPickConfig(){
  if(!pToG())return;
  $('task-config').value=taskConfigs.some(c=>c.name==='DEF-P2G-PICK')?'DEF-P2G-PICK':'';
}
function waypointPayload(){
  const payload={deliveryMode:pToG()?'p2g':'default',waypoints:pToG()?waypointRows.map(row=>row.select.value):[]};
  if(pToG())payload.containerTypeId=$('task-container-type').value===''?null:Number($('task-container-type').value);
  return payload;
}
function containerTypeScope(){return JSON.stringify([config.host,config.port,config.scheme,currentMap]);}
function resetP2GContainerSelection(){$('task-container-type').value='';}
function invalidateP2GContainerTypes(){
  p2gContainerRequest++;p2gContainerTypes=[];p2gContainerScope='';p2gContainerLoading=false;p2gContainerError='';
  $('task-container-type').replaceChildren(new Option('타입 선택',''));
}
async function loadP2GContainerTypes(){
  invalidateP2GContainerTypes();
  if(!pToG()||sample||!config.host||!currentMap){updateTaskControls();return;}
  const request=p2gContainerRequest,scope=containerTypeScope();
  p2gContainerLoading=true;$('task-container-type').replaceChildren(new Option('불러오는 중…',''));updateTaskControls();
  try{
    const types=await api('/api/container-types');
    if(request!==p2gContainerRequest||!pToG()||sample||scope!==containerTypeScope())return;
    if(!Array.isArray(types)||!types.length)throw Error('서버에 등록된 컨테이너 타입이 없습니다.');
    const seen=new Set();
    for(const t of types){
      if(!t||!Number.isInteger(t.containerTypeId)||t.containerTypeId<0||t.containerTypeId>2147483647||typeof t.name!=='string'||!t.name.trim()||seen.has(t.containerTypeId))throw Error('컨테이너 타입 목록 응답을 확인하세요.');
      seen.add(t.containerTypeId);
    }
    p2gContainerTypes=types;p2gContainerScope=scope;
    $('task-container-type').replaceChildren(new Option('타입 선택',''));
    for(const item of types)$('task-container-type').append(new Option(`${item.name} (${item.containerTypeId})`,String(item.containerTypeId)));
  }catch(error){
    if(request!==p2gContainerRequest||!pToG()||scope!==containerTypeScope())return;
    p2gContainerError=`컨테이너 타입 조회 실패: ${error.message}`;
    $('task-container-type').replaceChildren(new Option('조회 실패',''));
  }finally{
    if(request===p2gContainerRequest){p2gContainerLoading=false;updateTaskControls();}
  }
}
function waypointChoices() {
  const result=[];
  for(const p of points) {
    if(p.dataType===40)for(const name of stationNames(p))result.push({value:name,group:'Workbench'});
  }
  const seen=new Set();
  return result.filter(r=>{if(seen.has(r.value))return false;seen.add(r.value);return true;});
}
function addWaypoint() {
  if(!pToG()||busy||taskSending||taskFinished||taskBlocked||waypointRows.length>=20)return;
  const key=++waypointSerial,row=document.createElement('div');row.className='target-row waypoint-row';
  const step=document.createElement('span');step.className='step';
  const icon=document.createElement('span');icon.className='waypoint-arrow';icon.textContent='○';
  const label=document.createElement('label');label.htmlFor=`task-via-${key}`;
  const caption=document.createElement('span');
  const control=document.createElement('span');control.className='target-control';
  const select=document.createElement('select');select.id=`task-via-${key}`;select.required=true;
  select.append(new Option('경유지 선택',''));
  const groups=new Map();
  for(const choice of waypointChoices()) {
    if(!groups.has(choice.group)){const group=document.createElement('optgroup');group.label=choice.group;groups.set(choice.group,group);select.append(group);}
    groups.get(choice.group).append(new Option(choice.value,choice.value));
  }
  const remove=document.createElement('button');remove.type='button';remove.className='clear-target';remove.textContent='−';remove.title='경유지 삭제';remove.setAttribute('aria-label','경유지 삭제');
  control.append(select,remove);label.append(caption,control);row.append(step,icon,label);$('waypoint-rows').append(row);
  const entry={key,row,step,caption,select,remove};waypointRows.push(entry);
  const picker=new TargetSearch(select,{onStateChange:()=>updateTaskControls()});entry.picker=picker;targetSearches.set(`via-${key}`,picker);
  picker.input.addEventListener('focus',()=>{activeWaypoint=key;});
  select.addEventListener('change',()=>{activeWaypoint=null;updateTaskControls();});
  remove.onclick=()=>removeWaypoint(key);
  updateTaskControls();picker.input.focus();
}
function removeWaypoint(key) {
  if(taskSending||busy)return;
  const entry=waypointRows.find(r=>r.key===key);if(!entry)return;
  entry.picker.destroy();targetSearches.delete(`via-${key}`);entry.row.remove();waypointRows=waypointRows.filter(r=>r!==entry);
  if(activeWaypoint===key)activeWaypoint=null;
  updateTaskControls();
}
function resetWaypoints() {
  for(const entry of waypointRows){entry.picker.destroy();targetSearches.delete(`via-${entry.key}`);entry.row.remove();}
  waypointRows=[];activeWaypoint=null;
}
function updateWaypointControls() {
  const locked=busy||taskSending||taskFinished||taskBlocked;
  $('delivery-mode').disabled=locked;$('waypoint-add-row').hidden=!pToG();
  $('task-config-label').textContent=pToG()?'Pick Configuration':'Task Configuration';
  if(pToG()){$('task-config').disabled=true;$('task-mode').value='single';$('task-mode').disabled=true;}
  $('p2g-container-field').hidden=!pToG();
  $('task-container-type').required=pToG();
  $('task-container-type').disabled=!pToG()||locked||p2gContainerLoading||!p2gContainerTypes.length||p2gContainerScope!==containerTypeScope();
  $('container-type-result').hidden=!pToG()||!p2gContainerError;$('container-type-result').textContent=p2gContainerError;
  $('retry-container-types').hidden=!pToG()||!p2gContainerError;$('retry-container-types').disabled=locked||p2gContainerLoading;
  $('add-waypoint').disabled=locked||waypointRows.length>=20;
  $('drop-step').textContent=String(waypointRows.length+2);
  for(const [i,entry] of waypointRows.entries()) {
    entry.step.textContent=String(i+2);entry.caption.textContent=`경유지 ${i+1}`;
    entry.select.disabled=locked;entry.remove.disabled=locked;entry.picker.sync();
  }
  if(pToG()) {
    const values=[$('task-pick').value,...waypointRows.map(r=>r.select.value),$('task-drop').value];
    if(!waypointRows.length||values.some(v=>!v)||new Set(values).size!==values.length||p2gContainerLoading||p2gContainerScope!==containerTypeScope()||!p2gContainerTypes.some(t=>String(t.containerTypeId)===$('task-container-type').value))$('send-task').disabled=true;
  }
}
function assignWaypoint(names) {
  if(busy||taskSending||taskFinished||taskBlocked)return false;
  if(!pToG()||activeWaypoint===null)return false;
  const entry=waypointRows.find(r=>r.key===activeWaypoint);
  if(!entry||names.length!==1)return false;
  if(!waypointChoices().some(c=>c.value===names[0])) {
    $('task-result').textContent='P to G 경유지는 워크벤치만 선택할 수 있습니다.';
    $('task-result').className='error';return true;
  }
  entry.select.value=entry.select.value===names[0]?'':names[0];entry.picker.reset();
  activeWaypoint=entry.select.value?null:entry.key;updateTaskControls();return true;
}
function chooseWaypointPoint(point) {
  // Consume point clicks while Deliver is open, preserving the active waypoint
  // and its selection. Normal point details/right-click moves remain available
  // outside this P2G selection context.
  return pToG()&&!$('task-panel').hidden&&['1','50'].includes(String(point.dataType));
}
function clearActiveWaypoint(){activeWaypoint=null;}
for(const slot of ['pick','drop'])targetSearches.get(slot).input.addEventListener('focus',()=>{activeWaypoint=null;nextTaskSlot=slot;});
$('delivery-mode').addEventListener('change',()=>{
  resetWaypoints();
  if(pToG())selectP2GPickConfig();
  else if(taskConfigs.some(c=>c.name==='DEF'))$('task-config').value='DEF';
  loadP2GContainerTypes();
});
$('task-container-type').addEventListener('change',updateTaskControls);
$('retry-container-types').onclick=()=>loadP2GContainerTypes();
$('add-waypoint').onclick=addWaypoint;
updateWaypointControls();
