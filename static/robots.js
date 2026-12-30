// Robot telemetry is independent of the map render and task command flow.
const robotModels=new Map();
let robotScope='',robotFrame=0,robotStamp=0,robotSource='',robotError='',robotTimer=0,robotPolling=false;
let selectedRobotId=null,targetTasks={},targetStamp=0,targetError='',targetPolling=false;
const AGV_ERRORS={129:'비상 정지',130:'충돌 감지',131:'알람',132:'액추에이터 이상',133:'리셋 대기',134:'팔레트 코드 오류',135:'포크 장치 준비 안 됨',136:'리프트·포크 장치 준비 안 됨',137:'잠금 장치 준비 안 됨'};
function robotAlarm(robot) { return AGV_ERRORS[Number(robot.agvStat)]||null; }
function updateRobotIndicators(model) {
  const r=model.info;
  model.root.classList.toggle('robot-working',Boolean(r.taskId)&&!r.offline);
  model.root.classList.toggle('robot-fault',Boolean(robotAlarm(r)));
  model.root.classList.toggle('robot-selected',selectedRobotId===r.id);
}
function robotTargetLayer() {
  let layer=$('robot-targets-layer');
  if(!layer) {
    layer=svg('g',{id:'robot-targets-layer'});
    $('world').insertBefore(layer,$('robots-layer'));
    layer.style.display=$('robots-layer').style.display||'';
  }
  return layer;
}
function selectRobot(id) {
  if(typeof moveSending!=='undefined'&&moveSending)return;
  selectedRobotId=id;
  for(const m of robotModels.values())m.root.classList.toggle('robot-selected',m.info.id===id);
  if(typeof updateMoveMenu==='function')updateMoveMenu();
  if(typeof updateMoveDialog==='function')updateMoveDialog();
}
function activeRobotScope() { return sample?'sample':`${config.host}|${currentMap}|${data.mapId??data.id??''}`; }
function resetRobotLayer() {
  robotModels.clear();$('robots-layer').replaceChildren();robotTargetLayer().replaceChildren();robotStamp=0;robotScope=activeRobotScope();
  targetTasks={};targetStamp=0;selectedRobotId=null;
  cancelAnimationFrame(robotFrame);robotFrame=0;
}
function robotPose(model,now) {
  const t=Math.max(0,Math.min(1,(now-model.start)/model.duration));
  return {x:model.from.x+(model.to.x-model.from.x)*t,y:model.from.y+(model.to.y-model.from.y)*t,theta:model.from.theta+(model.to.theta-model.from.theta)*t};
}
function robotDetail(model) {
  selectRobot(model.info.id);
  $('task-panel').hidden=true;
  $('detail').hidden=false;$('detail-name').textContent=`로봇 ${model.info.id}`;
  const dl=$('detail-values');dl.replaceChildren();
  const r=model.info;
  for(const [key,value] of [['상태',r.offline?'오프라인':robotAlarm(r)|| (r.paused?'일시 정지':r.driving?'이동 중':'대기')],['agvStat',r.agvStat??'미확인'],['화물',typeof r.load==='boolean'?(r.load?'적재 중':'없음'):'미확인'],['배터리',r.batteryCharge==null?'—':`${r.batteryCharge}%`],['X',r.x],['Y',r.y],['방향',`${r.theta}°`],['지도',r.mapId||'미확인'],['작업',r.taskId||'없음']]) {
    const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=String(value);dl.append(dt,dd);
  }
}
function robotNode(robot) {
  const root=svg('g',{class:'robot-marker',role:'button',tabindex:0,'aria-label':`로봇 ${robot.id}`},$('robots-layer'));
  const idWidth=Math.max(1,robot.id.length*.23+.24);
  const body=svg('g',{},root);
  svg('rect',{x:-.85,y:-.85,width:1.7,height:1.7,rx:.15,class:'robot-selection-frame','pointer-events':'none'},body);
  svg('path',{d:'M -.55 -.85 H -.7 Q -.85 -.85 -.85 -.7 V -.55 M .55 -.85 H .7 Q .85 -.85 .85 -.7 V -.55 M .85 .55 V .7 Q .85 .85 .7 .85 H .55 M -.55 .85 H -.7 Q -.85 .85 -.85 .7 V .55',class:'robot-brackets'},body);
  svg('rect',{x:-.65,y:-.65,width:1.3,height:1.3,rx:.09,class:'robot-body'},body);
  svg('path',{d:'M .65 -.4 H -.25 V -.19 H .65 M .65 .19 H -.25 V .4 H .65',class:'robot-forks'},body);
  const cargo=svg('g',{class:'robot-cargo','pointer-events':'none'},body);
  svg('rect',{x:-.48,y:-.48,width:.96,height:.96,rx:.06,class:'cargo-box'},cargo);
  svg('path',{d:'M -.48 0 H .48 M 0 -.48 V .48',class:'cargo-tape'},cargo);
  const badge=svg('g',{transform:'translate(0 -1.3)'},root);
  svg('rect',{x:-idWidth-.09,y:-.23,width:idWidth,height:.48,rx:.08,class:'robot-id-badge'},badge);
  const label=svg('text',{x:-idWidth/2-.09,y:.1,'text-anchor':'middle','font-size':.32,class:'robot-badge-text'},badge);label.textContent=robot.id;
  svg('rect',{x:.04,y:-.23,width:.95,height:.48,rx:.08,class:'robot-battery-badge'},badge);
  const battery=svg('text',{x:.51,y:.1,'text-anchor':'middle','font-size':.32,class:'robot-battery-text'},badge);
  const title=svg('title',{},root);
  const line=svg('line',{class:'robot-target-line',style:'display:none'},robotTargetLayer());
  const model={root,body,title,battery,line,info:robot};
  root.addEventListener('click',()=>robotDetail(model));
  root.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();robotDetail(model);}});
  return model;
}
function updateRobotCargo(model,load) {
  const known=typeof load==='boolean',previous=model.loaded;
  // Keep the last confirmed cargo on missing telemetry; never infer pickup from distance.
  if(known)model.loaded=load;
  model.root.classList.toggle('robot-loaded',model.loaded===true);
  model.root.classList.toggle('cargo-unconfirmed',!known);
  if(known&&typeof previous==='boolean'&&previous!==load&&typeof pollStorage==='function')pollStorage();
}
function robotTarget(model) {
  const r=model.info;
  if(!r.taskId||r.offline||robotError||Date.now()-robotStamp>3500)return null;
  let name=r.targetPoint||r.currentTarget;
  if(typeof name!=='string'||!name) {
    const task=targetTasks[r.taskId];
    if(targetError||Date.now()-targetStamp>6000||!task||(task.robotId&&task.robotId!==r.id))return null;
    if(task.routeManaged) {
      name=task.currentTarget;
    } else if(!task.pick||!task.drop||task.pick===task.drop) {
      name=task.drop||task.pick;
    } else {
      if(typeof r.load!=='boolean')return null;
      if(model.phaseTask!==r.taskId){model.phaseTask=r.taskId;model.pickDone=false;}
      if(r.load)model.pickDone=true;
      name=model.pickDone?task.drop:task.pick;
    }
  }
  const candidates=points.filter(p=>stationNames(p).includes(name)||p.dataCode===name);
  return candidates.length===1?candidates[0]:null;
}
function drawRobots(now) {
  robotFrame=0;
  if(document.hidden) return;
  let moving=false;
  for(const model of robotModels.values()) {
    const pose=robotPose(model,now);
    model.root.setAttribute('transform',`translate(${pose.x} ${-pose.y}) scale(.42)`);
    model.body.setAttribute('transform',`rotate(${-pose.theta})`);
    const target=robotTarget(model);
    model.line.style.display=target?'':'none';
    if(target)for(const [key,value] of Object.entries({x1:pose.x,y1:-pose.y,x2:target.x,y2:-target.y}))model.line.setAttribute(key,value);
    if(now-model.start<model.duration) moving=true;
  }
  if(moving) robotFrame=requestAnimationFrame(drawRobots);
}
function freezeRobots() {
  const now=performance.now();
  for(const m of robotModels.values()) {const pose=robotPose(m,now);m.from=m.to=pose;m.start=now;m.duration=1;}
  cancelAnimationFrame(robotFrame);robotFrame=0;drawRobots(now);
}
function updateRobotStatus() {
  const status=$('robot-status');
  if(!$('show-robots').checked){status.textContent='로봇 위치 표시 꺼짐';return;}
  const age=robotStamp?Date.now()-robotStamp:Infinity;
  const stale=!sample&&(age>3500||Boolean(robotError));
  for(const m of robotModels.values()) m.root.classList.toggle('stale',stale||Boolean(m.info.offline));
  if(stale)for(const m of robotModels.values())m.line.style.display='none';
  if(stale) freezeRobots();
  if(sample) status.textContent='샘플 로봇 · 실제 위치 아님';
  else if(robotStamp) status.textContent=`로봇 ${robotModels.size}대 · ${stale?'수신 지연 '+Math.floor(age/1000)+'초':robotSource==='websocket'?'실시간 WS':'실시간 HTTP'}${[...robotModels.values()].some(m=>m.info.offline)?' · 오프라인 포함':''}`;
  else status.textContent=robotError?'로봇 연결 대기 · 재시도 중':'로봇 위치 연결 중…';
  status.classList.toggle('delayed',stale);
  status.title=robotError||'위치는 약 1초 주기로 수신하며 화면 이동은 보간됩니다.';
}
function applyRobots(packet) {
  robotError=packet.error||'';robotSource=packet.source;
  if(packet.receivedAt&&packet.receivedAt!==robotStamp) {
    const previousStamp=robotStamp;robotStamp=packet.receivedAt;
    const mapId=String(data.mapId??data.id??'');
    const items=packet.robots.filter(r=>sample||(mapId&&String(r.mapId)===mapId));
    const ids=new Set(items.map(r=>r.id)),now=performance.now();
    for(const [id,model] of robotModels) if(!ids.has(id)) {model.root.remove();model.line.remove();robotModels.delete(id);}
    for(const r of items) {
      let model=robotModels.get(r.id),fresh=!model;
      if(!model) {model=robotNode(r);robotModels.set(r.id,model);}
      let from=fresh?{x:r.x,y:r.y,theta:r.theta}:robotPose(model,now);
      // Snap after a long outage, map changes or localization jumps; never invent a path.
      const jump=Math.hypot(r.x-from.x,r.y-from.y)>5;
      const snap=fresh||!previousStamp||robotStamp-previousStamp>3500||jump;
      if(snap) from={x:r.x,y:r.y,theta:r.theta};
      const theta=from.theta+((r.theta-from.theta+540)%360+360)%360-180;
      model.info=r;model.from=from;model.to=r.offline?from:{x:r.x,y:r.y,theta};
      model.start=now;model.duration=snap?1:Math.max(300,Math.min(1200,robotStamp-previousStamp));
      model.root.classList.toggle('offline',Boolean(r.offline));
      model.root.classList.toggle('paused',Boolean(r.paused));
      updateRobotIndicators(model);
      updateRobotCargo(model,r.load);
      model.battery.textContent=r.batteryCharge==null?'—':`${r.batteryCharge}%`;
      model.title.textContent=`${r.id} · (${r.x}, ${r.y}) · ${r.theta}° · 배터리 ${r.batteryCharge??'—'}%${r.offline?' · 오프라인':''}${robotAlarm(r)?` · ${robotAlarm(r)} (agvStat ${r.agvStat})`:''}`;
    }
    cancelAnimationFrame(robotFrame);drawRobots(now);
  }
  updateRobotStatus();
}
async function pollRobots() {
  if(robotPolling)return;
  robotPolling=true;
  clearTimeout(robotTimer);
  try {
    if(document.hidden||!$('show-robots').checked) {updateRobotStatus();return;}
    const scope=activeRobotScope();
    if(scope!==robotScope) resetRobotLayer();
    if(sample) {
      const t=Date.now()/1000;
      const cycle=t%30,phase=Math.floor(cycle/10),loaded=phase===1;
      const taskId=phase===2?null:`DEMO-TASK-${Math.floor(t/30)}`;
      targetTasks={[taskId]:{pick:'a1',drop:'b1',robotId:'DEMO-01'}};targetStamp=Date.now();targetError='';
      const progress=(cycle%10)/10;
      const x=phase===0?3:phase===1?3+15*progress:18;
      const y=phase===0?12-10*progress:2;
      if(typeof applyDemoCargo==='function')applyDemoCargo(phase);
      applyRobots({robots:[{id:'DEMO-01',x,y,theta:phase===0?-90:0,mapId:'demo',batteryCharge:85,driving:phase!==2,taskId,load:loaded}],receivedAt:Date.now(),source:'demo'});
    } else if(config.host&&currentMap) {
      const packet=await api('/api/robots');
      if(scope===activeRobotScope()&&!document.hidden) applyRobots(packet);
    }
  } catch(error) {robotError=error.message;updateRobotStatus();}
  finally {robotPolling=false;robotTimer=setTimeout(pollRobots,500);}
}
$('show-robots').addEventListener('change',()=>{
  $('robots-layer').style.display=$('show-robots').checked?'':'none';
  robotTargetLayer().style.display=$('show-robots').checked?'':'none';
  if(!$('show-robots').checked) freezeRobots();
  pollRobots();
});
document.addEventListener('visibilitychange',()=>{if(document.hidden)freezeRobots();else pollRobots();});
pollRobots();
async function pollRobotTargets() {
  if(targetPolling)return;
  targetPolling=true;
  try {
    if(document.hidden||sample||!currentMap||!$('show-robots').checked||![...robotModels.values()].some(m=>m.info.taskId))return;
    const scope=activeRobotScope(),packet=await api('/api/robot-targets');
    if(scope!==activeRobotScope())return;
    targetTasks=packet.tasks;targetStamp=packet.receivedAt;targetError=packet.error||'';
    cancelAnimationFrame(robotFrame);drawRobots(performance.now());
  } catch(error) {targetError=error.message;for(const m of robotModels.values())m.line.style.display='none';}
  finally {targetPolling=false;setTimeout(pollRobotTargets,2000);}
}
pollRobotTargets();
