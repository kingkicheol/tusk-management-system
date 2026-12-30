const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
 constructor(){this.hidden=false;this.disabled=false;this.value='a1';this.textContent='';this.style={};this.attrs={};this.icon={innerHTML:''};}
 addEventListener(){}setAttribute(k,v){this.attrs[k]=v;}querySelector(){return this.icon;}append(){}insertBefore(){}contains(){return false;}focus(){}
 getBoundingClientRect(){return {width:270,height:350};}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const c=vm.createContext({$,Date,Map,JSON,Object,Boolean,String,encodeURIComponent,sample:false,config:{host:'server'},currentMap:'M',points:[],busy:false,taskSending:false,lotharAuthPacket:{loggedIn:true},confirm:()=>true,run:fn=>fn(),status(){},setTimeout(){},clearTimeout(){},document:{hidden:false,createElement:()=>new Element(),body:{append(){}},addEventListener(){}},window:{addEventListener(){}}});
vm.runInContext(fs.readFileSync('static/storage.js','utf8'),c);
const run=code=>vm.runInContext(code,c);
async function main(){
 run("stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'};storageStamp=Date.now();storageStates.set('a1',{carrierId:null,lockStatus:'unlock'});pollStorage=async()=>{};updateStockMenu()");
 assert.equal($('stock-lock-toggle').disabled,false);assert.equal($('stock-lock-toggle').attrs['aria-checked'],'false');
 assert.equal($('stock-cargo-toggle').attrs['aria-checked'],'false');
 c.lotharAuthPacket={loggedIn:false};run('updateStockMenu()');assert.equal($('stock-lock-toggle').disabled,true);
 c.lotharAuthPacket={loggedIn:true};run("stockContext.kind='area';updateStockMenu()");assert.equal($('stock-lock-toggle').hidden,true);
 run("stockContext.kind='point';stockContext.point={dataCode:'500001'};updateStockMenu()");assert.equal($('stock-cargo-toggle').hidden,true);
 run("stockContext.kind='workbench';updateStockMenu()");
 let calls=0,release;c.confirm=()=>{throw Error('toggle must not require a second click');};
 c.api=(url,options)=>{calls++;assert.equal(url,'/api/storage/lock');assert.deepEqual(JSON.parse(options.body),{sample:false,mapName:'M',name:'a1',kind:'workbench',action:'lock'});return new Promise(resolve=>release=resolve);};
 const pending=$('stock-lock-toggle').onclick();await $('stock-lock-toggle').onclick();assert.equal(calls,1);release({message:'accepted'});await pending;
 run("stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'};storageStates.set('a1',{carrierId:'BOX',lockStatus:'lock'});updateStockMenu()");
 assert.equal($('stock-lock-toggle').attrs['aria-checked'],'true');assert.equal($('stock-cargo-toggle').attrs['aria-checked'],'true');
 c.api=async(url,options)=>{assert.equal(JSON.parse(options.body).action,'unlock');return {message:'ok'};};await $('stock-lock-toggle').onclick();
 for(const [carrier,action] of [[null,'in'],['BOX','out']]){
  run(`stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'};storageStates.set('a1',{carrierId:${JSON.stringify(carrier)},lockStatus:'unlock'});updateStockMenu()`);
  c.api=async(url,options)=>{assert.equal(url,'/api/storage/modify');assert.equal(JSON.parse(options.body).action,action);return {ok:true,message:'ok'};};
  await $('stock-cargo-toggle').onclick();
 }
 c.data={mapAreaList:[{areaName:'A',allPoints:['a1','a2']}]};
 run("stockContext={kind:'area',scope:activeStorageScope(),mapName:'M'};storageStates.set('a2',{carrierId:null});");$('stock-name').value='A';run('updateStockMenu()');
 assert.equal($('stock-cargo-toggle').attrs['aria-checked'],'mixed');assert.equal($('stock-cargo-toggle').disabled,true);
 run("storageStates.set('a1',{carrierId:null});updateStockMenu()");assert.equal($('stock-cargo-toggle').disabled,false);
 run("storageError='offline';updateStockMenu()");assert.equal($('stock-cargo-toggle').disabled,true);
 $('stock-name').value='a1';run("storageError='';stockContext={kind:'workbench',scope:activeStorageScope(),mapName:'M'};storageStates.set('a1',{carrierId:null,lockStatus:'unlock'})");
 c.api=async()=>{throw Error('unknown outcome');};await $('stock-lock-toggle').onclick();assert.equal($('stock-lock-toggle').disabled,true);assert.match($('stock-result').textContent,/unknown outcome/);
 console.log('Storage icon toggles: state, auth, directions, one click, duplicate guard, area mixed/unknown and uncertainty passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
