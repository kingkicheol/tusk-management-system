const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element{
  constructor(){this.disabled=false;this.hidden=false;this.textContent='';this.open=false;}
  addEventListener(){}showModal(){this.open=true;}close(){this.open=false;}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const point={dataCode:'500225',dataType:1},robot={id:'R1',offline:false,mapId:'5',operatingMode:'AUTOMATIC',driving:false,taskId:null,paused:false,fieldViolation:false,agvStat:0};
const c=vm.createContext({$,Date,String,Boolean,JSON,Map,points:[point],sample:false,config:{},data:{id:5},currentMap:'M',selectedRobotId:'R1',robotModels:new Map([['R1',{info:robot}]]),robotError:'',robotStamp:Date.now(),busy:false,taskSending:false,stockSending:false,stockContext:{point},activeRobotScope:()=>c.scope,scope:'A',newTaskId:()=> 'WEB-1',pointName:()=> 'a1',closeStockMenu:()=>{c.stockContext=null;},document:{hidden:false,addEventListener(){}},setInterval(){}});
vm.runInContext(fs.readFileSync('static/robot_move.js','utf8'),c);
const run=code=>vm.runInContext(code,c);
async function main(){
  run('updateMoveMenu()');assert.equal($('point-move').disabled,false);
  c.selectedRobotId=null;run('updateMoveMenu()');assert.equal($('point-move').disabled,true);
  c.selectedRobotId='R1';run('openMoveDialog()');assert.equal($('robot-move-dialog').open,true);assert.equal($('move-point-name').textContent,'500225');
  let calls=0,release;
  c.api=(url,options)=>{calls++;assert.equal(url,'/api/robot-move');assert.deepEqual(JSON.parse(options.body),{sample:false,mapName:'M',dataCode:'500225',robotId:'R1',requestId:'MOVE-1'});return new Promise(resolve=>release=resolve);};
  const pending=run('sendRobotMove()');await run('sendRobotMove()');assert.equal(calls,1);
  assert.equal($('close-robot-move').disabled,true);
  release({message:'수락됨'});await pending;assert.equal($('send-robot-move').disabled,true);assert.equal($('robot-move-result').textContent,'수락됨');
  run('resetMoveContext()');assert.equal($('robot-move-dialog').open,false);
  c.stockContext={point};run('openMoveDialog()');
  c.api=async()=>{throw Object.assign(new Error('최신 조회 실패'),{submitted:false,retryable:true});};
  await run('sendRobotMove()');assert.equal($('send-robot-move').disabled,false);
  c.api=async()=>{throw Object.assign(new Error('결과 미확인'),{submitted:true,retryable:false});};
  await run('sendRobotMove()');assert.equal($('send-robot-move').disabled,true);
  assert.match($('robot-move-result').textContent,/MOVE-1/);
  run('resetMoveContext()');c.stockContext={point};run('openMoveDialog()');c.scope='B';run('updateMoveDialog()');assert.equal($('send-robot-move').disabled,true);
  c.scope='A';c.sample=true;c.stockContext={point};run('updateMoveMenu()');assert.equal($('point-move').disabled,true);
  c.sample=false;c.robotStamp=0;assert.match(run('moveUnavailable("R1",points[0])'),/최신 상태/);
  console.log('Robot move UI: robot selection, confirmation, exact point ID, single send, retry rules, scope and stale/sample checks passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
