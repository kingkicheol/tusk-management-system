const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {webcrypto}=require('node:crypto');
const source=fs.readFileSync('static/app.js','utf8');
const helper=source.slice(source.indexOf('function newTaskId()'),source.indexOf('function resetTask()'));
const uuid=/^WEB-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
function context(crypto){const c=vm.createContext({crypto});vm.runInContext(helper,c);return c;}

let calls=0;
const native={randomUUID(){assert.equal(this,native);calls++;return '01234567-89ab-4cde-8fab-0123456789ab';}};
const secure=context(native);
assert.equal(vm.runInContext('newTaskId()',secure),'WEB-01234567-89ab-4cde-8fab-0123456789ab');
assert.equal(calls,1);

// Reproduce http://SERVER_IP:8080: Web Crypto exists, but randomUUID is unavailable.
const http=context({getRandomValues:array=>webcrypto.getRandomValues(array)});
const ids=new Set();
for(let i=0;i<1000;i++){
  const id=vm.runInContext('newTaskId()',http);
  assert.match(id,uuid);
  ids.add(id);
}
assert.equal(ids.size,1000);

const allOnes=context({getRandomValues:array=>array.fill(255)});
assert.equal(vm.runInContext('newTaskId()',allOnes),'WEB-ffffffff-ffff-4fff-bfff-ffffffffffff');
const elements=new Map();
http.$=id=>{if(!elements.has(id))elements.set(id,{value:'old',textContent:'old',className:'error'});return elements.get(id);};
http.updateTaskControls=()=>{};
vm.runInContext(source.slice(source.indexOf('function resetTask()'),source.indexOf('function clearTaskSlot(')),http);
vm.runInContext('resetTask()',http);
assert.equal(http.$('task-pick').value,'');
assert.equal(http.$('task-drop').value,'');
assert.match(http.$('task-id').value,uuid);
const first=http.$('task-id').value;
vm.runInContext('resetTask()',http);
assert.notEqual(http.$('task-id').value,first,'New tasks must receive new IDs over HTTP');
assert.throws(()=>vm.runInContext('newTaskId()',context(undefined)),/작업 ID를 생성할 수 없습니다/);
console.log('Task IDs: HTTPS native UUID, LAN HTTP fallback, unique IDs, UUID format and task reset passed.');
