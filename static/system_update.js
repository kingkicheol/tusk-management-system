let systemUpdatePacket=null,systemUpdateBusy=false,systemUpdateReading=false,systemUpdateTimer=0;
let systemUpdateError='';
const updateActivePhases=new Set(['validating','loading','stopping','backup','switching','checking','rolling_back','recovery_failed']);
let updateWatching=sessionStorage.getItem('tms-update-job')||'';
function updateSystemControls() {
  const packet=systemUpdatePacket,active=updateActivePhases.has(packet?.phase),key=$('update-key').value.trim();
  $('inspect-update').disabled=systemUpdateBusy||active||!packet?.available||!key||!$('update-file').files.length;
  $('apply-update').disabled=systemUpdateBusy||active||!packet?.available||packet.phase!=='ready'||!key;
  $('update-file').disabled=systemUpdateBusy||active;$('update-key').disabled=systemUpdateBusy||active;
  $('close-system-update').disabled=systemUpdateBusy;
  $('update-versions').textContent=packet?.currentVersion?`현재 v${packet.currentVersion}${packet.version?' → v'+packet.version:''}`:'';
  if(packet?.currentVersion)$('settings-version').textContent='v'+packet.currentVersion;
}
function showUpdatePacket(packet) {
  systemUpdatePacket=packet;
  const terminal=['failed','rolled_back','recovery_failed','succeeded'].includes(packet.phase);
  if(updateActivePhases.has(packet.phase)||terminal)systemUpdateError='';
  $('update-message').textContent=(!updateActivePhases.has(packet.phase)&&!terminal&&systemUpdateError)||packet.message||'';
  $('update-message').className=systemUpdateError||['failed','rolled_back','recovery_failed'].includes(packet.phase)?'error':'';
  $('update-notes').textContent=packet.notes||'';$('update-notes').hidden=!packet.notes;
  updateSystemControls();
}
async function pollSystemUpdate() {
  clearTimeout(systemUpdateTimer);
  if(systemUpdateReading||systemUpdateBusy){systemUpdateTimer=setTimeout(pollSystemUpdate,2000);return;}
  systemUpdateReading=true;
  try {
    const packet=await api('/api/update/status',{cache:'no-store'});showUpdatePacket(packet);
    if(updateWatching&&packet.jobId===updateWatching) {
      if(packet.phase==='succeeded'&&packet.currentVersion===packet.version) {
        sessionStorage.removeItem('tms-update-job');updateWatching='';location.reload();return;
      }
      if(['failed','rolled_back','recovery_failed'].includes(packet.phase)) {sessionStorage.removeItem('tms-update-job');updateWatching='';}
    }
  } catch(error) {
    $('update-message').textContent=updateWatching?'TMS 재시작 중 · 연결을 기다리는 중…':error.message;
  } finally {
    systemUpdateReading=false;
    if(updateWatching||$('system-update-dialog').open)systemUpdateTimer=setTimeout(pollSystemUpdate,2000);
  }
}
function uploadUpdateFile(file,key,onProgress) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();xhr.open('POST','/api/update/upload');xhr.timeout=10*60*1000;
    xhr.setRequestHeader('Content-Type','application/octet-stream');xhr.setRequestHeader('X-TMS-Update-Key',key);
    xhr.upload.onprogress=event=>{if(event.lengthComputable)onProgress(Math.round(event.loaded/event.total*100));};
    xhr.onload=()=>{
      let packet;try{packet=JSON.parse(xhr.responseText);}catch{reject(Error('업데이트 응답을 확인할 수 없습니다.'));return;}
      if(xhr.status>=200&&xhr.status<300)resolve(packet);else reject(Error(packet.error||'업로드가 거부되었습니다.'));
    };
    xhr.onerror=()=>reject(Error('TAR 업로드가 중단되었습니다. 상태를 확인한 뒤 다시 선택하세요.'));
    xhr.ontimeout=()=>reject(Error('TAR 검사 응답 시간이 초과되었습니다. 상태를 확인하세요.'));
    xhr.send(file);
  });
}
$('open-system-update').onclick=()=>{$('system-update-dialog').showModal();pollSystemUpdate();};
$('close-system-update').onclick=()=>{if(!systemUpdateBusy)$('system-update-dialog').close();};
$('system-update-dialog').addEventListener('cancel',event=>{if(systemUpdateBusy)event.preventDefault();});
$('system-update-dialog').addEventListener('close',()=>{$('update-key').value='';if(!updateWatching)clearTimeout(systemUpdateTimer);});
for(const id of ['update-key','update-file'])$(id).addEventListener('input',updateSystemControls);
$('update-file').addEventListener('change',updateSystemControls);
$('inspect-update').onclick=async()=>{
  updateSystemControls();if($('inspect-update').disabled)return;
  const file=$('update-file').files[0];let key=$('update-key').value.trim();
  if(!file.name.toLowerCase().endsWith('.tar')||!file.size||file.size>1024*1024*1024){$('update-message').textContent='1GB 이하의 배포 TAR을 선택하세요.';return;}
  systemUpdateError='';systemUpdateBusy=true;updateSystemControls();$('update-message').textContent='TAR 업로드·검사 중…';$('update-progress').hidden=false;$('update-progress').value=0;
  try {
    const pending=uploadUpdateFile(file,key,percent=>$('update-progress').value=percent);key='';
    const packet=await pending;showUpdatePacket({...packet,available:true,currentVersion:systemUpdatePacket?.currentVersion});
  } catch(error){systemUpdateError=error.message;$('update-message').textContent=error.message;$('update-message').className='error';}
  finally{key='';systemUpdateBusy=false;$('update-progress').hidden=true;updateSystemControls();}
};
$('apply-update').onclick=async()=>{
  updateSystemControls();if($('apply-update').disabled)return;
  if(!confirm(`v${systemUpdatePacket.version}(으)로 업데이트할까요? TMS 웹 연결이 잠시 끊겼다가 자동으로 다시 연결됩니다.`))return;
  let key=$('update-key').value.trim();const jobId=systemUpdatePacket.jobId;
  systemUpdateError='';systemUpdateBusy=true;updateSystemControls();
  // Remember only the job ID. Never store the administrator key.
  updateWatching=jobId;sessionStorage.setItem('tms-update-job',jobId);
  try {
    const pending=api('/api/update/apply',{method:'POST',headers:{'Content-Type':'application/json','X-TMS-Update-Key':key},body:JSON.stringify({jobId})});
    key='';$('update-key').value='';const packet=await pending;
    showUpdatePacket({...packet,available:true,currentVersion:systemUpdatePacket.currentVersion});
  } catch(error){systemUpdateError=error.message;$('update-message').textContent=error.message;if(error.httpStatus>=400&&error.httpStatus<500){updateWatching='';sessionStorage.removeItem('tms-update-job');}}
  finally{key='';$('update-key').value='';systemUpdateBusy=false;updateSystemControls();pollSystemUpdate();}
};
window.addEventListener('pagehide',()=>{$('update-key').value='';});
document.addEventListener('visibilitychange',()=>{if(document.hidden)$('update-key').value='';});
if(updateWatching)pollSystemUpdate();else api('/api/version').then(packet=>{$('settings-version').textContent='v'+packet.version;}).catch(()=>{});
