// Isolated telemetry/render-state checks; no real robot commands or browser needed.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
  constructor(){this.attrs={};this.style={};this.children=[];this.classList={toggle:(k,v)=>this.attrs[k]=v};}
  setAttribute(k,v){this.attrs[k]=String(v);}
  addEventListener(){} remove(){} replaceChildren(){this.children=[];}
  insertBefore(node,before){const index=this.children.indexOf(before);this.children.splice(index<0?this.children.length:index,0,node);}
}
const elements=new Map(),get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const context=vm.createContext({console,Date,performance,Map,Set,Math,Number,String,Boolean,
  $:get,svg:(tag,attrs={},parent)=>{const e=new Element();e.tag=tag;for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(attrs.id)elements.set(attrs.id,e);if(parent)parent.children.push(e);return e;},
  document:{hidden:false,addEventListener(){}},requestAnimationFrame:()=>1,cancelAnimationFrame(){},setTimeout:()=>1,clearTimeout(){},
  sample:false,config:{host:'test'},currentMap:'M',data:{mapId:'5'},
  points:[{dataCode:'500403',dataType:40,x:1,y:2,storageList:[{name:'a1'}]},{dataCode:'500405',dataType:40,x:3,y:4,storageList:[{name:'b1'}]}],stationNames:p=>p.storageList.map(s=>s.name),
});
const code=fs.readFileSync('static/robots.js','utf8').replace(/^pollRobots\(\);$/gm,'').replace(/^pollRobotTargets\(\);$/gm,'');
vm.runInContext(code,context);
vm.runInContext(`
robotStamp=Date.now();targetStamp=Date.now();targetTasks={T1:{pick:'a1',drop:'b1',robotId:'R1'}};
var m=robotNode({id:'R1'});m.info={id:'R1',taskId:'T1',load:false};robotModels.set('R1',m);
`,context);
const run=code=>vm.runInContext(code,context);
run('updateRobotCargo(m,false)');assert.equal(run('m.root.attrs["robot-loaded"]'),false);
run('updateRobotCargo(m,true)');assert.equal(run('m.root.attrs["robot-loaded"]'),true,'Pickup shows carton on robot');
run('updateRobotCargo(m,undefined)');assert.equal(run('m.root.attrs["robot-loaded"]'),true,'Missing load must not drop the carton');
assert.equal(run('m.root.attrs["cargo-unconfirmed"]'),true);
run('updateRobotCargo(m,false)');assert.equal(run('m.root.attrs["robot-loaded"]'),false,'Drop removes carton from robot');
assert.equal(run('robotTarget(m).dataCode'),'500403');
run('m.info.load=true');assert.equal(run('robotTarget(m).dataCode'),'500405');
run('m.info.load=false');assert.equal(run('robotTarget(m).dataCode'),'500405','Unloading must not send the line back to pick');
run('selectRobot("R1")');assert.equal(run('m.root.attrs["robot-selected"]'),true);
run('selectRobot(null)');assert.equal(run('m.root.attrs["robot-selected"]'),false);
run('m.info.agvStat=0;updateRobotIndicators(m)');
assert.equal(run('m.root.attrs["robot-working"]'),true);
assert.equal(run('m.root.attrs["robot-fault"]'),false);
assert.equal(run('m.body.children[0].attrs.class'),'robot-selection-frame','Selection must rotate with the body, below the status corners');
assert.equal(run('m.body.children[0].attrs.x'),'-0.85');
assert.equal(run('m.body.children[0].attrs.width'),'1.7');
assert.equal(run('m.body.children[1].attrs.class'),'robot-brackets','Working/error corners must be drawn above selection');
run('selectRobot("R1");m.info.agvStat=131;updateRobotIndicators(m)');
assert.equal(run('m.root.attrs["robot-selected"]'),true,'Blue selection must remain visible during an alarm');
assert.equal(run('m.root.attrs["robot-fault"]'),true);
run('m.info.agvStat=16;updateRobotIndicators(m)');
assert.equal(run('m.root.attrs["robot-fault"]'),false,'Ordinary obstacle-stop state must not be treated as the alarm code range');
run('m.info.taskId=null;m.info.agvStat=129;updateRobotIndicators(m)');
assert.equal(run('m.root.attrs["robot-working"]'),false);
assert.equal(run('m.root.attrs["robot-fault"]'),true,'Emergency stop must show red even without an assigned task');
run('m.info.agvStat=0;m.info.taskId="T1";updateRobotIndicators(m)');
assert.equal(run('m.root.attrs["robot-fault"]'),false);
run('m.info.offline=true');assert.equal(run('robotTarget(m)'),null);
run('m.info.offline=false; robotStamp=Date.now()-5000');assert.equal(run('robotTarget(m)'),null);
run('robotStamp=Date.now();m.info.targetPoint="unknown"');assert.equal(run('robotTarget(m)'),null);
run('m.info.targetPoint="a1"');assert.equal(run('robotTarget(m).dataCode'),'500403');
run('m.info.taskId=null');assert.equal(run('robotTarget(m)'),null);
// Reproduce old cached HTML: the new target layer is absent from the document.
elements.set('robot-targets-layer',null);
run('resetRobotLayer()');
assert.ok(elements.get('robot-targets-layer'),'Missing SVG layer must be created without crashing map startup');
assert.ok(get('world').children.includes(elements.get('robot-targets-layer')));
const recovered=elements.get('robot-targets-layer');
run('resetRobotLayer()');assert.equal(elements.get('robot-targets-layer'),recovered,'Do not create duplicate layers');
console.log('Robot UI: pick/drop transition, selection, stale/offline/unknown targets passed.');
