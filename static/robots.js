// Robot telemetry is independent of the map render and task command flow.
const robotModels=new Map();
let robotScope='',robotFrame=0,robotStamp=0,robotSource='',robotError='',robotTimer=0,robotPolling=false;
function activeRobotScope() { return sample?'sample':`${config.host}|${currentMap}|${data.mapId??data.id??''}`; }
function resetRobotLayer() {
  robotModels.clear();$('robots-layer').replaceChildren();robotStamp=0;robotScope=activeRobotScope();
  cancelAnimationFrame(robotFrame);robotFrame=0;
}
function robotPose(model,now) {
  const t=Math.max(0,Math.min(1,(now-model.start)/model.duration));
  return {x:model.from.x+(model.to.x-model.from.x)*t,y:model.from.y+(model.to.y-model.from.y)*t,theta:model.from.theta+(model.to.theta-model.from.theta)*t};
}
function robotDetail(model) {
  $('task-panel').hidden=true;
  $('detail').hidden=false;$('detail-name').textContent=`로봇 ${model.info.id}`;
  const dl=$('detail-values');dl.replaceChildren();
  const r=model.info;
  for(const [key,value] of [['상태',r.offline?'오프라인':r.paused?'일시 정지':r.driving?'이동 중':'대기'],['배터리',r.batteryCharge==null?'—':`${r.batteryCharge}%`],['X',r.x],['Y',r.y],['방향',`${r.theta}°`],['지도',r.mapId||'미확인'],['작업',r.taskId||'없음']]) {
    const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=String(value);dl.append(dt,dd);
  }
}
function robotNode(robot) {
  const root=svg('g',{class:'robot-marker',role:'button',tabindex:0,'aria-label':`로봇 ${robot.id}`},$('robots-layer'));
  const body=svg('g',{},root);
  svg('circle',{r:.8,class:'robot-halo'},body);
  svg('rect',{x:-.6,y:-.4,width:1.2,height:.8,rx:.16,class:'robot-body'},body);
  svg('path',{d:'M .72 -.2 L 1 0 L .72 .2 Z',class:'robot-arrow'},body);
  const label=svg('text',{x:0,y:-1,'text-anchor':'middle','font-size':.45,class:'robot-label'},root);label.textContent=robot.id;
  const title=svg('title',{},root);
  const model={root,body,title,info:robot};
  root.addEventListener('click',()=>robotDetail(model));
  root.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();robotDetail(model);}});
  return model;
}
function drawRobots(now) {
  robotFrame=0;
  if(document.hidden) return;
  let moving=false;
  for(const model of robotModels.values()) {
    const pose=robotPose(model,now);
    model.root.setAttribute('transform',`translate(${pose.x} ${-pose.y})`);
    model.body.setAttribute('transform',`rotate(${-pose.theta})`);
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
    for(const [id,model] of robotModels) if(!ids.has(id)) {model.root.remove();robotModels.delete(id);}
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
      model.title.textContent=`${r.id} · (${r.x}, ${r.y}) · ${r.theta}° · 배터리 ${r.batteryCharge??'—'}%${r.offline?' · 오프라인':''}`;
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
      applyRobots({robots:[{id:'DEMO-01',x:15+Math.sin(t/8)*12,y:12,theta:Math.cos(t/8)>0?0:180,mapId:'demo',batteryCharge:85,driving:true}],receivedAt:Date.now(),source:'demo'});
    } else if(config.host&&currentMap) {
      const packet=await api('/api/robots');
      if(scope===activeRobotScope()&&!document.hidden) applyRobots(packet);
    }
  } catch(error) {robotError=error.message;updateRobotStatus();}
  finally {robotPolling=false;robotTimer=setTimeout(pollRobots,500);}
}
$('show-robots').addEventListener('change',()=>{
  $('robots-layer').style.display=$('show-robots').checked?'':'none';
  if(!$('show-robots').checked) freezeRobots();
  pollRobots();
});
document.addEventListener('visibilitychange',()=>{if(document.hidden)freezeRobots();else pollRobots();});
pollRobots();
