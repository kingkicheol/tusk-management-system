let lotharAuthBusy=false,lotharAuthReading=false,lotharAuthPacket=null,lotharAuthScope='',lotharAuthRequest=0;
function clearLotharPassword() {$('lothar-password').value='';}
function lotharAuthUiScope() {return JSON.stringify([config.host,config.port,config.scheme]);}
function updateLotharAuthControls() {
  for(const id of ['lothar-login','lothar-logout','lothar-username','lothar-password'])$(id).disabled=lotharAuthBusy;
  $('lothar-login').textContent=lotharAuthBusy?'로그인 중…':'로그인';
}
function renderLotharAuth(packet) {
  lotharAuthPacket=packet;
  // Preserve the server-rendered visibility during the initial scope reset.
  if(typeof packet.autoLogin==='boolean')$('lothar-auth-card').hidden=packet.autoLogin;
  $('lothar-auth-state').textContent=packet.loggedIn?'로그인됨':packet.expired?'로그인 만료':packet.configured?'서버 토큰 설정됨':'미로그인';
  $('lothar-auth-state').className=packet.loggedIn?'connected':'';
  $('lothar-login-form').hidden=packet.loggedIn;
  $('lothar-logout').hidden=!packet.configured;
  $('lothar-auth-user').hidden=!packet.loggedIn;
  $('lothar-auth-user').textContent=packet.loggedIn?`${packet.username||'Lothar 계정'} · ${packet.host}`:'';
  $('lothar-auth-note').textContent=packet.autoLogin
    ?(packet.autoLoginPaused?'자동 로그인 일시 중지 · 다시 로그인하거나 TMS를 재시작하면 재개됩니다.':'서버 환경변수로 자동 로그인 · 인증 만료 시 다시 로그인합니다.')
    :'이 TMS 서버에서 공유하는 로그인입니다. 화면에서 입력한 비밀번호는 저장하지 않습니다.';
  if(packet.loggedIn)clearLotharPassword();
  if(!lotharAuthBusy&&packet.autoLoginError){$('lothar-auth-message').textContent=packet.autoLoginError;$('lothar-auth-message').className='error';}
  else if(packet.expired&&!lotharAuthBusy&&!packet.autoLogin){$('lothar-auth-message').textContent='로그인이 만료되었습니다. 다시 로그인하세요.';$('lothar-auth-message').className='error';}
  else if(packet.loggedIn&&$('lothar-auth-message').textContent.startsWith('자동 로그인에 실패')){$('lothar-auth-message').textContent='';$('lothar-auth-message').className='';}
  updateLotharAuthControls();
  if(typeof updateStockMenu==='function')updateStockMenu();
}
async function refreshLotharAuth() {
  if(lotharAuthReading||lotharAuthBusy||document.hidden)return;
  const scope=lotharAuthUiScope(),request=++lotharAuthRequest;
  if(scope!==lotharAuthScope){lotharAuthScope=scope;clearLotharPassword();renderLotharAuth({loggedIn:false,configured:false});$('lothar-auth-message').textContent='';}
  lotharAuthReading=true;
  try {
    const packet=await api('/api/lothar-auth',{cache:'no-store'});
    if(request===lotharAuthRequest&&scope===lotharAuthUiScope()&&!lotharAuthBusy)renderLotharAuth(packet);
  } catch(error) {
    if(scope===lotharAuthUiScope()&&!lotharAuthBusy){$('lothar-auth-message').textContent='로그인 상태를 확인하지 못했습니다.';$('lothar-auth-message').className='error';}
  } finally {lotharAuthReading=false;}
}
function refreshAfterLotharAuth() {
  if(typeof pollTaskOverview==='function')pollTaskOverview();
  if(typeof pollStorage==='function')pollStorage();
  if(typeof pollRobots==='function')pollRobots();
  if(typeof loadTaskList==='function'&&$('task-list-dialog').open)loadTaskList();
  if(typeof updateMoveDialog==='function')updateMoveDialog();
}
$('lothar-login-form').addEventListener('submit',async event=>{
  event.preventDefault();if(lotharAuthBusy)return;
  const username=$('lothar-username').value.trim(),scope=lotharAuthUiScope();
  let password=$('lothar-password').value;clearLotharPassword();
  if(!config.host||$('host').value.trim()!==config.host){password='';$('lothar-auth-message').textContent='먼저 서버 주소를 저장하고 연결하세요.';return;}
  if(!username||!password){password='';$('lothar-auth-message').textContent='ID와 비밀번호를 입력하세요.';return;}
  lotharAuthBusy=true;++lotharAuthRequest;updateLotharAuthControls();
  const message=$('lothar-auth-message');message.className='';message.textContent='Lothar에 로그인하는 중…';
  try {
    const pending=api('/api/lothar-auth/login',{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify({username,password})});
    password='';
    const packet=await pending;
    if(scope!==lotharAuthUiScope())return;
    renderLotharAuth(packet);message.textContent='로그인했습니다.';message.className='success';refreshAfterLotharAuth();
  } catch(error) {
    if(scope===lotharAuthUiScope()){message.textContent=error.message;message.className='error';}
  } finally {password='';clearLotharPassword();lotharAuthBusy=false;updateLotharAuthControls();}
});
$('lothar-logout').onclick=async()=>{
  if(lotharAuthBusy)return;
  const scope=lotharAuthUiScope();lotharAuthBusy=true;++lotharAuthRequest;clearLotharPassword();updateLotharAuthControls();
  const message=$('lothar-auth-message');message.className='';message.textContent='로그아웃하는 중…';
  try {
    const packet=await api('/api/lothar-auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',cache:'no-store'});
    if(scope!==lotharAuthUiScope())return;
    renderLotharAuth(packet);message.textContent='로그아웃했습니다.';refreshAfterLotharAuth();
  } catch(error) {if(scope===lotharAuthUiScope()){message.textContent=error.message;message.className='error';}}
  finally {lotharAuthBusy=false;updateLotharAuthControls();}
};
window.addEventListener('pagehide',clearLotharPassword);
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearLotharPassword();else if(!$('settings-panel').hidden)refreshLotharAuth();});
setInterval(()=>{if(!$('settings-panel').hidden)refreshLotharAuth();},15000);
