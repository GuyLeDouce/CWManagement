"""Company-wide unit quotes. Published requests and applied prices are snapshots."""
import json
import os
import re
import smtplib
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from .auth import smtp_connection, smtp_ready, valid_email
from .db import database
from .domain import uid, now, integer_money
from .records import version
from .source_data import source

from .footing_costs import SPF

bp = Blueprint('checker', __name__)
INTRO = ('Could you send us your current material pricing for the items below? '
         'Please quote one of each listed unit in CAD before HST, excluding installation. '
         'For average allowances, please use a representative product at each level.')
OUTRO = ('Your usual quote format is perfect. Please note any pack sizes, exclusions '
         'and how long the prices are valid.\n\nThanks,\nCedar Winds Design-Build')
TIERS = ('Avg. Entry Level ', 'Avg. Mid-Level ', 'Avg. Upper-Level ')


def state(db, write=False):
    if write:
        db.run("INSERT INTO settings(key,value) VALUES('price_checker','{}') ON CONFLICT(key) DO NOTHING")
        db.run("UPDATE settings SET value=value WHERE key='price_checker'")
    row = db.one("SELECT value FROM settings WHERE key='price_checker'")
    data = json.loads(row['value']) if row else {}
    for key in ('requests','rates','custom','vendors'):
        data.setdefault(key,{})
    data.setdefault('history',[])
    return data


def save(db,data):
    db.run("UPDATE settings SET value=? WHERE key='price_checker'",(json.dumps(data),))


def vendors(db,data):
    result = dict(data['vendors'])
    for row in source(db,'partners'):
        email = row[3].strip().lower()
        if valid_email(email):
            result.setdefault(email,row[2] or row[0] or row[1] or email)
    for row in db.all("SELECT name,email FROM users WHERE role='vendor' AND disabled=0"):
        result.setdefault(row['email'].lower(),row['name'])
    return result


def add_item(items,key,group,name,unit,code=''):
    items[key]=dict(group=group or 'Other materials',name=name,unit=unit or 'EA',code=code)


def materials(db,data):
    items={}
    for size in SPF:
        for ft in (8,10,12,14,16):
            add_item(items,f'{size}-{ft}','Form lumber',f'{size} SPF · {ft} ft','EA')
    for key,name,unit in [('wire','Rebar tie wire','ROLL'),('cross','1×3 SPF strapping · 14 ft','EA'),
        ('stakes','2×2 × 24 in pointed stakes · 15 pack','PACK'),
        ('fabric','62 in Fastfoot · 100 ft','ROLL'),
        ('bar10','15 mm fibreglass rebar · 10 ft','EA'),
        ('bar20','15 mm fibreglass rebar · 20 ft','EA'),
        ('bends','15 mm fibreglass corner · 24″ × 24″','EA'),
        ('supply','25 MPa concrete incl. standard delivery','m³')]:
        add_item(items,key,'Footings',name,unit)
    for name in ('Light fixture','Plumbing fixture','Kitchen faucet','Bathroom faucet','Toilet','Sink','Shower trim','Vanity','Pendant light','Wall sconce','Ceiling fan','Door hardware'):
        for level,prefix in enumerate(TIERS):
            add_item(items,f'{name}-{level}','Fixture allowances',prefix+name,'EA')
    items.update(data['custom'])
    return dict(sorted(items.items(),key=lambda x:(x[1]['group'].casefold(),x[0] if x[1]['name'].startswith(TIERS) else x[1]['name'].casefold())))


def age(at):
    return (datetime.fromisoformat(now()).date()-datetime.fromisoformat(at).date()).days


def rate_options(db):
    result={}
    for key,r in state(db)['rates'].items():
        result['pc:'+key]=dict(name=r['name'],description=r['name'],vendor=r['vendor'],
            number=r['code'],code=r['code'],price=r['price'],unit=r['unit'],catalog_id='pc:'+key,
            context='Price Checker · '+r['group']+' · '+r['at'][:10],cost_type='Material',tags='')
    return result


def estimate_options(db):
    options=rate_options(db)
    for key,item in materials(db,state(db)).items():
        options['mi:'+key]=dict(name=item['name'],description=item['name'],vendor='',
            number=item['code'],code=item['code'],price=None,unit=item['unit'],catalog_id='mi:'+key,
            context='Material Items · '+item['group'],cost_type='Material',tags='')
    return options


def body(q):
    lines=[q['intro'],'']
    group=None
    for item in q['lines'].values():
        if item['group']!=group:
            group=item['group']
            lines.extend(['',group])
        lines.append(f"1 {item['unit']}  |  {item['name']}")
    return '\n'.join(lines+['',q['outro']])


def delivery(q):
    message=EmailMessage()
    message['From']=os.getenv('EMAIL_FROM') or os.getenv('SMTP_USER')
    message['To']=q['email']
    message['Reply-To']=q['reply']
    message['Subject']=q['subject']
    message.set_content(body(q))
    with smtp_connection() as server:
        if server.send_message(message):
            raise ValueError


def field(name,limit=200):
    value=request.form.get(name,'').strip()
    if len(value)>limit or (limit<=200 and ('\n' in value or '\r' in value)):
        abort(400,'Check the length and format of your inputs.')
    return value


def change_set(data,q):
    changes={}
    if q:
        if q['status'] not in ('Sent','Published','Partially priced','Priced'):
            abort(409)
        prices={}
        upload=request.files.get('upload')
        if upload:
            from .connect import read_rows
            for row in read_rows(upload,['ID','Item','Unit','Price']):
                k=row['ID']
                if k not in q['lines'] or k in prices or row['Unit']!=q['lines'][k]['unit'] or row['Item']!=q['lines'][k]['name']:abort(400,'Check vendor template IDs, names and units.')
                prices[k]=row['Price'].strip()
        for key,item in q['lines'].items():
            raw=prices.get(key) or field('cost:'+key)
            if not raw:continue
            if not re.fullmatch(r'\d{1,7}(?:\.\d{1,2})?',raw) or not integer_money(raw):
                abort(400,'Enter positive unit costs with up to two decimals.')
            identifier=version([q['email'],key,item['unit'],item.get('material',item['name'])])
            changes[identifier]=dict(item,name=item.get('material',item['name']),item=key,vendor=q['vendor'],email=q['email'],
                price=integer_money(raw),ref=field('ref') or q['id'][:8])
    else:
        raw=field('percent')
        if not re.fullmatch(r'[+-]?\d{1,3}(?:\.\d{1,2})?',raw) or not -100<Decimal(raw)<=999 or Decimal(raw)==0:
            abort(400,'Enter a non-zero percentage above −100 and at most 999.')
        for key in set(request.form.getlist('rate')):
            old=data['rates'].get(key)
            if not old or old['email']!=field('email'):abort(409)
            price=int((old['price']*(1+Decimal(raw)/100)).quantize(Decimal(1),rounding=ROUND_HALF_UP))
            if not 0<price<1000000000:abort(400,'Adjusted price is outside the supported range.')
            changes[key]=dict(old,price=price,ref=raw+'% adjustment')
    if not changes:abort(400,'Select at least one price to update.')
    return changes


@bp.route('/company/price-checker',methods=['GET','POST'])
def home():
    if g.user['role'] not in ('owner','operations'):abort(403)
    writing=request.method=='POST'
    action=field('action')
    with database(write=writing) as db:
        data=state(db,writing)
        directory=vendors(db,data)
        items=materials(db,data)
        stamp=version([data,items,directory])
        if writing and field('version')!=stamp:abort(409,'Pricing or requests changed. Reload before continuing.')
        rid=request.args.get('id','')
        q=data['requests'].get(rid)
        if q and not writing and request.args.get('view')=='csv':
            from .connect import download
            return download('vendor-prices',[['ID','Item','Unit','Price']]+[[k,v['name'],v['unit'],''] for k,v in q['lines'].items()])
        if rid and not q:abort(404)
        page=request.args.get('view','list')
        email=request.args.get('vendor','')
        def go(view='list',key='',vendor=''):
            return redirect(url_for('checker.home',view=view,id=key or None,vendor=vendor or None))
        if not writing:
            if q and page in ('edit','repeat'):
                items.update(q['lines'])
            if page in ('preview','quote') and not q:abort(404)
            return render_template('checker.html',page=page,q=q,data=data,items=items,directory=directory,
                version=stamp,email=email,intro=INTRO,outro=OUTRO,body=body,ready=smtp_ready(),age=age)
        if action=='material':
            key=field('key')
            if key and key not in data['custom']:abort(409)
            name=field('custom')
            if not name or not field('unit',30) or not field('group'):abort(400)
            for prefix in TIERS if field('tier') and not key else ('',):
                if any(i!=key and x['name'].casefold()==(prefix+name).casefold()
                       and x['unit'].casefold()==field('unit',30).casefold() for i,x in items.items()):
                    abort(400,'This item and unit already exist.')
                add_item(data['custom'],key or uid(),field('group'),prefix+name,field('unit',30))
            save(db,data)
            return go('items')
        if action=='draft':
            email=field('newemail').lower() or field('vendor')
            name=field('vendorname') if field('newemail') else directory.get(email)
            if not valid_email(email) or re.search(r'[,;:<>]',email) or not name:abort(400,'Choose a vendor or enter a name and email.')
            data['vendors'][email]=name
            selected=set(request.form.getlist('item'))
            lines={k:v for k,v in items.items() if k in selected}
            if q:
                for k,v in q['lines'].items():
                    if k in selected and k not in lines:lines[k]=v
            custom=field('custom')
            if custom:
                for prefix in TIERS if field('tier') else ('',):
                    if any(x['name'].casefold()==(prefix+custom).casefold() and
                           x['unit'].casefold()==(field('unit',30) or 'EA').casefold() for x in items.values()):
                        abort(400,'This material already exists. Select it from the list.')
                    k=uid()
                    add_item(data['custom'],k,field('group'),prefix+custom,field('unit',30))
                    lines[k]=data['custom'][k]
            if not lines:abort(400,'Choose at least one material.')
            for k,v in lines.items():
                label=field('label:'+k)
                if label:v=dict(v,name=label,material=v.get('material',v['name']))
                lines[k]=v
            editing=q and q['status']=='Draft' and page!='repeat'
            key=rid if editing else uid()
            data['requests'][key]=dict(id=key,status='Draft',vendor=name,email=email,
                subject=field('subject') or 'Cedar Winds | Material pricing request',
                intro=field('intro',5000),outro=field('outro',5000),lines=lines,
                reply=g.user['email'],at=now(),by=g.user['name'],priced=[])
            save(db,data)
            return go('preview',key)
        if action in ('send','publish'):
            if not q or q['status']!='Draft':abort(409)
            if action=='send' and not smtp_ready():abort(400,'Configure email or publish for manual delivery.')
            q.update(status='Sending' if action=='send' else 'Published',at=now(),by=g.user['name'])
            save(db,data)
            if action=='publish':return go('preview',rid)
        elif action in ('review','apply'):
            changes=change_set(data,q)
            if request.files.get('upload') and action!='review':abort(400)
            if action=='review':
                return render_template('checker.html',page='review',changes=changes,data=data,
                    fields=[(k,v) for k,v in request.form.items(multi=True) if k not in ('_csrf','action','version') and v and not k.startswith('cost:')]+([('cost:'+v['item'],format(v['price']/100,'.2f')) for v in changes.values()] if q else []),
                    version=stamp,q=q)
            for key,r in changes.items():
                prior=data['rates'].get(key)
                r.update(key=key,at=now(),by=g.user['name'])
                data['history'].append(dict(r,previous=prior['price'] if prior else None))
                data['rates'][key]=r
            if q:
                q['priced']=sorted(set(q['priced'])|{r['item'] for r in changes.values()})
                q['status']='Priced' if len(q['priced'])==len(q['lines']) else 'Partially priced'
            save(db,data)
            return go('rates',vendor=next(iter(changes.values()))['email'])
        else:abort(400)
    # Commit the sending state before SMTP to prevent double submissions.
    try:
        delivery(q)
        status='Sent'
    except (OSError,smtplib.SMTPException,ValueError):
        status='Published'
        flash('Delivery unconfirmed. Check sent mail before sending manually.','error')
    with database(write=True) as db:
        data=state(db,True)
        data['requests'][rid]['status']=status
        save(db,data)
    return go('preview',rid)
