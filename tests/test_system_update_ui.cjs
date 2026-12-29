const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element{constructor(){this.value='';this.files=[];this.disabled=false;this.open=false;this.events={};}addEventListener(k,v){this.events[k]=v;}showModal(){this.open=true;}close(){this.open=false;this.events.close?.();}}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const storage=new Map();let xhr,reloads=0;
class XHR{constructor(){this.upload={};this.headers={};xhr=this;}open(method,url){this.url=url;}setRequestHeader(k,v){this.headers[k]=v;}send(file){this.file=file;}}
const c=vm.createContext({$,Set,JSON,Error,Math,XMLHttpRequest:XHR,sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},api:async()=>({version:'1.2.0'}),setTimeout:()=>1,clearTimeout(){},location:{reload(){reloads++;}},confirm:()=>true,window:{addEventListener(){}},document:{addEventListener(){}}});
vm.runInContext(fs.readFileSync('static/system_update.js','utf8'),c);const run=s=>vm.runInContext(s,c);
async function main(){
 run("showUpdatePacket({available:false,phase:'unavailable'})");assert.equal($('inspect-update').disabled,true);
 $('update-key').value='admin-key';$('update-file').files=[{name:'release.tar',size:100}];
 run("showUpdatePacket({available:true,phase:'idle',currentVersion:'1.2.0'})");assert.equal($('inspect-update').disabled,false);
 const inspecting=$('inspect-update').onclick();assert.equal(xhr.headers['X-TMS-Update-Key'],'admin-key');assert.equal(xhr.url,'/api/update/upload');
 xhr.status=200;xhr.responseText=JSON.stringify({phase:'ready',jobId:'J1',version:'1.3.0',notes:'<not html>'});xhr.onload();await inspecting;
 assert.equal($('apply-update').disabled,false);assert.equal($('update-notes').textContent,'<not html>');
 let calls=0,finish;c.api=(url,options)=>{if(options?.method==='POST'){calls++;return new Promise(resolve=>finish=resolve);}return Promise.resolve({available:true,phase:'succeeded',jobId:'J1',version:'1.3.0',currentVersion:'1.3.0'});};
 const applying=$('apply-update').onclick();await $('apply-update').onclick();assert.equal(calls,1);assert.equal($('update-key').value,'');assert.deepEqual([...storage.keys()],['tms-update-job']);
 finish({phase:'checking',jobId:'J1',version:'1.3.0'});await applying;await new Promise(resolve=>setImmediate(resolve));assert.equal(reloads,1);assert.equal(storage.size,0);
 $('update-key').value='not saved';$('system-update-dialog').events.close();assert.equal($('update-key').value,'');
 console.log('Web update UI: availability, TAR upload, key lifetime, safe notes, duplicate start and reconnect passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
