(()=>{
const root=document.querySelector('#guide'), stage=document.querySelector('#stage'), status=document.querySelector('#saved')
const s=JSON.parse(root.dataset.state), b=s.builder, drafts=b.drafts, cfg=b.config, steps=[...s.steps,'Review']
root.removeAttribute('data-state')
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const money=v=>new Intl.NumberFormat('en-CA',{style:'currency',currency:'CAD'}).format(v/100)
const btn=(act,title,secondary=true)=>'<button type="button" class="btn '+(secondary?'secondary':'')+'" data-go="'+esc(act)+'">'+esc(title)+'</button>'
const row=(a,c)=>'<div class="pairline"><span>'+a+'</span><strong>'+c+'</strong></div>'
const card=(title,html)=>'<section class="card stack"><h2>'+esc(title)+'</h2>'+html+'</section>'
const note=t=>'<div class="warn">'+esc(t)+'</div>'
const sizes='length:Length · ft|width:Width · ft|area:Override area · SF|perimeter:Override perimeter · LF|height:Override height · ft'
const doors='Single swing,Double swing,Pocket,Sliding barn,French,Custom'
const finish='Inherit,Stained,Painted'
const ceiling='Painted drywall,Tongue and groove,Suspended,Custom'
const doorFields='frame:Opening framing:Choose,2×4,2×6,2×8|dw:Width · in|dh:Height · in|sides:Casing:Both,One,None|finish:Finish:'+finish+'|reverse:Reverse finish:'+finish+'|depth:Jamb depth · in|handle:Hardware:Inherit,Privacy,Passage|hours:Install hours override|glass:Glass inserts:?'
const optional='None,'
const sound='None,Standard,Enhanced'
const defaults=()=>Object.fromEntries(s.steps.map(k=>[k,[k==='Room'?{floor:'Main floor',name:'Bedroom #'+(Object.keys(drafts).length+1)}:k==='Doors'?{door:'Single swing'}:k==='Closets'?{type:''}:k==='Finishes'?{standards:true,included:true,gross:true,grosspaint:true}:{}]]))
const repeat=['Doors','Windows','Closets','Feature walls','Sound','Extras']
let rid='',d,step=0,timer,bindings=[],seq=Promise.resolve(),revision=0,dirty=false,sort='component',inclusive=false
const schema={
 Room:a=>'floor:Floor:Main floor,Lower floor,Upper floor|name:Bedroom name:text|'+sizes+'|style:Ceiling:Flat,Vaulted,Cathedral,Sloped,Tray,Coffered,Custom'+(a.style&&a.style!='Flat'?'|pitch:Rise per 12 in|surface:Actual ceiling · SF|extra:Extra wall area · SF':''),
 Doors:a=>'door:Entry door:'+doors+',None'+(a.door==='None'?'':'|'+doorFields+'|link:Shared opening ID:text'),
 Windows:a=>'type:Window:None,Fixed,Casement,Awning,Single hung,Double hung,Single slider,Double slider,Tilt and turn,Specialty,Combination,Custom'+(a.type&&a.type!='None'?'|tag:Window ID:text|w:Rough width · in|h:Rough height · in|material:Frame material:text|glass:Glazing:text|colour:Exterior colour:text|cover:Covering:Inherit,None,Supplier,Cedar Winds|hours:Install hours override|depth:Jamb depth · in|wall:Assembly depth · in|frame:Frame depth · in|offset:Installation offset · in|finish:Trim finish:'+finish+'|factor:Trim labour %':''),
 Closets:a=>'type:Closet type:Choose,None,Reach-in,Double reach-in,Walk-in,Wardrobe,Custom'+(!a.type||a.type==='None'?'':(a.type.includes('reach-in')||a.type==='Reach-in'?'|cw:Interior width · ft|cd:Depth · in (24)|ch:Height · ft|door:Door:Double swing,Single swing,Single bifold,Double bifold,Bypass sliding,Pocket,Sliding barn,Open,Custom'+(a.door==='Open'?'':'|'+doorFields)+'|organizer:Organizer package:?'+(a.organizer?'':'|shelf:Shelf depth · in (12)')+'|control:Light control:Wall switch,Door switch,Occupancy sensor':'')+'|notes:Custom scope or linked room:text'),
 Electrical:a=>'runs:Usable wall runs · ft comma separated:text|outlets:Duplex count override|usb:USB-C replacements|more:Extra receptacles|fan:Ceiling fan:?'+(a.fan?'|both:Keep ceiling light too:?|controls:Fan control override:text':'')+'|switch:Ceiling light control:White Decora single pole,Dimmer,Three-way,Smart|pots:Pot lights:?'+(a.pots?'|count:Quantity override|light:Fixture:Inherit,4 in white slim LED,LED gimbal|dimmer:Control:Inherit,Standard switch,Smart':'')+'|sconce:Bedside sconces:?'+(a.sconce?'|number:Quantity (2)|scontrol:Control:Individual switches,Individual dimmers,Integrated,Shared switch':'')+'|tv:TV package:?'+(a.tv?'|Elevated outlet::+|CAT6::+|TV blocking::+|Conduit::+|Coax::?|Media box::?|Bracket::?|TV installation::?':'')+'|data:Additional CAT6|locations:Locations:text|zone:Review individual HVAC zoning:?',
 Mechanical:()=> 'zone:Independent zoning upgrade:?',
 Finishes:()=> 'standards:Use company estimating defaults:?|tier:Flooring quality:Choose,Standard,Premium,Luxury,Custom|product:Flooring category:Inherit,Engineered hardwood,Solid hardwood,Luxury vinyl plank,Laminate,Carpet,Tile|flooring:Other flooring or product name:text|waste:Flooring waste %|included:Closet included in room area:?|base:Baseboard override:text|paint:Wall finish override:text|gross:No drywall deductions:?|grosspaint:No paint deductions:?',
 'Feature walls':a=>'type:Finish:None,Accent paint,Wallpaper,Horizontal shiplap,Vertical shiplap,Tongue and groove,Board and batten,Decorative mouldings,Wood slat panels,Reclaimed wood,Stone veneer,Brick veneer,Custom'+(a.type&&a.type!=='None'?'|length:Wall length · ft|height:Height override · ft|area:Area override · SF|substrate:Substrate:Inherit,None,Drywall|notes:Finish details:text'+(/veneer/.test(a.type)?'|corners:Outside corners · LF|credit:Coverage · SF per LF|waste:Waste % (10)':'')+(/Vertical|batten|veneer/.test(a.type)?'|spacing:Strap spacing · in (16)|additional:Additional strapping · LF':'')+(/shiplap|groove|batten|Reclaimed/.test(a.type)?'|coverage:Exposed width · in (5)|direction:Direction:Vertical,Horizontal|finish:Finish:'+finish+',Natural clear coat,Factory prefinished,Unfinished,Custom|edges:Edge area · SF':''):''),
 Ceiling:a=>{
 const t=a.type||floorCfg().ceiling||'Painted drywall'
 return 'type:Finish:Inherit,'+ceiling+'|partial:Feature area · SF|peak:Highest point · ft|rise:Height premium %|slope:Pitch premium %|paint:Ceiling paint:text|thickness:Drywall thickness:text'+(t==='Suspended'?'|grid:Grid colour:text|gw:Grid waste % (15)|tile:Tile waste % (15)|holes:Total cutouts':t==='Tongue and groove'?'|run:Board run override · ft|strap:Strap override · LF|waste:Waste % (15)':t==='Custom'?'|notes:Detail:text':'')+'|sound:Review sound insulation:?|beams:Decorative beams:?'+(a.beams?'|amount:Beam count|beam:Length each · ft|size:Size (6×8):text|bw:Waste % (15)':'')
 },
 Sound:a=>'type:Package:Inherit,'+sound+((a.type||cfg.Project?.sound||'None')!=='None'?'|above:Overhead assembly:?'+(a.above?'':'|length:Shared length · ft|link:Shared wall ID:text'):''),
 Extras:a=>'type:Exterior access:None,Sliding patio doors,Multi-panel sliding doors,Lift-and-slide doors,Folding accordion doors,Custom doors'+(a.type&&a.type!=='None'?'|notes:ID, size and details:text':'')
}
function floorCfg(){return cfg[d.answers.Room[0].floor]??={}}
function field(obj,spec,reflow=true){
 const [k,label,kind]=spec.split(':'),v=obj[k]??'',i=bindings.push({obj,k,reflow})-1,bind=' data-bind="'+i+'"'
 const check=kind==='?'||kind==='+'
 let control=check?'<input type="checkbox" '+bind+((obj[k]??kind==='+')?' checked':'')+'>':kind?.includes(',')?'<select'+bind+'>'+kind.split(',').map(x=>{
 const val=['Choose','Inherit'].includes(x)?'':x
 return '<option value="'+esc(val)+'" '+(v===val?'selected':'')+'>'+esc(x)+'</option>'}).join('')+'</select>':'<input '+bind+' type="'+(kind==='text'?'text':kind==='date'?'date':'number')+'" step="any" min="0" maxlength="300" value="'+esc(v)+'">'
 return '<label class="'+(check?'checkbox':'')+'">'+(check?control:'')+esc(label||k)+(check?'':control)+'</label>'
}
const fields=(obj,list)=>'<div class="fields">'+list.split('|').map(spec=>field(obj,spec)).join('')+'</div>'
function home(){
 rid='';d=null
 const list=Object.entries(drafts)
 const ready=list.filter(([,a])=>!a.published)
 stage.innerHTML=card('Rooms and scope',row('Configure a room, check the takeoff, then publish all ready rooms together.',btn('new','+ New bedroom',false))+
 Object.entries(s.templates).map(([title],i)=>btn('use/'+i,'Use '+title)).join(' ')+list.map(([id,a])=>{
 const room=a.answers.Room[0],v=a.snapshot||s.results[id]
 return '<div class="unit">'+row(esc(room.floor)+' / '+esc(room.name)+' · '+(a.published?'Published':a.ready?'Ready':'Draft'),(v.missing?'Partial ':'')+money(v.sell)+' · '+v.missing+' unpriced')+
 (a.published?'':btn('open/'+id,'Continue',false)+' '+btn('remove/'+id,'Remove draft'))+' '+(a.takeoff?'':btn('copy/'+id,'Duplicate'))+'</div>'
 }).join(''))+(ready.length?card('Project review',row('Working budget · known costs',money(ready.reduce((n,[id])=>n+s.results[id].cost,0)))+row('Client price before tax · known lines',money(ready.reduce((n,[id])=>n+s.results[id].sell,0)))+'<p>Creates internal Build estimate lines and draft specifications, selections and linked schedule tasks. No client notification or approval. Published rooms are edited in the project modules.</p>'+btn('publish','Publish ready drafts',false)):'')
}
function rail(v){
 if(!v)return ''
 const lines=v.lines.filter(l=>!l.excluded)
 const total=(k,attr='total')=>lines.filter(k).reduce((n,l)=>n+l[attr],0)
 const profit=v.sell-v.cost
 return '<small>'+esc(steps[step])+' · cost '+money(total(l=>l.component===steps[step]))+'</small><h2>'+money(v.sell+(inclusive?v.tax:0))+'</h2><small>Room price '+(inclusive?'with tax':'before tax')+' · priced lines only</small>'+
 row('Estimated cost',money(v.cost))+row('Gross profit',money(profit))+row('Margin',v.sell?(100*profit/v.sell).toFixed(1)+'%':'—')+
 '<label><input type="checkbox" id="tax" '+(inclusive?'checked':'')+'> Include tax '+money(v.tax)+'</label>'+
 '<details '+(document.querySelector('#rail details')?.open?'open':'')+'><summary>Cost breakdown</summary>'+['Material','Labour','Subcontract','Allowance'].map(t=>row(t,money(total(l=>l.type===t)))).join('')+row('Labour hours',total(l=>l.unit==='HR','qty').toFixed(2))+row('Client selections',money(total(l=>l.selection,'sell')))+row(esc(v.pricing),v.rate/100+'%')+'</details>'+note(v.missing+' unpriced lines')+'<small>'+v.area.toFixed(1)+' SF · '+v.perimeter.toFixed(1)+' LF · '+v.height+' ft high</small>'
}
function review(v){
 const sets=new Map()
 v.lines.forEach((l,i)=>{
 const key=(sort==='category'?(l.selection?'Selections':'Specifications'):l[sort])||'Unassigned'
 if(!sets.has(key))sets.set(key,[])
 sets.get(key).push([l,i])
 })
 const active=v.lines.filter(l=>!l.excluded)
 const linked=active.filter(l=>l.catalog)
 const check=linked.filter(l=>['Inferred unit','Related labour rate'].includes(l.match))
 return '<div class="unit"><strong>Catalog coverage</strong>'+row(linked.length+' of '+active.length+' lines linked',v.missing+' unpriced')+(check.length?note(check.length+' rates need confirmation. Check inferred units and related labour rates before quoting.'):'')+'</div><p>'+esc(v.hvac)+'</p>'+[...v.errors,...v.flags].map(note).join('')+'<div class="steps">'+['component','trade','code','category','match'].map(x=>btn('sort/'+x,(x===sort?'✓ ':'')+(x==='match'?'Catalog status':x))).join('')+'</div>'+
 [...sets].map(([k,ls])=>'<details class="unit"><summary>'+esc(k)+' · '+money(ls.reduce((n,[l])=>n+l.total,0))+'</summary>'+ls.map(([l,i])=>'<details class="unit"><summary class="'+(l.excluded?'strike':'')+'">'+esc(l.name)+' · '+l.qty+' '+l.unit+' · '+(l.price===null?'Unpriced':money(l.total))+(l.manual?' · Override':'')+(l.changed?' · Check quantity':'')+'</summary><p>'+esc(l.body)+' · '+esc(l.match)+' · '+esc(l.catalog||l.code)+' '+esc(l.context)+' · '+esc(l.trade)+' · '+(l.selection?'Selection':'Specification')+'</p>'+(l.related?note('Related item only · verify scope and units. No price applied from '+l.related):'')+row('Calculated '+l.base+' '+l.unit+' × '+(l.price===null?'—':money(l.price)),btn('edit/'+i,'Adjust line'))+'</details>').join('')+'</details>').join('')+
 '<p>Missing rates are flagged and excluded. Confirm takeoffs and pricing before issuing documents.</p>'+(d.takeoff?'':btn('template','Save company template'))
}
function render(){
 bindings=[]
 const key=steps[step], v=s.results[rid]
 if(d.takeoff){
 stage.innerHTML='<div class="work">'+card(d.answers.Room[0].name,'<p>Change geometry and measurements in Plan takeoff. Adjust rates or quantities below.</p>'+review(v)+'<div class="pairline">'+btn('home','Back')+btn('ready','Ready for publish',false)+'</div>')+'<aside class="rail" id="rail">'+rail(v)+'</aside></div>'
 return
 }
 const hints={Room:'Enter decimal feet, or enter area and perimeter from your plans. Include reach-in closets in the room footprint.',Doors:'Choose framing for each opening. Use the same shared ID in both rooms to count a door once. Default 32 × 80 in, solid core, privacy hardware.',Windows:'Enter rough openings. Vinyl, double Low-E argon, white inside and out unless overridden.',Closets:'Confirm a closet type or choose None. Standard reach-in includes a shelf, rod, light and switch.',Electrical:'Two bedside receptacles count toward the preliminary total. Confirm locations with the electrician. Fan preparation and a smoke/CO alarm are included.',Mechanical:v?.hvac,Sound:'Enter the same unique wall ID on both sides of a shared partition.',Finishes:'Closet finishes default to painted drywall. Flooring and baseboards follow the bedroom.',Ceiling:'Partial feature areas leave the balance as painted drywall. Enter the highest point for vaulted ceilings.'}
 if(key==='Electrical'&&d.electrical&&Object.keys(d.electrical).length)hints.Electrical='Counts from Plan takeoff replace matching defaults. '+Object.entries(d.electrical).map(([k,v])=>k+' '+v).join(' · ')
 const body=key==='Review'?review(v):'<p>'+esc(hints[key]||'Choose applicable options. Leave optional fields blank to inherit standards.')+'</p>'+
 d.answers[key].map((a,i)=>'<div class="unit">'+(d.answers[key].length>1?row(key+' '+(i+1),btn('drop/'+i,'Remove')):'')+fields(a,schema[key](a))+'</div>').join('')+(repeat.includes(key)?btn('add','+ Add another'):'')+
 (step===0?'<details><summary>Floor standards · '+esc(d.answers.Room[0].floor)+'</summary>'+fields(floorCfg(),'height:Ceiling height · ft|flooring:Flooring:text|paint:Wall finish:text|base:Baseboard:text|ceiling:Ceiling:'+ceiling+'|heat:Heating:text|cool:Cooling:text')+'</details><details><summary>Project defaults and pricing</summary>'+fields(cfg.Project??={},'trim:Trim finish:Stained,Painted|dw:Door width · in|dh:Door height · in|waste:Trim waste %|window:Window material:text|glass:Glazing:text|colour:Exterior colour:text|cover:Window coverings:None,Supplier,Cedar Winds|density:SF per pot light (30)|sound:Sound insulation:'+sound+'|start:Bedroom work starts:date|capacity:Crew hours per day (8)')+'<p>Markup or margin comes from project settings. Tax follows the Build worksheet. Schedule tasks allow at least one workday per stage. Leave the start blank for undated drafts. Changes to shared standards apply across unpublished rooms.</p></details>':'')
 stage.innerHTML='<div class="pairline">'+btn('home','← Rooms and scope')+'<strong>'+esc(d.answers.Room[0].name)+' · '+(step+1)+' / '+steps.length+'</strong></div><progress value="'+(step+1)+'" max="'+steps.length+'"></progress><div class="steps">'+steps.map((k,i)=>'<button class="'+(i===step?'on':'')+'" data-go="step/'+i+'">'+esc(k)+'</button>').join('')+'</div><div class="work">'+card(key,body+'<div class="pairline">'+btn(step?'back':'home',step?'Back':'Save & exit')+btn(key==='Review'?'ready':'next',key==='Review'?'Ready for publish':'Continue →',false)+'</div>')+'<aside class="rail" id="rail">'+rail(v)+'</aside></div>'
}
function save(action='save',extra={}){
 clearTimeout(timer)
 const id=rid,tick=++revision
 const change=JSON.stringify({action,rid,answers:d?.answers,overrides:d?.overrides,step,config:cfg,...extra})
 status.textContent='Saving…'
 seq=seq.catch(()=>{}).then(async()=>{
 const response=await fetch(location.pathname,{method:'POST',body:new URLSearchParams({_csrf:root.dataset.csrf,change,version:s.version})})
 if(!response.headers.get('content-type')?.includes('application/json')){
 const doc=new DOMParser().parseFromString(await response.text(),'text/html')
 throw Error(doc.querySelector('p')?.textContent||'Reload to reconnect.')
 }
 const out=await response.json()
 if(!response.ok)throw Error(out.error)
 s.version=out.version;s.results=out.results
 if(action==='new'){rid=out.rid;drafts[rid]=d}
 if(action==='remove')delete drafts[id]
 Object.entries(drafts).forEach(([k,a])=>a.ready=out.ready.includes(k))
 if(tick===revision){
 dirty=false;status.textContent='Saved'
 if(document.querySelector('#rail')&&d)document.querySelector('#rail').innerHTML=rail(s.results[rid])
 }
 })
 seq.catch(e=>{status.textContent='Not saved · '+e.message})
 return seq
}
stage.addEventListener('input',ev=>{
 const el=ev.target
 if(el.id==='tax'){inclusive=el.checked;document.querySelector('#rail').innerHTML=rail(s.results[rid]);return}
 if(el.dataset.bind===undefined)return
 const {obj,k}=bindings[+el.dataset.bind]
 obj[k]=el.type==='checkbox'?el.checked:el.value
 dirty=true;revision++;status.textContent='Unsaved changes'
 clearTimeout(timer);timer=setTimeout(()=>save(),450)
 if(el.type==='checkbox'||el.tagName==='SELECT'){const open=[...stage.querySelectorAll('details')].map(n=>n.open);render();stage.querySelectorAll('details').forEach((n,j)=>{if(open[j])n.open=true})}
})
function dialog(title,html,done){
 const el=document.createElement('dialog')
 el.className='catalog-picker'
 el.innerHTML='<form class="stack"><h2>'+esc(title)+'</h2>'+html+'<div class="buttons">'+btn('cancel','Cancel')+'<button class="btn">Apply</button></div></form>'
 root.append(el);el.showModal()
 el.querySelector('[data-go]').onclick=()=>el.close()
 el.onclose=()=>el.remove()
 el.querySelector('form').onsubmit=ev=>{ev.preventDefault();const form=new FormData(ev.target);el.close();done(form)}
}
function choose(source,template){
 dialog(template?'Save reusable company template':'Duplicate bedroom',(template?'<input required name="title" placeholder="New template name"><label><input name="pricing" type="checkbox"> Include catalog links and project unit rates</label>':'')+s.steps.map(k=>'<label><input name="key" value="'+k+'" type="checkbox" checked> '+k+'</label>').join('')+'<p>Pricing uses current catalog links. Review shared IDs and project-specific notes before reuse.</p>',async form=>{
 const keys=form.getAll('key')
 if(template){
 const title=form.get('title')
 if(Object.hasOwn(s.templates,title)&&!confirm('Replace this company template?'))return
 await save('template',{title,keys,pricing:form.has('pricing')});location.reload()
 }else await create(Object.fromEntries(keys.map(k=>[k,source[k]])))
 })
}
async function create(from={}){
 const answers=defaults(),name=answers.Room[0].name
 from=structuredClone(from)
 if(from._links){cfg.links={...from._links,...cfg.links};cfg.rates={...from._rates,...cfg.rates};delete from._links;delete from._rates}
 Object.assign(answers,structuredClone(from))
 answers.Room[0].name=name
 for(const rows of Object.values(answers))for(const obj of rows){delete obj.link;delete obj.tag}
 d={answers,overrides:{}};step=0;rid=''
 await save('new');render()
}
function edit(l){
 const o=d.overrides[l.id]||{}, key=l.name+'|'+l.unit
 const choices=s.catalog.filter(x=>!x.normalized||x.normalized===l.unit).map(x=>({...x,ref:(x.normalized?'':'['+l.unit+'] ')+x.reference}))
 const typed=o.catalog||cfg.links?.[key]||''
 dialog(l.name,'<p>'+esc(l.match)+' · '+esc(l.catalog||l.code)+' · '+(l.price===null?'Unpriced':money(l.price)+' / '+l.unit)+'</p><label>Quantity · '+l.unit+'<input type="number" min="0" step="any" name="qty" value="'+esc(o.qty)+'" placeholder="'+l.base+'"></label><label>Unit cost · $<input type="number" min="0" step=".01" name="price" value="'+esc(o.price)+'"></label><label>Catalog item · '+l.unit+' or confirm blank unit<input name="catalog" list="matches" value="'+esc(typed)+'"></label><datalist id="matches">'+choices.map(x=>'<option value="'+esc(x.ref)+'">'+(x.price===null?'Unpriced':money(x.price))+'</option>').join('')+'</datalist><label><input type="checkbox" name="link"> Apply unit cost or catalog link to all matching lines in this project · '+esc(key)+'</label><label><input type="checkbox" name="exclude" '+(l.excluded?'checked':'')+'> Exclude this line</label><label><input type="checkbox" name="reset"> Restore calculated values</label>',async f=>{
 const value=f.get('catalog')
 if(f.has('reset'))delete d.overrides[l.id]
 else{
 if(value&&value!==typed&&!choices.some(x=>x.ref===value)){alert('Choose a catalog item from the list.');return}
 if(value.startsWith('['+l.unit+'] ')&&value!==typed&&!confirm('This item has no catalog unit. Confirm the price is per '+l.unit+' and covers the same scope.'))return
 if(f.has('link')){
 if(value&&f.get('price')){alert('Use a catalog link or a fixed unit cost.');return}
 ;(cfg.links??={})[key]=value
 ;(cfg.rates??={})[key]=f.get('price')
 }
 d.overrides[l.id]={unit:l.unit,price:f.has('link')?'':f.get('price'),qty:f.get('qty'),catalog:f.has('link')?'':value,exclude:f.has('exclude'),base:l.base}
 }
 dirty=true;await save();render()
 })
}
stage.addEventListener('click',async ev=>{
 const go=ev.target.closest('[data-go]')?.dataset.go
 if(!go||stage.inert)return
 const [act,i]=go.split('/')
 stage.inert=true
 try{
 if(d&&dirty)await save()
 if(act==='new')return await create()
 if(act==='copy')return choose(drafts[i].answers,false)
 if(act==='use')return await create(Object.values(s.templates)[+i])
 if(act==='template')return choose(d.answers,true)
 if(act==='edit')return edit(s.results[rid].lines[i])
 if(act==='remove'){
 if(confirm('Permanently remove only this unpublished draft?')){rid=i;await save('remove');home()}
 return
 }
 if(act==='publish'){
 if(Object.values(drafts).some(a=>!a.published&&!a.ready)){alert('Mark each draft ready first.');return}
 if(prompt('Publish all ready drafts into Build? Unpriced lines remain flagged. Type Publish to confirm.')==='Publish'){await save('publish',{confirm:'Publish'});location.reload()}
 return
 }
 if(act==='home')return home()
 if(act==='ready'){if(s.results[rid].errors.length){alert(s.results[rid].errors.join('\n'));return}await save('ready');return home()}
 if(act==='open'){rid=i;d=drafts[i];step=d.step||0}
 if(act==='sort')sort=i
 if(act==='step')step=+i
 if(act==='back')step--
 if(act==='next'){
 step++
 if(steps[step]==='Mechanical'&&!d.answers.Mechanical[0].zone&&!d.answers.Electrical[0].zone)step++
 if(steps[step]==='Sound'&&(!cfg.Project?.sound||cfg.Project.sound==='None')&&!d.answers.Sound[0].type&&!d.answers.Ceiling[0].sound)step++
 }
 if(['drop','add'].includes(act)){
 const rows=d.answers[steps[step]]
 if(Object.keys(d.overrides).length&&act==='drop'&&!confirm('Removing a component clears manual line overrides for this section to avoid reassigning them. Continue?'))return
 if(act==='drop'){
 rows.splice(+i,1)
 for(const key of Object.keys(d.overrides))if(key.startsWith(steps[step]+'/'))delete d.overrides[key]
 }else rows.push(structuredClone(defaults()[steps[step]][0]))
 }
 if(!['open','sort'].includes(act))await save()
 render()
 if(['next','back','step'].includes(act))root.scrollIntoView()
 }catch(e){status.textContent=e.message}finally{stage.inert=false}
})
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue=true}})
home()
})()
