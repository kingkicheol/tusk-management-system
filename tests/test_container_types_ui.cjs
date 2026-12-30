const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Option {constructor(text,value){this.textContent=text;this.value=String(value);}}
class Element {
  constructor(){this.value='';this.options=[];this.hidden=false;this.disabled=false;this.textContent='';this.listeners={};}
  replaceChildren(...options){this.options=options;this.value=options[0]?.value??'';}
  append(option){this.options.push(option);}
  addEventListener(type,fn){this.listeners[type]=fn;}
  querySelectorAll(){return [];}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
$('delivery-mode').value='default';$('task-pick').value='a1';$('task-drop').value='a2';
const c=vm.createContext({$,Option,taskConfigs:[{name:'DEF'},{name:'DEF-P2G-PICK'},{name:'pick'}],config:{host:'server',port:7777,scheme:'http'},currentMap:'M',sample:false,busy:false,taskSending:false,taskFinished:false,taskBlocked:false,
  points:[{dataType:40,dataCode:'500100',storageList:[{name:'via1'}]},{dataType:1,dataCode:'500015'},{dataType:50,dataCode:'500019'}],stationNames:p=>(p.storageList||[]).map(s=>s.name),
  targetSearches:new Map(['pick','drop'].map(s=>[s,{input:new Element()}])),
  updateTaskControls(){$('send-task').disabled=false;vm.runInContext('updateWaypointControls()',c);}});
vm.runInContext(fs.readFileSync('static/waypoints.js','utf8'),c);
const run=code=>vm.runInContext(code,c);
const types=[{containerTypeId:7,name:'Pallet'},{containerTypeId:0,name:'Shelf <tag>'}];
async function main(){
  assert.equal($('p2g-container-field').hidden,true);
  assert.equal(run("chooseWaypointPoint({dataType:1,dataCode:'500015'})"),false,'Default point interactions are unchanged');
  assert.equal(Object.hasOwn(run('waypointPayload()'),'containerTypeId'),false);
  $('delivery-mode').value='p2g';
  assert.deepEqual(JSON.parse(JSON.stringify(run('waypointChoices()'))),[{value:'via1',group:'Workbench'}]);
  $('task-panel').hidden=false;
  run("waypointRows=[{key:1,select:{value:'via1'},step:{},caption:{},remove:{},picker:{sync(){},reset(){}}}];activeWaypoint=1");
  assert.equal(run("chooseWaypointPoint({dataType:1,dataCode:'500015'})"),true);
  assert.equal(run("chooseWaypointPoint({dataType:50,dataCode:'500019'})"),true);
  assert.equal(run('waypointRows[0].select.value'),'via1');
  assert.equal(run('activeWaypoint'),1);
  run("waypointRows[0].select.value='';activeWaypoint=1");
  assert.equal(run("chooseWaypointPoint({dataType:1,dataCode:'500015'})"),true);
  assert.equal(run('waypointRows[0].select.value'),'');
  assert.equal(run("assignWaypoint(['via1'])"),true);
  assert.equal(run('waypointRows[0].select.value'),'via1');
  $('task-panel').hidden=true;
  assert.equal(run("chooseWaypointPoint({dataType:1,dataCode:'500015'})"),false);
  $('task-panel').hidden=false;
  run('selectP2GPickConfig()');
  assert.equal($('task-config').value,'DEF-P2G-PICK');
  run("waypointRows=[{select:{value:'via1'},step:{},caption:{},remove:{},picker:{sync(){}}}]");
  let resolve;
  c.api=url=>{assert.equal(url,'/api/container-types');return new Promise(r=>{resolve=r;});};
  $('task-mode').value='clear';
  const loading=run('loadP2GContainerTypes()');
  assert.equal($('task-mode').value,'single');assert.equal($('task-mode').disabled,true);
  assert.equal($('task-container-type').disabled,true);
  assert.equal($('send-task').disabled,true);
  resolve(types);await loading;
  assert.equal($('p2g-container-field').hidden,false);
  assert.equal($('task-container-type').options[1].textContent,'Pallet (7)');
  assert.equal($('task-container-type').options[2].textContent,'Shelf <tag> (0)');
  assert.equal($('task-container-type').value,'','Never silently select a type');
  assert.equal($('send-task').disabled,true);
  $('task-container-type').value='0';$('task-container-type').listeners.change();
  assert.equal($('send-task').disabled,false);
  assert.equal($('task-config').disabled,true,'P2G uses the dedicated Pick configuration');
  assert.equal(run('waypointPayload().containerTypeId'),0);
  run('resetP2GContainerSelection();updateWaypointControls()');
  assert.equal($('send-task').disabled,true);
  c.api=async()=>{throw Error('offline');};
  await run('loadP2GContainerTypes()');
  assert.match($('container-type-result').textContent,/offline/);
  assert.equal($('retry-container-types').hidden,false);
  assert.equal($('send-task').disabled,true);
  c.api=async()=>[];await run('loadP2GContainerTypes()');
  assert.match($('container-type-result').textContent,/등록된 컨테이너 타입/);
  c.api=async()=>types;await $('retry-container-types').onclick();
  assert.equal($('container-type-result').hidden,true);
  c.api=()=>new Promise(r=>{resolve=r;});
  const stale=run('loadP2GContainerTypes()');
  c.config={host:'other',port:7777,scheme:'http'};
  run('invalidateP2GContainerTypes();updateWaypointControls()');
  resolve(types);await stale;
  assert.equal($('task-container-type').options.length,1,'Ignore old server response');
  assert.equal($('send-task').disabled,true);
  const late=run('loadP2GContainerTypes()');
  $('delivery-mode').value='default';run('invalidateP2GContainerTypes();updateWaypointControls()');
  resolve(types);await late;
  assert.equal($('p2g-container-field').hidden,true);
  assert.equal($('task-container-type').required,false);
  assert.equal(Object.hasOwn(run('waypointPayload()'),'containerTypeId'),false);
  c.sample=true;$('delivery-mode').value='p2g';c.api=()=>{throw Error('Sample must not query live server');};
  await run('loadP2GContainerTypes()');
  assert.equal($('send-task').disabled,true);
  console.log('P2G container types: loading, explicit selection, ID zero, errors/retry, stale server response and default/sample guards passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
