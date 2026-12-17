"""Management decision register and preliminary cost checks."""
import json
from decimal import Decimal as D, ROUND_CEILING
from pathlib import Path

DECISIONS=json.loads(Path(__file__).with_name('decisions.json').read_text())
SECTIONS={1:'Bedrooms and openings',42:'Electrical and lighting',60:'Flooring and tile',
          105:'Trim and finishes',140:'Drywall, painting and wallpaper',175:'Catalog and pricing',
          190:'Feature walls',343:'Design and revisions',357:'Exterior and roofing',
          448:'Accounting and overhead',464:'Time and labour'}
for row in DECISIONS:
    row['section']=SECTIONS[max(k for k in SECTIONS if k<=row['number'])]

FLOORS={
    'Engineered hardwood':(10,(7.2,10.8,14.4),6),
    'Solid hardwood':(12,(12,18,24),7.5),
    'Luxury vinyl plank':(10,(3.6,6,8.4),None),
    'Laminate':(10,(3,4.8,7.2),5),
    'Carpet':(15,(3.6,6,9.6),3.5),
    'Tile':(15,(7.5,12,18),16)}
ROOFS={'Asphalt':(10,15,20),'Steel shingles':(10,15,25),'Standing seam':(10,20,30)}

def check(form):
    def number(key):
        v=D(form.get(key) or '0')
        if not v.is_finite() or not 0<=v<=100000000:
            raise ValueError
        return v.quantize(D('.0001'))
    def packs(n,size):
        return (n/size).to_integral_value(rounding=ROUND_CEILING)
    def dollars(n):
        return f'${n:,.2f}'
    kind=form.get('kind')
    sf=number('area')
    if kind=='roof':
        roof=form['roof']
        waste=ROOFS[roof][['Gable / shed','Hip','Complex'].index(form['shape'])]
        gross=sf*(100+waste)/100
        if roof!='Asphalt':
            return {'Waste':f'{waste}%','Supply and installation':dollars(gross*(12 if roof=='Steel shingles' else 18))}
        bundle=packs(gross,30)
        edge=number('edge')*D('1.1')
        starter=packs(edge,100)
        caps=packs(number('cap')*D('1.1'),20)
        drip=packs(edge,10)
        vent=packs(number('vent'),25)
        return {'Waste':f'{waste}%','Field bundles':bundle,'Starter bundles':starter,
                'Cap bundles':caps,'Drip edge lengths':drip,'Vent rolls':vent,
                'Materials':dollars(bundle*90+(starter+caps)*45+drip*25+vent*175),
                'Installation':dollars((bundle+starter+caps)*35+drip*10)}
    if kind=='paint':
        ceiling=number('ceiling')
        primer=packs((sf+ceiling)*D('1.05'),250)
        wall=packs(sf*D('2.10'),300)
        flat=packs(ceiling*D('2.10'),300)
        labour=sf*D('1.95')+ceiling*D('2.34')
        return {'Primer gallons':primer,'Wall gallons':wall,'Ceiling gallons':flat,
                'Materials including sundries':dollars((primer+wall+flat)*130),'Labour including prep':dollars(labour),
                'Combined':dollars(labour+(primer+wall+flat)*130)}
    if kind=='floor':
        waste,rates,rate=FLOORS[form['floor']]
        material=D(str(rates[['Standard','Premium','Luxury'].index(form['tier'])]))
        coverage=number('carton')
        gross=sf*(100+waste)/100
        result={'Waste':f'{waste}%'}
        if coverage and sf:
            result['Cartons including one spare']=packs(gross,coverage)+1
            gross=result['Cartons including one spare']*coverage
        result['Material']=dollars(material*gross)
        result['Installation']=dollars(sf*D(str(rate))) if rate else f'{sf*4/100:g} person-hours'
        if form['floor']=='Carpet':
            result['Underpad before waste']=dollars(sf*D('1.50'))
        return result
    if kind!='fees':
        raise ValueError
    base=number('base')
    adjusted=base*D('1.115')
    net=adjusted/D('.82')
    result={k:dollars(base*D(v)) for k,v in [('Architecture','.01'),('Interior design','.025'),
             ('Administration','.01'),('Operating costs','.035'),('Site services','.035')]}
    result.update({'Management margin':dollars(net-adjusted),'Pre-tax':dollars(net),
                   'HST':dollars(net*D('.13')),'Including HST':dollars(net*D('1.13'))})
    for stage,pct in zip(['Initial','Revision 1','Revision 2','Revision 3','Final preliminary'],[15,12.5,10,7.5,5]):
        spread=net*D(str(pct))/100
        result[stage+' before tax']=dollars(net-spread)+' – '+dollars(net+spread)
    return result
