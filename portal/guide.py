"""Project builder. Recompute every price on the server, including on final release."""
from math import ceil, hypot
from decimal import Decimal
from . import rooms, records
from .domain import integer_money, prorate, uid, insert
from .estimating import calculate
from .guide_catalog import Index, catalog

STEPS=['Room','Doors','Windows','Closets','Electrical','Mechanical','Finishes','Feature walls','Ceiling','Sound','Extras']
DOORS={'Single swing':1.5,'Double swing':4,'Pocket':6,'Sliding barn':4,'French':5}
WALLS={'Horizontal shiplap':.1,'Vertical shiplap':.125,'Tongue and groove':.125,'Board and batten':.2,'Reclaimed wood':.3}
FINISH={'Painted':.1,'Stained':.15,'Natural clear coat':.125}
def num(v,default=0):
    if v in (None,''): return default
    n=float(v)
    if not 0<=n<=1000000: raise ValueError('Use positive measurements up to 1,000,000.')
    return n

def evaluate(d,config,defaults,items,shared):
    answers=d['answers']
    def group(k): return answers.get(k,[{}])[0]
    from .standards import FLOORS
    standard=group('Finishes').get('standards')
    r=group('Room')
    if not isinstance(items,Index):items=Index([])
    items.for_room(r)
    floor=r.get('floor','Main floor')
    f=config.get(floor,{})
    p=config.get('Project',{})
    pricing=defaults['pricing']
    rate=defaults['rate']
    tax=defaults.get('tax',1300)
    lines=[]; errors=[]; flags=[]
    if not f.get('heat') or not f.get('cool'):flags.append('Confirm the heating and cooling systems for this floor.')
    if not r.get('name','').strip() or len(r.get('name',''))>90: errors.append('Name the bedroom using up to 90 characters.')
    length,width=num(r.get('length')),num(r.get('width'))
    area=num(r.get('area'),length*width)
    perimeter=num(r.get('perimeter'),2*(length+width) if length and width else 0)
    height=num(r.get('height'),num(f.get('height')))
    if not area or not perimeter or not height: errors.append('Enter area, perimeter and ceiling height or use dimensions and a floor height.')
    style=r.get('style','Flat')
    pitch=num(r.get('pitch'))/12 if style!='Flat' else 0
    ceiling=num(r.get('surface'),area*hypot(1,pitch))
    if style!='Flat' and not r.get('surface') and not pitch: errors.append('Enter ceiling pitch or actual ceiling area.')
    extra=num(r.get('extra'),width*width*pitch/2 if style in ('Vaulted','Cathedral') else 0)
    if style!='Flat' and not r.get('extra'): flags.append('Verify additional wall area and ceiling geometry.')
    trim=p.get('trim','Stained')
    opening=gap=closet_area=closet_wall=closet_trim=0
    part='Room'
    indexes={}
    def add(name,q=1,unit='EA',price=None,trade=None,typ='Material',selection=False,body='',key=None):
        if q<=0:return
        k=part+'/'+(key or name)
        indexes[k]=indexes.get(k,0)+1
        ident=k+'/'+str(indexes[k])
        override=d.get('overrides',{}).get(ident,{})
        if override.get('unit',unit)!=unit:
            flags.append('Review changed unit for '+name)
            override={}
        original=round(q,4)
        qty=num(override.get('qty'),original)
        key=name+'|'+unit
        links=config.get('links',{})
        rates=config.get('rates',{})
        if unit=='HR' and not (links.get(key) or rates.get(key)):
            key='Labour|HR'  # Preserve earlier project-wide labour settings.
        ref=override.get('catalog') or links.get(key)
        item,code,match=items.resolve(name,unit,part,trade or part,ref)
        fallback=defaults.get('parts',{}).get(name,{})
        if not item and not ref and fallback.get('unit','').upper()==unit:
            if fallback.get('catalog_name'):
                item=items.get((fallback['catalog_name'],unit))
                if item:match='Room library'
            elif fallback.get('rate') and price is None:price=fallback['rate']
        if not ref and not override.get('price') and rates.get(key):
            item=None
            match="Project rate"
            price=rates.get(key) or price
        cents=item['price'] if item else (integer_money(price) if price is not None and not ref else None)
        if override.get('price','')!='':
            cents=integer_money(override['price'])
            match='Override'
        elif price is not None and not item and not ref and match!='Project rate':match='Allowance'
        if item and (item['price'] is None or item['price']<=0):cents=None
        if cents is not None and cents<0: raise ValueError('Rates must be positive.')
        excluded=bool(override.get('exclude'))
        total=integer_money(Decimal(str(qty))*Decimal(cents or 0)/100) if not excluded else 0
        data=dict(lines=[dict(total=total)],pricing=pricing,rate=rate)
        calculate(data)
        lines.append(dict(id=ident,name=name,component=part,trade=trade or part,unit=unit,qty=qty,base=original,
            price=cents,total=total,sell=data['sell'],type=typ,selection=selection,body=body,excluded=excluded,
            code=item['code'] if item and match!='Related labour rate' else code,catalog=item['name'] if item else '',match=match,
            related='' if item else items.related(name,part,trade,unit),context=item['context'] if item else '',vendor=item['vendor'] if item else '',tags=item['tags'] if item else '',
            cost_type=item['cost_type'] if item else '',catalog_id=item['catalog_id'] if item else '',
            manual=bool(override),changed=bool(override and override.get('base')!=original)))
    if d.get('takeoff'):
        from .tracing import template_lines
        flags.clear()
        if d['takeoff']['kind'] in ('Interior wall','Exterior wall','Linear takeoff'):
            errors.clear()
        part=d['takeoff']['kind']
        template_lines(d,defaults,add,errors,flags)
        return finish_preview(lines,errors,flags,pricing,rate,'',area,perimeter,height,ceiling,tax)
    def labour(name,h,trade='Carpentry'): add(name,h,'HR',70 if standard else None,trade=trade,typ='Labour')
    def sub(name,q=1,unit='EA',price=None,trade=None,selection=False,body=''):
        add(name,q,unit,price,trade,'Subcontract',selection,body)
    def allowance(name,q=1,unit='EA',price=None,trade=None,body=''):
        add(name,q,unit,price,trade,'Allowance',True,body)
    def casing(lf,h,touch,finish,depth=0,kind='Casing'):
        add(kind+' · clear pine',lf*(1+num(p.get('waste'),10)/100),'LF',trade='Trim',body='Mill shaped, eased edge · '+finish)
        labour(kind+' installation',h)
        factor=max(1,depth/4.5)
        labour(kind+' sanding',lf*.015*factor)
        labour(kind+' · '+finish,lf*(.05 if finish=='Painted' else .04)*factor)
        labour(kind+' touch-ups',touch)
        add(finish+' finish supplies',lf*2*((depth or 4.5)+.75)/12,'SF',trade='Painting')
    def door(a,closet=False):
        nonlocal gap,opening
        t=a.get('door','Double swing' if closet else 'Single swing')
        if t=='Open':return
        framing=a.get('frame')
        if not framing:errors.append('Select framing for each door opening.')
        double=t in ('Double swing','French','Double bifold')
        w=num(a.get('dw'),min(72,max(24,int(num(a.get('cw'),6)*12/6)*6-6)) if closet else num(p.get('dw'),32))
        h=num(a.get('dh'),num(p.get('dh'),80))
        if not closet:
            gap+=(w+9)/12
            opening+=w*h/144
        depth=num(a.get('depth'),{'2×4':4.5,'2×6':6.5,'2×8':8.25}.get(framing,4.5))
        finish=a.get('finish') or trim
        hardware=a.get('handle') or ('Passage' if closet else 'Privacy')
        desc=f'{w:g} × {h:g} in · solid core · {depth:g} in clear pine jamb · {finish} · '+a.get('link','')
        allowance(f'{t} door {w:g}×{h:g}',trade='Doors',body=desc)
        hrs=num(a.get('hours'),DOORS.get(t,0))
        if not w*h:errors.append('Enter positive door dimensions.')
        if not hrs:errors.append('Enter installation hours for custom or sliding closet configurations.')
        labour(t+' door installation',hrs)
        sets=2 if double else 1
        allowance(hardware+' handles',sets,trade='Doors')
        if closet and double:add('Ball catch',2,trade='Doors')
        labour('Hardware installation',3 if closet and double else sets)
        labour('Slab finishing',3*sets*max(1,w*h/(sets*32*80))*(1.25 if t=='French' or a.get('glass') else 1),'Painting')
        slab_area=(2*w*h+3.5*(w+sets*h))/144
        supplied=items.resolve(finish+' slab supplies','EA',part,'Painting',None)[0]
        if (supplied and supplied['normalized']=='EA' and not any('slab supplies/' in k and v.get('unit')!='EA' for k,v in d.get('overrides',{}).items())
                and not any(config.get(t,{}).get(finish+' slab supplies|SF') for t in ('links','rates'))):
            add(finish+' slab supplies',sets,'EA',trade='Painting',body=f'{slab_area:.2f} SF including faces and edges · priced per slab')
        else:
            add(finish+' slab supplies',slab_area,'SF',trade='Painting')
        labour('Jamb sanding and '+finish,(2*h+w)/12*(.065 if finish=='Painted' else .055),'Painting')
        sides=a.get('sides','Both')
        for j in range(0 if sides=='None' else 1 if sides=='One' else 2):
            fin=(a.get('reverse') if j else None) or finish
            mult=(1.25 if double or t=='Pocket' else 1)*(.75 if sides=='One' else .5)
            casing(2*max(8,2*ceil((h+4.5)/24))+max(4,2*ceil((w+9)/24)),mult*(2 if fin=='Painted' else 2.5),mult*(1 if fin=='Painted' else .5),fin)
    part='Doors'
    for a in answers.get(part,[]):
        if a.get('door')=='None':continue
        if a.get('link') and not shared('door',a['link']):
            gap+=(num(a.get('dw'),32)+9)/12
            opening+=num(a.get('dw'),32)*num(a.get('dh'),80)/144
            flags.append('Shared door already priced in adjoining room.')
            continue
        door(a)
    part='Windows'
    for a in answers.get(part,[]):
        if a.get('type','None')=='None':continue
        w,h=num(a.get('w'))/12,num(a.get('h'))/12
        if not w*h:errors.append('Enter window rough openings in inches.');continue
        sf=w*h; lf=2*(w+h); opening+=sf
        t=a['type']; special=t=='Specialty'
        mat=a.get('material') or p.get('window','Vinyl')
        label=f'{mat} {t} {w*12:g}×{h*12:g}'
        desc=' · '.join([a.get('tag',''),a.get('glass') or p.get('glass','Double Low-E argon'),a.get('colour') or p.get('colour','White'),'White interior'])
        if items.get((label,'EA')): allowance(label,trade='Windows',body=desc)
        else: allowance(mat+' '+t+' window allowance',sf,'SF',trade='Windows',body=label+' · '+desc)
        hrs=next((v for limit,v in [(6,2),(12,2.75),(20,4.25),(30,5.5),(40,8.5)] if sf<=limit),0)
        if not hrs and not a.get('hours'):errors.append('Review installation hours above 40 SF.')
        items.window=(sf,special)
        labour('Window installation',num(a.get('hours'),hrs*(1.25 if floor=='Upper floor' else 1)*(1.5 if special or t=='Combination' else 1)))
        for title,n in [('Flashing tape',(2*h+w)*1.15),('Stretch sill membrane',(w+1)*1.1),('Low expansion foam',lf),('Exterior sealant',lf),('Interior airtight tape',lf)]:
            add(title,n,'LF')
        add('Window shims and fasteners',price=15)
        depth=num(a.get('depth'),max(0,num(a.get('wall'),6)-num(a.get('frame'),0)+num(a.get('offset'))))
        if not a.get('depth') and not a.get('frame'):flags.append('Verify window jamb depth against selected frame.')
        mult=num(a.get('factor'),150 if special else 100)/100
        fin=a.get('finish') or trim
        casing(lf,(.5+.125*lf)*mult,0,fin,depth,'Window jamb')
        casing(lf+3,((.75 if fin=='Painted' else 1.25)+.05*lf)*mult,(1 if fin=='Painted' else .5)*mult,fin)
        cover=a.get('cover') or p.get('cover')
        if cover in ('Supplier','Cedar Winds'):
            allowance('Window covering · '+cover,trade='Coverings')
            if cover=='Cedar Winds':labour('Covering installation',1.5)
    traced=d.get('electrical',{})
    part='Closets'
    if not answers.get(part) or not group(part).get('type'):errors.append('Confirm the closet configuration, including no closet.')
    for a in answers.get(part,[]):
        t=a.get('type')
        if not t or t=='None':continue
        if t in ('Walk-in','Wardrobe','Custom'):
            allowance(t+' closet',trade='Millwork',body=a.get('notes',''))
            flags.append('Review separate closet scope and room quantities.');continue
        w=num(a.get('cw')); dep=num(a.get('cd'),24)/12
        if not w:errors.append('Enter reach-in closet width.');continue
        closet_area+=w*dep
        closet_wall+=2*(w+dep)*num(a.get('ch'),height)
        closet_trim+=max(0,2*(w+dep)-num(a.get('dw'),w*12-6)/12-.75)
        door(a,True)
        if a.get('organizer'):sub('Closet organizer',w,'LF',200,'Millwork',True)
        else:
            if (num(a.get('shelf'),12)==12 and items.resolve('Shelf and rod','LF',part,part,None)[0]
                    and not any('melamine shelf' in k or 'White steel rod' in k for k in d.get('overrides',{}))
                    and not any(k in config.get(t,{}) for t in ('links','rates') for k in ('White melamine shelf|LF','White steel rod|LF'))):
                add('Shelf and rod',w,'LF',body='¾ × 12 in white melamine shelf and white painted steel rod')
            else:
                add('White melamine shelf',w,'LF',body='¾ in × '+str(a.get('shelf') or 12)+' in')
                add('White steel rod',w,'LF')
            add('Shelf and rod brackets',ceil(w*12/32)-1)
            add('Matching trim cleats',w+num(a.get('shelf'),12)/6,'LF')
            labour('Closet installation',1+.2*w)
        if 'fixtures' not in traced:allowance('Closet light',trade='Electrical')
        if 'switches' not in traced:sub(a.get('control','Wall switch'),trade='Electrical')
        if a.get('notes'):allowance('Closet customization',trade='Millwork',body=a['notes'])
    part='Electrical'
    e=group(part)
    runs=[num(v.strip()) for v in e.get('runs','').split(',') if v.strip()]
    outlets=num(e.get('outlets'),max(2,sum(ceil(x/11.81) for x in runs) if runs else ceil(max(0,perimeter-gap)/11.81)))
    if 'outlets' in traced:
        outlets=traced['outlets']
        flags.append('Receptacle total follows the drawing. Confirm all locations.')
    else:flags.append('Confirm receptacle locations and count with the electrical contractor. Two bedside outlets included.')
    usb=min(outlets,num(e.get('usb'))) if 'outlets' in traced else num(e.get('usb'))
    sub('White Decora duplex',max(0,outlets-usb)+(0 if 'outlets' in traced else num(e.get('more'))))
    sub('USB-C duplex',usb)
    sub('Smoke and CO alarm')
    fans=traced.get('fans',0)+traced.get('combos',0)
    lighting=any(k in traced for k in ('fixtures','fans','combos'))
    sub('Fan-rated box and control wiring',max(1,fans))
    fixtures=traced.get('fixtures',0) if lighting else int(not e.get('fan') or bool(e.get('both')))
    if fixtures:
        allowance('Ceiling fixture',fixtures,price=250)
        sub('Fixture installation',fixtures)
        if 'switches' not in traced:sub(e.get('switch','White Decora single pole'))
    if fans or (not lighting and e.get('fan')):
        allowance('Ceiling fan',traced.get('fans',0) if lighting else 1,price=500)
        if traced.get('combos'):allowance('Ceiling fan with light',traced['combos'],price=500)
        sub('Fan installation · '+style+(' high' if height>9 else ''),fans or 1,body=e.get('controls') or 'Manufacturer controls')
    pots=0
    if 'pots' in traced or e.get('pots'):
        pots=traced.get('pots',num(e.get('count'),2*ceil(area/(2*max(1,num(p.get('density'),30))))))
        sub(e.get('light') or ('LED gimbal' if pitch else '4 in white slim LED'),pots)
        if 'switches' not in traced:sub(e.get('dimmer') or 'Decora dimmer')
    if 'switches' in traced:
        sub('White Decora single pole',traced['switches']-traced['dimmers'])
        sub('Decora dimmer',traced['dimmers'])
    if e.get('sconce'):
        n=num(e.get('number'),2)
        allowance('Bedside sconce',n,price=250)
        sub('Sconce installation',n)
        ctrl=e.get('scontrol','Individual switches')
        if 'switches' not in traced and ctrl!='Integrated':sub(ctrl,1 if ctrl=='Shared switch' else n)
    if e.get('tv'):
        for k in ('Elevated outlet','CAT6','TV blocking','Conduit','Coax','Media box','Bracket','TV installation'):
            if e.get(k,k in ('Elevated outlet','CAT6','TV blocking','Conduit')):sub(k)
    sub('Additional CAT6',num(e.get('data')),body=e.get('locations',''))
    part='Mechanical'
    if group(part).get('zone'):sub('Independent bedroom zoning',selection=True)
    hvac=' · '.join([f.get('heat') or 'Heating pending',f.get('cool') or 'Cooling pending','Registers and returns by mechanical contractor. Include in floor package.'])
    part='Feature walls'
    feature=removed=0
    for a in answers.get(part,[]):
        t=a.get('type')
        if not t or t=='None': continue
        w=num(a.get('length')); h=num(a.get('height'),height)
        sf=num(a.get('area'),w*h)
        if not sf or not h:errors.append('Enter feature wall dimensions.');continue
        feature+=sf
        if a.get('substrate')=='None' or (not a.get('substrate') and (t in WALLS or t in ('Stone veneer','Brick veneer'))):removed+=sf
        if t in ('Vertical shiplap','Board and batten','Stone veneer','Brick veneer'):
            lf=(ceil(h*12/max(1,num(a.get('spacing'),16)))+1)*(w or sf/max(h,1))+2*h+num(a.get('additional'))
            add('1×3 SPF strapping',lf,'LF')
            labour('Wall strapping',1+.025*lf)
            flags.append('Verify jamb depth at openings on strapped walls.')
        if t in WALLS:
            vertical=t=='Vertical shiplap' or (a.get('direction','Vertical')=='Vertical' and t!='Horizontal shiplap')
            run=h if vertical else w or sf/max(h,1)
            rows=ceil(sf/max(run,.01)*12/max(.1,num(a.get('coverage'),5)))
            stock=min(range(8,17,2),key=lambda x:ceil(rows*ceil(run/x)/max(1,int(x/run)))*x)
            allowance(t+' '+str(stock)+' ft',ceil(ceil(rows*ceil(run/stock)/max(1,int(stock/run)))*1.15),'EA',trade='Millwork')
            labour(t+' installation',1+sf*WALLS[t])
            finish=a.get('finish') or trim
            if finish in FINISH:
                labour(t+' finishing',sf*FINISH[finish],'Painting')
                add(finish+' all faces and edges',sf*2+num(a.get('edges')),'SF',trade='Painting')
        elif t in ('Stone veneer','Brick veneer'):
            corners=num(a.get('corners'))
            allowance(t,max(0,sf-corners*num(a.get('credit'),.75))*(1+num(a.get('waste'),10)/100),'SF',25 if t=='Stone veneer' else 20,'Masonry')
            allowance(t+' corners',corners,'LF',trade='Masonry')
            sub('Veneer installation',sf,'SF',trade='Masonry')
            sub('Corner installation',corners,'LF',trade='Masonry')
            sub('Substrate package',sf,'SF',trade='Masonry',body='Mason supplies and installs ½ in plywood, ¼ in cement board, lath and scratch coat. Verify assembly.')
        elif t=='Wallpaper':
            allowance(t,sf,'SF',10)
            sub('Wallpaper installation',sf,'SF',7)
        elif t=='Accent paint':sub('Accent paint',sf,'SF',trade='Painting',body=a.get('notes',''))
        else:allowance(t,sf,'SF',{'Decorative mouldings':25,'Wood slat panels':40}.get(t),body=a.get('notes',''))
    enhanced=overhead=0
    for a in answers.get('Sound',[]):
        if (a.get('type') or p.get('sound'))=='Enhanced':
            if a.get('above'): overhead=ceiling
            else: enhanced+=num(a.get('length'))*height
    part='Finishes'
    u=group(part)
    floor_sf=area+(0 if u.get('included') else closet_area)
    wall=max(0,perimeter*height+extra+closet_wall)
    if feature>wall:errors.append('Feature walls exceed wall area.')
    label=u.get('flooring') or u.get('product') or f.get('flooring') or 'Floor covering'
    product=u.get('product') or label
    if standard and product in FLOORS:
        waste,rates,install=FLOORS[product]
        tier=u.get('tier')
        if not tier:errors.append('Select a flooring quality level or Custom for quotation.')
        price=dict(zip(('Standard','Premium','Luxury'),rates)).get(tier)
        allowance(label,floor_sf*(1+num(u.get('waste'),waste)/100),'SF',price,trade='Flooring')
        labour('Subfloor preparation',floor_sf*(.015 if floor=='Lower floor' else .01),'Flooring')
        if install is None:
            labour('LVP installation',floor_sf*.04,'Flooring')
        else:
            sub(product+' installation',floor_sf,'SF',install,trade='Flooring')
        if product=='Carpet':
            add('8 lb rebond underpad',floor_sf,'SF',1.5,trade='Flooring')
        flags.append('Consolidate by flooring product before ordering full cartons and one spare.')
    else:
        allowance(label,floor_sf*(1+num(u.get('waste'))/100),'SF',trade='Flooring')
        sub('Floor installation',floor_sf,'SF',trade='Flooring')
    add(u.get('base') or f.get('base') or 'Baseboard',max(0,perimeter-gap+closet_trim),'LF',trade='Trim')
    def board(name,sf):
        if standard and (name=='Wall drywall' or '½ in' in name):
            sloped=name.startswith('Ceiling') and style in ('Vaulted','Sloped','Cathedral')
            sub(name,sf,'SF',5.85 if sloped else 4.5,trade='Drywall',body='Supply, installation and Level 4 finish')
            return
        # Keep existing complete subcontract rates intact. Split only where
        # the catalog explicitly identifies install/tape/sand separately.
        ref=items.resolve(name,'SF',part,'Drywall',None)[0]
        if sf>0 and ref and 'install, tape and sand' in ref['description'].lower():
            add(name.split()[0]+' drywall material',sf,'SF',trade='Drywall')
            sub(name,sf,'SF',trade='Drywall',body='Installation, tape and sanding only')
            flags.append('Verify compound, edge trim and fasteners once in the project drywall bid.')
        else:sub(name,sf,'SF',trade='Drywall')
    board('Wall drywall',max(0,wall-removed-enhanced-(0 if u.get('gross') else opening)))
    sub(u.get('paint') or f.get('paint') or 'Wall painting',max(0,wall-feature-(0 if u.get('grosspaint') else opening)),'SF',trade='Painting',selection=True)
    part='Ceiling'
    c=group(part)
    finish=c.get('type') or f.get('ceiling') or 'Painted drywall'
    sf=num(c.get('partial'),ceiling)
    if sf>ceiling+.001:errors.append('Partial ceiling exceeds the room ceiling.')
    closet_ceiling=0 if u.get('included') else closet_area
    drywall=max(0,ceiling-overhead)+closet_ceiling-(0 if finish=='Painted drywall' else sf)
    board('Ceiling drywall '+(c.get('thickness') or '½ in')+' Level 4',drywall)
    sub('Ceiling painting',ceiling+closet_ceiling-(0 if finish=='Painted drywall' else sf),'SF',trade='Painting',body=(c.get('paint') or 'Flat white')+' · primer and two finish coats')
    high=num(c.get('peak'),height)
    if high>20 and not c.get('rise'):errors.append('Review height adjustment above 20 ft.')
    factor=1+(num(c.get('rise'),0 if high<=9 else 15 if high<=12 else 30 if high<=16 else 50)+(num(c.get('slope'),25) if style in ('Vaulted','Sloped','Cathedral') else 0))/100
    if finish=='Tongue and groove':
        def boards(run):
            run=max(.1,run)
            rows=ceil(sf/run*12/5)
            return ceil(rows/max(1,int(14/run))) if run<=14 else ceil(rows*run/14)
        options=[boards(n) for n in (length,width) if n]
        count=min(options) if options else ceil(sf*12/70)
        if c.get('run'):count=boards(num(c['run']))
        qty=ceil(count*(1+num(c.get('waste'),15)/100))
        allowance('Prefinished pine',qty*14,'LF',3.25,body=f'{qty} × 14 ft boards · 5½ in width, 5 in coverage · client selects finish')
        lf=num(c.get('strap'),sf*.75+perimeter)
        add('1×3 SPF ceiling strapping',lf,'LF',body='16 in on centre')
        labour('Ceiling strapping',(1.5+.0375*lf)*factor)
        labour('Pine ceiling installation',(2+.15*sf)*factor)
        add('Ceiling fasteners',ceil(sf*12/5*.75),'EA')
    elif finish=='Suspended':
        count=ceil(width/2)*ceil(length/2) if length*width and not c.get('partial') else ceil(sf/4)
        allowance('White acoustic tile 2×2',ceil(count*(1+num(c.get('tile'),15)/100)))
        for title,n in [('Main tees 12 ft',sf/48),('Cross tees 4 ft',sf/8),('Cross tees 2 ft',sf/8),('Perimeter angle 10 ft',perimeter/10),('Hanger wires',sf/16),('Grid fasteners',sf/16)]:
            add((c.get('grid') or 'White')+' '+title,ceil(n*(1+num(c.get('gw'),15)/100)))
        labour('Grid installation',3+.1*sf)
        labour('Tile installation',.075*sf)
        labour('Fixture cutouts',.25*num(c.get('holes'),pots+(fixtures+fans if lighting else 1)))
    elif finish=='Custom':allowance('Custom ceiling',sf,'SF',body=c.get('notes',''))
    if c.get('beams'):
        lf=num(c.get('amount'),1)*num(c.get('beam'))
        if not lf:errors.append('Enter beam length.')
        add('Hollow pine beam '+(c.get('size') or '6×8'),lf*(1+num(c.get('bw'),15)/100),'LF',40,body=trim)
        labour('Beam finishing',.25*lf)
        labour('Beam installation',.5*lf*factor)
    part='Sound'
    for a in answers.get(part,[]):
        t=a.get('type') or p.get('sound')
        if not t or t=='None':continue
        if not a.get('above') and not a.get('link'):flags.append('Add a shared wall ID if this partition also appears in another room.')
        if a.get('link') and not shared('wall',a['link']):continue
        sf=ceiling if a.get('above') else num(a.get('length'))*height
        if not sf:errors.append('Enter shared wall length or select overhead insulation.')
        if t=='Enhanced':
            sub('Enhanced sound assembly',sf,'SF',25,'Insulation',body='Safe’n’Sound, acoustic sealant, isolation clips, hat channels and double drywall.')
            flags.append('Check the automatic drywall deduction against the enhanced assembly bid.')
        else:sub('ROCKWOOL Safe’n’Sound',sf,'SF',4,'Insulation')
    part='Extras'
    for a in answers.get(part,[]):
        if a.get('type') and a['type']!='None': allowance(a['type'],trade='Exterior doors',body=a.get('notes',''))
    for x in lines:
        if x['type']=='Labour' and x['trade']=='Carpentry':
            x['trade']={'Ceiling':'Ceiling','Doors':'Doors','Windows':'Windows','Closets':'Millwork','Feature walls':'Millwork'}.get(x['component'],'Carpentry')
    return finish_preview(lines,errors,flags,pricing,rate,hvac,area,perimeter,height,ceiling,tax)

def finish_preview(lines,errors,flags,pricing,rate,hvac,area,perimeter,height,ceiling,tax):
    active=[x for x in lines if not x['excluded']]
    cost=sum(x['total'] for x in active)
    sell=sum(x['sell'] for x in active)
    missing=sum(x['price'] is None and x['qty']>0 for x in active)
    if any(l['qty']!=int(l['qty']) and l['unit']=='EA' for l in lines):errors.append('Use whole quantities for individual items.')
    if any(l['qty']>1000000 for l in lines):errors.append('Check unusually large dimensions.')
    if missing:flags.append(f'{missing} unpriced lines excluded from totals. Review allowances before sending an OFC.')
    if any(x['changed'] for x in active):flags.append('Measurements changed under a manual override.')
    if not active:errors.append('Include at least one component.')
    return dict(lines=lines,errors=list(dict.fromkeys(errors)),flags=list(dict.fromkeys(flags)),cost=cost,sell=sell,
                tax=prorate(sell,tax),missing=missing,pricing=pricing,rate=rate,hvac=hvac,area=area,perimeter=perimeter,height=height,ceiling=ceiling)

def previews(builder,defaults,rows):
    items=Index(rows)
    seen=set()
    def unique(kind,key):
        token=(kind,key.strip().casefold())
        if token in seen:return False
        seen.add(token)
        return True
    results={}
    for rid,d in sorted(builder['drafts'].items(),key=lambda x:x[1]['order']):
        if d.get('published'):
            for section,kind in [('Doors','door'),('Sound','wall')]:
                for a in d['answers'].get(section,[]):
                    if a.get('link'):unique(kind,a['link'])
        else:
            results[rid]=evaluate(d,builder['config'],defaults,items,unique)
    return results

def stamp(d,result):
    return records.version([d['answers'],d.get('overrides'),result])

def publish(db,pid,user,state,builder,results):
    labels={rooms.label(r).casefold() for r in state['rooms'].values()}
    for rid,result in results.items():
        d=builder['drafts'][rid]
        if result['errors'] or d.get('ready')!=stamp(d,result):
            raise ValueError('Review and mark every changed room ready first.')
        r=d['answers']['Room'][0]
        floor=r.get('floor','Main floor')
        if floor not in rooms.FLOORS: raise ValueError('Choose a floor.')
        room=dict(floor=floor,name=r['name'].strip(),kind=d.get('drawingKind','Bedroom'),inputs={k:str(result[k]) for k in ('area','perimeter','height','ceiling')},parts=[],overrides={},heated=False,shower='None',shared=[])
        if rid in state['rooms'] and d.get('drawing'):
            existing=state['rooms'][rid]
            if existing.get('roomScope'):raise ValueError('This room already has estimate scope. Review it in Rooms & spaces.')
            if existing['name']!=room['name'] or existing['floor']!=floor:raise ValueError('Change linked names in Rooms & spaces first.')
            labels.discard(rooms.label(existing).casefold())
            room=existing
        label=rooms.label(room)
        if label.casefold() in labels: raise ValueError('Duplicate room name on this floor.')
        labels.add(label.casefold())
        room['applied']=rooms.config_stamp(state,room)
        state['rooms'][rid]=room
        changes=[]
        for x in result['lines']:
            if x['excluded'] or not x['qty']:continue
            line=dict(name=x['name'] if x['match']=='Related labour rate' else x['catalog'] or x['name'],unit=x['unit'],price=x['price'],quantity=str(x['qty']),total=x['total'],cost_type=x['cost_type'] or x['type'],code=x['code'],catalog_id=x['catalog_id'],
                      vendor=x['vendor'],tags=x['tags'],rate_source=x['catalog'],match=x['match'],review=x['match']+' · verify '+x['unit'] if x['match'] in ('Inferred unit','Related labour rate') else '')
            common=dict(lines=[line],room=label,room_id=rid,category=x['trade'],space='build',layout_row='source-guide-'+rid+'/'+records.version(x['id'])[:24])
            data=dict(**common,pricing=result['pricing'],rate=result['rate'])
            calculate(data)
            scope=dict(**common,type='Selection' if x['selection'] else 'Specification',options=[],client_notes='',trade_notes='',due='',allowance=data['sell'])
            changes.append(dict(action='Add',name=x['name'],data=data,scope=scope,body=x['body'] or x['name']))
        rooms.apply(db,pid,user,changes)
        if not d.get('takeoff'):insert(db,pid,'spec','Heating and cooling',user,audience='client',body=result['hvac'],data=dict(room=label,room_id=rid,category='Mechanical',type='Specification',options=[],lines=[],allowance=0,client_notes='',trade_notes='',due=''))
        tasks(db,pid,user,label,result,builder['config'].get('Project',{}))
        d['published']=True
        d['snapshot']=result


def tasks(db,pid,user,label,result,config):
    from .planning import workday,end_date
    from .source_data import source
    from datetime import date,timedelta
    holidays=source(db,'holidays.'+pid)
    anchor=config.get('start')
    cursor=date.fromisoformat(anchor) if anchor else None
    prior=[]
    stages=[('Openings',{'Windows','Exterior doors'}),('Rough-in',{'Mechanical','Electrical'}),
            ('Insulation',{'Insulation'}),('Boarding and ceiling',{'Drywall','Ceiling'}),
            ('Feature walls',{'Masonry','Feature walls'}),('Flooring',{'Flooring'}),
            ('Doors and millwork',{'Doors','Trim','Millwork','Carpentry'}),('Finishes',{'Painting','Coverings'})]
    other={l['trade'] for l in result['lines']}-set().union(*(ts for _,ts in stages))
    if other:stages.append(('Additional scope',other))
    for title,trades in stages:
        lines=[l for l in result['lines'] if not l['excluded'] and l['trade'] in trades and l['qty']]
        if not lines:continue
        hours=sum(l['qty'] for l in lines if l['unit']=='HR')
        days=max(1,ceil(hours/max(1,num(config.get('capacity'),8))))
        data=dict(predecessors=prior,workdays=days,progress=0,start='',finish='',milestone='')
        if cursor:
            start=workday(cursor,holidays)
            finish=end_date(start,days,holidays)
            data.update(start=start.isoformat(),finish=finish.isoformat())
            cursor=finish+timedelta(days=1)
        prior=[insert(db,pid,'schedule',label+' · '+title,user,data=data,audience='shared',
                      body='Preliminary duration. Confirm subcontractor availability and crew capacity.')]
