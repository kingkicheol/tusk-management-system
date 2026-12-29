const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
 constructor(){this.hidden=false;this.disabled=false;this.value='a1';this.textContent='';this.style={};}
 addEventListener(){}setAttribute(){}append(){}insertBefore(){}contains(){return false;}focus(){}
 getBoundingClientRect(){return {width:270,height:350};}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const c=vm.createContext({$,Date,Map,JSON,Object,Boolean,String,encodeURIComponent,sample:false,config:{host:'server'},currentMap:'M',points:[],busy:false,taskSending:false,lotharAuthPacket:{loggedIn:true},confirm:()=>true,run:fn=>fn(),status(){},setTimeout(){},clearTimeout(){},document:{hidden:false,createElement:()=>new Element(),body:{append(){}},addEventListener(){}},window:{addEventListener(){}}});
vm.runInContext(fs.readFileSync('static/storage.js','utf8'),c);
const run=code=>vm.runInContext(code,c);
async function main(){
 run("stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'};storageStamp=Date.now();storageStates.set('a1',{carrierId:null,lockStatus:'unlock'});pollStorage=async()=>{};updateStockMenu()");
 assert.equal($('stock-lock').disabled,false);assert.equal($('stock-unlock').disabled,true);
 c.lotharAuthPacket={loggedIn:false};run('updateStockMenu()');assert.equal($('stock-lock').disabled,true);
 c.lotharAuthPacket={loggedIn:true};run("stockContext.kind='area';updateStockMenu()");assert.equal($('stock-lock').hidden,true);
 run("stockContext.kind='point';stockContext.point={dataCode:'500001'};updateStockMenu()");assert.equal($('stock-unlock').hidden,true);
 run("stockContext.kind='workbench';updateStockMenu()");
 c.confirm=()=>false;let calls=0;c.api=async()=>{calls++;};await run("sendStorageLock('lock')");assert.equal(calls,0);
 c.confirm=()=>true;let release;c.api=(url,options)=>{calls++;assert.equal(url,'/api/storage/lock');assert.deepEqual(JSON.parse(options.body),{sample:false,mapName:'M',name:'a1',kind:'workbench',action:'lock'});return new Promise(resolve=>release=resolve);};
 const pending=run("sendStorageLock('lock')");await run("sendStorageLock('lock')");assert.equal(calls,1);release({message:'accepted'});await pending;
 run("stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'}");c.api=async()=>{throw Error('unknown outcome');};await run("sendStorageLock('lock')");assert.equal($('stock-lock').disabled,true);assert.match($('stock-result').textContent,/unknown outcome/);
 console.log('Storage lock UI: login, correct target, confirmation, duplicate clicks, areas/points and uncertainty passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
