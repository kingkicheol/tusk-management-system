let moveContext=null,moveSending=false;
function moveUnavailable(robotId,point,scope=activeRobotScope()) {
  if(sample)return '샘플 모드에서는 이동할 수 없습니다.';
  if(scope!==activeRobotScope())return '지도가 변경되었습니다. 다시 선택하세요.';
  if(!point||!currentMap||!points.some(p=>p.dataCode===point.dataCode))return '목적지를 다시 선택하세요.';
  if(!robotId||robotId!==selectedRobotId)return '이동할 로봇을 먼저 선택하세요.';
  const robot=robotModels.get(robotId)?.info;
  if(!robot||robotError||Date.now()-robotStamp>3500)return '로봇 최신 상태를 확인할 수 없습니다.';
  if(robot.offline!==false)return '로봇이 오프라인입니다.';
  const mapId=data.id??data.mapId;
  if(mapId==null||String(robot.mapId)!==String(mapId))return '같은 지도에 있는 로봇만 이동할 수 있습니다.';
  if(robot.operatingMode!=='AUTOMATIC')return '자동 운전 상태인 로봇만 이동할 수 있습니다.';
  if(robot.taskId!=null&&robot.taskId!==''||robot.driving!==false)return '작업 또는 이동 중인 로봇입니다.';
  if(robot.paused!==false||robot.fieldViolation!==false||robot.agvStat!==0)return '로봇의 정지·오류 상태를 확인하세요.';
  return '';
}
function updateMoveMenu() {
  const context=typeof stockContext==='undefined'?null:stockContext;
  const button=$('point-move'),hint=$('point-move-hint');
  button.hidden=hint.hidden=!context?.point;
  if(!context?.point)return;
  const reason=moveUnavailable(selectedRobotId,context.point);
  button.disabled=Boolean(reason)||busy||taskSending||stockSending||moveSending;
  button.textContent=selectedRobotId?`이동 · 로봇 ${selectedRobotId}`:'이동';
  button.title=reason||'선택한 로봇을 이 포인트로 이동';hint.textContent=reason;
}
function updateMoveDialog() {
  if(!moveContext)return;
  const reason=moveUnavailable(moveContext.robotId,moveContext.point,moveContext.scope);
  $('send-robot-move').disabled=moveSending||busy||taskSending||Boolean(reason)||moveContext.blocked;
  $('send-robot-move').textContent=moveSending?'전송 중…':moveContext.finished?'전송 완료':'이동';
  $('close-robot-move').disabled=$('cancel-robot-move').disabled=moveSending;
  if(reason&&!moveSending&&!moveContext.blocked){$('robot-move-result').textContent=reason;$('robot-move-result').className='error';}
}
function openMoveDialog() {
  if(moveSending||busy||taskSending||!stockContext?.point)return;
  updateMoveMenu();if($('point-move').disabled)return;
  const point={...stockContext.point};
  moveContext={robotId:selectedRobotId,point,mapName:currentMap,scope:activeRobotScope(),requestId:newTaskId().replace(/^WEB-/,'MOVE-'),blocked:false};
  closeStockMenu();
  $('move-robot-name').textContent=moveContext.robotId;
  $('move-point-name').textContent=point.dataType===40?`${pointName(point)} · ${point.dataCode}`:point.dataCode;
  $('move-map-name').textContent=currentMap;
  $('robot-move-result').textContent='';$('robot-move-result').className='';
  $('robot-move-dialog').showModal();updateMoveDialog();
}
function resetMoveContext() {
  if(moveSending)return;
  moveContext=null;if($('robot-move-dialog').open)$('robot-move-dialog').close();
}
async function sendRobotMove() {
  updateMoveDialog();if(!moveContext||$('send-robot-move').disabled)return;
  const context=moveContext;moveSending=true;updateMoveDialog();updateMoveMenu();
  try {
    const result=await api('/api/robot-move',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sample:false,mapName:context.mapName,dataCode:context.point.dataCode,robotId:context.robotId,requestId:context.requestId})});
    context.blocked=true;context.finished=true;$('robot-move-result').textContent=result.message;$('robot-move-result').className='success';
  } catch(error) {
    context.blocked=!(error.submitted===false&&error.retryable===true);
    $('robot-move-result').textContent=error.message+(context.blocked?` 요청 ID: ${context.requestId}`:'');$('robot-move-result').className='error';
  } finally {moveSending=false;updateMoveDialog();updateMoveMenu();}
}
$('point-move').onclick=openMoveDialog;
$('send-robot-move').onclick=sendRobotMove;
for(const id of ['close-robot-move','cancel-robot-move'])$(id).onclick=resetMoveContext;
$('robot-move-dialog').addEventListener('cancel',event=>{if(moveSending)event.preventDefault();else moveContext=null;});
document.addEventListener('visibilitychange',()=>{if(!document.hidden){updateMoveMenu();updateMoveDialog();}});
setInterval(()=>{if($('robot-move-dialog').open)updateMoveDialog();if(typeof stockContext!=='undefined'&&stockContext)updateMoveMenu();},1000);
