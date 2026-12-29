const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.value='';this.children=[];this.events={};this.style={};this.attributes={};this.disabled=false;this.classes=new Set();this.classList={toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name)};}
 append(el){el.parentNode=this;this.children.push(el);}insertBefore(el){this.append(el);}replaceChildren(){this.children=[];}
 addEventListener(name,fn){this.events[name]=fn;}dispatchEvent(event){this.events[event.type]?.(event);}
 setAttribute(k,v){this.attributes[k]=v;}removeAttribute(k){delete this.attributes[k];}closest(){return null;}
 contains(el){return this===el||this.children.some(c=>c.contains(el));}focus(){this.events.focus?.();}scrollIntoView(){}
 getBoundingClientRect(){return {left:100,top:100,bottom:150,width:200};}
}
const elements=new Map(),root=new Element();
const $=id=>{if(!elements.has(id)){const el=new Element(['task-pick','task-drop'].includes(id)?'select':'input');el.id=id;el.options=[];root.append(el);elements.set(id,el);}return elements.get(id);};
const option=(value,group='Workbench',disabled=false)=>({value,disabled,parentElement:{tagName:'OPTGROUP',label:group}});
for(const id of ['task-pick','task-drop'])$(id).options=[option('a1'),option('a10'),option('a2'),option('b1'),option('area_a','Area'),option('blocked_a','Workbench',true)];
const c=vm.createContext({$,Map,Set,Array,String,Event:class{constructor(type){this.type=type;}},updateTaskControls(){},document:{createElement:tag=>new Element(tag),body:root,addEventListener(){}},window:{innerHeight:700,innerWidth:1000,addEventListener(){}}});
vm.runInContext(fs.readFileSync('static/target_search.js','utf8'),c);
const run=code=>vm.runInContext(code,c),key=key=>({key,preventDefault(){},stopPropagation(){}});
const pick=run("targetSearches.get('pick')"),edit=run('editTargetSearch');
pick.source.value='a1';pick.sync();assert.equal(pick.input.value,'a1');
pick.popup.scrollTop=200;pick.input.value='A';pick.input.events.input();
assert.equal(pick.popup.scrollTop,0);assert.equal(run('targetSearchPending()'),true);
assert.deepEqual(Array.from(pick.filtered,r=>r.value),['area_a','a1','a2','a10','blocked_a']);
assert.equal(pick.source.value,'a1','Typing must not silently change the selected task target');
pick.choose(pick.filtered.find(r=>r.value==='blocked_a'));assert.equal(pick.source.value,'a1');
pick.keydown(key('ArrowDown'));pick.keydown(key('Enter'));assert.equal(pick.source.value,'area_a');assert.equal(pick.popup.hidden,true);
pick.input.value='no-match';pick.input.events.input();assert.equal(pick.filtered.length,0);pick.keydown(key('Escape'));assert.equal(pick.input.value,'area_a');assert.equal(run('targetSearchPending()'),false);
pick.input.value='draft';pick.input.events.input();pick.input.events.blur();assert.equal(run('targetSearchPending()'),true,'Clicking outside must not re-enable Send with an old hidden selection');assert.equal(pick.input.value,'draft');
pick.input.value='a';pick.input.events.input();pick.source.value='b1';assert.equal(run('targetSearchPending()'),false);pick.sync();assert.equal(pick.input.value,'b1');
pick.toggle.onclick();assert.equal(pick.opened,true);pick.toggle.onclick();assert.equal(pick.opened,false);
pick.source.disabled=true;pick.sync();assert.equal(pick.input.disabled,true);pick.open(true);assert.equal(pick.opened,false);
edit.setItems([{value:'area_a',group:'Area'},{value:'a2',group:'Workbench'},{value:'b1',group:'Workbench'}]);edit.input.value='a';edit.input.events.input();assert.deepEqual(Array.from(edit.filtered,r=>r.value),['area_a','a2']);edit.choose(edit.filtered[1]);assert.equal(edit.source.value,'a2');
edit.input.value='500225';edit.input.events.input();edit.close();assert.equal(edit.source.value,'500225','Task edits retain direct entry for other Lothar target types');
console.log('Target search: substring/case matching, groups, numeric sorting, selection, keyboard, pending drafts, reset, disabled targets and edit direct entry passed.');
