let taskEditContext=null,taskEditReading=false,taskEditSending=false,taskEditBlocked=false,taskEditRequest=0;
function taskEditRequestId(){return newTaskId().replace(/^WEB-/,'EDIT-');}
function updateTaskEditControls() {
  const frozen=taskEditReading||taskEditSending||!taskEditContext||taskEditBlocked;
  for(const id of ['task-edit-kind','task-edit-step','task-edit-target','task-edit-priority','save-task-edit'])$(id).disabled=frozen;
  for(const id of ['close-task-edit','cancel-task-edit'])$(id).disabled=taskEditSending;
  $('save-task-edit').textContent=taskEditSending?'저장 중…':'저장';
  const target=$('task-edit-kind').value==='target';
  $('task-edit-target-fields').hidden=!target;$('task-edit-priority-field').hidden=target;
  $('task-edit-target').required=target;$('task-edit-priority').required=!target;
  if(typeof editTargetSearch!=='undefined'){editTargetSearch.sync();if(!target)editTargetSearch.close();}
}
function closeTaskEdit(){if(!taskEditSending)$('task-edit-dialog').close();}
async function openTaskEdit(task) {
  if(sample||task.canEdit!==true||taskEditReading||taskEditSending||taskListBusy||taskListCancelId!==null)return;
  const request=++taskEditRequest,scope=activeTaskOverviewScope();
  taskEditContext=null;taskEditBlocked=false;taskEditReading=true;
  $('task-edit-kind').value='target';$('task-edit-step').replaceChildren();$('task-edit-target').value='';$('task-edit-priority').value='';
  if(typeof editTargetSearch!=='undefined'){editTargetSearch.setItems([]);editTargetSearch.reset();}
  $('task-edit-route').textContent=`${task.pick||'—'} → ${task.drop||'—'}`;
  $('task-edit-result').textContent='최신 태스크 단계를 조회하는 중…';$('task-edit-result').className='';
  $('task-edit-dialog').showModal();updateTaskEditControls();
  try {
    const packet=await api(`/api/task-edit?taskId=${encodeURIComponent(task.taskId)}`,{cache:'no-store'});
    if(request!==taskEditRequest||scope!==activeTaskOverviewScope()||!$('task-edit-dialog').open)return;
    if(packet.taskId!==task.taskId||!Array.isArray(packet.steps)||!packet.steps.length||typeof packet.revision!=='string')throw Error('태스크 상세 응답을 확인할 수 없습니다.');
    taskEditContext={...packet,scope,requestId:taskEditRequestId()};
    if(typeof editTargetSearch!=='undefined')editTargetSearch.setItems(packet.targets);
    const actions={pick:'Pick',drop:'Drop',move:'이동',rotate:'회전',detectObject:'감지'};
    for(const step of packet.steps) {
      const option=document.createElement('option');option.value=String(step.taskDetailId);
      const label=(step.actions||[]).map(a=>actions[a]||a).join(' · ');
      option.textContent=`${step.index}단계${label?' · '+label:''} · ${step.destText||'—'}${step.status==='EXECUTING'?' (진행 중)':''}`;
      $('task-edit-step').append(option);
    }
    // Prefer the currently executing step, then the first pending step.
    $('task-edit-step').value=String((packet.steps.find(s=>s.status==='EXECUTING')||packet.steps[0]).taskDetailId);
    $('task-edit-priority').value=packet.priority==null?'':String(packet.priority);
    $('task-edit-result').textContent=packet.targetWarning||'';
  } catch(error) {
    if(request===taskEditRequest&&scope===activeTaskOverviewScope()){$('task-edit-result').textContent=error.message;$('task-edit-result').className='error';}
  } finally {if(request===taskEditRequest){taskEditReading=false;updateTaskEditControls();}}
}
async function saveTaskEdit(event) {
  event.preventDefault();
  if(!taskEditContext||taskEditReading||taskEditSending||taskEditBlocked||sample)return;
  const context=taskEditContext,message=$('task-edit-result');
  if(context.scope!==activeTaskOverviewScope()){taskEditBlocked=true;message.textContent='서버 설정이 변경되었습니다. 수정 창을 다시 여세요.';updateTaskEditControls();return;}
  const kind=$('task-edit-kind').value;
  const payload={sample:false,taskId:context.taskId,requestId:context.requestId,revision:context.revision,kind};
  let summary;
  if(kind==='priority') {
    const raw=$('task-edit-priority').value.trim(),priority=Number(raw);
    if(!raw||!Number.isInteger(priority)||priority<0||priority>100){message.textContent='우선순위는 0~100 정수로 입력하세요.';return;}
    payload.priority=priority;summary=`우선순위를 ${priority}(으)로 변경할까요?`;
  } else {
    const step=context.steps.find(s=>String(s.taskDetailId)===$('task-edit-step').value),dest=$('task-edit-target').value.trim();
    if(!step||!dest){message.textContent='변경할 단계와 새 목적지를 입력하세요.';return;}
    payload.taskDetailId=step.taskDetailId;payload.destText=dest;summary=`${step.index}단계 목적지를 ${step.destText||'—'} → ${dest}(으)로 변경할까요?`;
  }
  if(!confirm(summary))return;
  taskEditSending=true;updateTaskEditControls();message.className='';message.textContent='최신 상태를 확인하고 수정하는 중…';
  let accepted=false;
  try {
    const result=await api('/api/task-edit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    accepted=true;message.textContent=result.message;
  } catch(error) {
    taskEditBlocked=!(error.submitted===false&&error.retryable===true);
    if(!taskEditBlocked)context.requestId=taskEditRequestId();
    message.textContent=error.message;message.className='error';
  } finally {
    taskEditSending=false;updateTaskEditControls();
    if(accepted)closeTaskEdit();
    if(context.scope===activeTaskOverviewScope()) {
      if($('task-list-dialog').open)await loadTaskList();
      if(typeof pollTaskOverview==='function')pollTaskOverview();
      if(typeof pollTaskTargets==='function')pollTaskTargets();
    }
  }
}
$('task-edit-form').addEventListener('submit',saveTaskEdit);
$('task-edit-kind').onchange=updateTaskEditControls;
$('task-edit-step').onchange=()=>{$('task-edit-target').value='';if(typeof editTargetSearch!=='undefined')editTargetSearch.reset();};
$('close-task-edit').onclick=closeTaskEdit;$('cancel-task-edit').onclick=closeTaskEdit;
$('task-edit-dialog').addEventListener('cancel',event=>{if(taskEditSending)event.preventDefault();});
$('task-edit-dialog').addEventListener('close',()=>{++taskEditRequest;taskEditContext=null;taskEditReading=false;taskEditBlocked=false;if(typeof editTargetSearch!=='undefined')editTargetSearch.close();});
