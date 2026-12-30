// Read-only server task overview. Task creation remains in app.js.
let taskOverviewScope='',taskOverviewTimer=0,taskOverviewPolling=false,taskOverviewReady=false;
let overviewRunningTasks=[],overviewRunningId=null;
let overviewContentKeys={};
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
}
function renderTaskOverview(packet) {
  if(!$('task-overview'))return;
  const errors=packet.errors||{},updated=packet.updatedAt||{};
  const entries={completed:packet.completed?[packet.completed]:[],running:Array.isArray(packet.running)?packet.running:[],next:packet.next?[packet.next]:[]};
  const empty={completed:'완료된 태스크가 없습니다.',running:'진행 중인 태스크가 없습니다.',next:'대기 중인 태스크가 없습니다.'};
  for(const section of ['completed','running','next']) {
    const root=$(`overview-${section}`);
    $(`overview-${section}-section`).classList.toggle('overview-stale',Boolean(errors[section]));
    root.title=errors[section]||'';
    const emptyText=!sample&&typeof config!=='undefined'&&!config.host?'서버 연결 없음':errors[section]&&!updated[section]?'조회하지 못했습니다.':empty[section];
    const contentKey=JSON.stringify([entries[section],entries[section].length?'':emptyText]);
    if(overviewContentKeys[section]!==contentKey) {
      root.replaceChildren();overviewContentKeys[section]=contentKey;
      if(entries[section].length)for(const task of entries[section])taskOverviewCard(task,section,root);
      else taskOverviewText('p','task-overview-empty',emptyText,root);
    }
  }
  $('overview-running-count').textContent=String(entries.running.length);
  overviewRunningTasks=entries.running;updateOverviewCarousel();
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
      for(const section of ['completed','running','next'])$(`overview-${section}`).replaceChildren();
    }
    if(sample) {
      const now=Date.now(),task=(id,pick,drop,extra={})=>({taskId:id,pick,drop,config:'DEF',robotId:'',createTime:now-60000,...extra});
      renderTaskOverview({completed:task('DEMO-COMPLETED','t1','a1',{endTime:now-30000}),
        running:[task('DEMO-RUNNING','a1','b1',{robotId:'DEMO-01',startTime:now-15000})],
        next:task('DEMO-NEXT','a4','b4',{priority:10}),errors:{},updatedAt:{}});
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
  } finally {
    taskOverviewPolling=false;taskOverviewTimer=setTimeout(pollTaskOverview,3000);
  }
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollTaskOverview();});
$('overview-previous').onclick=()=>moveOverviewCarousel(-1);
$('overview-following').onclick=()=>moveOverviewCarousel(1);
