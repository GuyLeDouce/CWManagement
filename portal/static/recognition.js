// Work from the calibrated page pixels, including scans and older sheets.
function recognizeRooms(image,sheet,feet,recipes,existing){
 const w=sheet.width,h=sheet.height,n=w*h
 const surface=document.createElement('canvas')
 surface.width=w;surface.height=h
 const ctx=surface.getContext('2d')
 ctx.drawImage(image,0,0)
 const pixels=ctx.getImageData(0,0,w,h).data,ink=new Uint8Array(n),mask=new Uint8Array(n)
 for(let i=0;i<n;i++)ink[i]=pixels[i*4+1]<172
 const tags=planTags(sheet.labels||[],recipes)
 const gaps=[],minRun=Math.max(6,Math.round(.85/feet))
 // Join aligned wall strokes over plausible openings. Ignore short text strokes.
 function sweep(vertical){
  const length=vertical?h:w,step=vertical?w:1
  for(let j=0;j<(vertical?w:h);j++){
   const origin=vertical?j:j*w
   let last=-Infinity
   for(let i=0;i<length;){
    if(!ink[origin+i*step]){i++;continue}
    const start=i
    while(i<length&&ink[origin+i*step])i++
    if(i-start<minRun)continue
    const size=(start-last)*feet,bridge=size<=6
    if(bridge&&size>=1.5&&gaps.length<8000){
     const mid=(start+last)/2
     gaps.push({vertical,at:vertical?[j,mid]:[mid,j],width:Math.round(size*12)})
    }
    for(let k=bridge?last:start;k<i;k++)mask[origin+k*step]=1
    last=i
   }
  }
 }
 sweep(false);sweep(true)
 const queue=new Int32Array(n),boxes=[]
 function visit(p){
  if(!mask[p]){mask[p]=2;queue[end++]=p}
 }
 let end=0
 for(let p=0;p<n;p++){
  if(mask[p])continue
  end=0;visit(p)
  let a=w,b=h,c=0,d=0
  for(let pos=0;pos<end;pos++){
   const i=queue[pos],x=i%w,y=Math.floor(i/w)
   a=Math.min(a,x);c=Math.max(c,x);b=Math.min(b,y);d=Math.max(d,y)
   if(x)visit(i-1)
   if(x<w-1)visit(i+1)
   if(y)visit(i-w)
   if(y<h-1)visit(i+w)
  }
  if(a&&b&&c<w-1&&d<h-1&&end>.85*(c-a+1)*(d-b+1)&&Math.min(c-a,d-b)*feet>=3)
   boxes.push([a,b,c,d])
 }
 const bounds=pts=>[0,1,0,1].map((axis,i)=>(i<2?Math.min:Math.max)(...pts.map(p=>p[axis])))
 const used=existing.filter(s=>recipes.includes(s.kind)).map(s=>bounds(s.points))
 const found=[]
 const annotated=tags.map(t=>fitTag(t,pixels,w,h,feet)).filter(Boolean)
 for(const r of annotated){
  const [a,b,c,d]=r.box
  if(used.some(([l,t,x,y])=>l<(a+c)/2&&x>(a+c)/2&&t<(b+d)/2&&y>(b+d)/2))continue
  if(sheet.labels.some(([x,y,v])=>/^(UP|DN|DOWN|STAIRS?)$/i.test(v)&&x>a&&x<c&&y>b&&y<d)){
   r.weak=true
   r.warning='Stair label inside this rectangle. Use Cut corner after adding the trace to exclude the stair opening.'
  }
  found.push(r)
 }
 for(const r of found){
  const [a,b,c,d]=r.box
  for(const g of gaps){
   const [x,y]=g.at
   const near=g.vertical?y>b&&y<d&&Math.min(Math.abs(x-a),Math.abs(x-c))*feet<.22:
     x>a&&x<c&&Math.min(Math.abs(y-b),Math.abs(y-d))*feet<.22
   if(near&&r.openings.length<12&&!r.openings.some(o=>Math.hypot(x-o.at[0],y-o.at[1])*feet<1))r.openings.push(g)
  }
 }
 if(annotated.length>=2){
  for(const box of boxes){
   const [a,b,c,d]=box
   const tag=sheet.labels.find(([x,y,v])=>x>a&&x<c&&y>b&&y<d&&/^(covered )?deck$/i.test(v))
   if(!tag||Math.min(c-a,d-b)*feet<4||[...used,...found.map(f=>f.box)].some(([l,t,r,z])=>tag[0]>=l&&tag[0]<=r&&tag[1]>=t&&tag[1]<=z))continue
   found.push({label:tag[2],box,kind:recipes.find(k=>k==='Deck'),weak:true,openings:[]})
  }
  return found
 }
 used.push(...found.map(r=>r.box))
 const area=([a,b,c,d])=>(c-a)*(d-b)
 const norm=t=>t.toLowerCase().replace(/[^a-z0-9]/g,'')
 const aliases={bed:'Bedroom',office:'Home office',masterbedroom:'Primary bedroom',greatrm:'Great room',dining:'Dining room',laundry:'Laundry room',recroom:'Recreation room'}
 for(const box of boxes.concat((sheet.boxes||[]).map(b=>b.slice())).sort((a,b)=>area(a)-area(b))){
  // Prefer exact PDF endpoints when all four corners agree within one inch.
  if(sheet.anchors?.length){
   const corners=[[0,1],[2,1],[2,3],[0,3]].map(([x,y])=>{
    let best,limit=Math.min(12,1/12/feet)
    for(const pt of sheet.anchors){
     const delta=Math.hypot(pt[0]-box[x],pt[1]-box[y])
     if(delta<limit){best=pt;limit=delta}
    }
    return best
   })
   const [tl,tr,br,bl]=corners
   if(tl&&tr&&br&&bl&&tl[0]===bl[0]&&tr[0]===br[0]&&tl[1]===tr[1]&&bl[1]===br[1])
    box.splice(0,4,...tl,...br)
  }
  const [a,b,c,d]=box
  if(Math.min(c-a,d-b)*feet<3||area(box)*feet*feet<16||area(box)*feet*feet>2500||area(box)>.93*n)continue
  if(used.some(r=>Math.max(0,Math.min(c,r[2])-Math.max(a,r[0]))*Math.max(0,Math.min(d,r[3])-Math.max(b,r[1]))>.6*Math.min(area(box),area(r))))continue
  const labels=(sheet.labels||[]).filter(([x,y])=>x>a&&x<c&&y>b&&y<d).map(l=>l[2])
  let kind='',label=''
  for(const name of labels){
   const key=norm(name.replace(/\s*#?\d+\s*$/,''))
   kind=recipes.find(k=>norm(k)===key||k===aliases[key])
   if(kind){label=name;break}
  }
  const openings=[]
  for(const gap of gaps){
   const [x,y]=gap.at
   const near=gap.vertical?y>b&&y<d&&Math.min(Math.abs(x-a),Math.abs(x-c))*feet<.45:
    x>a&&x<c&&Math.min(Math.abs(y-b),Math.abs(y-d))*feet<.45
   if(near&&openings.length<20&&!openings.some(g=>Math.hypot(x-g.at[0],y-g.at[1])*feet<.8))openings.push(gap)
  }
  used.push(box)
  found.push({box,kind,label,openings})
  if(found.length>=100)break
 }
 return found.sort((a,b)=>Number(!!b.kind)-Number(!!a.kind)||area(b.box)-area(a.box))
}

// Match architectural room tags to nearby dimension strings. Work in sheet
// coordinates so calibration, zoom and device pixel ratio remain independent.
function planTags(labels,recipes){
 const dims=[],tags=[]
 const norm=t=>t.toLowerCase().replace(/[^a-z0-9]/g,'')
 const aliases={mechanical:'Mechanical room',entry:'Main entry',recroom:'Recreation room',dining:'Dining room',office:'Home office',laundry:'Laundry room',covereddeck:'Deck'}
 const measure=s=>{
  const m=s.trim().match(/^(\d{1,2})(?:'?\s*-\s*(\d{1,2})(?:\s+(\d+)\/(\d+))?"?)?$/)
  if(!m||Number(m[2])>=12)return 0
  return +m[1]+(+(m[2]||0)+(m[3]?m[3]/m[4]:0))/12
 }
 const runs=labels.slice()
 // Older uploads split labels and fractions at spaces.
 for(const [x,y,t] of labels){
  // Combine foot/inch dimensions separated by PDF kerning.
  if(/^\d+'$/.test(t)){
   const row=labels.filter(([a,b,v])=>a>=x&&a-x<220&&Math.abs(b-y)<4).sort((a,b)=>a[0]-b[0])
   const line=row.map(l=>l[2]).join('')
   if(/^\d+'-\d+"\s*x\s*\d+'-\d+"$/i.test(line))runs.push([(x+row.at(-1)[0])/2,y,line])
  }
  if(/^\d+-\d+$/.test(t)){
   const row=labels.filter(([a,b,v])=>a>=x&&a-x<230&&Math.abs(y-b)<4&&/^(\d+-\d+|\d+\/\d+)$/.test(v)).sort((a,b)=>a[0]-b[0])
   const j=row.findIndex((l,i)=>i&&l[2].includes('-'))
   if(j>0){
    const pair=row.slice(0,j+1+(row[j+1]?.[2].includes('/')?1:0))
    runs.push([(x+pair.at(-1)[0])/2,y,pair.map((l,i)=>(i===j?'X ':'')+l[2]).join(' ')])
   }
  }
  if(/^(primary|great|rec\.|cold)$/i.test(t)){
   const next=labels.find(([a,b,v])=>a>x&&a-x<175&&Math.abs(b-y)<5&&/^(bedroom|room|cellar)$/i.test(v))
   if(next)runs.push([(x+next[0])/2,y,t+' '+next[2]])
  }
 }
 for(const [x,y,text] of runs){
  const pair=text.split(/\s*[x×]\s*/i)
  if(pair.length!==2||!text.includes('-'))continue
  const [w,h]=pair.map(measure)
  if(Math.min(w,h)>=2&&Math.max(w,h)<=80)dims.push({x,y,w,h,text})
 }
 for(const [x,y,text] of runs){
  if(/^bedroom$/i.test(text)&&runs.some(([a,b,v])=>/^primary bedroom$/i.test(v)&&a<x&&x-a<90&&Math.abs(b-y)<5))continue
  const key=norm(text.replace(/\s*#?\d+\s*$/,''))
  const kind=recipes.find(k=>norm(k)===key||k===aliases[key])
  if(!kind&&!['bath','bathroom','mechanical','coldcellar','utility','mudroom','storage','pantry','foyer','hall'].includes(key))continue
  const d=dims.filter(d=>d.y>y&&d.y-y<95&&Math.abs(d.x-x)<55).sort((a,b)=>Math.hypot(a.x-x,a.y-y)-Math.hypot(b.x-x,b.y-y))[0]
  if(d&&!tags.some(t=>t.d===d)){
   const prefix=key==='deck'&&labels.some(([a,b,v])=>/^covered$/i.test(v)&&Math.abs(x-a)<30&&y>b&&y-b<55)
   tags.push({x,y,label:prefix?'COVERED DECK':text,kind,d})
  }
 }
 return tags.slice(0,80)
}

function fitTag(tag,pixels,w,h,feet){
 const {x,y,d}=tag
 // Score parallel pairs at the printed spacing. Discount coloured cabinetry,
 // dimension lines and furnishings, and prefer continuous neutral wall strokes.
 function axis(vertical,center,size,start,span){
  const limit=vertical?w:h,other=vertical?h:w
  const from=Math.max(0,Math.round(start)),to=Math.min(other,Math.round(start+span))
  const low=Math.max(0,Math.round(center-size*.94)),high=Math.min(limit-1,Math.round(center+size*.94))
  const scores=new Float32Array(limit)
  for(let a=low;a<=high;a++){
   let count=0
   for(let b=from;b<to;b+=2){
    const i=(vertical?b*w+a:a*w+b)*4,r=pixels[i],g=pixels[i+1],blue=pixels[i+2]
    if(g<214&&Math.max(r,g,blue)-Math.min(r,g,blue)<22)count++
   }
   scores[a]=Math.min(1,count*2/span)
  }
  let pos=center-size/2,best=-Infinity
  const tol=Math.max(2,Math.min(9,Math.round(.18/feet)))
  for(let a=low;a+size<=high;a++){
   const b=Math.round(a+size)
   let end=0
   for(let k=-tol;k<=tol;k++)end=Math.max(end,(scores[b+k]||0)-Math.abs(k)*.02)
   const score=scores[a]+end-.65*Math.abs((center-a)/size-.5)
   if(score>best){best=score;pos=a}
  }
  return [pos,best]
 }
 function fit(W,H){
  let a=x-W/2,b=y-H/2,u,v
  for(let i=0;i<2;i++){
   ;[a,u]=axis(true,x,W,b,H)
   ;[b,v]=axis(false,y,H,a,W)
  }
  return {box:[a,b,a+W,b+H],score:u+v}
 }
 const W=d.w/feet,H=d.h/feet
 if(Math.max(W,H)>Math.max(w,h)||Math.min(W,H)<10)return
 const normal=fit(W,H),rotated=fit(H,W)
 const result=rotated.score>normal.score+.25?rotated:normal
 const [a,b,c,e]=result.box
 if(a<0||b<0||c>w||e>h)return
 // Check each edge individually. A weak edge can be an open zone or a stair void.
 const support=[]
 for(const [vertical,pos,start,stop] of [[true,a,b,e],[true,c,b,e],[false,b,a,c],[false,e,a,c]]){
  let hits=0
  for(let z=Math.ceil(start);z<stop;z++){
   for(let t=Math.max(0,Math.round(pos)-5);t<=Math.min(Math.round(pos)+5,(vertical?w:h)-1);t++){
    const i=4*(vertical?z*w+t:t*w+z)
    if(pixels[i+1]<201&&Math.max(pixels[i],pixels[i+1],pixels[i+2])-Math.min(pixels[i],pixels[i+1],pixels[i+2])<25){hits++;break}
   }
  }
  support.push(hits/(stop-start))
 }
 result.weak=Math.min(...support)<.42
 if(tag.kind==='Deck'&&result.score<2.55)return
 return {...result,label:tag.label,kind:tag.kind,printed:d.text,openings:[]}
}
