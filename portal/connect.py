"""Project exchange. Never issue a PO or publish imported dates implicitly."""
import csv,io,re,secrets,hashlib
from datetime import date,timedelta,datetime,timezone
from flask import abort,g,request,render_template,redirect,url_for,flash,Response
from . import desk,records, build_rules as rules
from .source_data import source
from .db import database
from .domain import integer_money,now,entries,entry,uid,update,insert,visible
from .catalog import MANAGEMENT,FINANCE,CREW

def read_rows(file,fields,aliases=None):
    try:
        raw=file.read(2000001)
        if len(raw)>2000000:abort(413)
        text=raw.decode('utf-8-sig')
        reader=csv.DictReader(io.StringIO(text,newline=''),delimiter='\t' if aliases and '\t' in text.partition('\n')[0] else ',')
        if aliases:
            names=[s.strip().casefold() for s in (reader.fieldnames or [])]
            lookup={k.casefold():k for k in fields}
            reader.fieldnames=[lookup.get(n,aliases.get(n,n)) for n in names]
            if len(set(reader.fieldnames))!=len(names) or not set(fields)<=set(reader.fieldnames):
                abort(400,'Include unique columns for '+', '.join(fields))
        elif reader.fieldnames!=fields:abort(400,'Use columns '+', '.join(fields))
        rows=list(reader)
        if not 1<=len(rows)<=2500 or any(None in r or None in r.values() for r in rows):abort(400)
        return [{k:r[k].strip() for k in fields} for r in rows] if aliases else rows
    except (UnicodeError,csv.Error):abort(400,'Use a UTF-8 CSV file.')

def match_materials(db,rows):
    from .price_checker import estimate_options
    from .source_data import normalize
    options={}
    for v in estimate_options(db).values():
        key=(normalize(v['name']),normalize(v['unit']))
        options.setdefault(key,[]).append(v)
    for x in rows:
        hits=options.get((normalize(x['Description']),normalize(x['Unit'])),[])
        rates=[r for r in hits if r['price'] is not None]
        label='No exact match'
        if hits:label='Needs pricing'
        if len(rates)>1:label='Choose vendor'
        if len(rates)==1:label='Quoted'
        x.update(label=label,rates=rates)
    return rows

def download(name,rows):
    out=io.StringIO()
    writer=csv.writer(out)
    for row in rows:
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in row])
    return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename={name}.csv'})

def settled(db,pid):
    return {i for inv in entries(db,pid,'invoice') if inv['status']=='Reconciled'
        and inv['data'].get('posted_total',0)>=inv['data'].get('total',0)>0
        and inv['data'].get('payments',0)+inv['data'].get('qb_credit',0)>=inv['data']['posted_total']
        for i in inv['data'].get('adjustments',[])}

def order_ready(db,pid,s):
    d=s['data']
    if s['kind']!='spec' or s['status']!='Released' or d.get('type')!='Selection' or d.get('space','build')!='build':return False
    if not d.get('needs_approval'):return True
    paid=settled(db,pid)
    return any(c['status']=='Accepted' and c['data'].get('spec_id')==s['id']
        and c['data'].get('decision_id')==d.get('decision_id') and (c['id'] in paid or c['data'].get('total',1)<=0)
        for c in entries(db,pid,'change',space='build'))

def handoff(db,pid,row,status):
    key='work.'+pid
    work=source(db,key)
    def add(kind,title,ref,due=''):
        if any(w.get('origin')==ref for w in work):return
        work.insert(0,dict(id=uid(),kind=kind,title=title,origin=ref,due=due,author=g.user['id'],
            assignee='',body='Generated from '+row['title'],state='Open',checks=[],
            history=[dict(at=now(),by=g.user['name'],state='Open',note='Automatic handoff',assignee='Cedar Winds',checks=[])]))
        records.save(db,key,work)
    if row['kind']=='po' and status=='Issued':
        add('Delivery','Confirm delivery · '+row['title'],row['id'],row['data'].get('due',''))
        due=row['data'].get('due')
        if due and row['data'].get('space','build')=='build' and not row['data'].get('delivery_task'):
            row['data']['delivery_task']=insert(db,pid,'schedule','Delivery · '+row['title'],g.user['id'],
                partner=row['partner'],audience='assigned',data=dict(space='build',start=due,finish=due,progress=0,
                predecessors=[],workdays=1,milestone='',order=row['id']))
            update(db,row,status=status)
    if row['kind']=='po' and status=='Voided' and row['data'].get('delivery_task'):
        task=entry(db,row['data']['delivery_task'],pid)
        if task['status']=='Draft':update(db,task,status='Voided')
        elif task['status']=='Published':add('Delivery','Reschedule cancelled order · '+row['title'],'cancel'+row['id'])
    if row['kind']=='po' and status=='Delivered':
        add('Inspection','Check delivery · '+row['title'],'check'+row['id'])
    if row['kind']=='schedule' and status=='Complete' and str(row['data'].get('milestone'))=='7':
        add('Home manual','Review handover documents',row['id'])
    if row['kind'] not in ('spec','invoice') or status not in ('Released','Reconciled'):return
    paid=settled(db,pid)
    for s in entries(db,pid,'spec'):
        d=s['data']
        if s['status']!='Released' or d.get('type')!='Selection':continue
        if d.get('needs_approval') and not any(c['status']=='Accepted' and c['data'].get('spec_id')==s['id']
            and c['data'].get('decision_id')==d.get('decision_id') and (c['id'] in paid or c['data'].get('total',1)<=0)
            for c in entries(db,pid,'change')):continue
        add('Material request','Review purchase · '+s['title'],s['id']+str(d.get('decision_id','')),d.get('due',''))

def calendar_changes(raw,tasks):
    try:
        events=re.findall(r'BEGIN:VEVENT\r?\n(.*?)END:VEVENT',re.sub(r'\r?\n[ \t]','',raw.decode('utf-8-sig')),re.S)
        if not events or len(events)>1000:abort(400)
        seen=set()
        changes=[]
        for event in events:
            fields=dict(line.split(':',1) for line in event.splitlines() if ':' in line)
            key=fields['UID'].removesuffix('@thebetterwaytobuild.com')
            r=tasks.get(key)
            if not r or r['status']!='Published':continue
            d=r['data']
            if fields.get('X-CW-VERSION',records.version(d))!=records.version(d):abort(409,'Schedule changed since export. Export again.')
            a=date.fromisoformat(fields['DTSTART;VALUE=DATE'])
            b=date.fromisoformat(fields['DTEND;VALUE=DATE'])-timedelta(days=1)
            if key in seen or not a<=b<=a+timedelta(days=730):abort(400)
            seen.add(key)
            if (str(a),str(b))!=(d['start'],d.get('finish') or d['start']):
                changes.append(dict(id=key,title=r['title'],start=str(a),finish=str(b),previous=d['start'],version=records.version(d)))
        if not seen:abort(400,'No matching published activities.')
        return changes
    except (KeyError,ValueError,OverflowError):abort(400,'Use the exported all-day calendar format.')

def install(app,access,act,store_asset):
    @app.route('/invite/<token>',methods=['GET','POST'])
    def bid_reply(token):
        key='invite.'+hashlib.sha256(token.encode()).hexdigest()
        with database(write=request.method=='POST') as db:
            link=source(db,key)
            if not link:abort(404)
            pid=link['pid']
            db.lock(pid) if request.method=='POST' else None
            r=entry(db,link['id'],pid)
            d=r['data']
            if r['kind']!='bid' or r['status']!='Issued' or d.get('invite')!=key or r['partner']!=link['partner'] or datetime.fromisoformat(link['until'])<datetime.now(timezone.utc):abort(410)
            user=db.one('SELECT u.id,u.name,u.role FROM users u JOIN members m ON m.uid=u.id WHERE m.project=? AND u.id=? AND u.disabled=0',(pid,r['partner']))
            if not user or user['role'] not in ('vendor','trade'):abort(410)
            if request.method=='POST':
                g.user=user
                try:act(db,{'id':pid},r,'quote')
                except (ValueError,ArithmeticError):abort(400,'Check all quote amounts.')
                d.pop('invite')
                d['quotes'][-1]['via']='Invitation'
                update(db,r)
                return 'Quote received. You can close this window.'
            return render_template('invite.html',row=r)

    @app.route('/p/<pid>/exchange',methods=['GET','POST'])
    def exchange(pid):
        role=g.user['role']
        if role not in MANAGEMENT|CREW:abort(403)
        writing=request.method=='POST'
        with database(write=writing) as db:
            project=access(db,pid)
            if writing:db.lock(pid)
            action=request.form.get('action') if writing else request.args.get('export')
            allowed=['Field note','Report an issue']+[k for k in ['Material request','Tool request','Safety observation'] if k in desk.types_for(role)]
            if action=='session' and not writing:
                from flask import session
                return dict(user=g.user['id'],csrf=session['csrf'])
            if action=='note' and writing:
                if request.form.get('author')!=g.user['id']:abort(403)
                key=request.form.get('key','')
                body=request.form.get('body','').strip()
                if not re.fullmatch('[a-f0-9-]{36}',key) or not 0<len(body)<=5000:abort(400)
                slot='journal.'+pid+'.'+g.user['id']+'.'+key
                if not source(db,slot):
                    kind=request.form.get('kind','Field note')
                    if kind not in allowed:abort(403)
                    ids=[]
                    if kind in ('Field note','Report an issue'):
                        ids.append(insert(db,pid,'log',kind+' · '+now()[:10],g.user['id'],body=body,status='Published',audience='internal'))
                    else:
                        work=source(db,'work.'+pid)
                        rid=uid()
                        work.insert(0,dict(id=rid,kind=kind,title=body[:90],due='',author=g.user['id'],assignee='',body=body,
                            state='Open',checks=[],history=[dict(at=now(),by=g.user['name'],state='Open',note='Field kit',assignee='Cedar Winds',checks=[])]))
                        records.save(db,'work.'+pid,work)
                        ids.append(rid)
                    photo=request.files.get('photo')
                    if photo:
                        rid=insert(db,pid,'photo',kind+' · '+now()[:10],g.user['id'],body=body,status='Published',audience='internal',data={'related':ids[0]})
                        try:store_asset(db,rid,photo,'photo')
                        except ValueError:abort(400)
                        media=entry(db,rid,pid)
                        mime=db.one('SELECT mime FROM assets WHERE id=?',(rid,))['mime']
                        if not mime.startswith('image/'):abort(400)
                        media['data']['media']=mime
                        update(db,media)
                        ids.append(rid)
                    if kind=='Report an issue':
                        from .operations import state,stamp
                        s=state(db,pid)
                        s.setdefault('issues',{})[uid()]=dict(record=ids[0],title=body[:90],kind='Field kit',status='Open',photo=ids[1] if photo else None,notes=[stamp(body)])
                        records.save(db,'operations.'+pid,s)
                    records.save(db,slot,ids)
                return {'saved':True}
            suppliers=db.all("SELECT u.id,u.name FROM users u JOIN members m ON u.id=m.uid WHERE m.project=? AND u.disabled=0 AND u.role IN ('trade','vendor')",(pid,)) if role in FINANCE else []
            orders={p['data']['selection_ref']:p for p in entries(db,pid,'po',space='build') if p['status']!='Voided' and p['data'].get('selection_ref')} if role in FINANCE else {}
            if action=='purchase' and writing and role in FINANCE:
                s=entry(db,request.form['selection'],pid)
                if not order_ready(db,pid,s) or s['id'] in orders:abort(409)
                partner=request.form['partner']
                if partner not in {u['id'] for u in suppliers}:abort(403)
                try:
                    amount=integer_money(request.form['amount'])
                    due=date.fromisoformat(request.form['due']).isoformat()
                except ValueError:abort(400)
                if amount<=0:abort(400)
                d=s['data']
                chosen=d['options'][d['choice']]['name'] if d.get('options') else ''
                rid=insert(db,pid,'po',s['title'],g.user['id'],partner=partner,audience='assigned',body=chosen,
                    data=dict(space='build',selection_ref=s['id'],category=d.get('category',''),due=due,amount=amount))
                return redirect(url_for('detail',pid=pid,identifier=rid))
            plan='calendar.'+pid
            materials='takeoff.import.'+pid
            link=None
            comparisons=[]
            columns=['ID','Title','Total CAD','QB reference','Payments CAD','Credits CAD']
            if action:
                if role not in MANAGEMENT:abort(403)
                if action=='invoices' and not writing and role in FINANCE:
                    return download('invoice-register',[columns]+[
                        [r['id'],r['title'],format(r['data'].get('total',0)/100,'.2f'),r['data'].get('reference',''),format(r['data'].get('payments',0)/100,'.2f'),format(r['data'].get('qb_credit',0)/100,'.2f')]
                        for r in entries(db,pid,'invoice',space='all') if r['status']!='Voided'])
                if not writing:abort(400)
                if action in ('compare','references') and role in FINANCE:
                    by_id={i['id']:i for i in entries(db,pid,'invoice',space='all') if i['status']!='Voided'}
                    seen=set()
                    if action=='references':
                        index={r['data']['reference'].strip().casefold():r['id'] for r in by_id.values() if r['data'].get('reference')}
                        rows=read_rows(request.files['file'],columns[2:],{'invoice #':'QB reference','num':'QB reference','refnumber':'QB reference','amount':'Total CAD','payments':'Payments CAD','credits':'Credits CAD'})
                        for x in rows:
                            x['ID']=index.get(x['QB reference'].casefold())
                            if not x['ID']:abort(400,'Unmatched QuickBooks reference. Use the project register for unlinked invoices.')
                    else:rows=read_rows(request.files['file'],columns)
                    for x in rows:
                        inv=by_id.get(x['ID'])
                        if not inv or x['ID'] in seen:abort(400,'Unknown or duplicate invoice ID.')
                        seen.add(x['ID'])
                        d=inv['data']
                        try:
                            if any(not x[k].strip() for k in columns[2::] if k!='QB reference'):abort(400,'Include explicit zero amounts.')
                            total,paid,credit=[integer_money(x[k]) for k in ('Total CAD','Payments CAD','Credits CAD')]
                        except ValueError:abort(400,'Check the register amounts.')
                        if min(paid,credit)<0 or paid+credit>max(0,total):abort(400,'Check the register allocations.')
                        comparisons.append(dict(row=inv,ref=x['QB reference'],paid=paid,credit=credit,total=total,
                            matches=(total,paid,credit,x['QB reference'])==(d.get('posted_total'),d.get('payments'),d.get('qb_credit'),d.get('reference'))))
                elif action=='chief' and role in FINANCE|{'architecture'}:
                    rows=read_rows(request.files['file'],['Room','Description','Quantity','Unit'],
                        {'room name':'Room','location':'Room','item description':'Description','qty':'Quantity','qty.':'Quantity','units':'Unit','uom':'Unit'})
                    for x in rows:
                        if not all(v.strip() and len(v)<=180 for v in x.values()) or not re.fullmatch(r'\d{1,7}(\.\d{1,4})?',x['Quantity']):abort(400)
                    records.save(db,materials,rows)
                elif action=='calendar' and role in FINANCE:
                    raw=request.files['file'].read(2000001)
                    if len(raw)>2000000:abort(413)
                    tasks={r['id']:r for r in entries(db,pid,'schedule',space='build') if not r['data'].get('milestone')}
                    records.save(db,plan,calendar_changes(raw,tasks))
                elif action=='dates' and role in FINANCE:
                    if not rules.permitted(rules.config(db),'approve'):abort(403)
                    pending=source(db,plan)
                    if request.form.get('version')!=records.version(pending):abort(409)
                    for c in pending:
                        r=entry(db,c['id'],pid)
                        if r['status']!='Published' or records.version(r['data'])!=c['version']:abort(409)
                        if r['data'].get('predecessors') or any(r['id'] in x['data'].get('predecessors',[]) for x in entries(db,pid,'schedule',space='build')):abort(409,'Use scheduling for linked activities.')
                        cal=rules.calendar_for(rules.config(db),rules.settings(db,pid),r['partner'])
                        cal=dict(cal,closed=cal['closed']+source(db,'holidays.'+pid))
                        a,b=date.fromisoformat(c['start']),date.fromisoformat(c['finish'])
                        if not rules.working(a,cal) or not rules.working(b,cal):abort(409,'Choose working days for start and finish.')
                        count=sum(rules.working(a+timedelta(days=i),cal) for i in range((b-a).days+1))
                        r['data'].setdefault('baseline',[r['data']['start'],r['data'].get('finish') or r['data']['start']])
                        r['data'].update(start=c['start'],finish=c['finish'],workdays=count)
                        rules.notify(db,pid,r,'change')
                        update(db,r)
                    records.save(db,plan,[])
                elif action in ('invite','revoke') and role in FINANCE:
                    r=entry(db,request.form['bid'],pid)
                    if r['kind']!='bid' or r['status']!='Issued' or not r['partner'] or r['data'].get('applied_at'):abort(409)
                    r['data'].pop('invite',None)
                    if action=='invite':
                        token=secrets.token_urlsafe(32)
                        key='invite.'+hashlib.sha256(token.encode()).hexdigest()
                        records.save(db,key,dict(pid=pid,id=r['id'],partner=r['partner'],until=(datetime.now(timezone.utc)+timedelta(days=7)).isoformat()))
                        r['data']['invite']=key
                        link=url_for('bid_reply',token=token,_external=True)
                    update(db,r)
                else:abort(403)
                if not link and not comparisons:return redirect(url_for('exchange',pid=pid))
            pending=source(db,plan)
            return render_template('exchange.html',project=project,link=link,comparisons=comparisons,finance=role in FINANCE,
                suppliers=suppliers,field_types=allowed,orders=orders,
                selections=[s for s in entries(db,pid,'spec',space='build') if order_ready(db,pid,s)] if role in FINANCE else [],
                changes=pending,stamp=records.version(pending),materials=match_materials(db,source(db,materials)) if role in FINANCE|{'architecture'} else [],chief=role in FINANCE|{'architecture'},
                bids=[r for r in entries(db,pid,'bid',space='all') if r['status']=='Issued' and r['partner'] and not r['data'].get('applied_at')] if role in FINANCE else [])
