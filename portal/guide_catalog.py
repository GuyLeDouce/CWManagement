"""Resolve takeoff quantities against current catalog records, never row positions."""
from collections import defaultdict
import re
from .source_data import catalog_line

def norm(s):
    return ' '.join(s.casefold().replace('×','x').split())

def unit(s):
    s=re.sub(r'[. /_-]','',s.upper().replace('²','2'))
    if s.startswith('PER'):s=s[3:]
    return {'DOOR':'EA','FIXTURE':'EA','DEVICE':'EA','LIGHT':'EA','WINDOW':'EA','BOARD':'EA',
            'SURFACESQUAREFOOT':'SF','SURFACESQFT':'SF','SQUAREFT':'SF','LINEALFOOT':'LF',
            'EACH':'EA','EACHES':'EA','UNIT':'EA','PCS':'EA','PC':'EA','PIECE':'EA','UNITS':'EA',
            'HOURS':'HR','HRS':'HR','HOUR':'HR','H':'HR','MANHOURS':'HR',
            'SQFT':'SF','FT2':'SF','SQUAREFEET':'SF','SQUAREFOOT':'SF',
            'LINFT':'LF','LINEARFEET':'LF','LINEARFOOT':'LF','LFT':'LF','FT':'LF'}.get(s,s)

def catalog(rows):
    result=[]
    for i,row in enumerate(rows):
        item=catalog_line(i,row)
        prefix,sep,desc=row[0].partition(' - ')
        if sep and re.fullmatch(r'[0-9.]+',prefix):item['code']=prefix
        else:desc=row[0]
        floor,room,section=(list(row[7:10])+['','',''])[:3]
        context=' / '.join(dict.fromkeys(s for s in (floor,room,section) if s))
        result.append(dict(**item,description=desc,context=context,floor=floor,room=room,
                           normalized=unit(item['unit']),pending='Review pricing' in row[10:],
                           reference=item['name']+(' | '+context if context else '')))
    return result

# Explicit crosswalk. Missing units are inferred only for these known workbook
# descriptions. A different recorded unit is never silently converted.
DEVICE=' - Device, Box, Wire, Breaker'
SWITCH='Single Pole Switch'+DEVICE
MATCH={
    '4 in white slim LED':('07.9.2.2','Paradigm - Pot Lights - 4" Slim LED','EA'),
    'Decora dimmer':('07.9.2.2','Paradigm - Switches and dimmers, Lutron','EA'),
    'Dimmer':('07.9.2.2','Paradigm - Switches and dimmers, Lutron','EA'),
    'Individual dimmers':('07.9.2.2','Paradigm - Switches and dimmers, Lutron','EA'),
    'Stained slab supplies':('11.0.1','Doors - Stain/Varathane Material','EA'),
    'White Decora duplex':('07.9.2.2','15A Arc Fault Recept.'+DEVICE,'EA'),
    'Elevated outlet':('07.9.2.2','15A Arc Fault Recept.'+DEVICE,'EA'),
    'Smoke and CO alarm':('07.9.2.2','3-IN-1 Smoke/ Strobe/ CO Detector'+DEVICE,'EA'),
    'Fan-rated box and control wiring':('07.9.2.2','Ceiling Fan Box'+DEVICE,'EA'),
    'Three-way':('07.9.2.2','3-Way Switch'+DEVICE,'EA'),
    'Ceiling fixture':('07.0.2','Standard Lighting (1 per room)','EA'),
    'Privacy handles':('11.0.1.2','Interior door knobs','EA'),
    'Passage handles':('11.0.1.2','Interior door knobs','EA'),
    'Window jamb installation':('06.1.0','build out install 1.5hr each','HR'),
    'Closet installation':('11.9.4','Shelving Labour','HR'),
    'Shelf and rod':('11.9.4','Shelf and Rod','LF'),
    'Slab finishing':('11.0.1','Door - paint/varathane','HR'),
    'Beam finishing':('05.9.1','LABOUR - Timber Sand and Finish','HR'),
    'Pine ceiling installation':('09.0.2','Labour - Interior Surface Wood','HR'),
    '1×3 SPF strapping':('05.0.1','Strapping 1x3 linear','LF'),
    '1×3 SPF ceiling strapping':('05.0.1','Strapping 1x3 linear','LF'),
    'Ceiling strapping':('05.2.2','Interior Surfaces - Wood Strapping','HR'),
    'Wall strapping':('05.2.2','Interior Surfaces - Wood Strapping','HR'),
}
for switch in ('White Decora single pole','Standard switch','Individual switches','Shared switch','Wall switch'):
    MATCH[switch]=('07.9.2.2',SWITCH,'EA')

def code_for(name,part,trade,floor):
    if trade=='Flooring':
        return '10.1.0' if name=='Floor installation' else {'Lower':'10.0.1','Main':'10.0.2','Upper':'10.0.3'}.get(floor,'')
    if name.startswith(('Casing','Window jamb','Jamb sanding','Matching trim')) or trade=='Trim':return '11.0.0'
    if name.endswith('handles') or name in ('Hardware installation','Ball catch'):return '11.0.1.2'
    if name.endswith('finish supplies'):return '11.0.0'
    if 'door installation' in name:return '11.0.1'
    if trade=='Doors' or 'slab' in name.lower() or part=='Doors':return '11.0.1'
    if trade=='Electrical':
        if name in ('Additional CAT6','CAT6','Coax','Media box','Conduit'):return '07.9.2.3' if name=='Coax' else ''
        return '07.0.2' if name in ('Bedside sconce','Ceiling fan','Ceiling fixture','Closet light') else '07.9.2.2'
    if trade=='Insulation':return '08.0.2'
    if trade=='Mechanical':return '07.9.1'
    if trade=='Drywall':return '09.0.0'
    if trade=='Painting':return '09.0.1'
    if part=='Closets':return '11.9.4'
    if part=='Windows' and trade!='Coverings':return '06.1.0' if 'window allowance' in name else '06.1.9'
    if part=='Extras':return '06.1.3' if 'sliding' in name.lower() else ''
    if 'beam' in name.lower():return '11.0.0'
    if part in ('Ceiling','Feature walls'):return '09.0.2'
    return ''

def rule(name,part,trade,floor,bed,window):
    if name in MATCH:return MATCH[name]
    if name=='Window installation':
        sf,special=window
        size="-10sq'" if sf<10 else "10-20sq'" if sf<=20 else "+20sq'"
        return '06.1.9',f"{floor} {size} "+('Shaped' if special and floor!='Lower' else 'Window'),'HR'
    if name=='Fixture installation':
        prefix={'Lower':'1000','Main':'2000','Upper':'3000'}.get(floor,'')
        label=f'{floor} Bed #{bed}' if floor!='Main' else ('Off/Bed 2' if bed==2 else 'Bedroom 1')
        return prefix,'Light Fixture Install - '+label,'EA'
    if name in ('Vinyl Plank - Solid Core','Vinyl plank','Solid core vinyl plank'):
        return code_for(name,part,trade,floor),'Vinyl Plank - Solid Core','SF'
    if name in ('Casing installation','Beam installation','Hardware installation') or name.endswith(' door installation'):
        return '09.0.2','Labour - Interior Surface Wood','HR'
    if name=='Casing sanding' or name=='Casing touch-ups':
        return '11.0.0','Stain/Varathane Labour (2 top coats) .15hr/ft','HR'
    if name=='Window jamb sanding':
        return '06.1.0','stain/clear coat .15hr/ft','HR'
    if name.startswith(('Casing · Stained','Jamb sanding and Stained')):
        return '11.0.0','Stain/Varathane Labour (2 top coats) .15hr/ft','HR'
    if name=='Window jamb · Stained':return '06.1.0','stain/clear coat .15hr/ft','HR'
    if part=='Feature walls' and name.endswith(' installation') and trade=='Carpentry':
        return '09.0.2','Labour - Interior Surface Wood','HR'
    if part=='Feature walls' and name.endswith(' finishing') and trade=='Painting':
        return '09.0.2','Labour Stain and Varathane','HR'
    if name in ('Wall drywall material','Ceiling drywall material'):
        return '09.0.0','Upper Material '+name.split()[0],'SF'
    if name in ('Wall drywall','Ceiling drywall ½ in Level 4'):
        return '09.0.0',('Upper' if floor=='Upper' else 'Main')+' Install, Tape and Sand','SF'
    return None

class Index:
    def __init__(self,rows):
        self.by_name=defaultdict(list)
        self.by_code=defaultdict(list)
        self.codes=set()
        for x in catalog(rows):
            self.codes.add(x['code'])
            self.by_code[x['code'],norm(x['description'])].append(x)
            for n in {norm(x[k]) for k in ('name','description','reference')}:
                self.by_name[n].append(x)

    def for_room(self,r):
        self.floor=r.get('floor','Main floor').split()[0]
        self.room=norm(r.get('name',''))
        number=re.search(r'(?:bedroom|bed)\s*#?\s*(\d{1,3})$',self.room)
        self.bed=int(number[1]) if number else 1
        self.window=(0,False)
        return self

    def choose(self,rows,u,infer=False,manual=False):
        def score(x):
            location=x['floor'].split(' ',1)[0]
            same=norm(x['room'])
            return (location==self.floor,bool(same and same==self.room),same==f'bedroom #{self.bed}',same.startswith('bedroom'))
        choices=[x for x in rows if x['normalized']==u or (not x['normalized'] and infer)]
        if not choices:return None
        best=max(map(score,choices))
        pool=[x for x in choices if score(x)==best]
        if len({(x['price'],x['code'],x['vendor'],x['pending'],x['normalized']) for x in pool})!=1:return None
        chosen=min(pool,key=lambda x:x['reference'])
        if not manual and (chosen['pending'] or not chosen['price'] or chosen['price']<0):return None
        return chosen

    def get(self,key,default=None):
        n,u=key
        return self.choose(self.by_name.get(norm(n),()),u) or default

    def resolve(self,name,u,part,trade,ref):
        mapped=rule(name,part,trade,self.floor,self.bed,self.window)
        code=mapped[0] if mapped else code_for(name,part,trade,self.floor)
        if name.endswith(' door installation') or name in ('Hardware installation','Casing installation','Beam installation'):
            code=code_for(name,part,trade,self.floor)
        if code not in self.codes:code=''
        if ref:
            confirmed=ref.startswith('['+u+'] ')
            x=self.choose(self.by_name.get(norm(ref[5:] if confirmed else ref),()),u,confirmed,manual=True)
            return x,code,'Manual link' if x else 'Check saved link'
        direct=self.get((name,u))
        if direct:return direct,code,'Exact'
        if mapped and mapped[2]==u:
            pool=self.by_code.get((mapped[0],norm(mapped[1])),[])
            x=self.choose(pool,u,True)
            if x:
                if name.endswith(' door installation') or name in ('Casing installation','Beam installation','Hardware installation','Window jamb sanding','Casing sanding','Casing touch-ups'):
                    if x['normalized']!='HR':return None,code,'Check unit or price'
                    return x,code or x['code'],'Related labour rate'
                return x,code,'Inferred unit' if not x['normalized'] else 'Mapped'
            if pool:return None,code,'Check unit or price'
        return None,code,'Code only' if code else 'Unlinked'

    def related(self,name,part,trade,u):
        # Candidates are for review, never extended as rates.
        hints={
            'Floor covering':'Vinyl Plank - Solid Core',
            'Floor installation':'FLooring',
            'Window jamb · clear pine':'Knotty Pine 1x6',
            'Casing · clear pine':'Knotty Pine 1x6',
            'Baseboard':'Knotty Pine 1x6',
            'Matching trim cleats':'Knotty Pine 1x6',
            'Wall painting':'BM Wall Paint 330 sf/gal',
            'Ceiling painting':'BM Ceiling Paint 330 sf/gal',
            'Stained slab supplies':'Doors - Stain/Varathane Material',
            'Stained finish supplies':'stain/varathane material',
            'Sliding patio doors':'1 Patio 72 x 80',
            'Prefinished pine':'Wall V joint 5 1/8" coverage (woodtone)',
            'Closet light':'Standard Lighting (1 per room)',
            'Ceiling fan':'Ceiling Fans',
            'Beam installation':'LABOUR - Timber Detail',
            'Stone veneer':'Facing - Cultured Stone',
            'Stone veneer corners':'O/S Corner',
            'ROCKWOOL Safe’n’Sound':'Sound Attenuation main walls',
            '4 in white slim LED':'White 4" Pot Light - Device, Box, Wire, Breaker',
        }
        desc=hints.get(name)
        if name.startswith('Single swing door ') and u=='EA':desc='Doors single panel shaker'
        if name.startswith('Vinyl ') and name.endswith(' window allowance'):desc='Lepage Vinyl PVC Windows'
        if name.startswith('Hollow pine beam'):desc='Knotty Pine Beam Facade'
        if name in ('Low expansion foam','Exterior sealant','Interior airtight tape','Flashing tape','Stretch sill membrane'):desc='Tapes, Foams and Sealants'
        if not desc:return ''
        pool=self.by_name.get(norm(desc),[])
        if not pool:return ''
        best=max(pool,key=lambda x:(self.floor in x['floor'],self.floor in x['room'],self.room==norm(x['room'])))
        return best['reference']+' · '+(best['unit'] or 'unit unspecified')
