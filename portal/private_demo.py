"""Temporary authenticated preview. Sample SQLite only. No mail or production accounts."""
import secrets
import hashlib
import hmac
from pathlib import Path
from flask import request,g,session,redirect,url_for,abort,Response
from werkzeug.security import generate_password_hash
from .db import database
from .catalog import ROLES
from .domain import uid,now,insert,entry,update,prorate
from .auth import digest
from . import records,rooms
from datetime import timedelta,date

def install(app,new_project,issue_proposal,design_invoice):
    app.config.update(SESSION_COOKIE_SECURE=True,SESSION_COOKIE_NAME='cw_demo',SESSION_COOKIE_SAMESITE='Lax')
    app.testing=False
    users={}
    with app.test_request_context('/'),database(write=True) as db:
        owner=db.one("SELECT * FROM users WHERE role='owner'")
        g.user=owner
        g.space='build'
        users['owner']=owner
        pwd=generate_password_hash(secrets.token_urlsafe(36))
        for role,label in ROLES.items():
            if role=='owner':continue
            account=dict(id=uid(),role=role,name=label,email=role+'@example.test',password=pwd)
            users[role]=account
            db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",tuple(account[k] for k in ('id','email','name','role','password')))
        actor=owner['id']
        def make(name,phase):
            pid=new_project(db,name,'Haliburton Highlands · Sample project','',1000000)
            db.run("UPDATE projects SET phase=? WHERE id=?",(phase,pid))
            for u in users.values():
                if u['role']!='owner':
                    db.run("INSERT INTO members VALUES(?,?)",(pid,u['id']))
            return pid
        def day(n):return str(date.fromisoformat(now()[:10])+timedelta(days=n))
        def pic(pid):
            rid=insert(db,pid,'photo','Evening exterior',actor,status='Published',audience='shared',data={'media':'image/webp'})
            db.run("INSERT INTO assets VALUES(?,?,?,?)",(rid,'exterior.webp','image/webp',(Path(__file__).parent/'static/cedar.webp').read_bytes()))
            return rid
        lake=make('The Lakehouse','Construction')
        design_invoice(db,lake,'Design services · Sample',850000,110500)
        insert(db,lake,'po','Entry hardware',actor,partner=users['vendor']['id'],audience='assigned',data=dict(space='build',amount=315000,category='Doors',due=day(12)))
        from .controls import ledger
        s=ledger(db,lake)
        s['transfers'].append({'from':'','to':'Doors','amount':425000})
        s['items']['roof']=dict(title='Roofing',code='Roofing',base=2500000,markup=1000,tax=1300,rows=[dict(title='Roof panels',ref='Sample-1',net=2240000,retail=2450000,qty='1',source='Supplier',type='Purchase')],versions=[],recognized=0,stage='Working',forecast=0,committed=0,notes='')
        records.save(db,'control.'+lake,s)
        from . import supply,estimating
        data=dict(space='build',category='Framing',pricing='Markup',rate=1000,lines=[dict(name=name,quantity=str(q),unit='ea',price=price,code='Framing',total=q*price,cost_type='Material') for name,q,price in [('Pre-engineered trusses',50,180000),('LVL beam',40,75000),('Wall panels',80,50000)]])
        estimating.calculate(data)
        est=insert(db,lake,'estimate','Framing',actor,data=data)
        rid=insert(db,lake,'proposal','Lakehouse construction',actor,audience='client',data=dict(space='build',type='Opinion of Forecasted Costs',estimate_ids=[est],spec_ids=[],signatures=1,tax=1300))
        row=entry(db,rid)
        issue_proposal(db,db.one('SELECT * FROM projects WHERE id=?',(lake,)),row)
        row['data'].update(accepted_at=now(),signed=[dict(id=users['client']['id'],name='Sample homeowner',at=now())])
        update(db,row,status='Acknowledged')
        s=supply.initial()
        for vendor,ref,amount,days,notes in [('Highland Timber','HT-242',420000,5,'LVL beam delivery · check against Framing'),('North Millwork','NM-138',197000,12,'Cabinet hardware · Lakehouse')]:
            s['bills'][uid()]=dict(pid=lake,author=actor,vendor=vendor,ref=ref,amount=amount,due=day(days),channel='Forwarded email',notes=notes,files=[],parsed={},status='Unassigned',alloc=[],approved=0,paid=0,credited=0,history=[],created=now(),mapped=False)
        from . import bill_lines, price_checker
        from email.message import EmailMessage
        import base64
        pricing=price_checker.state(db)
        pricing['custom']['demo-lvl']=dict(group='Framing',name='LVL beam',code='0500 Framing',unit='EA')
        import json
        db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",("price_checker",json.dumps(pricing)))
        b=next(iter(s["bills"].values()))
        msg=EmailMessage()
        msg["From"]="admin@example.test"
        msg["To"]="portal@thebetterwaytobuild.com"
        msg["Subject"]="Fwd: Highland Timber HT-242"
        msg.set_content("Invoice: HT-242\nLVL beam 4 875.00 3500.00\nDelivery 216.81\nHST 483.19\nTotal: $4200.00")
        data=msg.as_bytes()
        f=dict(name="HT-242.eml",body=base64.b64encode(data).decode(),digest=hashlib.sha256(data).hexdigest())
        costs,tax=bill_lines.split_tax(bill_lines.parse(bill_lines.read_file(f)))
        b.update(files=[f],drafts=costs,qb_tax=tax)
        records.save(db,'supply.v1',s)
        photo=pic(lake)
        for k,start,end in [('Framing',-8,-3),('Cabinet installation',1,3),('Interior trim',3,8)]:
            insert(db,lake,'schedule',k,actor,status='Complete' if end<0 else 'Published',audience='shared',partner=users['field']['id'],data=dict(start=day(start),finish=day(end),workdays=end-start+1,progress=0,predecessors=[]))
        insert(db,lake,'spec','Kitchen cabinetry',actor,status='Published',audience='client',data=dict(
            type='Selection',room='Kitchen',category='Millwork',allowance=1200000,due=day(5),options=[
            dict(name='Natural maple',price=1180000,description='Matte clear finish',image=''),
            dict(name='White oak',price=1320000,description='Rift cut · warm finish',image='')],lines=[]))
        insert(db,lake,'spec','Entry hardware',actor,status='Released',audience='client',data=dict(type='Selection',room='Foyer',category='Doors',allowance=42000,due=day(6),choice=0,chosen_by='Sample client',chosen_at=now(),options=[dict(name='Brushed nickel',price=42000,description='Lever set',image='')],lines=[]))
        insert(db,lake,'message','Site photos are ready',actor,status='Open',audience='shared',body='Review the new exterior photo in your gallery.')
        insert(db,lake,'inventory','Cedar posts',actor,status='Published',audience='internal',data=dict(quantity=8,unit='pieces',location='Rack B'))
        insert(db,lake,'todo','Confirm lighting layout',actor,status='Open',audience='internal',partner=users['pm']['id'],data={'due':day(-1)})
        insert(db,lake,'bid','Exterior cedar supply',actor,status='Issued',audience='assigned',partner=users['vendor']['id'],body='Supply cedar boards delivered to the shop.',data={'category':'Siding','due':day(7),'quotes':[],'target':0})
        jobs=[]
        for k,r,title in [('Timber preparation','shop','Prepare eight cedar posts'),('Delivery','vendor','Confirm millwork delivery'),('Design handoff','architecture','Review the drawing set'),('Sample request','interior','Oak finish sample'),('Inspection','field','Pre-drywall walk'),('Deficiency','trade','Check trim clearance'),('Home manual','client','Cabinet care'),('Payment review','finance','Check millwork invoice'),('Consultation','admin','Confirm the visit')]:
            jobs.append(dict(id=uid(),kind=k,author=actor,assignee=users[r]['id'],title=title,due=day(4),state='Open',history=[],checks=[],body='Sample assignment for the preview.'))
        records.save(db,'work.'+lake,jobs)
        pine=make('Pine Ridge','Design')
        start=make('Gull Lake','Design')
        g.space='design'
        project=db.one('SELECT * FROM projects WHERE id=?',(pine,))
        rid=insert(db,pine,'proposal','Design services',actor,audience='client',data=dict(type='Design Services Proposal',fee=150000,continuation=850000,tax=1300,signatures=1,spec_ids=[],estimate_ids=[]))
        row=entry(db,rid)
        issue_proposal(db,project,row)
        row['data'].update(accepted_at=now(),signed=[dict(id=users['client']['id'],name='Sample homeowner',at=now())])
        update(db,row,status='Signed')
        bill=entry(db,design_invoice(db,pine,'Site visit',150000,19500,site_proposal=rid))
        bill['data'].update(posted_total=169500,qb_credit=0,payments=169500,reference='SAMPLE-VISIT')
        update(db,bill,status='Reconciled')
        state=rooms.get(db,pine)
        state['design_flow']=dict(status='Pending',completed=now(),summary='Your site visit is complete.',scope='Preliminary design, initial budget and presentation.',timeline='Confirm the meeting following payment.',terms='Optional design services.',fee=850000,tax=1300,hourly=25000,included=3,primary=users['client']['id'])
        rooms.store(db,pine,state)

    def gate():
        if request.endpoint in ('health','demo_gate','demo_script','static'):return
        if session.get('demo')!=True:abort(404)
        if request.endpoint in ('website_lead','notify_record') or (request.blueprint=='auth' and request.endpoint!='auth.logout'):
            abort(403)
    app.before_request_funcs[None].insert(0,gate)
    def switch(role):
        u=users[role]
        session.clear()
        session.update(demo=True,uid=u['id'],auth=digest(u['password']),csrf=secrets.token_urlsafe(30))
    @app.get('/preview.js')
    def demo_script():
        return Response("""const token=location.hash.slice(1);history.replaceState(null,'','/preview');
if(token)fetch('/preview',{method:'POST',headers:{'X-Preview':token}}).then(r=>{if(r.ok)location.replace('/demo-start');else document.body.textContent='Use your private preview link.'})""",mimetype='application/javascript')
    @app.route('/preview',methods=['GET','POST'])
    def demo_gate():
        if request.method=='GET':return '<title>Cedar Winds</title><body>Open your private preview link to begin.<script src="/preview.js"></script></body>'
        if not hmac.compare_digest(hashlib.sha256(request.headers.get('X-Preview','').encode()).hexdigest(),'395c8eeb561645689700a9e9b835b89176226060b943cf9b4bc558d00d8bd7a5'):abort(403)
        switch('finance')
        return 'OK'
    @app.get('/demo-start')
    def demo_start():return redirect(url_for('supply',pid=lake,space='build'))
    @app.post('/preview-role')
    def demo_switch():
        role=request.form.get('role')
        if role not in users:abort(400)
        switch(role)
        target=request.form.get('target')
        if target=='supply' and role!='client':return redirect(url_for('supply',pid=lake,space='build'))
        if target=='decision' and role in ('client','owner','operations','architecture','finance','pm','admin','interior'):
            return redirect(url_for('design_steps',pid=pine,space='design'))
        if target=='proposal' and role in ('owner','operations','architecture','finance','pm','admin','interior'):
            return redirect(url_for('form_record',pid=start,kind='proposal',space='design'))
        if target=='lake':return redirect(url_for('project_home',pid=lake,space='all'))
        return redirect(url_for('portfolio'))

