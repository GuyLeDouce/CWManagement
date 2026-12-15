(()=>{
 const plan=document.getElementById('takeoff')
 const initial=document.currentScript.dataset.version
 let edited=false
 if(!plan)document.addEventListener('input',()=>edited=true)
 const safe=()=>plan?plan.canRefresh?.():!edited
 const version=()=>plan?plan.roomVersion?.():initial
 async function check(){
  if(document.hidden||!safe())return
  const before=version(),url=new URL(location.href)
  url.searchParams.set('check','1')
  try{
   const response=await fetch(url,{cache:'no-store'})
   if(!response.ok)return
   const remote=await response.json()
   if(remote.version&&remote.version!==before&&version()===before&&safe())location.reload()
  }catch{/* Keep local work visible while offline. */}
 }
 document.addEventListener('visibilitychange',check)
 window.addEventListener('pageshow',e=>{if(e.persisted)check()})
})()
