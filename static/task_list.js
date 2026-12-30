let taskListPage=1,taskListMore=false,taskListBusy=false,taskListRequest=0,taskListScope='',taskListLoaded=false;
let taskListCancelId=null,taskListCancelButtons=[];
let taskListEditButtons=[];
function updateTaskListControls() {
  const busy=taskListBusy||taskListCancelId!==null;
  $('task-list-previous').disabled=busy||taskListPage<=1;
  $('task-list-next').disabled=busy||!taskListMore;
  $('refresh-task-list').disabled=busy;
  for(const {button,task} of taskListCancelButtons)button.disabled=busy||sample||task.canCancel!==true;
  for(const {button,task} of taskListEditButtons)button.disabled=busy||sample||task.canEdit!==true;
  $('task-list-page').textContent=`${taskListPage} 페이지`;
  if(typeof updateOverviewCancelControls==='function')updateOverviewCancelControls();
}
function renderTaskList(tasks) {
  const root=$('task-list-content');root.replaceChildren();taskListCancelButtons=[];taskListEditButtons=[];
  if(!tasks.length) {taskOverviewText('p','task-list-empty','태스크가 없습니다.',root);return;}
  const table=document.createElement('table');root.append(table);
  const head=document.createElement('thead');table.append(head);
  const headings=document.createElement('tr');head.append(headings);
  for(const text of ['상태','Pick → Drop','설정','로봇','픽업','등록','시작','완료',''])taskOverviewText('th','',text,headings);
  const body=document.createElement('tbody');table.append(body);
  for(const task of tasks) {
    const row=document.createElement('tr');body.append(row);
    const state=document.createElement('td');row.append(state);
    const colors=['red','blue','green','yellow'],color=colors.includes(task.indicator)?task.indicator:'gray';
    const dot=taskOverviewText('span',`task-state-dot ${color}`,'',state);
    dot.title=task.statusLabel||'상태 미확인';dot.setAttribute('role','img');dot.setAttribute('aria-label',dot.title);
    const time=value=>{
      if(value==null)return '—';const date=new Date(Number(value));if(!Number.isFinite(date.getTime()))return '—';
      const pad=n=>String(n).padStart(2,'0');
      return `${date.getFullYear()}.${pad(date.getMonth()+1)}.${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
    };
    for(const text of [`${task.pick||'—'} → ${task.drop||'—'}`,task.config||'—',task.robotId||'—',task.pickupLabel||'—',time(task.createTime),time(task.startTime),time(task.endTime)])taskOverviewText('td','',text,row);
    if(task.routeMessage){const route=row.children[1];taskOverviewText('div','task-route-message',task.routeMessage,route);if(task.routeTargets)route.title=task.routeTargets.join(' → ');}
    const actions=document.createElement('td');row.append(actions);
    const button=taskOverviewText('button','task-list-cancel','취소',actions);button.type='button';
    button.title=sample?'샘플에서는 취소할 수 없습니다.':task.cancelReason||'태스크 취소';
    button.disabled=sample||task.canCancel!==true;
    button.onclick=()=>cancelListedTask(task);taskListCancelButtons.push({button,task});
    const edit=taskOverviewText('button','task-list-edit','수정',actions);edit.type='button';
    edit.disabled=sample||task.canEdit!==true;edit.title=task.routeManaged?'P to G 자동 경유 태스크는 취소 후 새로 생성하세요.':edit.disabled?'진행 중·대기 중인 태스크만 수정할 수 있습니다.':'목적지·우선순위 수정';
    edit.onclick=()=>openTaskEdit(task);taskListEditButtons.push({button:edit,task});
  }
}
async function loadTaskList() {
  const request=++taskListRequest,scope=activeTaskOverviewScope(),page=taskListPage;
  taskListScope=scope;taskListBusy=true;updateTaskListControls();
  const message=$('task-list-message');message.className='';message.textContent='불러오는 중…';
  try {
    let packet;
    if(sample) {
      const now=Date.now();
      packet={tasks:page===1?[['blue','진행 중'],['yellow','대기 중'],['green','완료'],['red','취소'],['red','강제완료']].map(([indicator,statusLabel],i)=>({taskId:`DEMO-${i}`,indicator,statusLabel,pick:i?'t1':'a1',drop:'b1',config:'DEF',robotId:'DEMO-01',createTime:now-60000,startTime:i===1?null:now-30000,endTime:i>1?now:null,canCancel:false})):[],hasMore:false};
    } else if(typeof config!=='undefined'&&!config.host)packet={tasks:[],hasMore:false,disconnected:true};
    else packet=await api(`/api/task-list?page=${page}`);
    if(request!==taskListRequest||scope!==activeTaskOverviewScope()||!$('task-list-dialog').open)return;
    if(!Array.isArray(packet.tasks))throw Error('태스크 목록 응답이 올바르지 않습니다.');
    renderTaskList(packet.tasks);taskListMore=packet.hasMore===true;taskListLoaded=true;message.textContent=packet.disconnected?'서버 연결 없음':sample?'샘플 목록':'';
    $('task-list-content').classList.remove('task-list-stale');
  } catch(error) {
    if(request!==taskListRequest||scope!==activeTaskOverviewScope()||!$('task-list-dialog').open)return;
    message.className='error';message.textContent=error.httpStatus===404?'TMS 서버를 다시 실행해 주세요.':`태스크 목록을 불러오지 못했습니다: ${error.message}`;
    $('task-list-content').classList.add('task-list-stale');
    for(const {button} of taskListCancelButtons)button.disabled=true;
    for(const entry of taskListCancelButtons)entry.task.canCancel=false;
    for(const entry of taskListEditButtons)entry.task.canEdit=false;
    if(!taskListLoaded){$('task-list-content').replaceChildren();taskListMore=false;}
  } finally {if(request===taskListRequest){taskListBusy=false;updateTaskListControls();}}
}
async function cancelListedTask(task,options={}) {
  if(options.scope&&options.scope!==activeTaskOverviewScope())return;
  if(sample||taskListBusy||taskListCancelId!==null||task.canCancel!==true)return;
  if(!confirm(`${task.pick||'—'} → ${task.drop||'—'} 태스크를 취소할까요?`))return;
  const scope=activeTaskOverviewScope();taskListCancelId=task.taskId;updateTaskListControls();
  const message=$(options.overview?'task-overview-action':'task-list-message');message.hidden=false;message.className='';message.textContent='최신 상태를 확인하고 취소 요청을 보내는 중…';
  let outcome='',failed=false;
  try {
    const packet=await api('/api/task-cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({taskId:task.taskId})});
    outcome=packet.message||'취소 요청이 수락되었습니다.';
    task.canCancel=false;
  } catch(error) {outcome=error.message;failed=true;if(error.submitted!==false)task.canCancel=false;}
  finally {
    taskListCancelId=null;
    if(scope===activeTaskOverviewScope()) {
      if($('task-list-dialog').open)await loadTaskList();
      message.textContent=outcome;message.className=failed?'error':'';
    }
    updateTaskListControls();
    if(typeof pollTaskOverview==='function')pollTaskOverview();
  }
}
function resetTaskListPage() {
  taskListPage=1;taskListMore=false;taskListLoaded=false;taskListCancelButtons=[];taskListEditButtons=[];$('task-list-content').replaceChildren();
}
function resetTaskList() {
  if(taskListScope===activeTaskOverviewScope())return;
  ++taskListRequest;taskListBusy=false;resetTaskListPage();
  if($('task-list-dialog').open)loadTaskList();
}
$('open-task-list').onclick=()=>{resetTaskListPage();$('task-list-dialog').showModal();loadTaskList();};
$('close-task-list').onclick=()=>$('task-list-dialog').close();
$('task-list-dialog').addEventListener('close',()=>{++taskListRequest;taskListBusy=false;});
$('refresh-task-list').onclick=loadTaskList;
for(const [id,direction] of [['task-list-previous',-1],['task-list-next',1]])$(id).onclick=()=>{if(taskListBusy||taskListCancelId!==null)return;taskListPage+=direction;taskListLoaded=false;$('task-list-content').replaceChildren();loadTaskList();};
