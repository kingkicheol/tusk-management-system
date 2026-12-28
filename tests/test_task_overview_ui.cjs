const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
  constructor(){this.children=[];this.textContent='';this.title='';this.hidden=false;this.classes={};this.classList={toggle:(key,value)=>this.classes[key]=value,add:key=>this.classes[key]=true,remove:key=>delete this.classes[key]};}
  append(node){this.children.push(node);}
  replaceChildren(){this.children=[];}
  querySelector(selector){return selector==='.task-summary-card'?this.children.find(node=>node.className?.startsWith('task-summary-card'))||null:null;}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const c=vm.createContext({$,Date,Number,Array,Object,JSON,String,document:{hidden:false,createElement:()=>new Element(),addEventListener(){}},sample:false,config:{host:'A',port:7777,scheme:'http'},setTimeout:()=>1,clearTimeout(){}});
const source=fs.readFileSync('static/tasks.js','utf8').replace(/^pollTaskOverview\(\);$/m,'');
vm.runInContext(source,c);
const run=code=>vm.runInContext(code,c),task=id=>({taskId:id,pick:'a1',drop:'b1',config:'DEF',robotId:'R1',priority:10,createTime:Date.now(),startTime:Date.now(),endTime:Date.now()});
c.packet={completed:task('C'),running:[task('R1'),task('R2')],next:task('Q'),errors:{},updatedAt:{completed:1,running:1,next:1}};
run('renderTaskOverview(packet)');
assert.equal($('overview-completed').children.length,1);
assert.equal($('overview-running').children.length,2);
assert.equal($('overview-next').children.length,1);
assert.equal($('overview-running-count').textContent,'2');
assert.equal($('task-overview-state').hidden,true);
assert.equal($('overview-navigation').hidden,false);
assert.equal($('overview-position').textContent,'1 / 2');
assert.equal($('overview-running').children[0].hidden,false);
assert.equal($('overview-running').children[1].hidden,true);
run('moveOverviewCarousel(1)');
assert.equal($('overview-position').textContent,'2 / 2');
assert.equal($('overview-running').children[0].hidden,true);
assert.equal($('overview-running').children[1].hidden,false);
const focusedCard=$('overview-running').children[1];
run('renderTaskOverview(packet)');
assert.equal($('overview-running').children[1],focusedCard,'Unchanged polling must not rebuild or flash the active card');
assert.equal($('overview-position').textContent,'2 / 2','Polling must preserve the task being viewed');
c.packet.running=[c.packet.running[1],task('R3')];
run('renderTaskOverview(packet)');
assert.equal($('overview-position').textContent,'1 / 2','Selection follows the same task when the list changes');
c.packet.running=[task('R4')];
run('renderTaskOverview(packet)');
assert.equal($('overview-navigation').hidden,true);
assert.equal($('overview-running').children[0].hidden,false,'When the viewed task finishes, show the next running task');
c.packet.errors={completed:'timeout'};
run('renderTaskOverview(packet)');
assert.equal($('overview-completed-section').classes['overview-stale'],true);
assert.equal($('overview-running-section').classes['overview-stale'],false);
assert.equal($('task-overview-state').hidden,false);
c.packet={completed:null,running:[],next:null,errors:{completed:'offline'},updatedAt:{completed:0}};
run('renderTaskOverview(packet)');
assert.equal($('overview-completed').children[0].textContent,'조회하지 못했습니다.');
assert.equal($('overview-next').children[0].textContent,'대기 중인 태스크가 없습니다.');
c.packet={completed:task('<script>unsafe</script>'),running:[],next:null,errors:{}};
c.packet.completed.pick='<script>unsafe</script>';
run('renderTaskOverview(packet)');
assert.equal($('overview-completed').children[0].children.some(node=>node.className==='task-summary-id'),false);
assert.equal($('overview-completed').children[0].children[0].children[0].textContent,'<script>unsafe</script>');

async function main(){
  let count=0,release;
  c.api=()=>{count++;return new Promise(resolve=>release=resolve);};
  await run('pollTaskOverview()');
  assert.equal(count,0,'Polling must wait for the saved connection settings, without flashing sample tasks');
  run('taskOverviewReady=true');
  const pending=run('pollTaskOverview()');
  c.config.host='B';
  run('resetTaskOverview()');
  release({completed:task('OLD-SERVER'),running:[],next:null,errors:{}});
  await pending;
  assert.equal($('overview-completed').children[0].textContent,'불러오는 중…','Late replies from the previous server must be ignored');
  c.document.hidden=true;
  await run('pollTaskOverview()');
  assert.equal(count,1,'Hidden tabs must not request task lists');
  c.document.hidden=false;c.sample=true;
  await run('pollTaskOverview()');
  assert.equal(count,1,'Sample mode must not query the real server');
  assert.equal($('task-overview-mode').textContent,'샘플');
  assert.equal($('overview-running').children.length,1);
  const sampleCard=$('overview-running').children[0];
  run('taskOverviewPolling=true;resetTaskOverview();taskOverviewPolling=false');
  assert.equal($('overview-running').children[0],sampleCard,'Map redraws on the same server must preserve displayed tasks');
  c.sample=false;
  c.api=async()=>{throw Object.assign(new Error('Not Found'),{httpStatus:404});};
  run('resetTaskOverview()');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal($('task-overview-state').textContent,'TMS 서버를 다시 실행해 주세요.');
  assert.equal($('overview-running').children[0].textContent,'조회하지 못했습니다.','A failed initial request must not remain stuck on loading');
  c.api=async()=>({completed:task('RESTORED'),running:[],next:null,errors:{}});
  await run('pollTaskOverview()');
  assert.equal($('task-overview-state').hidden,true,'Polling must recover after the server restarts');
  console.log('Task overview UI: three sections, multiple running tasks, errors, safe text, server switches and sample/hidden polling passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
