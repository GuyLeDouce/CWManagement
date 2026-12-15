"""Project-local, calibrated sheet geometry. Measurements never come from client totals."""
import json
import math
import pathlib
import re
import subprocess
import sys
from copy import deepcopy
from . import guide,rooms,records
from .domain import uid
from .estimating import quantity

LINE={'Interior wall','Exterior wall','Linear takeoff'}
AREA={'Footprint','Roof plane','Area takeoff'}
EXTRA=LINE|AREA

def raster(raw,page):
    try:
        proc=subprocess.run([sys.executable,str(pathlib.Path(__file__).with_name('render_sheet.py')),str(page)],
            input=raw,capture_output=True,timeout=20,env={'LANG':'C.UTF-8'})
    except subprocess.TimeoutExpired:
        raise ValueError('Drawing took too long. Export a single page at a lower resolution.')
    if proc.returncode==2 and proc.stderr.startswith(b'Page not available'):
        raise ValueError(proc.stderr.decode()[:90])
    if proc.returncode:raise ValueError('Cannot read this drawing. Use an unlocked PDF, JPEG, WebP or PNG.')
    meta,image=proc.stdout.split(b'\n',1)
    return json.loads(meta),image

def positive(v,limit=100000):
    v=float(v)
    if not 0<v<=limit:raise ValueError('Check dimensions and calibration.')
    return v

def point(p,s):
    x,y=p
    if not (0<=x<=s['width'] and 0<=y<=s['height']):raise ValueError('Point outside drawing.')
    return x,y

def cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

def intersects(a,b,c,d):
    return (cross(a,b,c)*cross(a,b,d)<=0 and cross(c,d,a)*cross(c,d,b)<=0 and
        all(max(min(a[i],b[i]),min(c[i],d[i]))<=min(max(a[i],b[i]),max(c[i],d[i])) for i in (0,1)))

def measure(obj,s,scale):
    pts=[point(p,s) for p in obj['points']]
    line=obj['kind'] in LINE
    if not (2 if line else 3)<=len(pts)<=100 or len(set(pts))!=len(pts):
        raise ValueError('Trace distinct corners. Use up to 100 points per shape.')
    edges=list(zip(pts,pts[1:]+([] if line else pts[:1])))
    for i,(a,b) in enumerate(edges):
        for j,(c,d) in enumerate(edges[i+2:],i+2):
            if not line and not i and j==len(edges)-1:continue
            if intersects(a,b,c,d):raise ValueError('The outline crosses itself. Correct the corners.')
    perimeter=sum(math.dist(a,b) for a,b in edges)*scale
    area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in edges))*scale**2/2 if not line else 0
    if not line:positive(area,1000000)
    if obj['kind']=='Roof plane':area*=math.hypot(1,guide.num(obj.get('pitch'))/12)
    return round(area,3),round(positive(perimeter),3)

ELECTRICAL={'Light':('Ceiling light','Pot light','Ceiling fan','Fan with light'),
            'Switch':('Single','Double'),'Receptacle':('Duplex',)}

def electrical_counts(marks):
    counts={}
    for m in marks:
        kind=m['kind']
        if kind=='Light':
            k={'Ceiling light':'fixtures','Pot light':'pots','Ceiling fan':'fans','Fan with light':'combos'}[m['type']]
            counts[k]=counts.get(k,0)+1
        elif kind=='Switch':
            double=m['type']=='Double'
            counts['switches']=counts.get('switches',0)+1+double
            counts['dimmers']=counts.get('dimmers',0)+bool(m.get('dimmer'))+bool(double and m.get('secondDimmer'))
        elif kind=='Receptacle':counts['outlets']=counts.get('outlets',0)+1
    return counts

def validate(sheet,geom,lib):
    if not isinstance(geom,dict) or len(geom.get('shapes',[]))>150:raise ValueError('Limit each sheet to 150 shapes.')
    cal=geom.get('scale')
    factor=0
    if cal:
        a,b=[point(p,sheet) for p in cal['points']]
        distance=math.dist(a,b)
        if distance<5:raise ValueError('Use a longer dimension to calibrate.')
        factor=positive(cal['feet'])/distance
    if geom['shapes'] and not factor:raise ValueError('Set the scale first.')
    ids=set()
    for obj in geom['shapes']:
        if not re.fullmatch('[a-f0-9]{16,32}',obj['id']) or obj['id'] in ids:raise ValueError('Invalid shape ID.')
        ids.add(obj['id'])
        if obj['kind'] not in EXTRA and obj['kind'] not in lib['recipes']:raise ValueError('Choose a valid template.')
        if not 0<len(obj['name'].strip())<=90:raise ValueError('Name each shape using up to 90 characters.')
        positive(obj.get('height') or geom.get('height'),100)
        measure(obj,sheet,factor)
        if obj.get('unit','SF') not in ('LF','EA','SF'):raise ValueError('Choose a unit.')
        if obj['kind'] in EXTRA and obj.get('marks'):raise ValueError('Place openings in a room.')
        if obj.get('frame','') not in ('','2×4','2×6','2×8'):raise ValueError('Check framing.')
        if len(obj.get('marks',[]))>180:raise ValueError('Limit each room to 180 components.')
        for m in obj.get('marks',[]):
            point(m['at'],sheet)
            if m['kind'] in ELECTRICAL:
                if m['type'] not in ELECTRICAL[m['kind']] or any(type(m.get(k,False)) is not bool for k in ('dimmer','secondDimmer')):
                    raise ValueError('Check electrical symbol settings.')
                continue
            if m['kind']=='Closet' and 'ends' in m:
                a,b=[point(p,sheet) for p in m['ends']]
                m['w']=round(math.dist(a,b)*factor*12,4)
                m['at']=[(x+y)/2 for x,y in zip(a,b)]
            if m['kind'] not in ('Door','Window','Closet','Feature wall'):raise ValueError('Unknown component.')
            positive(m['w'],2000)
            positive(m['h'],2000)
            if not isinstance(m.get('link',''),str) or len(m.get('link',''))>90:raise ValueError('Check opening ID.')
            if m.get('frame','') not in ('','2×4','2×6','2×8'):raise ValueError('Check opening framing.')
            if not isinstance(m['type'],str) or len(m['type'])>80:raise ValueError('Check component type.')
    return factor

def textnum(n):
    return str(round(n,4))

def draft_for(sheet,geom,obj,scale,prior,lib):
    kind=obj['kind']
    area,perim=measure(obj,sheet,scale)
    height=positive(obj.get('height') or geom['height'],100)
    d=deepcopy(prior or dict(answers={k:[{}] for k in guide.STEPS},overrides={},step=0))
    ans=d['answers']
    r=ans['Room'][0]
    r.update(name=obj['name'].strip(),floor=sheet['floor'],height=textnum(height),
             area=textnum(area),perimeter=textnum(perim))
    marks=obj.get('marks',[])
    d['electrical']=electrical_counts(marks)
    def vals(k):return [m for m in marks if m['kind']==k]
    if kind=='Bedroom':
        if not prior:
            ans['Doors']=[{'door':'Single swing','frame':''}]
            ans['Closets']=[{'type':''}]
        parts={
          'Doors':[dict(door=m['type'],frame=m.get('frame',''),dw=str(m['w']),dh=str(m['h']),link=m.get('link','')) for m in vals('Door')],
          'Windows':[dict(type=m['type'],w=str(m['w']),h=str(m['h']),tag=m.get('link','')) for m in vals('Window')],
          'Closets':[dict(type=m['type'],cw=textnum(float(m['w'])/12),cd=str(m['h']),frame=m.get('frame','')) for m in vals('Closet')],
          'Feature walls':[dict(type=m['type'],length=textnum(float(m['w'])/12),height=textnum(float(m['h'])/12)) for m in vals('Feature wall')]}
        for section,values in parts.items():
            if values or section in d.get('traced',[]):
                old=ans[section]
                ans[section]=[{**(old[i] if i<len(old) else {}),**value} for i,value in enumerate(values)] or [{'type':'None','door':'None'}]
        d['traced']=[k for k,v in parts.items() if v]
        if obj.get('noCloset') and not parts['Closets']:ans['Closets']=[{'type':'None'}]
        if obj.get('noDoor') and not parts['Doors']:ans['Doors']=[{'door':'None'}]
        if obj.get('frame') and not parts['Doors'] and ans['Doors'][0].get('door')!='None':ans['Doors'][0]['frame']=obj['frame']
    else:
        d['step']=len(guide.STEPS)
        inputs=dict(area=textnum(area),perimeter=textnum(perim),height=textnum(height),
            doors=str(len(vals('Door'))),windows=str(len(vals('Window'))),
            openings=textnum(sum(float(m['w'])*float(m['h'])/144 for m in vals('Door')+vals('Window'))),
            trim_gap=textnum(sum(float(m['w'])/12 for m in vals('Door'))),
            shelves=textnum(sum(float(m['w'])/12 for m in vals('Closet'))))
        for k,v in obj.get('inputs',{}).items():
            if k in rooms.MEASURES and k not in inputs and v!='': inputs[k]=textnum(guide.num(v))
        inputs.update({k:str(v) for k,v in d['electrical'].items()})
        d['takeoff']=dict(kind=kind,inputs=inputs,marks=marks,notes=obj.get('notes','')[:360],
            selection=bool(obj.get('selection')),trade=obj.get('trade','')[:60],unit=obj.get('unit','SF'),
            shower=obj.get('shower','None'),heated=bool(obj.get('heated')))
    return d

def project(state,sid,proposed,lib):
    sheet=state['drawings'][sid]
    scale=validate(sheet,proposed,lib)
    builder=deepcopy(state.get('builder',dict(config={},drafts={})))
    drafts=builder['drafts']
    compare=sheet.get('compare')
    links=sheet.get('links',{}).copy()
    if compare:
        links=sheet['baselineLinks'].copy()
        for ref in links.values():
            if ref in drafts:
                drafts[ref].pop('published',None)
                drafts[ref].pop('drawingStamp',None)
    identifiers={o['id'] for o in proposed['shapes']}
    for key,ident in list(links.items()):
        if key not in identifiers or ident not in drafts:
            if ident in drafts and not compare:raise ValueError('Remove the linked draft in Project builder before deleting its outline.')
            if compare:drafts.pop(ident,None)
            del links[key]
    order=max((v['order'] for v in drafts.values()),default=0)
    for obj in proposed['shapes']:
        key=obj['id']
        ident=links.setdefault(key,sheet.get('spaces',{}).get(key) or uid())
        prior=drafts.get(ident)
        if prior and prior.get('published'):
            if prior.get('drawingStamp')!=source_stamp(obj,proposed):raise ValueError('Published geometry is locked. Start a separate revision sheet.')
            continue
        if prior and prior.get('drawingKind')!=obj['kind']:raise ValueError('Remove the linked draft before changing room type.')
        if prior and prior.get('drawingStamp')==source_stamp(obj,proposed):continue
        draft=draft_for(sheet,proposed,obj,scale,prior,lib)
        space=state.get('rooms',{}).get(ident)
        if space and draft.get('takeoff') and not compare:
            draft['takeoff'].update(parts=space['parts'],overrides=space['overrides'])
            draft['takeoff']['inputs'].update(space['inputs'])
        order+=1
        draft.update(order=prior['order'] if prior else order,drawing=sid,drawingKind=obj['kind'],drawingStamp=source_stamp(obj,proposed))
        draft.pop('ready',None)
        drafts[ident]=draft
    return builder,links

def source_stamp(obj,geom):
    return records.version([obj,geom['scale'],geom.get('height')])

def template_lines(d,defaults,add,errors,flags):
    info=d['takeoff']
    kind=info['kind']
    args=info['inputs']
    room=d['answers']['Room'][0]
    if kind in EXTRA:
        u=info['unit']
        if u not in ('LF','SF','EA'):raise ValueError('Invalid takeoff unit.')
        q=float(args['perimeter']) if u=='LF' else 1 if u=='EA' else float(args['area'])
        if kind in LINE and u=='SF':q=float(args['perimeter'])*float(args['height'])
        add(room['name'],q,u,trade=info['trade'] or kind,selection=info['selection'],body=info['notes'])
        return
    recipe=info.get('parts',defaults['recipes'].get(kind,[]))
    temp=dict(inputs=args,parts=recipe,shower=info['shower'],heated=info['heated'])
    values=rooms.measurements(temp)
    for name in rooms.active(temp):
        part=defaults['parts'][name]
        qty=rooms.component_qty(name,part,values)
        if qty=='':errors.append('Enter measurements for '+name+' in Plan takeoff, or set unused counts to zero.');continue
        finish=part.get('finish')
        standards=defaults.get('standards',{})
        detail=info.get('overrides',{}).get(finish) or standards.get(room['floor'],{}).get(finish) or standards.get('All',{}).get(finish)
        add(name,float(qty),part['unit'],trade=part['trade'],selection=part['selection'],
            body=' · '.join(x for x in (part.get('body'),detail,info['notes']) if x))
    for m in info['marks']:
        if m['kind'] in ('Window','Feature wall'):
            add(m['type']+' '+m['kind'],float(m['w'])*float(m['h'])/144,'SF',trade=m['kind'],selection=True,body=f"{m['w']} × {m['h']} in")
    if not recipe:errors.append('This room has no active recipe. Configure its components in Room library.')

def placements(state):
    return {rid:(sid,obj) for sid,s in state.get('drawings',{}).items() if not s.get('compare')
            for obj in s['geom']['shapes'] if (rid:=s.get('spaces',{}).get(obj['id']))}

def locked_inputs(obj):
    keys={'area','perimeter'}|set(electrical_counts(obj['marks']))
    for m in obj['marks']:
        keys.update({'Door':{'doors','trim_gap','openings'},'Window':{'windows','openings'},
                     'Closet':{'shelves'}}.get(m['kind'],set()))
    return keys

def room_fields(state,rid):
    r=state['rooms'][rid]
    return {k:r[k] for k in ('name','floor','kind','inputs','heated','shower','parts','overrides')}

def reflect(room,obj):
    keys=locked_inputs(obj)
    obj.update(name=room['name'],heated=room['heated'],shower=room['shower'],
               inputs={k:v for k,v in room['inputs'].items() if k not in keys|{'height'}})
    h=room['inputs'].get('height','')
    if not h or not obj.get('height') or float(obj['height'])!=float(h):obj['height']=h

def connect(state,sid,geom,lib,legacy=False):
    """One stable project room per outline. Comparison pages remain independent."""
    sheet=state['drawings'][sid]
    if sheet.get('compare'):return
    old=sheet.get('spaces',{})
    spaces=state['rooms']
    other={rid for rid,(page,_) in placements(state).items() if page!=sid}
    scale=validate(sheet,geom,lib)
    mapping={}
    for obj in geom['shapes']:
        key=obj['id']
        if obj['kind'] in EXTRA:continue
        rid=old.get(key) or sheet['links'].get(key) or obj.get('place')
        if rid and (not isinstance(rid,str) or rid in other or rid in mapping.values()):
            raise ValueError('This room is already on a drawing.')
        if rid and rid not in spaces and key not in sheet['links']:
            raise ValueError('Choose an existing room.')
        if not rid:
            rid=records.version([sid,key])[:32]
            if rid in spaces and (rid in other or rid in mapping.values()):raise ValueError('Room already placed.')
        mapping[key]=rid
        if legacy and rid in spaces:continue
        if rid in spaces and key not in old and key not in sheet['links'] and spaces[rid]['name']!=obj['name']:
            raise ValueError('Select the room again before placing it.')
        if rid not in spaces:
            tmp=rooms.add(state,lib,sheet['floor'],obj['kind'])
            spaces[rid]=spaces.pop(tmp)
        r=spaces[rid]
        if r['floor']!=sheet['floor']:raise ValueError('Choose a room on this floor.')
        if r['kind']!=obj['kind']:
            if r.get('roomScope') or key in sheet['links'] or key not in old:raise ValueError('This room uses another template.')
            r.update(kind=obj['kind'],parts=lib['recipes'][obj['kind']].copy())
        if state.get('builder',{}).get('drafts',{}).get(rid,{}).get('published'):continue
        if r.get('roomScope') and obj['name'].strip()!=r['name']:
            raise ValueError('Rename a room with attached scope in Rooms & spaces.')
        name=obj['name'].strip()
        if any(k!=rid and v['floor']==r['floor'] and v['name'].casefold()==name.casefold() for k,v in spaces.items()) and not legacy:
            raise ValueError('Room already exists. Select it before tracing or use a different name.')
        area,perim=measure(obj,sheet,scale)
        inputs={}
        for k,v in obj.get('inputs',{}).items():
            if k in rooms.MEASURES:rooms.set_measure(dict(inputs=inputs),k,str(v))
        inputs.update(area=textnum(area),perimeter=textnum(perim),height=textnum(float(obj.get('height') or geom['height'])))
        marks=obj['marks']
        for kind,k in [('Door','doors'),('Window','windows')]:
            count=sum(m['kind']==kind for m in marks)
            if count:inputs[k]=str(count)
        if 'openings' in locked_inputs(obj):
            inputs['openings']=textnum(sum(float(m['w'])*float(m['h'])/144 for m in marks if m['kind'] in ('Door','Window')))
        if 'trim_gap' in locked_inputs(obj):inputs['trim_gap']=textnum(sum(float(m['w'])/12 for m in marks if m['kind']=='Door'))
        if 'shelves' in locked_inputs(obj):inputs['shelves']=textnum(sum(float(m['w'])/12 for m in marks if m['kind']=='Closet'))
        inputs.update({k:str(v) for k,v in electrical_counts(marks).items()})
        rooms.measurements(dict(inputs=inputs))
        if obj.get('shower','None') not in ('None','Tiled','Acrylic'):raise ValueError('Choose a shower system.')
        if obj['kind']!='Bedroom':
            auto={'fixtures':['Light fixtures','Light installation'],'pots':['Pot lights'],'switches':['Switches'],
                  'outlets':['Receptacles'],'shelves':['Closet shelving']}
            r['parts']=[p for p in r['parts'] if p not in r.get('traceParts',[])]
            r['traceParts']=[p for k in sorted(locked_inputs(obj)) for p in auto.get(k,[]) if p in lib['parts'] and p not in r['parts']]
            r['parts']+=sorted(r['traceParts'])
        r.update(name=name,inputs=inputs,heated=bool(obj.get('heated')),shower=obj.get('shower','None'))
    sheet['spaces']=mapping
