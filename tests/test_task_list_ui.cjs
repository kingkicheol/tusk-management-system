const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
  constructor(){this.children=[];this.textContent='';this.value='EXECUTING';this.open=false;this.classes=new Set();this.classList={add:v=>this.classes.add(v),remove:v=>this.classes.delete(v)};}
  append(node){this.children.push(node);}replaceChildren(){this.children=[];}addEventListener(){}
  showModal(){this.open=true;}close(){this.open=false;}
  setAttribute(key,value){this[key]=value;}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const c=vm.createContext({$,Date,Number,Array,Error,JSON,encodeURIComponent,confirm:()=>true,sample:false,document:{createElement:()=>new Element()},activeTaskOverviewScope:()=>c.scope,scope:'A',taskOverviewText:(tag,cls,text,parent)=>{const node=new Element();node.className=cls;node.textContent=text;parent.append(node);return node;}});
vm.runInContext(fs.readFileSync('static/task_list.js','utf8'),c);
const run=code=>vm.runInContext(code,c),task={taskId:'HIDDEN-ID',pick:'<unsafe>',drop:'b1',config:'DEF',robotId:'R1',createTime:1000,indicator:'yellow',statusLabel:'대기 중',canCancel:true,canEdit:true};
async function main(){
  $('task-list-dialog').open=true;
  const urls=[];c.api=async url=>{urls.push(url);return {tasks:[task],hasMore:true};};
  await run('loadTaskList()');
  assert.equal(urls[0],'/api/task-list?page=1');
  assert.equal($('task-list-next').disabled,false);
  const row=$('task-list-content').children[0].children[1].children[0];
  assert.equal(row.children[0].children[0].className,'task-state-dot yellow');
  assert.equal(row.children[1].textContent,'<unsafe> → b1');
  assert.equal(row.children.length,9,'Status, seven task columns and cancel action; IDs must not be displayed');
  assert.equal(row.children[8].children[0].disabled,false);
  assert.equal(row.children[8].children[1].disabled,false);
  let edited;c.openTaskEdit=value=>{edited=value;};row.children[8].children[1].onclick();assert.equal(edited.taskId,task.taskId);
  c.task={...task,canCancel:false,cancelReason:'이미 픽업했습니다.'};
  run('renderTaskList([task])');
  assert.equal($('task-list-content').children[0].children[1].children[0].children[8].children[0].disabled,true);
  c.api=async()=>{throw new Error('offline');};await run('loadTaskList()');
  assert.equal($('task-list-content').classes.has('task-list-stale'),true);
  assert.match($('task-list-message').textContent,/offline/);
  let release;c.api=()=>new Promise(resolve=>release=resolve);
  const pending=run('loadTaskList()');c.scope='B';release({tasks:[],hasMore:false});await pending;
  assert.equal($('task-list-content').children.length,1,'Old-server replies cannot replace the list');
  c.sample=true;await run('loadTaskList()');assert.equal($('task-list-message').textContent,'샘플 목록');
  c.sample=false;c.task={...task,canCancel:true};run('taskListBusy=false');
  let sends=0,finish;
  c.api=async(url,options)=>{if(options){sends++;return new Promise(resolve=>finish=resolve);}return {tasks:[],hasMore:false};};
  c.confirm=()=>false;await run('cancelListedTask(task)');assert.equal(sends,0);
  c.confirm=()=>true;
  const cancelling=run('cancelListedTask(task)');await run('cancelListedTask(task)');assert.equal(sends,1,'Double clicks cannot submit twice');
  finish({message:'취소 요청 수락'});await cancelling;
  assert.equal($('task-list-message').textContent,'취소 요청 수락');
  $('task-list-dialog').open=false;c.task={...task,canCancel:true};
  c.api=async(url,options)=>{assert.equal(url,'/api/task-cancel');assert.equal(JSON.parse(options.body).taskId,'HIDDEN-ID');return {message:'카드에서 취소됨'};};
  await run("cancelListedTask(task,{overview:true,scope:'B'})");
  assert.equal($('task-overview-action').textContent,'카드에서 취소됨');
  assert.equal($('task-overview-action').hidden,false);
  c.task={...task,canCancel:true};c.api=async()=>{throw Error('취소 결과 확인 필요');};
  await run("cancelListedTask(task,{overview:true,scope:'B'})");
  assert.equal(c.task.canCancel,false,'Uncertain cancellation cannot be clicked again');
  assert.equal($('task-overview-action').className,'error');
  c.task={...task,canCancel:true};c.api=async()=>{throw Error('Must not send to old server');};
  await run("cancelListedTask(task,{overview:true,scope:'OLD'})");
  console.log('Task list: paging, safe text, hidden IDs, errors, server switches and sample preview passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
