import {esc,toast,loadSettings,normalizeSettings} from './ui.js?v=7';

// Supabase REST: только publishable key и пользовательская сессия.
// Датасеты и изображения остаются в локальном приложении.
let config=null,session=null,user=null,profile=null,ready=false,busy=false;
let message='Подключаем облачный профиль…',error=false,mode='login',revision=0;
let refreshPromise=null,syncPromise=null,saveQueue=Promise.resolve(),initialized=false,settingsRevision=0;
const guestKey='vds-guest-settings';
const notify=()=>window.dispatchEvent(new Event('vds-cloud-change'));
const sessionKey=()=>`vds-cloud-session:${new URL(config.url).hostname}`;
const pendingKey=id=>`vds-cloud-pending:${new URL(config.url).hostname}:${id}`;
const readJSON=key=>{try{return JSON.parse(localStorage.getItem(key)||'null');}catch{return null;}};
function tell(text,isError=false){message=text;error=isError;notify();}
function storeSession(value){session=value;if(value)localStorage.setItem(sessionKey(),JSON.stringify(value));else localStorage.removeItem(sessionKey());}
function receivedSession(data){return {access_token:data.access_token,refresh_token:data.refresh_token,expires_at:data.expires_at||Math.floor(Date.now()/1000)+(Number(data.expires_in)||3600),user_id:data.user?.id||null};}
function applySettings(value){
 const clean=normalizeSettings(value);
 if(JSON.stringify(clean)===JSON.stringify(loadSettings()))return;
 localStorage.setItem('vds-settings',JSON.stringify(clean));
 window.dispatchEvent(new Event('vds-cloud-settings'));
}
function cloudError(data,status){
 const code=data?.error_code||data?.code;
 const known={invalid_credentials:'Неверная почта или пароль.',email_not_confirmed:'Сначала подтвердите почту по ссылке из письма.',user_already_exists:'Такая учётная запись уже существует. Попробуйте войти.',signup_disabled:'Регистрация отключена в настройках Supabase.',over_email_send_rate_limit:'Слишком много писем. Подождите перед повторной регистрацией.',over_request_rate_limit:'Слишком много запросов. Попробуйте позже.',weak_password:'Выберите более надёжный пароль.',session_not_found:'Сессия завершена. Войдите снова.',refresh_token_not_found:'Сессия завершена. Войдите снова.'};
 if(known[code])return known[code];
 if(['42P01','PGRST205','42501'].includes(code))return 'Облачные таблицы или права доступа ещё не настроены. Выполните scripts/supabase_setup.sql в SQL Editor проекта Supabase.';
 return data?.msg||data?.message||data?.error_description||`Облачный запрос не выполнен (${status}).`;
}
async function call(path,{method='GET',body,authorized=false,headers={},retry=true}={}){
 if(!config?.enabled)throw new Error('Облачное подключение не настроено.');
 const requestHeaders=new Headers({apikey:config.publishableKey,...headers});
 if(body!==undefined)requestHeaders.set('Content-Type','application/json');
 if(authorized)requestHeaders.set('Authorization',`Bearer ${await accessToken()}`);
 let response;
 try{response=await fetch(config.url+path,{method,headers:requestHeaders,body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(15000),cache:'no-store',credentials:'omit'});}
 catch{throw new Error('Нет связи с Supabase. Локальное приложение доступно; проверьте интернет и повторите синхронизацию.');}
 let data=null;const text=await response.text();try{data=text?JSON.parse(text):null;}catch{}
 if(response.status===401&&authorized&&retry){await accessToken(true);return call(path,{method,body,authorized,headers,retry:false});}
 if(!response.ok)throw Object.assign(new Error(cloudError(data,response.status)),{status:response.status});
 return data;
}
async function accessToken(force=false){
 if(!session?.refresh_token)throw new Error('Войдите в облачный профиль.');
 if(!force&&session.expires_at>Date.now()/1000+60)return session.access_token;
 if(!refreshPromise){
  const refresh=async()=>{
   const stored=readJSON(sessionKey());
   if(!stored?.refresh_token)throw new Error('Сессия завершена. Войдите снова.');
   if(stored.expires_at>Date.now()/1000+60&&(!force||stored.access_token!==session?.access_token)){session=stored;return session.access_token;}
   const generation=revision;
   try{
    const data=await call('/auth/v1/token?grant_type=refresh_token',{method:'POST',body:{refresh_token:stored.refresh_token}});
    if(generation!==revision)throw new Error('Учётная запись изменилась. Повторите действие.');
    storeSession(receivedSession(data));return session.access_token;
   }catch(err){
    if(generation===revision&&[400,401,403].includes(err.status)){storeSession(null);user=null;profile=null;ready=false;revision++;tell('Сессия завершена. Войдите снова.',true);}
    throw err;
   }
  };
  refreshPromise=(navigator.locks?navigator.locks.request(`vds-refresh:${config.url}`,refresh):refresh()).finally(()=>{refreshPromise=null;});
 }
 return refreshPromise;
}
async function upsertSettings(id,value){
 return call('/rest/v1/vds_user_settings?on_conflict=user_id',{method:'POST',authorized:true,headers:{Prefer:'resolution=merge-duplicates,return=representation'},body:{user_id:id,settings:normalizeSettings(value)}});
}
export function cloudSignedIn(){return Boolean(user);}
export async function saveCloudSettings(value){
 if(!user)return false;
 const id=user.id,generation=revision,clean=normalizeSettings(value),serialized=JSON.stringify(clean);
 settingsRevision++;
 // Локально сохраняем задачу до запроса: потеря связи не теряет изменения.
 localStorage.setItem(pendingKey(id),serialized);
 tell('Настройки сохранены на устройстве. Отправляем в облако…');
 const operation=saveQueue.catch(()=>{}).then(async()=>{
  if(generation!==revision||user?.id!==id)throw new Error('Учётная запись изменилась.');
  const rows=await upsertSettings(id,clean);
  if(generation!==revision||user?.id!==id)return false;
  if(localStorage.getItem(pendingKey(id))===serialized)localStorage.removeItem(pendingKey(id));
  ready=true;tell(`Настройки сохранены в облаке · ${formatTime(rows?.[0]?.updated_at)}`);return true;
 });
 saveQueue=operation;
 try{return await operation;}catch(err){if(generation===revision)tell(err.message+' Изменения сохранены на устройстве и ожидают синхронизации.',true);throw err;}
}
async function syncAccount(){
 if(syncPromise)return syncPromise;
 const id=user?.id,generation=revision,editsAtStart=settingsRevision;if(!id)return;
 tell('Синхронизируем профиль и настройки…');
 const operation=(async()=>{
  await saveQueue.catch(()=>{});
  const profiles=await call(`/rest/v1/vds_profiles?id=eq.${encodeURIComponent(id)}&select=id,display_name,updated_at`,{authorized:true});
  let current=profiles?.[0];
  if(!current){
   const name=String(user.user_metadata?.display_name||user.email?.split('@')[0]||'Исследователь').trim().slice(0,80)||'Исследователь';
   await call('/rest/v1/vds_profiles?on_conflict=id',{method:'POST',authorized:true,headers:{Prefer:'resolution=ignore-duplicates'},body:{id,display_name:name}});
   current=(await call(`/rest/v1/vds_profiles?id=eq.${id}&select=id,display_name,updated_at`,{authorized:true}))?.[0];
  }
  const rows=await call(`/rest/v1/vds_user_settings?user_id=eq.${id}&select=settings,updated_at`,{authorized:true});
  if(generation!==revision||user?.id!==id)return;
  profile=current;
  const pending=readJSON(pendingKey(id));
  if(pending){await saveCloudSettings(pending);if(generation===revision&&user?.id===id)applySettings(pending);}
  else if(settingsRevision!==editsAtStart){await saveQueue;}
  else if(rows?.length){applySettings(rows[0].settings);ready=true;tell(`Синхронизировано · ${formatTime(rows[0].updated_at)}`);}
  else{
   // INSERT без перезаписи: другая вкладка могла создать настройки одновременно.
   await call('/rest/v1/vds_user_settings?on_conflict=user_id',{method:'POST',authorized:true,headers:{Prefer:'resolution=ignore-duplicates'},body:{user_id:id,settings:loadSettings()}});
   const created=await call(`/rest/v1/vds_user_settings?user_id=eq.${id}&select=settings,updated_at`,{authorized:true});
   if(generation!==revision||user?.id!==id)return;
   if(created?.[0])applySettings(created[0].settings);
   ready=true;tell('Профиль создан. Настройки сохранены в облаке.');
  }
 })();
 syncPromise=operation;
 try{await operation;}catch(err){if(generation===revision)tell(err.message,true);throw err;}finally{if(syncPromise===operation)syncPromise=null;}
}
function formatTime(value){return value?new Date(value).toLocaleString('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}):'сейчас';}
async function acceptSession(data){
 if(!data?.access_token||!data?.refresh_token)throw new Error('Не удалось получить сессию. Попробуйте войти снова.');
 revision++;ready=false;syncPromise=null;
 storeSession(receivedSession(data));
 const generation=revision;
 const account=await call('/auth/v1/user',{authorized:true});
 if(generation!==revision)throw new Error('Учётная запись изменилась. Повторите вход.');
 user=account;
 if(!readJSON(guestKey))localStorage.setItem(guestKey,JSON.stringify(loadSettings()));
 tell('Вход выполнен. Загружаем настройки…');
 await syncAccount();
}
export async function initCloud(){
 if(initialized)return;initialized=true;
 // Подтверждение почты возвращает токены во фрагменте URL; убираем их из адреса.
 const params=new URLSearchParams(location.hash.slice(1));
 const redirected=params.has('access_token')?{access_token:params.get('access_token'),refresh_token:params.get('refresh_token'),expires_in:Number(params.get('expires_in'))}:null;
 const redirectError=params.get('error_description');
 if(redirected||redirectError)history.replaceState(null,'',location.pathname+location.search+'#/account');
 try{
  const response=await fetch('/api/cloud/config',{cache:'no-store',signal:AbortSignal.timeout(8000)});
  if(!response.ok)throw new Error('Перезапустите приложение, чтобы включить облачный профиль.');
  config=await response.json();
  if(!config.enabled){tell('Облачное подключение не настроено. Добавьте публичные параметры Supabase в .env и перезапустите приложение.',true);return;}
  if(redirectError){tell(redirectError,true);return;}
  session=readJSON(sessionKey());
  if(redirected)await acceptSession(redirected);
  else if(session?.refresh_token){
   const generation=revision,account=await call('/auth/v1/user',{authorized:true});
   if(generation!==revision)return;
   user=account;
   if(!readJSON(guestKey))localStorage.setItem(guestKey,JSON.stringify(loadSettings()));
   await syncAccount();
  }else tell('Войдите, чтобы сохранять профиль и настройки между устройствами.');
 }catch(err){tell(err.message,true);}
 finally{notify();}
}
export function accountPage(){return `<div class="page-heading"><div><div class="eyebrow"><span></span>ВАШЕ ПРОСТРАНСТВО</div><h1>Облачный профиль</h1><p>Ваше имя, оформление и параметры исследования – между устройствами.</p></div></div><div id="cloud-account"></div>`;}
export function mountAccount(){
 const host=document.querySelector('#cloud-account');
 const avatar=document.querySelector('#account-avatar');
 if(avatar){avatar.textContent=user?(profile?.display_name||user.email||'П').slice(0,1).toUpperCase():'Л';avatar.title=user?user.email:'Облачный профиль';}
 if(!host)return;
 const notice=`<div class="notice ${error?'error':''}" role="status">${esc(message)}</div>`;
 const localNote='<p class="cloud-local-note">В облаке хранятся профиль и настройки. Изображения, датасеты и результаты анализа доступны на компьютере, где запущено приложение.</p>';
 const disabled=busy||!config?.enabled?'disabled':'';
 if(!user){host.innerHTML=`<div class="cloud-layout"><section class="panel glass-panel cloud-auth"><div class="tabs"><button type="button" class="tab-button ${mode==='login'?'active':''}" data-cloud-action="login-tab">Вход</button><button type="button" class="tab-button ${mode==='register'?'active':''}" data-cloud-action="register-tab">Регистрация</button></div>${notice}<form id="cloud-auth-form">${mode==='register'?'<label class="field">Ваше имя<input name="display_name" autocomplete="nickname" maxlength="80" required placeholder="Как к вам обращаться"></label>':''}<label class="field">Почта<input type="email" name="email" autocomplete="username" maxlength="254" required placeholder="you@example.com"></label><label class="field">Пароль<input type="password" name="password" autocomplete="${mode==='register'?'new-password':'current-password'}" ${mode==='register'?'minlength="8"':''} maxlength="128" required placeholder="${mode==='register'?'Не менее 8 символов':'Ваш пароль'}"></label><button class="button primary" type="submit" ${disabled}>${busy?'Подождите…':mode==='register'?'Создать аккаунт':'Войти'}</button></form>${error?'<button type="button" class="button cloud-retry" data-cloud-action="retry">Повторить подключение</button>':''}</section><section class="panel glass-panel cloud-about"><span class="cloud-symbol" aria-hidden="true">☁</span><h2>Настройки, которые всегда с вами</h2><p>Войдите под одной учётной записью, чтобы переносить оформление, размер галереи и параметры поиска сходства.</p>${localNote}<a class="button" href="#/datasets">Продолжить локально</a></section></div>`;}
 else host.innerHTML=`<div class="cloud-layout"><section class="panel glass-panel"><div class="cloud-profile-heading"><span class="cloud-profile-avatar">${esc((profile?.display_name||user.email||'П').slice(0,1).toUpperCase())}</span><div><h2>${esc(profile?.display_name||'Ваш профиль')}</h2><p>${esc(user.email)}</p></div></div>${notice}<form id="cloud-profile-form"><label class="field">Имя профиля<input name="display_name" value="${esc(profile?.display_name||user.user_metadata?.display_name||'')}" minlength="1" maxlength="80" autocomplete="nickname" required></label><button class="button primary" type="submit" ${disabled}>Сохранить профиль</button></form><div class="cloud-profile-actions"><button class="button" type="button" data-cloud-action="sync" ${disabled}>Синхронизировать настройки</button><button class="button" type="button" data-cloud-action="logout" ${busy?'disabled':''}>Выйти</button></div></section><section class="panel glass-panel cloud-about"><span class="cloud-symbol" aria-hidden="true">☁</span><h2>${ready?'Ваше пространство синхронизировано':'Облачное пространство'}</h2><p>После входа приложение получает настройки из облака. Изменения на экране настроек отправляются автоматически при сохранении.</p><a class="button" href="#/settings">Открыть настройки</a>${localNote}<p class="cloud-local-note">Для получения изменений с другого устройства нажмите «Синхронизировать настройки».</p></section></div>`;
}
window.addEventListener('vds-cloud-change',mountAccount);
window.addEventListener('online',()=>{if(user&&!busy)syncAccount().catch(()=>{});});
window.addEventListener('storage',async event=>{
 if(!config?.enabled||event.key!==sessionKey())return;
 const next=readJSON(sessionKey()),previous=user?.id;
 session=next;
 if(!next){revision++;user=null;profile=null;ready=false;syncPromise=null;applySettings(readJSON(guestKey)||{});localStorage.removeItem(guestKey);tell('Вы вышли из профиля в другой вкладке.');}
 else if(next.user_id!==previous){revision++;profile=null;ready=false;syncPromise=null;try{user=await call('/auth/v1/user',{authorized:true});await syncAccount();}catch(err){tell(err.message,true);}}
});
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-cloud-action]');if(!button||busy)return;
 const action=button.dataset.cloudAction;
 if(action.endsWith('-tab')){mode=action==='register-tab'?'register':'login';mountAccount();return;}
 busy=true;mountAccount();
 try{
  if(action==='retry'){initialized=false;await initCloud();}
  else if(action==='sync')await syncAccount();
  else if(action==='logout'){
   let remoteError=false;
   try{await call('/auth/v1/logout?scope=local',{method:'POST',authorized:true});}catch{remoteError=true;}
   revision++;storeSession(null);user=null;profile=null;ready=false;syncPromise=null;
   applySettings(readJSON(guestKey)||{});localStorage.removeItem(guestKey);
   tell(remoteError?'Вы вышли на этом устройстве. Supabase не подтвердил завершение удалённой сессии.':'Вы вышли из облачного профиля. Локальная работа доступна.');
  }
 }catch(err){tell(err.message,true);}finally{busy=false;mountAccount();}
});
document.addEventListener('submit',async event=>{
 const form=event.target;if(!['cloud-auth-form','cloud-profile-form'].includes(form.id))return;
 event.preventDefault();if(busy)return;
 const data=new FormData(form);const activeMode=mode;busy=true;mountAccount();
 try{
  if(form.id==='cloud-auth-form'){
   const email=String(data.get('email')).trim(),password=String(data.get('password'));
   if(activeMode==='register'){
    const displayName=String(data.get('display_name')).trim();
    if(!displayName)throw new Error('Укажите имя профиля.');
    const result=await call('/auth/v1/signup?redirect_to='+encodeURIComponent(location.origin+'/'),{method:'POST',body:{email,password,data:{display_name:displayName}}});
    if(result?.access_token)await acceptSession(result);
    else{mode='login';tell('Подтвердите почту по ссылке из письма, затем войдите. Если аккаунт уже существует, используйте его пароль.');}
   }else{
    const result=await call('/auth/v1/token?grant_type=password',{method:'POST',body:{email,password}});
    await acceptSession(result);
   }
  }else{
   const name=String(data.get('display_name')).trim(),id=user?.id,generation=revision;
   if(!id)throw new Error('Войдите снова.');
   if(!name||name.length>80)throw new Error('Имя должно содержать от 1 до 80 символов.');
   const rows=await call('/rest/v1/vds_profiles?on_conflict=id',{method:'POST',authorized:true,headers:{Prefer:'resolution=merge-duplicates,return=representation'},body:{id,display_name:name}});
   if(generation===revision){profile=rows?.[0];tell('Профиль сохранён в облаке.');toast('Профиль сохранён');}
  }
 }catch(err){tell(err.message,true);}finally{busy=false;mountAccount();}
});

