(async()=>{
 const form=document.querySelector('#journal'),output=form.querySelector('output');
 const button=form.querySelector('.btn');
 if(!form.dataset.project){
  const [pid,user]=location.hash.slice(1).split('/');
  if(![pid,user].every(s=>/^[a-f0-9]{32}$/.test(s)))return;
  form.dataset.project=pid;form.dataset.user=user;
  const name=localStorage.getItem('cw-kit:'+pid+':'+user);
  if(!name)return;
  const info=JSON.parse(name);
  document.querySelector('#site').textContent=info.name;
  for(const o of [...form.elements.kind.options])if(!info.allowed.includes(o.value))o.remove();
  document.querySelector('#return').href='/p/'+pid+'/exchange';
 }
 const {project,user}=form.dataset, path='/p/'+project+'/exchange',prefix='cw-note:'+user+':'+project+':';
 button.disabled=true;
 if(form.dataset.name && 'serviceWorker' in navigator){
  navigator.serviceWorker.register('/static/field-sw.js').then(async reg=>{
   const worker=reg.installing||reg.waiting;
   if(worker && worker.state!=='activated')await new Promise(resolve=>worker.addEventListener('statechange',()=>{if(worker.state==='activated')resolve()}));
   localStorage.setItem('cw-kit:'+project+':'+user,JSON.stringify({name:form.dataset.name,allowed:[...form.elements.kind.options].map(o=>o.value)}));
   document.querySelector('#kit').hidden=false;
  }).catch(()=>{});
 }
 function read(request){return new Promise((resolve,reject)=>{request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error)})}
 const open=indexedDB.open('cw-field',1);
 open.onupgradeneeded=()=>open.result.createObjectStore('queue');
 const db=await read(open);
 async function write(key,row){
  const tx=db.transaction('queue','readwrite'),store=tx.objectStore('queue');
  if(row)store.put(row,key);else store.delete(key);
  return new Promise((resolve,reject)=>{tx.oncomplete=resolve;tx.onabort=reject});
 }
 const store=()=>db.transaction('queue').objectStore('queue');
 const keys=()=>read(store().getAllKeys(IDBKeyRange.bound(prefix,prefix+'~')));
 for(const key of Object.keys(localStorage).filter(k=>k.startsWith(prefix))){
  await write(key,{kind:'Field note',body:localStorage.getItem(key)});localStorage.removeItem(key);
 }
 const synced='cw-last:'+user+':'+project;
 const displaySync=()=>{const last=localStorage.getItem(synced);output.textContent=last?'Last upload · '+new Date(last).toLocaleString():'No pending uploads'};
 displaySync();
 let busy=false;
 async function sync(){
  if(busy)return;
  busy=true;
  try{
   if(!(await keys()).length){displaySync();return}
   const session=await fetch(path+'?export=session',{redirect:'error',cache:'no-store'}).then(r=>r.json());
   if(session.user!==user)throw Error();
   let key;
   while((key=(await keys())[0])){
    const row=await read(store().get(key));if(!row)continue;
    const data=new FormData();
    for(const [k,v] of Object.entries({...row,key:key.slice(prefix.length),action:'note',author:user,_csrf:session.csrf}))data.set(k,v);
    const res=await fetch(path,{method:'POST',body:data,redirect:'error'});
    if(!res.ok||!(await res.json()).saved)throw Error();
    await write(key);
   }
   localStorage.setItem(synced,new Date().toISOString());displaySync();
  }catch{output.textContent=(await keys()).length+' queued. Reconnect or sign back in as the same user and retry.'}
  finally{busy=false}
 }
 form.onsubmit=async e=>{
  e.preventDefault();
  const body=form.elements.body.value.trim(),photo=form.elements.photo.files[0];
  if(!body)return;
  if(photo){
   const sig=Array.from(new Uint8Array(await photo.slice(0,12).arrayBuffer())).map(n=>n.toString(16).padStart(2,'0')).join('');
   const ok=/\.jpe?g$/i.test(photo.name)&&sig.startsWith('ffd8')||/\.png$/i.test(photo.name)&&sig.startsWith('89504e470d0a1a0a')||/\.webp$/i.test(photo.name)&&/^52494646........57454250/.test(sig);
   if(!ok||photo.size>20*1024*1024){output.textContent='Choose a JPEG, PNG or WebP up to 20 MB.';return}
  }
  button.disabled=true;
  try{await write(prefix+crypto.randomUUID(),{kind:form.elements.kind.value,body,...(photo?{photo}:{})});form.reset();sync()}
  catch{output.textContent='Unable to save locally. Copy your text before leaving.'}
  finally{button.disabled=false}
 };
 form.querySelector('[type=button]').onclick=sync;
 window.addEventListener('online',sync);
 button.disabled=false;
 if((await keys()).length)sync();
})().catch(()=>{document.querySelector('#journal output').textContent='Storage unavailable. Use the online Job Log.'});
