(()=>{
const one=(s,root=document)=>root.querySelector(s), all=(s,root=document)=>[...root.querySelectorAll(s)];
const key='cedar:'+document.body.dataset.local+':';
const read=k=>{try{return localStorage.getItem(key+k)}catch{return null}};
const save=(k,v)=>{try{localStorage.setItem(key+k,v)}catch{}};
const theme=v=>document.body.classList.toggle('evening',v==='night');
theme(read('theme'));
one('[data-theme]')?.addEventListener('click',()=>{const v=document.body.classList.contains('evening')?'day':'night';save('theme',v);theme(v)});
const fee=one('.fee-editor');
if(fee){
 const f=fee.closest('form'), fields=f.elements;
 const show=()=>{
  fee.hidden=fields.type.value!=='Design Services Proposal';
  const waived=fields.waive_visit.checked;
  fields.fee.disabled=waived||fee.hidden;
  fields.continuation.disabled=fee.hidden;
  const site=waived?0:Math.round(Number(fields.fee.value)*100);
  const additional=Math.round(Number(fields.continuation.value)*100);
  const fmt=n=>(n/100).toLocaleString('en-CA',{style:'currency',currency:'CAD'});
  const total=one('#program-total',f);
  if(total)total.textContent=fmt(site+additional);
  one('output',fee).textContent=total?('On signing '+(site?fmt(site):'waived')+' · Additional design only after approval') : 'At signing '+fmt(site)+'  ·  Only if both stages are accepted '+fmt(site+additional)+' before tax';
 }; f.addEventListener('input',show);show();
}
for(const select of all('[data-assign]')){
 const target=select.form.elements.assignee;
 if(!target)continue;
 const update=()=>{const roles=select.selectedOptions[0].dataset.for.split(' ');
 for(const option of target.options)option.disabled=!!option.value&&!roles.includes(option.dataset.role);
 if(target.selectedOptions[0]?.disabled)target.value=''};
 select.addEventListener('change',update);update();
}
for(const picker of all('[data-compare]')){
 const card=picker.closest('section'), page=one('[data-page]',card),image=one('img',card);
 const draw=()=>{image.hidden=!picker.value;if(picker.value)image.src=picker.value+'?page='+Number(page.value)};
 picker.onchange=page.onchange=draw;
}
const active=document.getElementById(location.hash.slice(1));
if(active?.matches('.desk-ticket'))active.open=true;
for(const print of all('[data-print]'))print.onclick=()=>{const card=print.closest('section');card.classList.add('printing');window.print();card.classList.remove('printing')};
const dashboard=one('.cw-dashboard');
if(dashboard){
 const cards=all(':scope>section',dashboard);
 const identity=card=>one('h2',card)?.textContent.split(' · ')[0]||'';
 let order=[];try{order=JSON.parse(read('order')||'[]')}catch{}
 if(Array.isArray(order)&&order.length)cards.forEach((el,i)=>{const idx=order.indexOf(identity(el));el.style.order=idx<0?i+order.length:idx});
 for(const el of cards){
  const btn=document.createElement('button');btn.type='button';btn.textContent='↑ Move to top';btn.className='btn secondary sort-card';
  btn.onclick=()=>{const next=[el,...cards.filter(c=>c!==el).sort((a,b)=>Number(getComputedStyle(a).order)-Number(getComputedStyle(b).order))];next.forEach((c,i)=>c.style.order=i);save('order',JSON.stringify(next.map(identity)));el.scrollIntoView({block:'center'})};
  el.prepend(btn);
 }
 one('[data-arrange]').onclick=e=>e.target.textContent=dashboard.classList.toggle('arranging')?'Done':'Customize dashboard';
}
for(const input of all('input[type=file]')){
 const parent=input.closest('label');if(!parent)continue;
 parent.ondragover=e=>e.preventDefault();
 parent.ondrop=e=>{e.preventDefault();if(e.dataTransfer.files.length===1||input.multiple){input.files=e.dataTransfer.files;input.dispatchEvent(new Event('change',{bubbles:true}))}};
}
const Speech=window.SpeechRecognition||window.webkitSpeechRecognition;
if(Speech)for(const field of all('textarea[name=body]')){
 const btn=document.createElement('button');btn.type='button';btn.className='text-button';btn.textContent='Dictate notes';
 btn.onclick=()=>{const voice=new Speech();voice.lang='en-CA';voice.onresult=e=>{field.value+=(field.value?' ':'')+e.results[0][0].transcript;field.dispatchEvent(new Event('input',{bubbles:true}))};voice.start()};field.after(btn);
}
})();
(()=>{
const box=document.querySelector('[data-draft]');
if(!box)return;
const f=box.form,msg=box.closest('details').querySelector('small');
const key='cw:draft:'+document.body.dataset.local+':'+location.pathname+location.search;
function clear(){try{localStorage.removeItem(key)}catch{}box.checked=false;msg.textContent='Draft removed.'}
function save(){
 if(!box.checked)return;
 try{
  localStorage.setItem(key,JSON.stringify({title:f.elements.title.value,body:f.elements.body.value,until:Date.now()+86400000}));
  msg.textContent=navigator.onLine?'Text stored on this device.':'Offline. Text stored locally. Submit once reconnected.';
 }catch{msg.textContent='Local storage unavailable.'}
}
try{
 const data=JSON.parse(localStorage.getItem(key));
 if(data&&data.until<Date.now())clear();
 else if(data){box.closest('details').open=true;msg.textContent='A local draft is available.'}
}catch{}
f.addEventListener('input',save);
box.onchange=()=>box.checked?save():clear();
f.querySelector('[data-erase]').onclick=clear;
f.querySelector('[data-restore]').onclick=()=>{
 try{
  const data=JSON.parse(localStorage.getItem(key));
  if(data&&data.until>Date.now()){
   f.elements.title.value=data.title;f.elements.body.value=data.body;box.checked=true;msg.textContent='Restored. Review before submitting.';
  }else msg.textContent='No current draft.';
 }catch{msg.textContent='Local storage unavailable.'}
};
f.addEventListener('submit',e=>{if(!navigator.onLine){e.preventDefault();box.closest('details').open=true;msg.textContent='Offline. Enable recovery to save this text, then submit once connected.'}});
})();

document.querySelectorAll('[data-cover-picker]').forEach(picker=>{
 picker.addEventListener('change',()=>{picker.form.querySelector('.dp-thumb').src=picker.selectedOptions[0].dataset.src})
})

document.querySelectorAll('.dp-try [data-outcome]').forEach(button=>{
 button.addEventListener('click',()=>{button.closest('.dp-try').querySelector('output').textContent=button.dataset.outcome})
})
