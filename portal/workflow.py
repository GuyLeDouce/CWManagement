"""Cedar Winds workflow register and footing estimating rules."""
from pathlib import Path
from collections import Counter, defaultdict
from math import ceil, floor, isfinite, dist
from . import tracing, footing_costs as fc
from datetime import date
from .domain import integer_money

GROUPS={1:'Lead and design',21:'Build estimating',32:'Bids and specifications',40:'Rooms and selections',
        50:'Purchasing and inventory',57:'Finance and scheduling',64:'Field and client operations',
        81:'Access and handover',90:'Administration and accounting',100:'Portal operations',
        125:'Drawing geometry',134:'Foundation and formwork',208:'Excavation and allowances',233:'Schedule and visibility',249:'Weather delays'}
RULES=[]
for i,line in enumerate(Path(__file__).with_name('workflow.txt').read_text().splitlines(),1):
    answer,title,body=line.split('|')
    RULES.append(dict(n=i,answer=answer,title=title,body=body,group=GROUPS[max(k for k in GROUPS if k<=i)]))
STAGES=['Project standards','Drawings and calibration','Site preparation, excavation and services',
        'Footings, foundation and slabs','Structural framing by floor','Roof structure and roofing',
        'Exterior elevations and finishes','Windows and exterior doors','Interior walls and rooms',
        'Plumbing','HVAC and mechanical','Electrical and low voltage','Insulation and air sealing',
        'Interior finishes by room','Cabinetry, millwork and countertops','Decks, porches and exterior structures',
        'Landscaping and grading','Construction specifications','Permits, engineering and professional services',
        'Labour, overhead, markups, margins and taxes','Validation and management review','Build project and OFC generation']
RAILS=['2×4','2×6','2×8','2×10','2×12']
DEFAULTS=dict(corner=2,joint=1,step=4,end=2,kerf=0.125,stakes=30,fabric=200)
SOURCES={'Linear takeoff','Footprint','Area takeoff','Exterior wall'}

def sources(state):
    out={}
    for sid,s in state.get('drawings',{}).items():
        geom=s['geom']
        if s.get('compare') or not geom.get('scale'):continue
        cal=geom['scale']
        scale=float(cal['feet'])/dist(*cal['points'])
        for obj in geom['shapes']:
            if obj['kind'] not in SOURCES:continue
            pts=obj['points']
            closed=obj['kind'] not in tracing.LINE
            spans=[round(dist(a,b)*scale,6) for a,b in zip(pts,pts[1:]+(pts[:1] if closed else []))]
            out[sid+'/'+obj['id']]=dict(label=s['name']+' · '+obj['name'],length=round(sum(spans),6),
                area=tracing.measure(obj,s,scale)[0],closed=closed,spans=spans)
    return out

def num(value,limit=10000,minimum=0):
    n=float(value)
    if not isfinite(n) or not minimum<=n<=limit:raise ValueError
    return n

def count(value,limit=1000):
    n=num(value,limit)
    if n!=int(n):raise ValueError
    return int(n)

def read(form,shapes):
    cfg={k:num(form.get(k,v),1 if k=='kerf' else 100000) for k,v in DEFAULTS.items()}
    for k in ('corner','joint','step','end'):cfg[k]=count(cfg[k],100)
    runs=[]
    used=set()
    for key in form.getlist('key'):
        if not key.isdigit() or len(key)>6 or len(runs)>=100:raise ValueError
        def get(k,default=''):
            return form.get(k+key,default).strip()
        if get('remove'):continue
        ref=get('ref')
        if ref and (ref not in shapes or ref in used):raise ValueError
        used.add(ref)
        kind=get('mode','Strip')
        rail=get('rail',RAILS[0])
        if kind not in ('Strip','Pad') or rail not in RAILS:raise ValueError
        length=num(shapes[ref]['length'] if ref else get('length'),5000,.01)
        if ref and kind=='Pad' and not shapes[ref]['closed']:raise ValueError
        when=get('when')
        if when: when=date.fromisoformat(when).isoformat()
        pour=count(get('pour','1'),100)
        if not pour or get('pump','yes') not in ('yes','no'):raise ValueError
        runs.append(dict(pad_dowels=count(get('pad_dowels','0')),dowel_length=num(get('dowel_length','3'),20,.1),pour=str(pour),when=when,pump=get('pump','yes')=='yes',
            courses=get('courses') if kind=='Pad' else '',ref=ref,name=get('name')[:90],mode=kind,rail=rail,length=length,
            width=num(get('width','20'),600,.1),depth=num(get('depth','8'),120,.1),
            core=num(get('core','6'),36,.1),height=num(get('height','112'),360,.1),
            steps=count(get('steps','0')),deduct=count(get('deduct','0'),20000),
            corners=count(get('corners','0')),pads=count(get('pads','1'),100) if kind=='Pad' else 1,
            padstakes=count(get('padstakes','0')),note=get('note')[:300]))
    if not runs:raise ValueError
    return dict(cfg=cfg,runs=runs)

def round_up(n):
    return ceil(n-1e-9)

def stock(length,joints):
    # Shorten the final stock order in 2 ft increments, with 8 ft minimum per board.
    n=max(joints+1,round_up(length/16))
    extra=max(0,round_up((length-8*n)/2))
    full,part=divmod(extra,4)
    sizes=Counter({16:full,8:n-full-int(bool(part))})
    if part:sizes[8+2*part]+=1
    return sizes

def estimate(plan,shapes):
    cfg=plan['cfg']
    lumber=defaultdict(Counter)
    cuts=Counter()
    stakes=0
    fabric=0
    concrete=0
    details=[]
    pours={}
    steel=[]
    grid_count=0
    padcuts=defaultdict(list)
    scraps=defaultdict(list)
    dowels=bends=0
    kerf=cfg['kerf']/12
    pieces=0
    for r in plan['runs']:
        shape=shapes.get(r['ref'])
        if r['ref'] and not shape:raise ValueError
        length=shape['length'] if shape else r['length']
        w=r['width']
        pad=r['mode']=='Pad'
        copies=r['pads']
        if not copies:raise ValueError
        if pad and shape and not shape['closed']:raise ValueError
        closed=pad or bool(shape and shape['closed'])
        spans=shape['spans'] if shape else ([length,w/12]*2 if pad else [length])
        edges=1 if pad else 2
        corners=(len(spans) if closed else len(spans)-1)+r['corners']
        joints=[max(0,round_up((x-2)/14)-1) for x in spans]
        board=sum(spans)+2*sum(joints)
        sizes,dressed=fc.pad_sizes(r) if pad else ([r['rail']],0)
        pieces+=sum(j+1 for j in joints)*len(sizes)*copies
        if pieces>50000:raise ValueError
        for x,j in zip(spans,joints):
            if pad:
                for size in sizes:
                    padcuts[size].extend(([16]*j+[x-14*j])*copies)
            else:
                order=stock(x+2*j,j)
                lumber[r['rail']].update({size:n*2 for size,n in order.items()})
                spare=sum(size*n for size,n in order.items())-x-2*j-kerf
                if spare>0:scraps[r['rail']].extend([spare]*2)
                laps=max(0,round_up((x-20)/18))
                steel.extend(([20]*laps+[x-18*laps])*2)
        if pad:
            # Preliminary bounding rectangle. Irregular outlines need takeoff review.
            long=max(spans)
            short=shape['area']/long if shape else min(spans)
            cut=round(long*12+3,5)
            if cut+cfg['kerf']>168 or short<=0:raise ValueError
            cuts[cut]+=2*copies
            for size,across in ((short,long),(long,short)):
                n=(round_up(across)+1)*copies
                laps=max(0,round_up((size-20)/18))
                if len(steel)+n*(laps+1)>100000:raise ValueError
                steel.extend(([20]*laps+[size-18*laps])*n)
                grid_count+=n
            steel.extend([r.get('dowel_length',3)]*(r.get('pad_dowels',0)*copies))
            if len(steel)>100000:raise ValueError
        if not pad:
            bends+=corners
            dowels+=sum(round_up(x/4) for x in spans)+2*corners
            if dowels>100000:raise ValueError
        key=r.get('pour','1')
        when=r.get('when','')
        pump=r.get('pump',True)
        pour=pours.setdefault(key,dict(date=when,pump=pump,net=0,strip=0,pad=0,steps=0))
        if (when,pump)!=(pour['date'],pour['pump']):raise ValueError
        pour['pad' if pad else 'strip']+=sum(spans)*copies
        if not pad:pour['steps']+=r['steps']
        intervals=sum(round_up(x/4) for x in spans)+int(not closed)
        extras=corners*cfg['corner']+r['steps']*cfg['step']+sum(joints)*edges*cfg['joint']+2*int(not closed)*cfg['end']
        qty=(r['padstakes'] or 8) if pad else intervals*edges+extras-r['deduct']
        if qty<0 or r['deduct']>extras:raise ValueError
        stakes+=qty*copies
        area=shape['area'] if pad and shape else length*w/12
        vol=area*r['depth']/12*.028316846592*copies
        concrete+=vol
        pour['net']+=vol
        if not pad:
            fabric+=length
            if w+3+cfg['kerf']>168:raise ValueError
            cuts[w+3]+=intervals
        details.append(dict(pour=key,sizes=' + '.join(sizes),dressed=dressed,depth=r['depth'],name=r['name'] or (shape['label'] if shape else r['mode']),length=length,
            volume=round(vol,3),joints=sum(joints)*edges*copies,rail=round(board*edges*copies*len(sizes),3),
            stakes=qty*copies,cross=2*copies if pad else intervals,cut=cut if pad else w+3,
            wall=round(length*r['height']/12,2) if not pad else 0))
    # Best-fit decreasing across all widths. Remaining lengths in inches.
    if sum(cuts.values())>25000:raise ValueError
    from bisect import bisect_left,insort
    offcuts=[]
    for size,qty in sorted(cuts.items(),reverse=True):
        for _ in range(qty):
            i=bisect_left(offcuts,size+cfg['kerf'])
            left=offcuts.pop(i) if i<len(offcuts) else 168
            insort(offcuts,left-size-cfg['kerf'])
    lines=[]
    def add(key,label,qty,unit,rate=None):
        if qty:lines.append(dict(key=key,name=label,quantity=str(qty),unit=unit,default=rate))
    for rail,parts in padcuts.items():
        lumber[rail].update(fc.pack(parts,(8,10,12,14,16),kerf,scraps[rail]))
    for rail,order in sorted(lumber.items()):
        net=sum(s*n for s,n in order.items())
        # Reserve added to the actual cut list, once per lumber dimension.
        extra=net*.15
        reserve=stock(extra,0)
        for size,qty in sorted((order+reserve).items()):
            add(rail+'-'+str(size),f'{rail} SPF · {size} ft',qty,'EA',fc.SPF[rail]*size/100)
    add('stakes','2×2 × 24 in pointed stakes · 15 pack',round_up(stakes*1.15/15),'PACK',cfg['stakes'])
    rolls=max(0,round_up((fabric-2)/98))
    laps=max(0,rolls-1)
    required=(fabric+2*laps)*1.1
    add('fabric','62 in Fastfoot · 100 ft',round_up(required/100),'ROLL',cfg['fabric'])
    add('cross','1×3 strapping · 14 ft',round_up(len(offcuts)*1.15),'EA',5.60)
    fc.add_costs(lines,pours,steel,dowels,bends)
    return dict(grid_count=grid_count,pours=pours,dowels=dowels,bends=bends*2+2*bool(bends),details=details,lines=lines,stakes=round_up(stakes*1.15),boards=len(offcuts),
                fabric=round(required,2),laps=laps,concrete=round(concrete,3))
