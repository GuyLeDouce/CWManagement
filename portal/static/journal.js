const journal=document.querySelector('#journal');
const prefix='cw-note:'+journal.dataset.user+':'+journal.dataset.project+':';
const output=journal.querySelector('output');
const pending=()=>Object.keys(localStorage).filter(k=>k.startsWith(prefix));
let busy=false;
async function syncNotes(){
 if(busy)return;
 busy=true;
 try{
  while(pending().length){
   const key=pending()[0],data=new FormData(journal);
   data.set('key',key.slice(prefix.length));data.set('body',localStorage.getItem(key));
   data.set('author',journal.dataset.user);
   const res=await fetch(location.pathname,{method:'POST',body:data,redirect:'error'});
   if(!res.ok||!(await res.json()).saved)throw Error();
   localStorage.removeItem(key);
  }
  output.textContent='All notes synced';
 }catch{output.textContent=pending().length+' queued. Reconnect or reopen this project as the same user.'}
 finally{busy=false;}
}
journal.onsubmit=e=>{
 e.preventDefault();
 if(!journal.body.value.trim())return;
 try{localStorage.setItem(prefix+crypto.randomUUID(),journal.body.value);}
 catch{output.textContent='Storage unavailable. Copy your note before closing.';return;}
 journal.reset();syncNotes();
};
journal.querySelector('[type=button]').onclick=syncNotes;
window.addEventListener('online',syncNotes);
if(pending().length)syncNotes();
