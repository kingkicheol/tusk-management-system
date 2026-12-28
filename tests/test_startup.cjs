const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('static/app.js','utf8');
const init=source.slice(source.indexOf('async function initializeWorkspace()'),source.indexOf('run(initializeWorkspace);'));
async function check(host) {
  const calls=[],elements=new Map();
  const context=vm.createContext({config:{},sample:true,
    api:async()=>({host,resolution:.05,originX:0,originY:0,rotation:0}),
    $:id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id);},
    resetTaskOverview:()=>calls.push(['overview',context.sample,context.config.host]),
    loadBackground:async()=>calls.push(['background']),
    connect:async()=>calls.push(['connect']),demo:async()=>calls.push(['demo'])});
  vm.runInContext(init,context);await vm.runInContext('initializeWorkspace()',context);
  assert.deepEqual(calls,[['overview',!host,host],['background'],[host?'connect':'demo']]);
}
(async()=>{await check('192.168.29.200');await check('');console.log('Startup: saved server settings precede polling; sample data only loads without a server.');})().catch(error=>{console.error(error);process.exitCode=1;});
