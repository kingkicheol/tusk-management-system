const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('static/app.js','utf8');
const elements=new Map();
function $(id){if(!elements.has(id))elements.set(id,{value:'',disabled:false,textContent:'',className:''});return elements.get(id);}
let submit;
$('task-form').addEventListener=(type,fn)=>{submit=fn;};
Object.entries({'task-pick':'a1','task-drop':'a2','task-config':'DEF','task-id':'UI-1','task-mode':'single'}).forEach(([id,value])=>$(id).value=value);
const c=vm.createContext({$,document:{querySelectorAll:()=>[...elements.values()]},sample:false,currentMap:'M',busy:false,taskSending:false,taskFinished:false,taskBlocked:false,status(){},closeTaskPanel(){assert.equal(c.taskSending,false);$('task-panel').hidden=true;}});
vm.runInContext('function updateTaskControls(){$("send-task").disabled=taskSending||taskFinished||taskBlocked;}',c);
vm.runInContext(source.slice(source.indexOf('async function api('),source.indexOf('async function run(')),c);
vm.runInContext(source.slice(source.indexOf("$('task-form').addEventListener('submit'"),source.indexOf('\nasync function initializeWorkspace()')),c);
const event={preventDefault(){}};
const reset=()=>{c.taskSending=c.taskFinished=c.taskBlocked=false;$('send-task').disabled=false;$('task-panel').hidden=false;};
const response=(ok,data)=>({ok,status:ok?200:400,json:async()=>data});
async function main(){
  let count=0;
  c.fetch=async()=>{count++;return response(false,{error:'Pick에 화물이 없습니다.',submitted:false,retryable:true});};
  await submit(event);
  assert.equal(c.taskBlocked,false);
  assert.equal($('send-task').disabled,false);
  assert.equal($('task-id').value,'UI-1');
  assert.equal($('task-result').textContent,'Pick에 화물이 없습니다.');
  assert.notEqual($('task-panel').hidden,true,'Rejected submissions keep the modal open');
  c.fetch=async()=>{count++;return response(true,{taskId:'UI-1',targets:['a1','a2']});};
  await submit(event);
  assert.equal(c.taskFinished,true);
  assert.equal($('send-task').disabled,true);
  assert.equal(count,2);
  assert.equal($('task-panel').hidden,true,'Successful submission closes the modal');

  reset();
  c.fetch=async()=>response(false,{error:'전송 결과 불명',submitted:true,retryable:false});
  await submit(event);
  assert.equal(c.taskBlocked,true);
  assert.equal($('task-panel').hidden,false,'Uncertain submissions keep the result visible');
  assert.match($('task-result').textContent,/Task ID: UI-1/);

  reset();
  let release;
  count=0;
  c.fetch=()=>{count++;return new Promise(resolve=>{release=resolve;});};
  const first=submit(event);
  await submit(event);
  assert.equal(count,1,'Repeated submit while checking or sending must not dispatch again');
  release(response(true,{taskId:'UI-1',targets:['a1','a2']}));
  await first;

  reset();
  c.fetch=async()=>{throw Error('Connection lost');};
  await submit(event);
  assert.equal(c.taskBlocked,true,'Network failure after POST is uncertain; never offer automatic retry');
  const template=fs.readFileSync('templates/index.html','utf8');
  assert.equal(template.includes('data-test-variant'),false);
  assert.equal(template.includes('p2g-test-buttons'),false);
  {
    reset();$('task-config').value='DEF-P2G-PICK';
    c.waypointPayload=()=>({deliveryMode:'p2g',waypoints:['500100'],containerTypeId:7});
    let sent;
    c.fetch=async(url,options)=>{sent={url,body:JSON.parse(options.body)};return response(true,{taskId:'UI-1',targets:['a1','500100','a2']});};
    await submit(event);
    assert.equal(sent.url,'/api/tasks/p2g');
    assert.equal(Object.hasOwn(sent.body,'testVariant'),false);
    assert.equal(sent.body.configId,'DEF-P2G-PICK');
    assert.deepEqual(sent.body.waypoints,['500100']);
    assert.equal(sent.body.containerTypeId,7);
    assert.equal($('task-panel').hidden,true);
  }
  {
    reset();delete c.waypointPayload;$('task-mode').value='clear';$('task-config').value='DEF';
    let sent;c.fetch=async(url,options)=>{sent={url,body:JSON.parse(options.body)};return response(true,{taskId:'UI-1',targets:['A','B'],warehouseRequest:true,message:'창고 비우기 요청 접수'});};
    await submit(event);
    assert.equal(sent.url,'/api/tasks');assert.equal(sent.body.mode,'clear');
    assert.match($('task-result').textContent,/요청 이름: UI-1/);assert.equal($('task-panel').hidden,true);
    assert.ok(template.includes('<option value="clear">Clear the warehouse</option>'));
  }
  console.log('Delivery UI: clear rejection reasons, editable preflight failures, uncertain-result block and double-click protection passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
