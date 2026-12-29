const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
 constructor(){this.children=[];this.value='';this.textContent='';this.disabled=false;this.open=false;this.events={};}
 addEventListener(name,fn){this.events[name]=fn;}append(node){this.children.push(node);}replaceChildren(){this.children=[];}
 showModal(){this.open=true;}close(){this.open=false;this.events.close?.();}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
let serial=0,refreshes=0;
const c=vm.createContext({$,String,Number,Array,JSON,Error,encodeURIComponent,sample:false,taskListBusy:false,taskListCancelId:null,scope:'A',activeTaskOverviewScope:()=>c.scope,document:{createElement:()=>new Element()},newTaskId:()=>`WEB-${++serial}`,confirm:()=>true,loadTaskList:async()=>{refreshes++;},pollTaskOverview(){}});
vm.runInContext(fs.readFileSync('static/task_edit.js','utf8'),c);
const run=code=>vm.runInContext(code,c),task={taskId:'T1',pick:'a1',drop:'b1',canEdit:true};
c.task=task;
const snapshot={taskId:'T1',revision:'REV1',priority:10,steps:[{taskDetailId:102,index:2,actions:['drop'],destText:'b1',status:'EXECUTING'}]};
const event={preventDefault(){}};
async function main(){
 $('task-list-dialog').open=true;c.api=async()=>snapshot;
 await run('openTaskEdit(task)');
 assert.equal($('task-edit-dialog').open,true);assert.equal($('task-edit-step').value,'102');assert.equal($('save-task-edit').disabled,false);
 $('task-edit-target').value='b2';c.confirm=()=>false;
 let sends=0,release;c.api=(url,options)=>{sends++;assert.equal(url,'/api/task-edit');const p=JSON.parse(options.body);assert.equal(p.taskId,'T1');assert.equal(p.taskDetailId,102);assert.equal(p.destText,'b2');assert.equal(p.revision,'REV1');return new Promise(resolve=>release=resolve);};
 await c.saveTaskEdit(event);assert.equal(sends,0);
 c.confirm=()=>true;const first=c.saveTaskEdit(event);await c.saveTaskEdit(event);assert.equal(sends,1);assert.equal($('close-task-edit').disabled,true);
 release({message:'accepted'});await first;assert.equal($('task-edit-dialog').open,false);assert.equal(refreshes,1);
 c.api=async()=>snapshot;await run('openTaskEdit(task)');$('task-edit-kind').value='priority';$('task-edit-priority').value='0';
 c.api=async(url,options)=>{assert.equal(JSON.parse(options.body).priority,0);throw Object.assign(Error('result uncertain'),{submitted:true,retryable:false});};
 await c.saveTaskEdit(event);assert.equal($('save-task-edit').disabled,true);assert.equal($('task-edit-dialog').open,true);assert.match($('task-edit-result').textContent,/uncertain/);
 run('closeTaskEdit()');c.api=async()=>snapshot;await run('openTaskEdit(task)');$('task-edit-target').value='b3';
 c.api=async()=>{throw Object.assign(Error('state changed'),{submitted:false,retryable:true});};await c.saveTaskEdit(event);assert.equal($('save-task-edit').disabled,false);assert.equal($('task-edit-dialog').open,true);
 c.scope='B';await c.saveTaskEdit(event);assert.equal($('save-task-edit').disabled,true);assert.match($('task-edit-result').textContent,/서버/);
 run('closeTaskEdit()');c.api=async()=>{throw Error('login required');};await run('openTaskEdit(task)');assert.equal($('save-task-edit').disabled,true);assert.match($('task-edit-result').textContent,/login required/);
 run('closeTaskEdit()');let finish;c.api=()=>new Promise(resolve=>finish=resolve);const pending=run('openTaskEdit(task)');run('closeTaskEdit()');finish(snapshot);await pending;assert.equal($('task-edit-dialog').open,false);assert.equal(run('taskEditContext'),null);
 console.log('Task editing UI: current steps, exact IDs, priority zero, confirmation, duplicate sends, uncertainty, stale servers and late replies passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
