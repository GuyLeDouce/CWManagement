"""Project exchange. Never issue a PO or publish imported dates implicitly."""
import csv,io,re,secrets,hashlib
from datetime import date,timedelta,datetime,timezone
from flask import abort,g,request,render_template,redirect,url_for,flash,Response
from . import records, build_rules as rules
from .source_data import source
from .db import database
from .domain import integer_money,now,entries,entry,uid,update,insert,visible
from .catalog import MANAGEMENT,FINANCE,CREW

def read_rows(file,fields):
    try:
        raw=file.read(2000001)
        if len(raw)>2000000:abort(413)
        reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        if reader.fieldnames!=fields:abort(400,'Use columns '+', '.join(fields))
        rows=list(reader)
        if not 1<=len(rows)<=2500 or any(None in r or None in r.values() for r in rows):abort(400)
        return rows
    except (UnicodeError,csv.Error):abort(400,'Use a UTF-8 CSV file.')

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
            a=date.fromisoformat(fields['DTSTART;VALUE=DATE'])
            b=date.fromisoformat(fields['DTEND;VALUE=DATE'])-timedelta(days=1)
            if key in seen or not a<=b<=a+timedelta(days=730):abort(400)
            seen.add(key)
            if (str(a),str(b))!=(d['start'],d.get('finish') or d['start']):
                changes.append(dict(id=key,title=r['title'],start=str(a),finish=str(b),previous=d['start'],version=records.version(d)))
        if not seen:abort(400,'No matching published activities.')
        return changes
    except (KeyError,ValueError,OverflowError):abort(400,'Use the exported all-day calendar format.')

def install(app,access,act):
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
            if action=='note' and writing:
                if request.form.get('author')!=g.user['id']:abort(403)
                key=request.form.get('key','')
                body=request.form.get('body','').strip()
                if not re.fullmatch('[a-f0-9-]{36}',key) or not 0<len(body)<=5000:abort(400)
                slot='journal.'+pid+'.'+g.user['id']+'.'+key
                if not source(db,slot):
                    rid=insert(db,pid,'log','Field note · '+now()[:10],g.user['id'],body=body,status='Published',audience='internal')
                    records.save(db,slot,[rid])
                return {'saved':True}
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
                if action=='compare' and role in FINANCE:
                    by_id={i['id']:i for i in entries(db,pid,'invoice',space='all') if i['status']!='Voided'}
                    seen=set()
                    for x in read_rows(request.files['file'],columns):
                        inv=by_id.get(x['ID'])
                        if not inv or x['ID'] in seen:abort(400,'Unknown or duplicate invoice ID.')
                        seen.add(x['ID'])
                        d=inv['data']
                        try:
                            total,paid,credit=[integer_money(x[k]) for k in ('Total CAD','Payments CAD','Credits CAD')]
                        except ValueError:abort(400,'Check the register amounts.')
                        if min(paid,credit)<0 or paid+credit>max(0,total):abort(400,'Check the register allocations.')
                        comparisons.append(dict(row=inv,ref=x['QB reference'],paid=paid,credit=credit,total=total,
                            matches=(total,paid,credit,x['QB reference'])==(d.get('posted_total'),d.get('payments'),d.get('qb_credit'),d.get('reference'))))
                elif action=='chief' and role in FINANCE|{'architecture'}:
                    rows=read_rows(request.files['file'],['Room','Description','Quantity','Unit'])
                    for x in rows:
                        if not all(v.strip() and len(v)<=180 for v in x.values()) or not re.fullmatch(r'\d{1,7}(\.\d{1,4})?',x['Quantity']):abort(400)
                    records.save(db,materials,rows)
                elif action=='calendar' and role in FINANCE:
                    raw=request.files['file'].read(2000001)
                    if len(raw)>2000000:abort(413)
                    tasks={r['id']:r for r in entries(db,pid,'schedule',space='build') if not r['data'].get('milestone')}
                    records.save(db,plan,calendar_changes(raw,tasks))
                elif action=='dates' and role in FINANCE:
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
                        r['data'].update(start=c['start'],finish=c['finish'],workdays=count)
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
                changes=pending,stamp=records.version(pending),materials=source(db,materials),chief=role in FINANCE|{'architecture'},
                bids=[r for r in entries(db,pid,'bid',space='all') if r['status']=='Issued' and r['partner'] and not r['data'].get('applied_at')] if role in FINANCE else [])
