const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('static/app.js','utf8');
const init=source.slice(source.indexOf('async function initializeWorkspace()'),source.indexOf('run(initializeWorkspace);'));
async function check(host,sampleEnabled=true,hostManaged=false) {
  const calls=[],elements=new Map();
  const context=vm.createContext({config:{},sample:true,
    api:async()=>({host,sampleEnabled,hostManaged,resolution:.05,originX:0,originY:0,rotation:0}),
    $:id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id);},
    resetTaskOverview:()=>calls.push(['overview',context.sample,context.config.host]),
    loadBackground:async()=>calls.push(['background']),
    connect:async()=>calls.push(['connect']),demo:async()=>calls.push(['demo']),disconnected:()=>calls.push(['disconnected'])});
  vm.runInContext(init,context);await vm.runInContext('initializeWorkspace()',context);
  assert.equal(elements.get('server-form').hidden,hostManaged);
  assert.deepEqual(calls,[['overview',!host&&sampleEnabled,host],['background'],[host?'connect':sampleEnabled?'demo':'disconnected']]);
}
(async()=>{await check('192.168.29.200');await check('');await check('',false);await check('192.168.29.200',false);await check('192.168.29.200',false,true);console.log('Startup: saved connection first, production disconnected state, and local-only sample verified.');})().catch(error=>{console.error(error);process.exitCode=1;});
