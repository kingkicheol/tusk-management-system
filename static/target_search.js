// Shared searchable target picker. The existing select remains the task value.
class TargetSearch {
  constructor(source,{items=null,onStateChange=()=>{}}={}) {
    this.source=source;this.select=source.tagName==='SELECT';this.items=items||[];this.onStateChange=onStateChange;
    this.opened=false;this.pending=false;this.active=-1;this.lastValue=source.value;
    this.shell=document.createElement('span');this.shell.className='target-search';
    source.parentNode.insertBefore(this.shell,source);
    if(this.select) {
      this.input=document.createElement('input');this.input.type='text';this.input.id=source.id+'-search';
      this.input.setAttribute('aria-label',source.id==='task-pick'?'Pick 대상 검색':source.id==='task-drop'?'Drop 대상 검색':'경유지 검색');
      this.shell.append(this.input);source.hidden=true;source.tabIndex=-1;
      const label=source.closest('label');if(label)label.htmlFor=this.input.id;
    } else {this.input=source;this.shell.append(source);}
    this.input.autocomplete='off';this.input.spellcheck=false;this.input.placeholder=this.select?'대상 검색·선택':'목적지 검색·선택';
    this.input.setAttribute('role','combobox');this.input.setAttribute('aria-autocomplete','list');this.input.setAttribute('aria-expanded','false');
    this.popup=document.createElement('div');this.popup.id=source.id+'-results';this.popup.className='target-search-results';this.popup.hidden=true;this.popup.setAttribute('role','listbox');
    this.popup.setAttribute('aria-label','대상 검색 결과');this.input.setAttribute('aria-controls',this.popup.id);
    (source.closest('dialog')||document.body).append(this.popup);
    this.toggle=document.createElement('button');this.toggle.type='button';this.toggle.className='target-search-toggle';this.toggle.textContent='⌄';
    this.toggle.tabIndex=-1;this.toggle.setAttribute('aria-label','대상 목록 열기');this.shell.append(this.toggle);
    this.toggle.onclick=()=>{if(!this.input.disabled){const wasOpen=this.opened;this.input.focus();wasOpen?this.close(true,false):this.open(true);}};
    this.input.addEventListener('focus',()=>this.open(true));
    this.input.addEventListener('click',()=>{if(!this.opened)this.open(true);});
    this.input.addEventListener('input',()=>{
      if(this.select)this.pending=this.input.value!==this.source.value;
      this.open(false);this.onStateChange();
    });
    this.input.addEventListener('keydown',event=>this.keydown(event));
    this.input.addEventListener('blur',()=>{if(!this.opened)return;this.close(true,false);});
    this.bindings=[];
    const listen=(target,name,fn,options)=>{target.addEventListener(name,fn,options);this.bindings.push([target,name,fn,options]);};
    listen(document,'pointerdown',event=>{if(!this.shell.contains(event.target)&&!this.popup.contains(event.target))this.close(true,false);});
    listen(document,'scroll',()=>{if(this.opened)this.position();},true);
    listen(window,'resize',()=>{if(this.opened)this.position();});
    this.sync();
  }
  rows() {
    const values=this.select?Array.from(this.source.options).filter(o=>o.value).map(o=>({value:o.value,group:o.parentElement.tagName==='OPTGROUP'?o.parentElement.label:'Workbench',disabled:o.disabled})):this.items;
    const seen=new Set();
    return values.filter(row=>{const key=row.group+'|'+row.value;if(seen.has(key))return false;seen.add(key);return true;});
  }
  destroy(){this.close(false);for(const [target,name,fn,options] of this.bindings)target.removeEventListener?.(name,fn,options);this.popup.remove();}
  setItems(items){this.items=Array.isArray(items)?items:[];if(this.opened)this.render(true);}
  sync() {
    this.input.disabled=this.source.disabled;this.toggle.disabled=this.source.disabled;
    if(this.select&&this.source.value!==this.lastValue){this.lastValue=this.source.value;this.input.value=this.source.value;this.pending=false;this.close(false);}
    if(this.select&&!this.pending&&!this.opened)this.input.value=this.source.value;
    if(this.source.disabled)this.close(false);
    else if(this.opened)this.render();
  }
  reset(){if(this.select)this.input.value=this.source.value;this.pending=false;this.lastValue=this.source.value;this.close(false);}
  open(all) {
    if(this.input.disabled)return;
    this.all=all;this.opened=true;this.popup.hidden=false;this.active=-1;
    this.input.setAttribute('aria-expanded','true');this.render(true);
  }
  close(notify=true,restore=true) {
    const changed=this.pending;
    if(this.select&&restore){this.input.value=this.source.value;this.pending=false;}
    this.opened=false;this.popup.hidden=true;this.active=-1;this.input.setAttribute('aria-expanded','false');this.input.removeAttribute('aria-activedescendant');
    if(notify&&changed&&restore)this.onStateChange();
  }
  render(resetScroll=false) {
    const query=this.all?'':this.input.value.trim().toLocaleLowerCase();
    this.filtered=this.rows().filter(row=>row.value.toLocaleLowerCase().includes(query)).sort((a,b)=>a.group.localeCompare(b.group)||a.value.localeCompare(b.value,undefined,{numeric:true}));
    this.popup.replaceChildren();this.buttons=[];
    let group;
    for(const [index,row] of this.filtered.entries()) {
      if(group!==row.group){group=row.group;const label=document.createElement('div');label.className='target-search-group';label.textContent=group;label.setAttribute('role','presentation');this.popup.append(label);}
      const option=document.createElement('button');option.type='button';option.id=this.popup.id+'-'+index;option.className='target-search-option';option.textContent=row.value;
      option.setAttribute('role','option');option.setAttribute('aria-selected',String(row.value===this.source.value));option.tabIndex=-1;option.disabled=Boolean(row.disabled);
      if(row.maps?.length)option.title=row.maps.join(' · ');
      option.addEventListener('pointerdown',event=>event.preventDefault());option.onclick=()=>this.choose(row);
      this.popup.append(option);this.buttons.push(option);
    }
    if(!this.filtered.length){const empty=document.createElement('div');empty.className='target-search-empty';empty.textContent='검색 결과가 없습니다.';this.popup.append(empty);}
    if(resetScroll)this.popup.scrollTop=0;
    this.active=-1;this.input.removeAttribute('aria-activedescendant');this.position();
  }
  position() {
    const rect=this.input.getBoundingClientRect();
    const below=window.innerHeight-rect.bottom-12,above=rect.top-12,up=below<140&&above>below;
    const height=Math.min(250,Math.max(70,up?above:below));
    Object.assign(this.popup.style,{left:Math.max(8,Math.min(rect.left,window.innerWidth-rect.width-8))+'px',width:rect.width+'px',maxHeight:height+'px',top:up?'auto':rect.bottom+4+'px',bottom:up?window.innerHeight-rect.top+4+'px':'auto'});
  }
  choose(row) {
    if(this.input.disabled||row.disabled)return;
    this.source.value=row.value;this.input.value=row.value;this.lastValue=row.value;this.pending=false;this.close(false);
    this.source.dispatchEvent(new Event('change',{bubbles:true}));this.onStateChange();
  }
  keydown(event) {
    if(event.key==='Escape'&&this.opened){event.preventDefault();event.stopPropagation();this.close();return;}
    if(event.key==='Enter') {
      event.preventDefault();
      if(this.opened&&this.active>=0)this.choose(this.filtered[this.active]);
      else if(this.opened){const candidates=this.filtered.filter(row=>!row.disabled);if(candidates.length===1)this.choose(candidates[0]);else if(!this.select)this.close();}
      return;
    }
    if(!['ArrowDown','ArrowUp'].includes(event.key))return;
    event.preventDefault();if(!this.opened)this.open(true);
    const enabled=this.filtered.map((r,i)=>r.disabled?-1:i).filter(i=>i>=0);if(!enabled.length)return;
    const old=enabled.indexOf(this.active),next=old<0?(event.key==='ArrowDown'?0:enabled.length-1):(old+(event.key==='ArrowDown'?1:-1)+enabled.length)%enabled.length;
    this.active=enabled[next];
    for(const [index,button] of this.buttons.entries())button.classList.toggle('active',index===this.active);
    this.input.setAttribute('aria-activedescendant',this.buttons[this.active].id);this.buttons[this.active].scrollIntoView({block:'nearest'});
  }
}
const targetSearches=new Map();
for(const slot of ['pick','drop'])targetSearches.set(slot,new TargetSearch($(`task-${slot}`),{onStateChange:()=>updateTaskControls()}));
const editTargetSearch=new TargetSearch($('task-edit-target'));
function syncTargetSearches(){for(const picker of targetSearches.values())picker.sync();}
function resetTargetSearch(slot){for(const [key,picker] of targetSearches)if(!slot||slot===key)picker.reset();}
function targetSearchPending(){return [...targetSearches.values()].some(p=>p.pending&&p.source.value===p.lastValue);}
