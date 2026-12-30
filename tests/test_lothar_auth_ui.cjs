const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element{
  constructor(){this.value='';this.textContent='';this.hidden=false;this.disabled=false;this.listeners={};}
  addEventListener(type,callback){this.listeners[type]=callback;}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const c=vm.createContext({$,JSON,document:{hidden:false,addEventListener(){}},window:{addEventListener(){}},config:{host:'server-a',port:7777,scheme:'http'},setInterval(){},localStorage:{setItem(){throw Error('Credentials cannot be stored');}},sessionStorage:{setItem(){throw Error('Credentials cannot be stored');}}});
vm.runInContext(fs.readFileSync('static/lothar_auth.js','utf8'),c);
const run=code=>vm.runInContext(code,c),submit=()=>$('lothar-login-form').listeners.submit({preventDefault(){}});
function fill(password='secret-password'){$('lothar-username').value='operator';$('lothar-password').value=password;$('host').value=c.config.host;}
async function main(){
  let calls=0,release,options;
  c.api=async(url,body)=>{calls++;options=body;return new Promise(resolve=>release=resolve);};
  fill();const pending=submit();
  assert.equal($('lothar-password').value,'','Password clears immediately, before the login response');
  assert.equal($('lothar-login').disabled,true);
  assert.deepEqual(JSON.parse(options.body),{username:'operator',password:'secret-password'});
  await submit();assert.equal(calls,1,'No duplicate login attempts');
  release({loggedIn:true,configured:true,username:'operator',host:'server-a'});await pending;
  assert.equal($('lothar-password').value,'');assert.equal($('lothar-login-form').hidden,true);
  assert.equal($('lothar-logout').hidden,false);
  assert.equal($('lothar-auth-state').textContent,'로그인됨');
  run('renderLotharAuth({loggedIn:false,configured:false,expired:true})');
  assert.equal($('lothar-login-form').hidden,false);
  assert.match($('lothar-auth-message').textContent,/만료/);
  c.api=async()=>{throw Error('로그인 거부');};fill();await submit();
  assert.equal($('lothar-password').value,'');assert.equal($('lothar-login').disabled,false);
  assert.equal($('lothar-auth-message').textContent,'로그인 거부');
  fill();$('host').value='unsaved-server';calls=0;c.api=async()=>{calls++;};await submit();
  assert.equal(calls,0,'Do not send credentials to an unsaved address');assert.equal($('lothar-password').value,'');
  fill();c.api=async()=>new Promise(resolve=>release=resolve);const changed=submit();c.config.host='server-b';release({loggedIn:true,configured:true,username:'OLD',host:'server-a'});await changed;
  assert.notEqual($('lothar-auth-user').textContent,'OLD · server-a');
  c.api=async()=>({loggedIn:false,configured:false,host:'server-b'});await $('lothar-logout').onclick();
  assert.equal($('lothar-auth-state').textContent,'미로그인');
  run("renderLotharAuth({autoLogin:true,autoLoginError:'자동 로그인에 실패했습니다.',loggedIn:false})");
  assert.equal($('lothar-auth-card').hidden,true);
  assert.match($('lothar-auth-note').textContent,/환경변수/);
  assert.match($('lothar-auth-message').textContent,/자동 로그인에 실패/);
  run('renderLotharAuth({loggedIn:false,configured:false})');
  assert.equal($('lothar-auth-card').hidden,true,'Initial scope reset must not flash the login card');
  run('renderLotharAuth({autoLogin:true,loggedIn:true,configured:true})');
  assert.equal($('lothar-auth-card').hidden,true);
  assert.equal($('lothar-auth-message').textContent,'');
  run('renderLotharAuth({autoLogin:true,autoLoginPaused:true})');
  assert.equal($('lothar-auth-card').hidden,true);
  assert.match($('lothar-auth-note').textContent,/일시 중지/);
  run('renderLotharAuth({autoLogin:false,loggedIn:false,configured:false})');
  assert.equal($('lothar-auth-card').hidden,false,'Manual installations retain the login card');
  console.log('Lothar login UI: immediate password clearing, no browser storage, duplicate prevention, expiry, host changes and logout passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
