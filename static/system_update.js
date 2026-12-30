let systemUpdatePacket=null,systemUpdateBusy=false,systemUpdateReading=false,systemUpdateTimer=0;
let systemUpdateError='',systemUpdateAuth=null,systemUpdateAuthRequest=0;
const updateActivePhases=new Set(['validating','loading','stopping','backup','switching','checking','rolling_back','recovery_failed']);
let updateWatching=sessionStorage.getItem('tms-update-job')||'';
function updateSystemControls() {
  const packet=systemUpdatePacket,active=updateActivePhases.has(packet?.phase),authorized=systemUpdateAuth?.loggedIn===true&&Boolean(systemUpdateAuth.csrfToken);
  $('inspect-update').disabled=systemUpdateBusy||active||!packet?.available||!authorized||!$('update-file').files.length;
  $('apply-update').disabled=systemUpdateBusy||active||!packet?.available||packet.phase!=='ready'||!authorized;
  $('update-file').disabled=systemUpdateBusy||active;
  $('update-login-form').hidden=authorized;$('update-workspace').hidden=!authorized;$('update-admin-session').hidden=!authorized;
  for(const id of ['update-admin-user','update-admin-password','update-admin-login','update-admin-logout'])$(id).disabled=systemUpdateBusy||active;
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
function clearUpdatePassword() {$('update-admin-password').value='';}
function showUpdateAuth(packet) {systemUpdateAuth=packet;if(packet.loggedIn)clearUpdatePassword();updateSystemControls();}
async function refreshUpdateAuth() {
  const ident=++systemUpdateAuthRequest;
  const packet=await api('/api/update/auth',{cache:'no-store'});
  if(ident===systemUpdateAuthRequest)showUpdateAuth(packet);
}
$('update-login-form').addEventListener('submit',async event=>{
  event.preventDefault();if(systemUpdateBusy)return;
  const username=$('update-admin-user').value.trim();let password=$('update-admin-password').value;
  clearUpdatePassword();if(!username||!password){password='';return;}
  systemUpdateBusy=true;++systemUpdateAuthRequest;updateSystemControls();
  $('update-message').textContent='관리자 로그인 중…';
  try {
    const pending=api('/api/update/auth',{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify({username,password})});
    password='';showUpdateAuth(await pending);systemUpdateError='';$('update-message').textContent='관리자로 로그인했습니다.';
  } catch(error){systemUpdateError=error.message;$('update-message').textContent=error.message;}
  finally{password='';clearUpdatePassword();systemUpdateBusy=false;updateSystemControls();}
});
$('update-admin-logout').onclick=async()=>{
  if(systemUpdateBusy||!systemUpdateAuth?.loggedIn)return;
  systemUpdateBusy=true;++systemUpdateAuthRequest;updateSystemControls();
  try{showUpdateAuth(await api('/api/update/auth',{method:'DELETE',headers:{'X-TMS-Update-CSRF':systemUpdateAuth.csrfToken},cache:'no-store'}));systemUpdateError='';$('update-message').textContent='로그아웃했습니다.';}
  catch(error){if(error.httpStatus===401)showUpdateAuth({loggedIn:false});$('update-message').textContent=error.message;}
  finally{clearUpdatePassword();systemUpdateBusy=false;updateSystemControls();}
};
async function pollSystemUpdate() {
  clearTimeout(systemUpdateTimer);
  if(systemUpdateReading||systemUpdateBusy){systemUpdateTimer=setTimeout(pollSystemUpdate,2000);return;}
  systemUpdateReading=true;
  try {
    await refreshUpdateAuth();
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
function uploadUpdateFile(file,csrf,onProgress) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();xhr.open('POST','/api/update/upload');xhr.timeout=10*60*1000;
    xhr.setRequestHeader('Content-Type','application/octet-stream');xhr.setRequestHeader('X-TMS-Update-CSRF',csrf);
    xhr.upload.onprogress=event=>{if(event.lengthComputable)onProgress(Math.round(event.loaded/event.total*100));};
    xhr.onload=()=>{
      let packet;try{packet=JSON.parse(xhr.responseText);}catch{reject(Error('업데이트 응답을 확인할 수 없습니다.'));return;}
      if(xhr.status>=200&&xhr.status<300)resolve(packet);else {const error=Error(packet.error||'업로드가 거부되었습니다.');error.httpStatus=xhr.status;reject(error);}
    };
    xhr.onerror=()=>reject(Error('TAR 업로드가 중단되었습니다. 상태를 확인한 뒤 다시 선택하세요.'));
    xhr.ontimeout=()=>reject(Error('TAR 검사 응답 시간이 초과되었습니다. 상태를 확인하세요.'));
    xhr.send(file);
  });
}
$('open-system-update').onclick=()=>{$('system-update-dialog').showModal();pollSystemUpdate();};
$('close-system-update').onclick=()=>{if(!systemUpdateBusy)$('system-update-dialog').close();};
$('system-update-dialog').addEventListener('cancel',event=>{if(systemUpdateBusy)event.preventDefault();});
$('system-update-dialog').addEventListener('close',()=>{clearUpdatePassword();if(!updateWatching)clearTimeout(systemUpdateTimer);});
$('update-file').addEventListener('input',updateSystemControls);
$('update-file').addEventListener('change',updateSystemControls);
$('inspect-update').onclick=async()=>{
  updateSystemControls();if($('inspect-update').disabled)return;
  const file=$('update-file').files[0],csrf=systemUpdateAuth.csrfToken;
  if(!file.name.toLowerCase().endsWith('.tar')||!file.size||file.size>1024*1024*1024){$('update-message').textContent='1GB 이하의 배포 TAR을 선택하세요.';return;}
  systemUpdateError='';systemUpdateBusy=true;updateSystemControls();$('update-message').textContent='TAR 업로드·검사 중…';$('update-progress').hidden=false;$('update-progress').value=0;
  try {
    const pending=uploadUpdateFile(file,csrf,percent=>$('update-progress').value=percent);
    const packet=await pending;showUpdatePacket({...packet,available:true,currentVersion:systemUpdatePacket?.currentVersion});
  } catch(error){if(error.httpStatus===401)showUpdateAuth({loggedIn:false});systemUpdateError=error.message;$('update-message').textContent=error.message;$('update-message').className='error';}
  finally{systemUpdateBusy=false;$('update-progress').hidden=true;updateSystemControls();}
};
$('apply-update').onclick=async()=>{
  updateSystemControls();if($('apply-update').disabled)return;
  if(!confirm(`v${systemUpdatePacket.version}(으)로 업데이트할까요? TMS 웹 연결이 잠시 끊겼다가 자동으로 다시 연결됩니다.`))return;
  const csrf=systemUpdateAuth.csrfToken,jobId=systemUpdatePacket.jobId;
  systemUpdateError='';systemUpdateBusy=true;updateSystemControls();
  // Remember only the job ID. Administrator session and CSRF stay out of browser storage.
  updateWatching=jobId;sessionStorage.setItem('tms-update-job',jobId);
  try {
    const pending=api('/api/update/apply',{method:'POST',headers:{'Content-Type':'application/json','X-TMS-Update-CSRF':csrf},body:JSON.stringify({jobId})});
    clearUpdatePassword();const packet=await pending;
    showUpdatePacket({...packet,available:true,currentVersion:systemUpdatePacket.currentVersion});
  } catch(error){if(error.httpStatus===401)showUpdateAuth({loggedIn:false});systemUpdateError=error.message;$('update-message').textContent=error.message;if(error.httpStatus>=400&&error.httpStatus<500){updateWatching='';sessionStorage.removeItem('tms-update-job');}}
  finally{clearUpdatePassword();systemUpdateBusy=false;updateSystemControls();pollSystemUpdate();}
};
window.addEventListener('pagehide',()=>{clearUpdatePassword();});
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearUpdatePassword();});
if(updateWatching)pollSystemUpdate();else api('/api/version').then(packet=>{$('settings-version').textContent='v'+packet.version;}).catch(()=>{});
