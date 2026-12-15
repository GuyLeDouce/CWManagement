(()=>{
'use strict'
const $=k=>document.getElementById(k), app=$('takeoff'), cfg=JSON.parse(app.dataset.payload), sheet=cfg.sheet
app.removeAttribute('data-payload')
const esc=v=>String(v??'').replace(/[&<>"']/g,k=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[k]))
const price=n=>(n/100).toLocaleString('en-CA',{currency:'CAD',style:'currency'})
const dist=(p,q)=>Math.hypot(p[0]-q[0],p[1]-q[1])
const line=k=>['Interior wall','Exterior wall','Linear takeoff'].includes(k)
const custom=k=>cfg.extra.includes(k)
const tell=(s,bad=false)=>{$('say').textContent=s;$('say').className=bad?'warn':''}
async function post(action,form=new FormData()){
 form.set('version',cfg.version);form.set('action',action);form.set('_csrf',app.dataset.csrf)
 const res=await fetch(location.href,{method:'POST',body:form})
 if(!res.headers.get('content-type')?.includes('application/json'))throw Error('Request failed. Check file size or sign in again.')
 const out=await res.json()
 if(!res.ok)throw Error(out.error||'Save failed.')
 return out
}
$('upload').onclick=()=>$('filebox').showModal()
$('cancel').onclick=()=>$('filebox').close()
$('fileform').onsubmit=async e=>{
 e.preventDefault()
 const form=new FormData(e.target)
 e.submitter.disabled=true
 $('uploadStatus').textContent='Reading drawing…'
 try{location.assign((await post('upload',form)).url)}
 catch(err){$('uploadStatus').textContent=err.message;e.submitter.disabled=false}
}
app.canRefresh=()=>!app.querySelector('dialog[open]')
app.roomVersion=()=>cfg.version
if(!sheet){$('start').onclick=$('upload').onclick;return}
let geom=sheet.geom,tool='Select',sel='',marker=-1,history=[],future=[],points=[],hover=null,drag=null,totals={},dirty=false,timer,serial=0,queue=Promise.resolve(),z=1,ox=0,oy=0
app.canRefresh=()=>!dirty&&!points.length&&!drag&&!placing&&!app.querySelector('dialog[open],input:focus,select:focus')
const cv=$('plan'),ctx=cv.getContext('2d'),img=new Image(),current=()=>geom.shapes.find(s=>s.id===sel)
const factor=()=>geom.scale?geom.scale.feet/dist(...geom.scale.points):0
const project=p=>[p[0]*z+ox,p[1]*z+oy]
const unique=()=>crypto.randomUUID().replaceAll('-','')
let placing=''
app.querySelector('a[href="'+cfg.roomsUrl+'"]').onclick=async e=>{
 e.preventDefault()
 if(dirty)await request('save')
 location.assign(cfg.roomsUrl)
}
const roomFor=id=>Object.entries(cfg.spaces).find(([k,r])=>r.sheet===cfg.sid&&r.shape===id)
const available=()=>Object.entries(cfg.spaces).filter(([k,r])=>!r.sheet&&r.floor===sheet.floor&&!geom.shapes.some(s=>s.place===k))
function place(s,key){
 const r=cfg.spaces[key]
 Object.assign(s,{place:key,name:r.name,kind:r.kind,height:r.inputs.height||'',inputs:{...r.inputs},heated:r.heated,shower:r.shower})
 for(const k of ['area','perimeter','height'])delete s.inputs[k]
}
function shelf(){
 const box=$('roomShelf')
 if(!box)return
 const entries=Object.entries(cfg.spaces)
 box.previousElementSibling.textContent='Project rooms · '+entries.length
 if(!entries.length){box.textContent='Saved room traces appear in Rooms & spaces.';return}
 entries.sort((a,b)=>Number(b[1].floor===sheet.floor)-Number(a[1].floor===sheet.floor)||a[1].name.localeCompare(b[1].name))
 const active=roomFor(sel)?.[0]||placing||box.querySelector('select')?.value||cfg.focus
 box.innerHTML='<select aria-label="Project room">'+entries.map(([k,r])=>'<option value="'+esc(k)+'" '+(active===k?'selected':'')+'>'+esc(r.floor+' · '+r.name+(r.sheet?' · On plan':' · Unplaced'))+'</option>').join('')+'</select><small></small><button></button><a>Room details →</a>'
 const q=box.querySelector('select'),btn=box.querySelector('button'),link=box.querySelector('a')
 q.onchange=()=>{
  const key=q.value,r=cfg.spaces[key],v=r.inputs
  link.href=cfg.roomsUrl+'?room='+key
  let info=box.querySelector('details')
  if(!info){info=document.createElement('details');box.append(info)}
  info.innerHTML='<summary>Room parameters</summary>'+Object.entries(v).filter(([k,x])=>cfg.measures[k]&&x!=='').map(([k,x])=>'<div>'+esc(cfg.measures[k])+' · '+esc(x)+'</div>').join('')+'<p>'+esc(r.kind)+(r.heated?' · Heated floor':'')+(r.shower!=='None'?' · '+esc(r.shower)+' shower':'')+'</p><p>'+esc(r.parts.join(' · '))+'</p>'+Object.entries(r.overrides).filter(([k,x])=>x).map(([k,x])=>'<div>'+esc(k)+' · '+esc(x)+'</div>').join('')
  const other=r.floor!==sheet.floor
  box.querySelector('small').textContent=[v.area?v.area+' SF':v.length&&v.width?v.length+' × '+v.width+' ft':'',v.height?v.height+' ft high':'',v.doors?v.doors+' doors':'',v.windows?v.windows+' windows':'',r.scope?'Review estimate in Rooms & spaces':''].filter(Boolean).join(' · ')
  btn.textContent=r.sheet?'Show on plan':other?'Choose '+r.floor+' drawing':placing===key?'Cancel placement':'Trace this room'
  btn.onclick=async()=>{
   if(r.sheet===cfg.sid){placing='';mode('Select');choose(r.shape);fit();return}
   if(r.sheet||other){
    if(dirty)await request('save')
    const next=r.sheet||cfg.choices.find(c=>c.floor===r.floor&&!c.compare)?.id
    if(next)location.assign(location.pathname+'?sheet='+next+'&room='+key)
    else{$('fileform').elements.floor.value=r.floor;$('upload').click()}
    return
   }
   if(placing===key){placing='';points=[];mode('Select');shelf();return}
   if(!factor())return tell('Calibrate the drawing first.',true)
   if(points.length)return tell('Finish or cancel the current outline first.',true)
   placing=key;choose('');mode('Room');tell('Trace '+r.name+' · the outline replaces its area and perimeter. Click the first corner to finish.')
  }
 }
 q.onchange()
 link.onclick=async e=>{e.preventDefault();if(dirty)await request('save');location.assign(link.href)}
}
function metrics(s){
 const f=factor(),p=s.points
 let length=0,area=0
 p.forEach(([x,y],i)=>{
  const q=p[(i+1)%p.length]
  if(i<p.length-1||!line(s.kind))length+=dist([x,y],q)
  area+=x*q[1]-q[0]*y
 })
 const sf=line(s.kind)?0:Math.abs(area)*f*f/2*(s.kind==='Roof plane'?Math.hypot(1,(s.pitch||0)/12):1)
 return {area:sf,length:length*f,label:(sf?sf.toFixed(1)+' SF · ':'')+(length*f).toFixed(1)+' LF'}
}
const coord=e=>{const rect=cv.getBoundingClientRect();return [(e.clientX-rect.left-ox)/z,(e.clientY-rect.top-oy)/z]}
function clamp(p){return [Math.max(0,Math.min(sheet.width,p[0])),Math.max(0,Math.min(sheet.height,p[1]))]}
function nearest(p,pts){
 let best=null,r=11/z
 for(const q of pts){const n=dist(p,q);if(n<r){r=n;best=q}}
 return best
}
function snapped(e,skip){
 let p=clamp(coord(e))
 const last=points.at(-1)
 if($('snap').checked&&!e.altKey){
  const candidates=geom.shapes.flatMap(s=>s.points).filter(x=>x!==skip)
  const corner=nearest(p,[...points,...candidates])||nearest(p,cfg.sheet.anchors)
  if(corner)return [...corner]
  if(last){if(Math.abs(last[0]-p[0])*z<7)p[0]=last[0];if(Math.abs(last[1]-p[1])*z<7)p[1]=last[1]}
 }
 if(e.shiftKey&&last)p[Math.abs(last[0]-p[0])<Math.abs(last[1]-p[1])?0:1]=last[Math.abs(last[0]-p[0])<Math.abs(last[1]-p[1])?0:1]
 return p.map(x=>Math.round(x*100)/100)
}
function path(pts,closed){
 ctx.beginPath()
 pts.forEach((p,i)=>i?ctx.lineTo(...project(p)):ctx.moveTo(...project(p)))
 if(closed)ctx.closePath()
}
function badge(p,t,c){
 const [x,y]=project(p)
 ctx.font='600 12px system-ui'
 const w=ctx.measureText(t).width+14
 ctx.fillStyle=c;ctx.fillRect(x-w/2,y-11,w,22)
 ctx.fillStyle='white';ctx.textAlign='center';ctx.fillText(t,x,y+4)
}
function dot(p,c){
 ctx.beginPath();ctx.arc(...project(p),5,0,Math.PI*2);ctx.fillStyle='white';ctx.fill()
 ctx.lineWidth=2;ctx.strokeStyle=c;ctx.stroke()
}
const edits={
 'Cut corner':'Move inside the room to preview a rectangular cut at the nearest corner. Click to apply. Esc cancels.',
 'Add corner':'Click a wall to insert a corner, then drag the new dot into place.',
 'Remove corner':'Click a corner to join the two adjacent walls. Esc cancels.'
}
function validOutline(pts){
 const side=([x,y],[u,v],[a,b])=>(u-x)*(b-y)-(v-y)*(a-x)
 const n=pts.length
 let area=0
 for(let i=0;i<n;i++){
  const a=pts[i],b=pts[(i+1)%n]
  area+=a[0]*b[1]-a[1]*b[0]
  if(dist(a,b)<.01)return false
  for(let j=i+2;j<n;j++){
   if(!i&&j===n-1)continue
   const c=pts[j],d=pts[(j+1)%n]
   if(side(a,b,c)*side(a,b,d)<=0&&side(c,d,a)*side(c,d,b)<=0&&
    [0,1].every(k=>Math.max(Math.min(a[k],b[k]),Math.min(c[k],d[k]))<=Math.min(Math.max(a[k],b[k]),Math.max(c[k],d[k]))))return false
  }
 }
 return Math.abs(area)>.01
}
function editPreview(s,p){
 if(!s||!p||line(s.kind)||totals[s.id]?.published)return
 const pts=s.points.slice(),n=pts.length
 let index=-1,point,best=Infinity
 if(tool==='Remove corner'){
  point=nearest(p,pts)
  if(!point||n<=3)return
  pts.splice(pts.indexOf(point),1)
 }else if(tool==='Add corner'){
  for(let i=0;i<n;i++){
   const a=pts[i],b=pts[(i+1)%n]
   const t=((p[0]-a[0])*(b[0]-a[0])+(p[1]-a[1])*(b[1]-a[1]))/dist(a,b)**2
   const q=a.map((v,k)=>v+t*(b[k]-v))
   if(t>0&&t<1&&dist(p,q)<best&&dist(p,q)*z<=13){best=dist(p,q);index=i;point=q}
  }
  if(index<0)return
  pts.splice(index+1,0,point)
 }else{
  // Project the new inside corner onto both perpendicular wall segments.
  let cut
  for(let i=0;i<n;i++){
   const a=pts[(i+n-1)%n],b=pts[i],c=pts[(i+1)%n]
   const u=a.map((x,k)=>x-b[k]),v=c.map((x,k)=>x-b[k])
   const dot=(x,y)=>x[0]*y[0]+x[1]*y[1]
   if(Math.abs(dot(u,v))>.025*dist(a,b)*dist(b,c))continue
   const w=p.map((x,k)=>x-b[k]),t=dot(w,u)/dot(u,u),r=dot(w,v)/dot(v,v)
   if(t<=0||t>=1||r<=0||r>=1||dist(b,p)>=best)continue
   cut=[b.map((x,k)=>x+t*u[k]),p,b.map((x,k)=>x+r*v[k])]
   best=dist(b,p);index=i
  }
  if(!cut)return
  pts.splice(index,1,...cut);point=p
  if(metrics({...s,points:pts}).area>=metrics(s).area)return
 }
 if(pts.length<=100&&validOutline(pts))return {pts,point}
}
function draw(){
 const ratio=window.devicePixelRatio||1
 ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,cv.width,cv.height)
 if(img.naturalWidth)ctx.drawImage(img,ox,oy,sheet.width*z,sheet.height*z)
 const layer=$('layer').value
 if(layer==='Drawing only')return
 for(const s of geom.shapes){
  const v=totals[s.id],active=sel===s.id
  const color=layer==='Missing prices'&&v?.missing?'#b44e12':active?'#00767c':line(s.kind)?'#8e5b26':'#2a5980'
  path(s.points,!line(s.kind));ctx.lineWidth=active?3:2;ctx.strokeStyle=color;ctx.stroke()
  if(!line(s.kind)){ctx.fillStyle=color+(active?'38':'18');ctx.fill()}
  const center=s.points.reduce((a,p)=>[a[0]+p[0]/s.points.length,a[1]+p[1]/s.points.length],[0,0])
  const extra=!v?'':layer==='Pricing'?' · '+price(v.sell)+(v.missing?'*':''):layer==='Selections'?' · '+v.selections+' choices':layer==='Missing prices'?' · '+v.missing+' open':''
  badge(center,s.name+extra,color)
  if(active)for(const p of s.points)dot(p,color)
  s.marks.forEach((m,i)=>{
   const color=active&&i===marker?'#bf5411':electrical(m.kind)?'#125788':'#673f89'
   if(m.ends){
    path(m.ends,false);ctx.lineWidth=4;ctx.strokeStyle=color;ctx.stroke()
    if(active)m.ends.forEach(p=>dot(p,color))
   }
   badge(m.at,m.ends?(m.w/12).toFixed(2)+' LF':symbol(m)+(electrical(m.kind)?'':i+1),color)
  })
 }
 if(geom.scale){
  const pts=geom.scale.points
  path(pts,false);ctx.lineWidth=2;ctx.strokeStyle='#b25313';ctx.stroke()
  for(const p of pts)dot(p,'#b25313')
 }
 if(points.length){
  const arr=hover?[...points,hover]:points
  path(arr,false);ctx.lineWidth=2;ctx.strokeStyle='#087984';ctx.setLineDash([6,4]);ctx.stroke();ctx.setLineDash([])
  points.forEach(p=>dot(p,'#00828a'))
  if(hover&&factor())badge(hover,(dist(points.at(-1),hover)*factor()).toFixed(2)+' ft','#102e46')
 }
 if(edits[tool]){
  const preview=editPreview(current(),hover)
  if(preview){
   path(preview.pts,true);ctx.strokeStyle='#bd4816';ctx.lineWidth=3;ctx.setLineDash([6,3]);ctx.stroke();ctx.setLineDash([])
   dot(preview.point,'#bd4816')
   badge([preview.point[0],preview.point[1]-24/z],metrics({...current(),points:preview.pts}).label,'#123347')
  }
 }else if(hover&&tool!=='Select'&&tool!=='Pan')dot(hover,'#d96b29')
}
function fit(){
 z=Math.min((cv.clientWidth-24)/sheet.width,(cv.clientHeight-24)/sheet.height)
 ox=(cv.clientWidth-sheet.width*z)/2;oy=(cv.clientHeight-sheet.height*z)/2
 draw()
}
new ResizeObserver(()=>{cv.width=cv.clientWidth*devicePixelRatio;cv.height=cv.clientHeight*devicePixelRatio;fit()}).observe(cv)
img.onload=fit;img.onerror=()=>tell('Drawing unavailable or changed. Please add a new sheet.',true);img.src=cfg.image
function zoom(scale,p=[cv.clientWidth/2,cv.clientHeight/2]){
 const next=Math.min(24,Math.max(.02,z*scale))
 ox=p[0]-(p[0]-ox)*next/z;oy=p[1]-(p[1]-oy)*next/z;z=next;draw()
}
cv.onwheel=e=>{e.preventDefault();zoom(e.deltaY>0?.84:1.19,[e.offsetX,e.offsetY])}
$('plus').onclick=()=>zoom(1.3);$('minus').onclick=()=>zoom(1/1.3);$('fit').onclick=fit
$('layer').onchange=draw
function summary(){
 const all=Object.values(totals)
 if(sheet.compare){
  const old=Object.values(sheet.before)
  const sum=(rows,k)=>rows.reduce((n,v)=>n+v[k],0)
  $('difference').textContent=geom.scale?'Known price change '+price(sum(all,'sell')-sum(old,'sell'))+' · '+sum(old,'missing')+' previously unpriced · '+sum(all,'missing')+' now unpriced':''
 }
 $('price').textContent=price(all.reduce((n,v)=>n+v.sell,0))
 $('unpriced').textContent=all.reduce((n,v)=>n+v.missing,0)+' unpriced · '+all.filter(v=>v.errors.length).length+' need inputs'
 const v=totals[sel],target=$('details')
 if(v&&target)target.innerHTML=(v.published?'<strong>Published · locked</strong>':v.delta===null?'':'<div class="quantity">Change from builder<br>'+price(v.delta)+' · '+v.deltaArea.toFixed(1)+' SF</div>')+'<strong>'+price(v.sell)+' before tax</strong><small>Cost '+price(v.cost)+' · '+v.selections+' selections</small>'+v.errors.map(t=>'<div class="warn">'+esc(t)+'</div>').join('')+'<details><summary>Quantities · '+v.lines.length+' lines</summary>'+v.lines.map(l=>'<div class="costrow">'+esc(l.name)+'<br>'+l.qty+' '+esc(l.unit)+' · '+(l.priced?price(l.cost):'Unpriced')+'</div>').join('')+'</details><details><summary>Review notes ('+v.flags.length+')</summary>'+v.flags.map(f=>'<p>'+esc(f)+'</p>').join('')+'</details>'
 draw()
}
function request(action){
 clearTimeout(timer)
 const tick=++serial,raw=JSON.stringify(geom)
 queue=queue.catch(()=>{}).then(async()=>{
  const data=new FormData();data.set('geometry',raw)
  const out=await post(action,data)
  cfg.version=out.version;sheet.links=out.links
  if(tick!==serial)return
  totals=out.summary;dirty=false;cfg.spaces=out.spaces;shelf()
  if(totals[sel]?.published)panel()
  const linked=roomFor(sel)?.[1]
  if(linked?.scope&&marker===-1){
   const input=app.querySelector('[data-field=name]')
   if(input)input.disabled=true
  }
  $('syncstate').textContent=sheet.compare?'Comparison only · saved':action==='sync'?'Builder drafts updated':'Tracing saved · update drafts to apply changes'
  summary()
  if(action==='sync')location.assign(out.reviewRoom?cfg.roomsUrl+'?room='+out.reviewRoom+'&review=1':cfg.guide)
 })
 queue.catch(err=>{tell(err.message,true);$('syncstate').textContent='Changes not saved';$('studio').inert=false})
 return queue
}
function remember(){history.push(structuredClone(geom));if(history.length>60)history.shift();future=[]}
function changed(refresh=true){
 dirty=true;serial++;clearTimeout(timer);$('syncstate').textContent='Unsaved · calculating…'
 if(refresh)panel()
 draw();timer=setTimeout(()=>request('save'),600)
}
function restore(from,to){
 if(!from.length)return
 to.push(geom);geom=from.pop();if(!current())sel='';marker=-1;points=[];mode('Select');$('floorHeight').value=geom.height;changed()
}
$('undo').onclick=()=>{if(points.length){points.pop();draw()}else restore(history,future)}
$('redo').onclick=()=>restore(future,history)
$('save').onclick=()=>request('save')
$('sync').onclick=()=>{
 if(points.length)return tell('Finish or cancel the active trace first.',true)
 if(!confirm('Update internal drafts from this sheet? Changed measurements and traced opening details replace those fields in linked drafts. Review before publishing.'))return
 $('studio').inert=true;request('sync')
}
$('sheets').onchange=async e=>{const id=e.target.value;if(dirty)await request('save');location.assign(location.pathname+'?sheet='+id)}
$('floorHeight').value=geom.height
$('floorHeight').onchange=e=>{remember();geom.height=e.target.value;changed()}
window.addEventListener('beforeunload',e=>{if(dirty||points.length){e.preventDefault();e.returnValue=true}})
function choose(id,i=-1){sel=id;marker=i;panel();draw()}
const types={Light:['Ceiling light','Pot light','Ceiling fan','Fan with light'],Switch:['Single','Double'],Receptacle:['Duplex'],Door:['Single swing','Double swing','Pocket','Sliding barn','French','Custom'],Window:['Fixed','Casement','Awning','Single hung','Double hung','Single slider','Double slider','Tilt and turn','Specialty','Combination','Custom'],Closet:['Reach-in','Double reach-in','Walk-in','Wardrobe','Custom'],'Feature wall':['Accent paint','Wallpaper','Horizontal shiplap','Vertical shiplap','Tongue and groove','Board and batten','Decorative mouldings','Wood slat panels','Reclaimed wood','Stone veneer','Brick veneer','Custom']}
const review=$('reviewScan')
let scanCache
$('dismissScan').onclick=()=>review.close()
$('scan').onclick=()=>scanRooms()
async function scanRooms(at){
 if(!factor())return tell('Set the scale using a known dimension first.',true)
 if(points.length)return tell('Finish or cancel your trace first.',true)
 const list=$('scanList'),apply=$('applyScan')
 list.textContent='Reading walls and openings…';apply.disabled=true;$('scanCount').textContent=''
 review.showModal()
 let matches
 try{
  await img.decode()
  await new Promise(r=>setTimeout(r,50))
  const version=JSON.stringify([factor(),geom.shapes.map(s=>[s.kind,s.points])])
  if(scanCache?.version!==version)scanCache={version,matches:recognizeRooms(img,sheet,factor(),cfg.recipes,geom.shapes)}
  matches=scanCache.matches
  if(!review.open)return
  if(at){
   const [x,y]=at
   matches=matches.filter(({box:[a,b,c,d]})=>x>=a&&x<=c&&y>=b&&y<=d).slice(0,1)
   if(!matches.length){
    review.close()
    tell('No new room found here. Click a room label, use Scan rooms, or trace with Room.',true)
    return
   }
  }
 }catch(e){list.textContent='Could not scan this drawing. Use Room to trace manually.';return}
 list.replaceChildren()
 if(!matches.length){list.textContent='No additional rectangular spaces found. Trace irregular or open rooms with Room.';return}
 const cards=matches.map(({box,kind,label,openings,printed,weak,warning})=>{
  const [a,b,c,d]=box,W=c-a,H=d-b,f=factor()
  const card=document.createElement('div')
  card.className='scanRoom'
  card.innerHTML='<canvas width="540" height="330"></canvas><div><strong>'+esc(label||'Unmatched space')+'</strong><br>'+ (W*f).toFixed(2)+' × '+(H*f).toFixed(2)+' ft · '+(W*H*f*f).toFixed(1)+' SF<select required aria-label="Room template"><option value="">Skip room</option>'+cfg.recipes.map(k=>'<option>'+esc(k)+'</option>').join('')+'</select>'+openings.map((g,i)=>'<select aria-label="Opening '+(i+1)+'"><option value="">'+(i+1)+' · '+g.width+'″ gap · Skip</option><option value="Door">'+(i+1)+' · Door '+g.width+'″ × 80″</option><option value="Window">'+(i+1)+' · Window '+g.width+'″ × 48″</option></select>').join('')+'</div>'
  list.append(card)
  const [select,...marks]=card.querySelectorAll('select')
  if(!sheet.compare)for(const [k,r] of available())select.add(new Option('Existing · '+r.name,'@'+k))
  select.value=weak?'':kind||''
  const exact=available().filter(([,r])=>r.name.toLowerCase().replace(/#/g,'')===label.toLowerCase())
  if(!sheet.compare&&exact.length===1&&!weak)select.value='@'+exact[0][0]
  if(at&&placing&&!weak)select.value='@'+placing
  if(printed||weak){
   const note=document.createElement('small')
   note.textContent=(printed?'Printed dimensions · '+printed+' · ':'')+(warning|| (weak?'Check open edges and offsets. Choose a template to include.':'Check against the plan before adding.'))
   select.before(document.createElement('br'),note)
  }
  const pen=card.querySelector('canvas').getContext('2d'),k=Math.min(470/W,260/H)
  pen.translate(270,165);pen.scale(k,k);pen.translate(-(a+c)/2,-(b+d)/2)
  pen.drawImage(img,0,0)
  pen.fillStyle='#009b9b22';pen.fillRect(a,b,W,H)
  pen.lineWidth=3/k;pen.strokeStyle='#007b80';pen.strokeRect(a,b,W,H)
  openings.forEach(({at:[x,y]},i)=>{
   pen.fillStyle='#a44412';pen.beginPath();pen.arc(x,y,16/k,0,2*Math.PI);pen.fill()
   pen.fillStyle='white';pen.font='bold '+18/k+'px sans-serif';pen.textAlign='center';pen.fillText(i+1,x,y+6/k)
  })
  return {select,marks,openings,label,printed,points:[[a,b],[c,b],[c,d],[a,d]]}
 })
 const selected=()=>cards.filter(r=>r.select.value)
 list.onchange=()=>{
  const count=selected().length
  $('scanCount').textContent=count+' of '+cards.length+' selected · '+(150-geom.shapes.length)+' spaces left'
  apply.disabled=!count||count+geom.shapes.length>150
 }
 list.onchange()
 apply.onclick=()=>{
  const added=[],taken=geom.shapes.flatMap(s=>s.marks)
  for(const row of selected()){
   const kind=row.select.value,marks=[]
   let i=1
   while([...geom.shapes,...added].some(r=>r.name===kind+' #'+i))i++
   for(const [j,el] of row.marks.entries()){
    if(!el.value)continue
    const gap=row.openings[j]
    if(taken.some(m=>['Door','Window'].includes(m.kind)&&dist(m.at,gap.at)*factor()<.85)){
     $('scanCount').textContent='Shared opening selected twice. Assign it to one room only.';return
    }
    const mark={at:gap.at,w:gap.width,h:el.value==='Door'?80:48,type:types[el.value][0],kind:el.value,frame:''}
    marks.push(mark);taken.push(mark)
   }
   const obj={id:unique(),kind,name:kind+' #'+i,points:row.points,marks,inputs:{},unit:'SF'}
   if(row.printed&&row.label){
    const name=row.label.toLowerCase().replace(/\b[a-z]/g,c=>c.toUpperCase()).replace(/^Bedroom (\d+)$/,'Bedroom #$1')
    if(![...geom.shapes,...added].some(o=>o.name.toLowerCase()===name.toLowerCase()))obj.name=name
   }
   if(kind.startsWith('@')){
    if(added.some(o=>o.place===kind.slice(1))){$('scanCount').textContent='Select each existing room once.';return}
    place(obj,kind.slice(1))
   }else if(!sheet.compare&&Object.values(cfg.spaces).some(r=>r.floor===sheet.floor&&r.name===obj.name)){
    $('scanCount').textContent='Choose Existing · '+obj.name+' or skip this space.';return
   }
   added.push(obj)
  }
  remember();geom.shapes.push(...added);sel=added[0].id;marker=-1;review.close();mode('Select');changed()
  tell('Added '+added.length+' room traces. Verify corners, opening sizes and framing before updating drafts.')
 }
}
const electrical=k=>['Light','Switch','Receptacle'].includes(k)
function updateRun(m){
 m.w=+(dist(...m.ends)*factor()*12).toFixed(4)
 m.at=m.ends[0].map((x,i)=>(x+m.ends[1][i])/2)
}
function symbol(m){
 if(m.kind==='Switch')return (m.dimmer?'D':'S')+(m.type==='Double'?(m.secondDimmer?'D':'S'):'')
 if(m.kind==='Light')return {'Ceiling light':'L','Pot light':'P','Ceiling fan':'F','Fan with light':'FL'}[m.type]
 return m.kind==='Receptacle'?'R':m.kind[0]
}
function openingHint(){
 const hint=$('openingHelp')
 if(!hint)return
 if(tool==='Closet'){hint.textContent='Click both ends of the closet run. Shift locks direction.';return}
 if(electrical(tool)){hint.textContent='Click the drawing to place the '+tool.toLowerCase()+'. Esc cancels.';return}
 hint.textContent=tool==='Width'?'Click both ends of the opening to measure its width.': ['Door','Window'].includes(tool)?'Click the centre of the '+tool.toLowerCase()+' on the drawing. Esc cancels.':'Place a missing opening, then confirm its size in inches.'
}
function mode(t){
 if(!factor()&&!['Scale','Pan','Select'].includes(t))return tell('Calibrate the sheet first.',true)
 if(edits[t]&&(!current()||totals[sel]?.published))return tell('Choose an unpublished room first.',true)
 if(t==='Width'&&(!current()?.marks[marker]||electrical(current().marks[marker].kind)||current().marks[marker].ends))return tell('Choose a placed opening or feature before tracing its width.',true)

 if((types[t]||t==='Width')&&totals[sel]?.published)return tell('Published room is locked.',true)
 if(types[t]&&(!current()||custom(current().kind)))return tell('Select the room that owns this component first.',true)
 if(points.length&&t!==tool&&!confirm('Discard the unfinished trace?'))return
 if(t!=='Room'&&t!=='Detect'&&placing){placing='';shelf()}
 points=[];tool=t;hover=null;openingHint()
 document.querySelectorAll('[data-tool],[data-edit]').forEach(b=>b.classList.toggle('on',(b.dataset.tool||b.dataset.edit)===t))
 const hint={Closet:'Click the two ends of the closet run. Shift locks direction.',Width:'Click both ends to measure the selected component width.',Detect:'Click inside a room near its name to review the suggested outline.',Select:'Select a shape or drag a corner to edit. Scroll to zoom. Hold Alt to disable snapping.',Pan:'Drag to pan the sheet.',Scale:'Click both ends of a known dimension. Choose the longest reliable dimension available.'}
 tell(edits[t]||hint[t]||(types[t]?'Click to place a '+t.toLowerCase()+' in '+current().name+'. Enter dimensions in the side panel.':'Click each corner. Click the first point or Finish to complete. Shift locks an axis.'))
 cv.style.cursor=t==='Pan'?'grab':t==='Select'?'default':'crosshair';draw()
}
document.querySelectorAll('[data-tool]').forEach(b=>b.onclick=()=>mode(b.dataset.tool))
$('clear').onclick=()=>{points=[];mode('Select')}
function finish(){
 if(!['Wall','Length','Area','Room'].includes(tool))return
 const isLine=['Wall','Length'].includes(tool)
 if(points.length<(isLine?2:3))return tell('Add more points first.',true)
 const kind=({Room:'Bedroom',Wall:'Interior wall',Area:'Footprint',Length:'Linear takeoff'})[tool]
 if(!kind)return
 remember()
 const s={id:unique(),name:kind+' #'+(geom.shapes.filter(x=>x.kind===kind).length+1),kind,points,marks:[],inputs:{},unit:isLine?'LF':'SF'}
 if(tool==='Room'&&placing){place(s,placing);placing=''}
 else if(tool==='Room'&&!sheet.compare){
  let i=1
  while(Object.values(cfg.spaces).some(r=>r.floor===sheet.floor&&r.name===s.name)||geom.shapes.some(r=>r.name===s.name))s.name=kind+' #'+(++i)
 }
 geom.shapes.push(s);points=[];sel=s.id;marker=-1;mode('Select');changed()
}
$('finish').onclick=finish
cv.onkeydown=e=>{if(e.key==='Escape')$('clear').click();if(e.key==='Enter')finish();if(e.key==='Backspace'){e.preventDefault();$('undo').click()}}
cv.oncontextmenu=e=>e.preventDefault()
cv.onpointerdown=e=>{
 cv.focus({preventScroll:true});cv.setPointerCapture(e.pointerId)
 if(tool==='Pan'||e.button===1||e.button===2){
  e.preventDefault()
  drag={pan:true,x:e.clientX-ox,y:e.clientY-oy,cursor:cv.style.cursor}
  cv.style.cursor='grabbing'
  return
 }
 const p=coord(e)
 if(p[0]<0||p[1]<0||p[0]>sheet.width||p[1]>sheet.height)return
 const s=current()
 if(edits[tool]){
  const preview=editPreview(s,tool==='Cut corner'?snapped(e):p)
  if(!preview)return tell(tool==='Remove corner'&&s?.points.length===3?'A room needs at least three corners.':edits[tool],true)
  remember();s.points=preview.pts;mode('Select');changed()
  tell('Outline updated. Drag any corner to adjust it, or use Undo.')
  return
 }
 if(tool==='Select'){
  const candidates=[...geom.shapes].reverse()
  for(const o of candidates){
   for(const [idx,m] of o.marks.entries()){
    const endpoint=m.ends&&nearest(p,m.ends)
    if(endpoint){choose(o.id,idx);if(!totals[o.id]?.published)drag={target:endpoint,run:m};return}
   }
   const i=o.marks.findIndex(m=>dist(p,m.at)*z<12)
   if(i>=0){choose(o.id,i);if(!o.marks[i].ends&&!totals[o.id]?.published)drag={target:o.marks[i].at};return}
  }
  const corner=s&&nearest(p,s.points)
  if(corner&&!totals[sel]?.published){drag={target:corner};return}
  for(const o of candidates){
   path(o.points,!line(o.kind));ctx.lineWidth=12
   const [x,y]=project(p)
   if(ctx.isPointInStroke(x*devicePixelRatio,y*devicePixelRatio)||(!line(o.kind)&&ctx.isPointInPath(x*devicePixelRatio,y*devicePixelRatio))){choose(o.id);return}
  }
  choose('');return
 }
 if((types[tool]||tool==='Width')&&!s)return tell('Select a room first.',true)
 if(tool==='Closet'&&s){
  const q=snapped(e)
  if(!points.length){points=[q];draw();return}
  if(dist(points[0],q)*factor()<.1)return tell('Choose a longer closet run.',true)
  remember();delete s.noCloset
  const run={kind:'Closet',type:types.Closet[0],ends:[points[0],q],h:24,frame:s.frame||''}
  updateRun(run);s.marks.push(run);marker=s.marks.length-1
  points=[];mode('Select');changed();return
 }
 if(electrical(tool)&&s){
  remember();s.marks.push({kind:tool,type:types[tool][0],at:clamp(p)})
  marker=s.marks.length-1;mode('Select');changed();return
 }
 if(types[tool]&&s){
  const [w,h]=({Door:[32,80],Window:[36,48],Closet:[72,24],'Feature wall':[120,Number(s.height||geom.height)*12]})[tool]
  remember();if(tool==='Door')delete s.noDoor
  s.marks.push({kind:tool,type:types[tool][0],at:snapped(e),w,h,frame:s.frame||''});marker=s.marks.length-1;mode('Select');changed();return
 }
 if(tool==='Detect'){scanRooms(p);return}
 const q=snapped(e)
 if(points.length>=3&&dist(q,points[0])*z<10){finish();return}
 if(nearest(q,points))return
 points.push(q)
 if(tool==='Width'&&points.length===2){
  remember();s.marks[marker].w=+(dist(...points)*factor()*12).toFixed(2)
  s.marks[marker].at=points[0].map((v,i)=>(v+points[1][i])/2)
  points=[];mode('Select');changed();return
 }
 if(tool==='Scale'&&points.length===2){
  const feet=prompt('Known distance in decimal feet (12 ft 6 in = 12.5)')
  if(Number(feet)>0&&Number(feet)<=100000&&dist(...points)>=5){
   remember();geom.scale={points,feet:Number(feet)}
   if(sheet.compare&&!geom.shapes.length){
    const old=sheet.original, [a,b]=old.scale.points,[c,d]=points
    const theta=Math.atan2(d[1]-c[1],d[0]-c[0])-Math.atan2(b[1]-a[1],b[0]-a[0])
    const k=old.scale.feet/dist(a,b)/factor()
    const convert=([x,y])=>[c[0]+k*((x-a[0])*Math.cos(theta)-(y-a[1])*Math.sin(theta)),c[1]+k*((x-a[0])*Math.sin(theta)+(y-a[1])*Math.cos(theta))]
    const transformed=structuredClone(old.shapes)
    for(const shape of transformed){
     shape.points=shape.points.map(convert)
     for(const mark of shape.marks){mark.at=convert(mark.at);if(mark.ends)mark.ends=mark.ends.map(convert)}
    }
    if(transformed.some(o=>[...o.points,...o.marks.flatMap(m=>m.ends||[m.at])].some(([x,y])=>x<0||y<0||x>sheet.width||y>sheet.height))){
     geom=history.pop();points=[];draw();return tell('Old outlines fall outside the drawing. Check the reference points.',true)
    }
    geom.shapes=transformed;geom.height=old.height;$('floorHeight').value=geom.height
   }
   for(const shape of geom.shapes)for(const mark of shape.marks)if(mark.ends)updateRun(mark)
   points=[];mode('Select');changed()
  }else{points=[];tell('Scale unchanged. Pick two points at least five drawing pixels apart and enter a positive length.',true)}
 }
 draw()
}
cv.onpointermove=e=>{
 if(drag?.pan){ox=e.clientX-drag.x;oy=e.clientY-drag.y}
 else if(drag){
  if(!drag.moved){remember();drag.moved=true}
  const p=snapped(e,drag.target);drag.target.splice(0,2,...p);if(drag.run)updateRun(drag.run)
 }else hover=edits[tool]&&tool!=='Cut corner'?coord(e):snapped(e)
 draw()
}
cv.onpointerup=cv.onpointercancel=cv.onlostpointercapture=()=>{
 if(drag?.pan)cv.style.cursor=drag.cursor
 if(drag?.moved){
  const s=current()
  if(drag.run&&drag.run.w<1){geom=history.pop();panel();draw();tell("Keep closet endpoints apart.",true)}
  else if(s&&!line(s.kind)&&s.points.includes(drag.target)&&!validOutline(s.points)){
   geom=history.pop();panel();draw();tell('That move crosses or collapses a wall. The previous outline was restored.',true)
  }else changed()
 }
 drag=null
}
function panel(){
 shelf()
 $('metric').textContent=geom.scale?geom.scale.feet+' ft reference':'Scale required'
 $('index').innerHTML='<strong>Traces · '+geom.shapes.length+'</strong>'+geom.shapes.map(s=>'<button class="'+(sel===s.id?'on':'')+'" data-select="'+s.id+'">'+esc(s.name)+' · '+metrics(s).label+'</button>').join('')
 const s=current(),el=$('settings')
 if(!s){el.innerHTML='<h2>'+(factor()?'Trace a space':'Calibrate the drawing')+'</h2><p>'+(factor()?'Choose Room to outline a finished space, Wall for a partition, or Area and Length for additional scope.':'Choose Scale and click the endpoints of a printed dimension.')+'</p><small>Page '+sheet.page+' of '+sheet.pages+' · '+sheet.anchors.length+' vector snap points</small>';return}
 const m=s.marks[marker],a=m||s
 function field(k,label,options=null,obj=a){
  const v=obj[k]??''
  return '<label>'+esc(label)+(Array.isArray(options)?'<select data-field="'+k+'">'+options.map(o=>'<option value="'+esc(o)+'" '+(o===v?'selected':'')+'>'+esc(o||'Choose')+'</option>').join('')+'</select>':'<input data-field="'+k+'" '+(options==='check'?'type="checkbox" '+(v?'checked':''):'type="'+(options==='text'?'text':'number')+'" min="0" step="any" maxlength="90" value="'+esc(v)+'"')+'>')+'</label>'
 }
 const measured=new Set(s.marks.flatMap(x=>x.kind==='Switch'?['switches','dimmers']:x.kind==='Receptacle'?['outlets']:x.kind==='Light'?[{'Ceiling light':'fixtures','Pot light':'pots','Ceiling fan':'fans','Fan with light':'combos'}[x.type]]:[]))
 const framing=['','2×4','2×6','2×8']
 let html='<h2>'+esc(m?m.kind+' · '+s.name:s.name)+'</h2><div class="quantity">'+metrics(s).label+'</div>'
 if(!custom(s.kind)&&!totals[sel]?.published){
  const count=k=>s.marks.filter(x=>x.kind===k).length
  const length=s.marks.filter(x=>x.kind==='Closet').reduce((v,x)=>v+Number(x.w)/12,0)
  html+='<div class="openingActions"><strong>Electrical &amp; closets</strong><div><button data-edit="Light">+ Light / fan</button><button data-edit="Switch">+ Switch</button><button data-edit="Receptacle">+ Receptacle</button><button data-edit="Closet">Trace closet</button></div><small>'+count('Light')+' lights/fans · '+count('Switch')+' switch locations · '+count('Receptacle')+' receptacles · '+length.toFixed(2)+' LF closet</small><small id="openingHelp"></small></div>'
  html+='<div class="openingActions"><strong>Placed · '+count('Door')+' doors · '+count('Window')+' windows</strong><div><button data-edit="Door">+ Add door</button> <button data-edit="Window">+ Add window</button></div></div>'
 }
 if(m){
  if(['Door','Window'].includes(m.kind)&&!totals[sel]?.published)html+='<button data-edit="Width">Measure width on plan</button>'
  html+='<button data-select="'+s.id+'">← Room settings</button>'+field('type','Configuration',types[m.kind])
  if(m.kind==='Switch')html+=field('dimmer',m.type==='Double'?'First control · dimmer':'Dimmer','check')+(m.type==='Double'?field('secondDimmer','Second control · dimmer','check'):'')
  if(!electrical(m.kind))html+=(m.ends?'<strong>'+Number(m.w/12).toFixed(2)+' LF · drag endpoints to resize</strong>':field('w','Width · in'))+field('h',m.kind==='Closet'?'Depth · in':'Height · in')
  if(['Door','Closet'].includes(m.kind))html+=field('frame','Framing',framing)
  if(m.kind==='Door'||m.kind==='Window')html+=field('link',m.kind==='Door'?'Shared opening ID':'Window ID','text')
 }else{
  if(!line(s.kind)&&!totals[sel]?.published)html+='<div><strong>Edit outline · '+s.points.length+' corners</strong><p>Drag a dot to move it. Cut a corner for an L-shaped room.</p>'+Object.keys(edits).map(k=>'<button data-edit="'+k+'">'+k+'</button>').join(' ')+'</div>'
  html+=field('name','Name','text')+field('kind','Template',custom(s.kind)?cfg.extra.filter(t=>line(t)===line(s.kind)):cfg.recipes)+field('height','Height override · ft')
  if(custom(s.kind)){
   html+=field('unit','Estimate quantity',line(s.kind)?['LF','SF','EA']:['SF','LF','EA'])+field('trade','Trade','text')+field('selection','Client selection','check')
   if(s.kind==='Roof plane')html+=field('pitch','Roof rise per 12 in')
   if(line(s.kind)&&s.unit==='SF')html+='<small>Length × height, one face</small>'
  }else if(s.kind==='Bedroom'){
   if(!s.marks.some(x=>x.kind==='Door'))html+=field('noDoor','No entry door','check')+(s.noDoor?'':field('frame','Entry framing',framing))
   if(!s.marks.some(x=>x.kind==='Closet'))html+=field('noCloset','No closet','check')
  }else{
   html+='<details><summary>Additional measurements</summary>'+Object.entries(cfg.measures).filter(([k])=>!measured.has(k)&&!['area','perimeter','length','width','height','doors','windows','shelves','openings','trim_gap'].includes(k)).map(([k,v])=>field(k,v,null,s.inputs).replace('data-field','data-measure')).join('')+'</details>'+field('shower','Shower',['None','Tiled','Acrylic'])+field('heated','Heated floor','check')
  }
  if(s.kind!=='Bedroom')html+=field('notes','Scope notes','text')
  if(s.marks.some(x=>electrical(x.kind)))html+='<small>Placed counts replace matching defaults. S = standard, D = dimmer, R = receptacle, L = light, P = pot light, F = fan, FL = fan with light.</small>'
  html+=s.marks.map((x,i)=>'<button data-marker="'+i+'">'+esc(x.kind)+' '+(i+1)+' · '+esc(x.type)+(electrical(x.kind)?' · '+symbol(x):x.kind==='Closet'?' · '+(x.w/12).toFixed(2)+' LF':'')+(['Door','Window'].includes(x.kind)?' · '+esc(x.w)+'″ × '+esc(x.h)+'″':'')+'</button>').join('')
 }
 html+='<button id="delete">Remove '+(m?'component':'trace')+'</button><div id="details" class="stack"></div>'
 el.innerHTML=html
 openingHint()
 const linked=roomFor(sel)?.[1]
 if(linked?.scope&&!m)el.querySelector('[data-field=name]').disabled=true
 if((s.place||sheet.links[s.id])&&!m)el.querySelector('[data-field=kind]').disabled=true
 if(totals[sel]?.published)el.querySelectorAll('input,select,#delete').forEach(n=>n.disabled=true)
 el.querySelectorAll('[data-field],[data-measure]').forEach(input=>input.onchange=()=>{
  const k=input.dataset.field||input.dataset.measure,obj=input.dataset.measure?s.inputs:a
  remember();obj[k]=input.type==='checkbox'?input.checked:input.value
  if(k==='kind'&&s.name.startsWith('Bedroom #'))s.name=s.kind+' #'+geom.shapes.filter(o=>o.kind===s.kind).length
  if(k==='type'&&obj.kind==='Switch'&&obj.type==='Single')delete obj.secondDimmer
  changed(k==='kind'||k==='noDoor'||k==='type')
 })
 $('delete').onclick=()=>{
  if(!m&&sheet.links[s.id])return tell('Remove the linked draft from Project builder first. Published rooms are locked.',true)
  if(!confirm(!m&&roomFor(s.id)?'Remove this outline? The room stays in Rooms & spaces.':'Remove this '+(m?'component':'trace')+'?'))return
  remember()
  if(m){s.marks.splice(marker,1);marker=-1}else{geom.shapes=geom.shapes.filter(o=>o!==s);sel=''}
  changed()
 }
 summary()
}
$('studio').addEventListener('click',e=>{
 const d=e.target.dataset
 if(d.edit){mode(tool===d.edit?'Select':d.edit);cv.focus({preventScroll:true});return}
 if(d.select){choose(d.select);mode('Select')}
 if(d.marker!==undefined){mode('Select');choose(sel,+d.marker);$('settings').parentElement.scrollTop=0}
})
$('export').onclick=async()=>{
 await request('save')
 const rows=[['Sheet','Floor','Room / scope','Category','Item','Quantity','Unit','Cost CAD','Price before tax CAD','Previous price CAD','Unpriced lines']]
 for(const o of geom.shapes){
  const t=totals[o.id]
  if(!t)continue
  const cells=[sheet.name,sheet.floor,o.name]
  rows.push([...cells,'Summary',o.kind,metrics(o).area||metrics(o).length,metrics(o).area?'SF':'LF',t.cost/100,t.sell/100,t.delta===null?'':(t.sell-t.delta)/100,t.missing])
  for(const l of t.lines)rows.push([...cells,l.trade,l.name,l.qty,l.unit,l.priced?l.cost/100:'Unpriced','','',''])
 }
 if(sheet.compare)for(const o of sheet.original.shapes)if(!totals[o.id])rows.push([sheet.name,sheet.floor,o.name,'Removed',o.kind,0,'',0,0,sheet.before[o.id].sell/100,0])
 const cell=v=>'"'+(typeof v==='string'&&/^\s*[=+@-]/.test(v)?"'":'')+String(v).replaceAll('"','""')+'"'
 const href=URL.createObjectURL(new Blob(['\ufeff'+rows.map(r=>r.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}))
 const link=document.createElement('a');link.href=href;link.download='cedar-winds-takeoff.csv';link.click();setTimeout(()=>URL.revokeObjectURL(href),2000)
}
if(cfg.spaces[cfg.focus]?.sheet===cfg.sid)sel=cfg.spaces[cfg.focus].shape
panel();mode(factor()?'Select':'Scale');request('preview')
})()
