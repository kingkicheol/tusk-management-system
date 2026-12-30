// Shared overview; cancellation uses the same guarded flow as the task list.
let taskOverviewScope='',taskOverviewTimer=0,taskOverviewPolling=false,taskOverviewReady=false;
let overviewRunningTasks=[],overviewRunningId=null;
let overviewContentKeys={};
let overviewQueuedTasks=[],overviewQueuedId=null,overviewQueueIndex=0;
let overviewCancelButtons={running:[],next:[]},overviewErrors={},overviewReceived=0;
let overviewWheelDelta=0,overviewWheelAt=0,overviewTouchY=null;
function updateOverviewCancelControls() {
  const busy=typeof taskListCancelId!=='undefined'&&taskListCancelId!==null
    ||typeof taskListBusy!=='undefined'&&taskListBusy||typeof taskSending!=='undefined'&&taskSending;
  for(const section of ['running','next'])for(const entry of overviewCancelButtons[section]) {
    entry.button.disabled=Boolean(busy||sample||entry.task.canCancel!==true||overviewErrors[section]
      ||Date.now()-overviewReceived>12000||entry.scope!==activeTaskOverviewScope()
      ||section==='next'&&entry.task.taskId!==overviewQueuedId);
  }
}
function updateOverviewQueue() {
  let index=overviewQueueIndex===0?0:overviewQueuedTasks.findIndex(task=>task.taskId===overviewQueuedId);
  if(index<0)index=Math.min(overviewQueueIndex,Math.max(0,overviewQueuedTasks.length-1));
  overviewQueueIndex=index;overviewQueuedId=overviewQueuedTasks[index]?.taskId??null;
  const root=$('overview-next'),cards=root.children;
  for(let i=0;i<overviewQueuedTasks.length;i++) {
    const card=cards[i];if(!card)continue;
    const depth=i-index;
    card.hidden=depth< -1||depth>6;
    card.classList.toggle('queue-current',depth===0);
    card.setAttribute('aria-hidden',String(depth!==0));
    card.style.transform=depth<0?'translateY(-30px) scale(.97)':`translateY(${depth*7}px) scale(${1-depth*.025})`;
    card.style.opacity=depth<0?'0':String(Math.max(.25,1-depth*.12));
    card.style.zIndex=String(depth<0?9:8-depth);
  }
  const active=overviewQueuedTasks.length?cards[index]:null;
  root.style.height=active?`${Math.max(86,active.offsetHeight||active.getBoundingClientRect?.().height||100)+Math.min(6,overviewQueuedTasks.length-index-1)*7}px`:'';
  $('overview-queue-navigation').hidden=overviewQueuedTasks.length<2;
  $('overview-queue-position').textContent=overviewQueuedTasks.length?`${index+1} / ${overviewQueuedTasks.length}`:'';
  $('overview-queue-previous').disabled=index===0;
  $('overview-queue-following').disabled=index>=overviewQueuedTasks.length-1;
  $('overview-queued-count').textContent=String(overviewQueuedTasks.length);
  updateOverviewCancelControls();
}
function moveOverviewQueue(direction) {
  const next=Math.max(0,Math.min(overviewQueuedTasks.length-1,overviewQueueIndex+direction));
  if(next===overviewQueueIndex)return false;
  overviewQueuedId=overviewQueuedTasks[next]?.taskId??null;overviewQueueIndex=next;
  updateOverviewQueue();return true;
}
function updateOverviewCarousel() {
  let index=overviewRunningTasks.findIndex(task=>task.taskId===overviewRunningId);
  if(index<0)index=0;
  overviewRunningId=overviewRunningTasks[index]?.taskId??null;
  const cards=$('overview-running').children;
  for(let i=0;i<cards.length;i++)cards[i].hidden=overviewRunningTasks.length>0&&i!==index;
  $('overview-navigation').hidden=overviewRunningTasks.length<2;
  $('overview-position').textContent=overviewRunningTasks.length?`${index+1} / ${overviewRunningTasks.length}`:'';
  $('overview-previous').disabled=index===0;
  $('overview-following').disabled=index>=overviewRunningTasks.length-1;
}
function moveOverviewCarousel(direction) {
  const index=overviewRunningTasks.findIndex(task=>task.taskId===overviewRunningId);
  const next=Math.max(0,Math.min(overviewRunningTasks.length-1,index+direction));
  overviewRunningId=overviewRunningTasks[next]?.taskId??null;updateOverviewCarousel();
}
function activeTaskOverviewScope() {return sample?'sample':JSON.stringify([config.host,config.port,config.scheme]);}
function taskOverviewText(tag,className,text,parent) {
  const el=document.createElement(tag);el.className=className;el.textContent=String(text);parent.append(el);return el;
}
function taskOverviewCard(task,section,parent) {
  const card=document.createElement('article');card.className=`task-summary-card ${section}`;parent.append(card);
  const route=taskOverviewText('div','task-summary-route','',card);
  const pick=taskOverviewText('span','',task.pick||'—',route);pick.title=task.pick||'';
  taskOverviewText('span','task-summary-arrow','→',route);
  const drop=taskOverviewText('span','',task.drop||'—',route);drop.title=task.drop||'';
  taskOverviewText('div','task-summary-meta',[task.config,task.robotId?`로봇 ${task.robotId}`:''].filter(Boolean).join(' · '),card);
  if(task.routeMessage)taskOverviewText('div','task-route-message',task.routeMessage,card);
  const stamp=section==='completed'?task.endTime:section==='running'?task.startTime:task.createTime;
  const labels={completed:'완료',running:'시작',next:'등록'};
  const detail=[];
  if(stamp!=null&&Number.isFinite(Number(stamp))) {
    const date=new Date(Number(stamp));
    if(Number.isFinite(date.getTime()))detail.push(`${labels[section]} ${date.toLocaleTimeString('ko-KR',{hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})}`);
  }
  if(section==='next'&&task.priority!=null)detail.push(`우선순위 ${task.priority}`);
  if(detail.length)taskOverviewText('div','task-summary-time',detail.join(' · '),card);
  if(section==='running'||section==='next') {
    const scope=activeTaskOverviewScope();
    const button=taskOverviewText('button','task-summary-cancel','×',card);button.type='button';
    button.setAttribute('aria-label',`${task.pick||'—'} → ${task.drop||'—'} 태스크 취소`);
    button.title=sample?'샘플에서는 취소할 수 없습니다.':task.cancelReason||'태스크 취소';
    button.disabled=true;
    button.onclick=event=>{
      event?.stopPropagation();updateOverviewCancelControls();
      if(!button.disabled&&scope===activeTaskOverviewScope()&&typeof cancelListedTask==='function')return cancelListedTask(task,{overview:true,scope});
    };
    overviewCancelButtons[section].push({button,task,scope});
  }
}
function renderTaskOverview(packet) {
  if(!$('task-overview'))return;
  const errors=packet.errors||{},updated=packet.updatedAt||{};
  overviewErrors=errors;overviewReceived=Date.now();
  const entries={completed:packet.completed?[packet.completed]:[],running:Array.isArray(packet.running)?packet.running:[],next:Array.isArray(packet.queued)?packet.queued:packet.next?[packet.next]:[]};
  const empty={completed:'완료된 태스크가 없습니다.',running:'진행 중인 태스크가 없습니다.',next:'대기 중인 태스크가 없습니다.'};
  for(const section of ['completed','running','next']) {
    const root=$(`overview-${section}`);
    $(`overview-${section}-section`).classList.toggle('overview-stale',Boolean(errors[section]));
    root.title=errors[section]||'';
    const emptyText=!sample&&typeof config!=='undefined'&&!config.host?'서버 연결 없음':errors[section]&&!updated[section]?'조회하지 못했습니다.':empty[section];
    const contentKey=JSON.stringify([entries[section],entries[section].length?'':emptyText]);
    if(overviewContentKeys[section]!==contentKey) {
      root.replaceChildren();overviewContentKeys[section]=contentKey;
      if(section!=='completed')overviewCancelButtons[section]=[];
      if(entries[section].length)for(const task of entries[section])taskOverviewCard(task,section,root);
      else taskOverviewText('p','task-overview-empty',emptyText,root);
    }
  }
  $('overview-running-count').textContent=String(entries.running.length);
  overviewRunningTasks=entries.running;updateOverviewCarousel();
  overviewQueuedTasks=entries.next;updateOverviewQueue();
  const message=$('task-overview-state');message.hidden=!Object.keys(errors).length;
  message.textContent=message.hidden?'':'태스크 조회 지연 · 재시도 중';
  message.title=Object.values(errors).join('\n');
  $('task-overview-mode').textContent=sample?'샘플':'';
}
function resetTaskOverview() {
  if(!$('task-overview'))return;
  if(taskOverviewReady&&taskOverviewScope===activeTaskOverviewScope()) {pollTaskOverview();return;}
  taskOverviewReady=true;
  taskOverviewScope=activeTaskOverviewScope();
  if(typeof resetTaskList==='function')resetTaskList();
  overviewRunningTasks=[];overviewRunningId=null;overviewContentKeys={};$('overview-navigation').hidden=true;
  overviewQueuedTasks=[];overviewQueuedId=null;overviewQueueIndex=0;overviewCancelButtons={running:[],next:[]};overviewReceived=0;overviewErrors={};
  overviewWheelDelta=0;overviewWheelAt=0;overviewTouchY=null;
  $('overview-queue-navigation').hidden=true;$('overview-queued-count').textContent='0';$('overview-next').style.height='';
  $('task-overview-action').hidden=true;
  $('task-overview-state').hidden=true;
  $('task-overview-mode').textContent=sample?'샘플':'';
  $('overview-running-count').textContent='0';
  for(const section of ['completed','running','next']) {
    const root=$(`overview-${section}`);root.replaceChildren();
    $(`overview-${section}-section`).classList.remove('overview-stale');
    taskOverviewText('p','task-overview-empty','불러오는 중…',root);
  }
  clearTimeout(taskOverviewTimer);pollTaskOverview();
}
async function pollTaskOverview() {
  if(!taskOverviewReady||taskOverviewPolling)return;
  taskOverviewPolling=true;clearTimeout(taskOverviewTimer);
  const scope=activeTaskOverviewScope();
  try {
    if(document.hidden||!$('task-overview'))return;
    if(scope!==taskOverviewScope) {
      taskOverviewScope=scope;
      overviewContentKeys={};
      overviewRunningTasks=[];overviewRunningId=null;overviewQueuedTasks=[];overviewQueuedId=null;overviewQueueIndex=0;
      overviewCancelButtons={running:[],next:[]};overviewReceived=0;$('task-overview-action').hidden=true;
      for(const section of ['completed','running','next'])$(`overview-${section}`).replaceChildren();
    }
    if(sample) {
      const now=Date.now(),task=(id,pick,drop,extra={})=>({taskId:id,pick,drop,config:'DEF',robotId:'',createTime:now-60000,...extra});
      renderTaskOverview({completed:task('DEMO-COMPLETED','t1','a1',{endTime:now-30000}),
        running:[task('DEMO-RUNNING','a1','b1',{robotId:'DEMO-01',startTime:now-15000})],
        queued:Array.from({length:5},(_,i)=>task(`DEMO-NEXT-${i+1}`,`a${i+4}`,`b${i+1}`,{priority:10-i})),errors:{},updatedAt:{}});
    } else if(config.host) {
      const packet=await api('/api/task-overview');
      if(scope===activeTaskOverviewScope())renderTaskOverview(packet);
    } else {
      renderTaskOverview({completed:null,running:[],next:null,errors:{},updatedAt:{}});
    }
  } catch(error) {
    if(scope!==activeTaskOverviewScope())return;
    const message=$('task-overview-state');message.hidden=false;
    message.textContent=error.httpStatus===404?'TMS 서버를 다시 실행해 주세요.':'태스크 조회 실패 · 재시도 중';message.title=error.message;
    for(const section of ['completed','running','next']) {
      $(`overview-${section}-section`).classList.add('overview-stale');
      const root=$(`overview-${section}`);
      if(!root.querySelector('.task-summary-card')) {
        delete overviewContentKeys[section];
        root.replaceChildren();taskOverviewText('p','task-overview-empty','조회하지 못했습니다.',root);
      }
    }
    overviewErrors={running:true,next:true};updateOverviewCancelControls();
  } finally {
    taskOverviewPolling=false;taskOverviewTimer=setTimeout(pollTaskOverview,3000);
  }
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollTaskOverview();});
$('overview-previous').onclick=()=>moveOverviewCarousel(-1);
$('overview-following').onclick=()=>moveOverviewCarousel(1);
$('overview-queue-previous').onclick=()=>moveOverviewQueue(-1);
$('overview-queue-following').onclick=()=>moveOverviewQueue(1);
$('overview-next').addEventListener('wheel',event=>{
  if(overviewQueuedTasks.length<2||event.ctrlKey||Math.abs(event.deltaY)<=Math.abs(event.deltaX||0))return;
  const direction=Math.sign(event.deltaY);
  if(!direction||direction<0&&overviewQueueIndex===0||direction>0&&overviewQueueIndex===overviewQueuedTasks.length-1)return;
  event.preventDefault();event.stopPropagation();
  if(Date.now()-overviewWheelAt<280)return;
  if(Math.sign(overviewWheelDelta)!==direction)overviewWheelDelta=0;
  overviewWheelDelta+=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?100:1);
  if(Math.abs(overviewWheelDelta)<28)return;
  overviewWheelDelta=0;overviewWheelAt=Date.now();moveOverviewQueue(direction);
},{passive:false});
$('overview-next').addEventListener('keydown',event=>{
  const direction={ArrowDown:1,PageDown:1,ArrowUp:-1,PageUp:-1}[event.key];
  if(direction&&overviewQueuedTasks.length>1){event.preventDefault();event.stopPropagation();moveOverviewQueue(direction);}
});
$('overview-next').addEventListener('touchstart',event=>{overviewTouchY=event.touches.length===1?event.touches[0].clientY:null;},{passive:true});
$('overview-next').addEventListener('touchmove',event=>{
  if(overviewTouchY===null||event.touches.length!==1||overviewQueuedTasks.length<2)return;
  const delta=overviewTouchY-event.touches[0].clientY;
  if(Math.abs(delta)<32)return;
  if(moveOverviewQueue(Math.sign(delta))){event.preventDefault();event.stopPropagation();overviewTouchY=null;}
},{passive:false});
$('overview-next').addEventListener('touchend',()=>{overviewTouchY=null;});
if(typeof window!=='undefined')window.addEventListener('resize',updateOverviewQueue);
