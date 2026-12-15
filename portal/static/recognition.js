// Work from the calibrated page pixels, including scans and older sheets.
function recognizeRooms(image,sheet,feet,recipes,existing){
 const w=sheet.width,h=sheet.height,n=w*h
 const surface=document.createElement('canvas')
 surface.width=w;surface.height=h
 const ctx=surface.getContext('2d')
 ctx.drawImage(image,0,0)
 const pixels=ctx.getImageData(0,0,w,h).data,ink=new Uint8Array(n),mask=new Uint8Array(n)
 for(let i=0;i<n;i++)ink[i]=pixels[i*4+1]<172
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
