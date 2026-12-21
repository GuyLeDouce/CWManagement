import io
import os
import smtplib
import tempfile
import unittest
import hashlib
import time
from unittest.mock import patch

from werkzeug.security import generate_password_hash

temp = tempfile.TemporaryDirectory()
os.environ["CEDAR_SQLITE"] = temp.name + "/portal.sqlite3"
os.environ["OWNER_EMAIL"] = "owner@example.test"
os.environ["CEDAR_OWNER_PASSWORD"] = "owner-test-password"
os.environ["CEDAR_WEBSITE_LEAD_SECRET"] = "test-intake-key"

from portal.app import app
from portal.auth import smtp_connection
from portal.db import database
from portal.domain import entries, finance_view, now, uid

app.config["TESTING"] = True

class PortalWorkflow(unittest.TestCase):
    def test_stage_decisions_and_fees(self):
        import re
        from portal.domain import entry
        owner,path,pid,users=self.build_trial('staged')
        client=self.login('stagedclient@example.test')
        self.post(owner,'/company/settings',dict(intent='design_rates',fee='1800',continuation='9123.45'))
        try:
            form=path+'/t/proposal/new?space=design'
            page=owner.get(form).text
            self.assertIn('9123.45',page)
            self.assertIn('1800.0',page)
            row=self.post(owner,form,dict(title='Services',type='Design Services Proposal',fee='1800',waive_visit='yes',continuation='9200',tax='13',signatures='1')).location.split('?')[0]
            rid=row.split('/')[-1]
            self.act(owner,pid,rid,'issue')
            self.assertIn('$9,200.00',client.get(row).text)
            self.assertEqual(client.get(row+'/download').mimetype,'application/pdf')
            self.act(client,pid,rid,'sign',confirm_signature='yes')
            def figures():
                with database() as db:
                    return finance_view(db,pid,'design')[1]['ofc'],len(entries(db,pid,'invoice',space='design'))
            self.assertEqual(figures(),(0,0))
            url=path+'/design-steps'
            def step(c,action,expected=302,**values):
                version=re.search('data-version="(.*?)"',c.get(url).text)[1]
                return self.post(c,url,dict(action=action,version=version,**values),expected)
            step(client,'Proceed',403)
            step(owner,'complete',notes='Internal only')
            terms=dict(tax='13',hourly='250',included='3',scope='Design package')
            step(owner,'publish',400,fee='9999',**terms)
            step(owner,'publish',fee='9200',**terms)
            step(client,'Discussion',response='Call first')
            self.assertEqual(figures(),(0,0))
            step(owner,'publish',fee='9200',**terms)
            step(client,'Proceed')
            step(client,'Proceed',403)
            self.assertEqual(figures(),(1039600,1))
        finally:
            self.post(owner,'/company/settings',dict(intent='design_rates',fee='1500',continuation='8500'))

    def test_decline_keeps_visit_only(self):
        import re
        owner,path,pid,users=self.build_trial('declinetwo')
        client=self.login('declinetwoclient@example.test')
        rid=self.post(owner,path+'/t/proposal/new?space=design',dict(title='Two stages',type='Design Services Proposal',fee='1200',continuation='7900',tax='13',signatures='1')).location.split('?')[0].split('/')[-1]
        self.act(owner,pid,rid,'issue')
        self.act(client,pid,rid,'sign',confirm_signature='yes')
        url=path+'/design-steps'
        for c,action,values in [(owner,'override',dict(reason='Approved exception')),(owner,'complete',dict(notes='Visit done')),(owner,'publish',dict(fee='7900',tax='13',hourly='250',included='3',scope='Concept')),(client,'Decline',dict(response='Stop here'))]:
            version=re.search('data-version="(.*?)"',c.get(url).text)[1]
            self.post(c,url,dict(action=action,version=version,**values))
        with database() as db:
            self.assertEqual([r['data']['total'] for r in entries(db,pid,'invoice',space='design')],[135600])
        self.assertIn('Stop here',owner.get(url).text)
        self.assertIn('$1,356.00',client.get(path+'?space=design').text)

    def test_work_register(self):
        from portal import records
        from portal.source_data import source
        c,path,pid,u=self.build_trial('workshop')
        client=self.login('workshopclient@example.test')
        trade=self.login('workshoptrade@example.test')
        url=path+'/work'
        self.post(c,url,dict(intent='add',kind='Delivery',title='Private delivery',assignee=u['trade']))
        self.assertIn('Private delivery',trade.get(url).text)
        self.assertNotIn('Private delivery',client.get(url).text)
        self.post(client,url,dict(intent='add',kind='Payment review',title='Not allowed'),403)
        with database() as db:
            item=source(db,'work.'+pid)[0]
        change=dict(intent='update',state='Confirmed',version=records.version(item),id=item['id'])
        self.post(client,url,change,404)
        self.post(trade,url,change)
        self.post(trade,url,change,409)
        self.assertEqual(client.get(url+'?tab=finance').status_code,403)
        self.assertEqual(client.get(path+'/clock').status_code,403)
        self.assertEqual(c.get('/portfolio/plan').status_code,200)
        self.assertIn('BEGIN:VCALENDAR',c.get(url+'?tab=calendar').text)
        self.assertEqual(c.get(url+'?tab=studio').status_code,200)
        self.assertEqual(client.get(url+'?tab=manual').status_code,200)

    def test_crew_clock(self):
        from portal import records
        from portal.source_data import source
        c,path,pid,u=self.build_trial('timer')
        with database(write=True) as db:
            db.run("UPDATE users SET role='field' WHERE id=?",(u['trade'],))
        user=self.login('timertrade@example.test')
        url=path+'/clock'
        with patch('portal.app.now',return_value='2026-12-21T08:00:00-05:00'):
            self.post(user,url,dict(intent='start',title='Trim',version=records.version({})))
        with database() as db:
            timer=source(db,'clock.'+u['trade'])
        with patch('portal.app.now',return_value='2026-12-21T16:30:00-05:00'):
            self.post(user,url,dict(intent='stop',version=records.version(timer),**{'break':'30'}))
            self.post(user,url,dict(intent='stop',version=records.version(timer)),409)
        with database() as db:
            self.assertEqual(entries(db,pid,'time')[0]['data']['hours'],800)

    def test_overview_and_draws(self):
        c,path,pid,_=self.build_trial("overview")
        self.assertIn("0 of 0",c.get(path+"?space=all").text)
        task=self.add(c,pid,"schedule","Cabinetry",start="2027-03-01",workdays=1,audience="shared")
        self.act(c,pid,task,"publish")
        self.assertIn("0 of 1",c.get(path+"?space=all").text)
        self.assertIn("0 of 0",c.get(path+"?space=design").text)
        self.assertIn("Move-in",c.get(path+"/t/schedule").text)
        client=self.login("overviewclient@example.test")
        self.assertEqual(client.get("/").location,path+"?space=all")
        self.assertIn("Cabinetry",client.get(path+"?space=all").text)

    def test_workspace_search_and_membership(self):
        from portal.domain import insert
        c,path,pid,_=self.build_trial("discover")
        with database(write=True) as db:
            insert(db,pid,"todo","Sample staff task","owner",status="Open",audience="internal")
            insert(db,pid,"todo","Sample client task","owner",status="Open",audience="client")
        client=self.login("discoverclient@example.test")
        self.assertEqual([r["label"] for r in client.get("/find?q=Sample").json],["Sample client task"])
        self.assertEqual([r["label"] for r in client.get("/find").json],["Trial discover"])
        self.assertIn("Sample staff task",c.get("/find?q=Sample").text)
        self.assertNotIn("Sample staff task",client.get(path+"?space=all").text)

    def test_saved_views_are_personal(self):
        c,path,pid,_=self.build_trial("viewowner")
        url="/operations?period=week"
        self.post(c,url,dict(intent="save-view",label="Weekly site tasks",query="framing"))
        self.assertIn("Weekly site tasks",c.get(url).text)
        other=self.login("viewownerclient@example.test")
        self.assertNotIn("Weekly site tasks",other.get(url).text)
        self.post(c,url,dict(intent="remove-view",label="Weekly site tasks"))
        self.assertNotIn("Weekly site tasks",c.get(url).text)

    def test_builder_add_room(self):
        import re
        c,path,pid,_=self.build_trial("roomstart")
        html=c.get(path+"/builder").text
        version=re.search('name="version" value="([^"]+)"',html)[1]
        response=self.post(c,path+"/rooms",dict(intent="add",single="1",floor="Main floor",kind="Bedroom",version=version))
        self.assertIn("room=",response.location)
        self.assertIn("Bedroom",c.get(response.location).text)

    def test_post_draw_credit(self):
        from portal.domain import insert,entry
        from portal.allowances import final_credit
        c,path,pid,u=self.build_trial('refund')
        with database(write=True) as db:
            last=insert(db,pid,'invoice','Move-in','owner',status='Reconciled',data=dict(
                kind='Draw',period='7',posted_total=1000000,payments=990000,qb_credit=0,adjustments=[]))
            change=insert(db,pid,'change','Excavation credit','owner',status='Accepted',
                data=dict(source='Selections',total=-15250,tm=True))
            for _ in range(2):final_credit(db,pid,change,15250)
            self.assertEqual(entry(db,last)['data']['tm_credit'],10000)
            self.assertEqual(entry(db,change)['data']['refund_due'],5250)
            self.assertEqual(finance_view(db,pid)[1]['due'],0)

    def test_notice_and_calendar(self):
        from portal.build_rules import shift,variance,defaults
        from datetime import date
        from portal.domain import entry
        cal=dict(days=list('01234'),closed=['2027-03-08'])
        self.assertEqual(str(shift(date(2027,3,5),1,cal)),'2027-03-09')
        self.assertEqual(variance('2027-03-09','2027-03-05',cal),-1)
        c,path,pid,u=self.build_trial('notice')
        url=path+'/coordination'
        self.build_post(c,url,'settings',override='on',days=list('01234'),closed='2027-03-08')
        task=self.add(c,pid,'schedule','Drainage',partner=u['trade'],start='2027-03-05',workdays='2',audience='assigned')
        self.act(c,pid,task,'publish')
        with database() as db:self.assertEqual(entry(db,task)['data']['finish'],'2027-03-09')
        self.build_post(c,url,'send',400,index='0',recipient=u['client'])
        self.build_post(c,url,'send',index='0',recipient=u['trade'])
        self.assertIn('publish · 2027-03-05',self.login('noticetrade@example.test').get('/operations').text)
        self.assertNotIn('Drainage',self.login('noticeclient@example.test').get(path+'/planning').text)
        self.build_post(c,url,'send',400,index='0',recipient=u['trade'])

    def test_weather_reading(self):
        from portal.weather import latest_observation
        import json
        station=dict(geometry=dict(coordinates=[-78,45]),properties=dict(
            air_temp=-5,stn_nam='Test',wind_speed=12,pcpn_amt=3))
        with patch('portal.weather.urlopen',return_value=io.BytesIO(json.dumps(dict(features=[station])).encode())):
            reading=latest_observation(45,-78)
            self.assertIn('12',reading['wind'])
            self.assertIn('3',reading['rain'])
            self.assertIn('Test',reading['summary'])
        with patch('portal.weather.urlopen',side_effect=OSError):
            self.assertIsNone(latest_observation(45,-78))

    def manager(self,pid):
        email=pid+'@finance.test'
        with database(write=True) as db:
            if not db.one('SELECT id FROM users WHERE email=?',(email,)):
                u=uid()
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",(u,email,'Finance','finance',generate_password_hash('member-test-password')))
                db.run('INSERT INTO members VALUES(?,?)',(pid,u))
        return self.login(email)

    def post_invoice(self,pid,rid,paid):
        from portal.domain import entry
        from portal.controls import today,timedelta
        c=self.manager(pid)
        def post(action,**fields):
            self.build_post(c,'/p/'+pid+'/controls',action,rid=rid,**fields)
        with database() as db:r=entry(db,rid)
        if r['status']=='Draft':
            post('approve')
            with database() as db:d=entry(db,rid)['data']
            post('verify',reference=d['reference'],total=d['total']/100)
            post('publish',due=str(today()+timedelta(days=14)))
        post('payment',payments=paid)

    def test_batch_reversal_and_client_boundary(self):
        from portal.domain import entry
        from portal.controls import ledger
        c,path,pid,users=self.build_trial('revpay')
        f=self.manager(pid)
        client=self.login('revpayclient@example.test')
        url=path+'/controls'
        self.assertEqual(client.get(url).status_code,403)
        rid=self.post(c,path+'/invoices?space=design',dict(kind='Design',title='Services',amount='500',tax='13')).location.split('?')[0].split('/')[-1]
        pdf=path+'/billing/'+rid+'.pdf'
        self.assertEqual(app.test_client().get(pdf).status_code,302)
        self.assertEqual(client.get(pdf).status_code,404)
        self.post_invoice(pid,rid,565)
        self.assertEqual(client.get(pdf).mimetype,'application/pdf')
        self.build_post(f,url,'payment',400,rid=rid,payments=0)
        self.build_post(f,url,'payment',rid=rid,payments=0,reason='Returned')
        with database() as db:
            self.assertEqual(entry(db,rid)['data']['payments'],0)
            self.assertIn('reversal',ledger(db,pid)['notices'][0]['action'])
        self.build_post(f,url,'batch',batch=[pid])
        self.build_post(f,url,'batch',409,batch=[pid])
        self.assertIn('Trial revpay',f.get(url+'?batch=0').text)
        self.assertEqual(c.get(url+'?batch=0').status_code,403)

    def test_draw_credit_rollover(self):
        from portal.domain import insert,entry,draft_invoice
        c,path,pid,users=self.build_trial('carrydraw')
        with database(write=True) as db:
            p=db.one('SELECT * FROM projects WHERE id=?',(pid,))
            insert(db,pid,'proposal','Contract','owner',status='Acknowledged',data=dict(type='Opinion of Forecasted Costs',accepted_at=now(),snapshot=dict(total=10000000,subtotal=10000000,closeout=100000,tax_rate=0)))
            insert(db,pid,'change','Credit','owner',status='Accepted',data=dict(total=-1500000,estimate_amount=-1500000))
            insert(db,pid,'schedule','Complete','owner',status='Complete',data=dict(milestone='1'))
            a=entry(db,draft_invoice(db,p,'owner','Draw','0'))
            b=entry(db,draft_invoice(db,p,'owner','Draw','1'))
            self.assertEqual(a['data']['total'],0)
            self.assertEqual(b['data']['total'],1500000)

    def test_approval_gates(self):
        from portal.domain import entry
        c,path,pid,users=self.build_trial('gates')
        f=self.manager(pid)
        client=self.login('gatesclient@example.test')
        self.post(c,path+'/invoices?space=design',dict(kind='Design',title='Visit',amount='100',tax='13'))
        with database() as db:rid=entries(db,pid,'invoice',space='design')[0]['id']
        url=path+'/controls'
        self.build_post(c,url,'approve',403,rid=rid)
        self.build_post(f,url,'approve',rid=rid)
        self.build_post(f,url,'verify',rid=rid,reference='wrong',total='113')
        self.build_post(f,url,'publish',409,rid=rid)
        self.assertEqual(client.get(path+'/billing/'+rid+'.pdf').status_code,404)
        self.assertEqual(f.get(path+'/billing/'+rid+'.pdf').mimetype,'application/pdf')
        self.build_post(f,url,'void',rid=rid,reason='Incorrect scope')
        with database() as db:self.assertEqual(entry(db,rid)['status'],'Voided')

    def test_revision_controls(self):
        from portal.controls import ledger
        c,path,pid,users=self.build_trial('retail')
        f=self.manager(pid)
        url=path+'/controls?tab=allowances'
        self.build_post(c,url,'open',title='Roof',code='Roof',base='1000',markup=0,tax=13)
        with database() as db:k=next(iter(ledger(db,pid)['items']))
        self.build_post(c,url,'cost',key=k,title='Steel',ref='s1',type='Purchase',retail=1500,net=1200)
        self.build_post(c,url,'review',key=k,title='Roof',markup=0,tax=13,final='yes')
        self.build_post(f,url,'release',409,key=k)
        self.build_post(c,url,'exception',key=k,reason='Verified')
        self.build_post(f,url,'release',key=k)
        self.build_post(f,url,'release',409,key=k)
        with database() as db:self.assertEqual(entries(db,pid,'change')[0]['data']['total'],56500)

    def build_trial(self,tag):
        c=self.login('owner@example.test','owner-test-password')
        path=self.post(c,'/projects',dict(name='Trial '+tag,closeout='1000')).location
        pid=path.split('/')[-1]
        users={}
        with database(write=True) as db:
            for role in ('client','trade'):
                u=uid()
                users[role]=u
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                    (u,tag+role+'@example.test',role,role,generate_password_hash('member-test-password')))
                db.run("INSERT INTO members VALUES(?,?)",(pid,u))
        return c,path,pid,users

    def build_post(self,c,url,action,expected=302,**fields):
        import re
        page=c.get(url)
        self.assertEqual(page.status_code,200)
        fields['version']=re.search('name="version" value="(.*?)"',page.text)[1]
        return self.post(c,url,dict(fields,action=action),expected)

    def test_allowance_cycle(self):
        from portal.domain import insert,draft_invoice,entry
        from portal.source_data import source
        from portal.allowances import allocation
        c,path,pid,users=self.build_trial('tm')
        url=path+'/allowances'
        self.assertEqual(c.get('/company/build-settings').status_code,200)
        self.assertIn('Clearing',c.get(url).text)
        self.build_post(c,url,'build',partner=users['trade'],mode0='Include',cost0='1000',mode1='Include',cost1='2000',prior1='0',mode3='N/A')
        with database(write=True) as db:
            state=source(db,'tm.'+pid)
            a,b=state['active']
            groups=[x['group'] for x in state['active'].values()]
            self.assertEqual(entry(db,state['active'][b]['task'])['data']['predecessors'],[state['active'][a]['task']])
            self.assertNotIn('Blasting',next(x for x in entries(db,pid,'spec') if x['title']=='Excavation exclusions')['body'])
            scopes=[x['id'] for x in entries(db,pid,'spec')]
        groups.append(self.add(c,pid,'estimate','Other work',category='Other',lines='Other',lines_quantity='1',lines_price='97000',pricing='Markup',rate='0'))
        proposal=self.add(c,pid,'proposal','OFC',type='Opinion of Forecasted Costs',signatures='1',tax='13',estimate_ids=groups,spec_ids=scopes)
        self.act(c,pid,proposal,'issue')
        client=self.login('tmclient@example.test')
        self.act(client,pid,proposal,'sign',confirm_signature='yes')
        with database() as db:self.assertEqual(entry(db,proposal)['status'],'Acknowledged')
        self.assertEqual(client.get(url).status_code,403)
        for k in (a,b):self.build_post(c,url,'start',item=k)
        fields=dict(vendor=users['trade'],amount='3390',tax='13',basis='gross',reference='A',method='percent')
        self.build_post(c,url,'bill',400,**fields,**{'alloc'+a:'40','alloc'+b:'55'})
        self.build_post(c,url,'bill',**fields,**{'alloc'+a:'40','alloc'+b:'60'})
        self.assertEqual(allocation(300000,1300,False,{'a':300000},False)[0],300000)
        finance=self.manager(pid)
        for k in (a,b):
            self.build_post(c,url,'finish',item=k)
            self.build_post(c,url,'review',item=k)
            self.build_post(c,url,'exception',item=k)
            self.build_post(finance,url,'publish',400,item=k,verify='on')
            self.build_post(c,url,'document',item=k,document=(io.BytesIO(b'%PDF-test'),'cost.pdf'))
            with database() as db:doc=source(db,'tm.'+pid)['active'][k]['docs'][0]
            self.assertEqual(client.get(path+'/r/'+doc+'/download').status_code,404)
            before=client.get(path+'/r/'+k).text
            self.assertNotIn('Internal Review',before)
            self.assertNotIn('Actual cost $',before)
            self.build_post(c,url,'exception',item=k)
            self.build_post(finance,url,'publish',item=k,verify='on',share=doc if k==a else [])
            self.assertEqual(client.get(path+'/r/'+doc+'/download').status_code,200 if k==a else 404)
        self.assertIn('Actual cost',client.get(path+'/r/'+a).text)
        with database(write=True) as db:
            p=db.one('SELECT * FROM projects WHERE id=?',(pid,))
            monthly=entry(db,draft_invoice(db,p,'owner','Monthly',now()[:7]))
            self.assertEqual(monthly['data']['total'],22600)
            self.assertEqual(len(monthly['data']['lines'][0]['parts']),1)
            draw=entry(db,draft_invoice(db,p,'owner','Draw','0'))
            self.assertEqual(draw['data']['lines'][-1]['total'],-22600)
            self.assertEqual(finance_view(db,pid)[1]['selections'],0)

    def test_coordinate_dates(self):
        from portal.domain import entry
        from portal.build_rules import settings
        import re
        c,path,pid,users=self.build_trial('coord')
        a=self.add(c,pid,'schedule','Excavate',start='2027-03-01',workdays='2',audience='shared',partner=users['trade'])
        b=self.add(c,pid,'schedule','Footings',start='2027-03-03',workdays='2',audience='shared',predecessors=a)
        for k in (a,b):self.act(c,pid,k,'publish')
        url=path+'/coordination'
        t=self.login('coordtrade@example.test')
        client=self.login('coordclient@example.test')
        self.assertEqual(client.get(url).status_code,403)
        self.assertNotIn('At publication',client.get(path+'/planning?mode=baseline').text)
        self.build_post(t,url,'respond',task=a,reply='Propose dates',proposed='2027-03-03')
        with database() as db:response=settings(db,pid)['responses'][0]['id']
        self.build_post(t,url,'confirm',403,response=response)
        def confirm(fields):
            preview=self.build_post(c,url,'preview',200,**fields)
            fields['hash']=re.search('name="hash" value="(.*?)"',preview.text)[1]
            self.build_post(c,url,'confirm',**fields)
        confirm(dict(response=response))
        with database() as db:
            self.assertEqual(entry(db,b)['data']['start'],'2027-03-05')
            self.assertEqual(entry(db,a)['data']['baseline'][0],'2027-03-01')
        self.build_post(c,url,'weather',affected=a,day='2027-03-03',hours='6',staff='12',trades='6',weather='Rain')
        with database() as db:log=settings(db,pid)['delays'][0]
        confirm(dict(delay=log,lost_days='1'))
        with database() as db:
            self.assertEqual(entry(db,b)['data']['start'],'2027-03-08')
            self.assertEqual(entry(db,a)['data']['weather_days'],1)
            self.assertEqual(entry(db,a)['data']['baseline'][0],'2027-03-01')
        self.assertIn('Weather days',c.get(path+'/planning?mode=baseline').text)

    def test_material_budget(self):
        import re
        from flask import g
        from portal.app import issue_proposal
        c=self.login("owner@example.test","owner-test-password")
        path=self.post(c,"/projects",dict(name='Material budget',closeout='1000')).location
        pid=path.split('/')[-1]
        rid=self.add(c,pid,'estimate','Materials',category='Foundation',lines='25 MPa concrete incl. standard delivery',
            lines_catalog_id='mi:supply',lines_unit='m³',lines_quantity='100',lines_price='200',pricing='Markup',rate='10')
        url=path+'/worksheet'
        for _ in range(2):
            page=c.get(url)
            stamp=re.search(rb'name="version" value="([a-f0-9]+)"',page.data)[1].decode()
            payload={'version':stamp,'save':'yes','tax':'13','q'+rid:'100','p'+rid:'200','n'+rid:''}
            response=self.post(c,url,payload,200).json
            self.assertEqual(response['lines'][0][1],'$21,000.00')
            self.assertEqual(response['summary']['sell'],'$23,100.00')
        with app.test_request_context(),database() as db:
            g.user={'name':'Operations'}
            g.space='build'
            project=db.one('SELECT * FROM projects WHERE id=?',(pid,))
            proposal=dict(body='',data=dict(type='Opinion of Forecasted Costs',estimate_ids=[rid],tax=1300))
            issue_proposal(db,project,proposal,preview=True)
            self.assertEqual(proposal['data']['snapshot']['budget_groups'][0]['cost'],2100000)

    def test_selection_to_delivery(self):
        from portal.domain import insert,entry
        c,path,pid,users=self.build_trial('readyorder')
        with c.session_transaction() as s:author=s['uid']
        with database(write=True) as db:
            selection=insert(db,pid,'spec','Door',author,status='Released',data=dict(type='Selection',category='Doors',choice=0,options=[dict(name='Red oak')]))
        url=path+'/exchange'
        form=dict(action='purchase',selection=selection,partner=users['trade'],due='2027-05-04',amount='445')
        self.post(c,url,dict(form,partner=users['client']),403)
        order=self.post(c,url,form).location.split('/')[-1]
        self.post(c,url,form,409)
        self.act(c,pid,order,'issue')
        with database() as db:self.assertEqual(entry(db,order)['status'],'Draft')
        self.build_post(c,path+'/controls?tab=orders','transfer',to='Doors',amount='500',remaining=0,reason='Approved budget increase')
        self.act(c,pid,order,'issue')
        with database() as db:
            row=entry(db,order)
            task=entry(db,row['data']['delivery_task'])
            self.assertEqual((task['status'],task['data']['start']),('Draft','2027-05-04'))
        self.act(c,pid,order,'void')
        with database() as db:self.assertEqual(entry(db,task['id'])['status'],'Voided')

    def test_import_variants(self):
        c,path,pid,users=self.build_trial('importvariants')
        url=path+'/exchange'
        rows=b'Room Name\tDescription\tQty\tUnits\tNotes\nKitchen\tRebar tie wire\t5\tROLL\textra'
        self.post(c,url,dict(action='chief',file=(io.BytesIO(rows),'takeoff.tsv')))
        self.assertIn('Rebar tie wire',c.get(url).text)
        self.post(c,path+'/invoices?space=design',dict(kind='Design',title='Visit',amount='100',tax='13'))
        with database() as db:rid=entries(db,pid,'invoice',space='design')[0]['id']
        self.post_invoice(pid,rid,20)
        with database() as db:ref=entries(db,pid,'invoice',space='design')[0]['data']['reference']
        rows=f'Num,Amount,Payments,Credits\n{ref},113,20,0'.encode()
        result=self.post(c,url,dict(action='references',file=(io.BytesIO(rows),'invoice.csv')),200)
        self.assertIn('Matched',result.text)
        self.post(c,url,dict(action='references',file=(io.BytesIO(rows.replace(ref.encode(),b'unknown')),'invoice.csv')),400)

    def test_exchange_notes(self):
        c,path,pid,users=self.build_trial('notesx')
        url=path+'/exchange'
        self.assertEqual(self.login('notesxclient@example.test').get(url).status_code,403)
        with c.session_transaction() as s:author=s['uid']
        form=dict(action='note',author=author,key='00000000-1111-2222-3333-444444444444',body='Install trim')
        self.post(c,url,dict(form,author=users['trade']),403)
        for _ in range(2):self.post(c,url,form,200)
        with database() as db:self.assertEqual(len(entries(db,pid,'log')),1)
        self.post(c,path+'/invoices?space=design',dict(kind="Design",title="Visit",amount="100",tax="13"))
        register=c.get(url+'?export=invoices').data
        self.assertIn(b'QB reference',register)
        page=self.post(c,url,dict(action='compare',file=(io.BytesIO(register),'qb.csv')),200)
        self.assertIn('Register ',page.text)
        with database() as db:self.assertEqual(entries(db,pid,'invoice',space='design')[0]['status'],'Draft')
        def send(data,code):
            self.post(c,url,dict(action='chief',file=(io.BytesIO(data),'rows.csv')),code)
        send(b'Room,Description,Quantity,Unit\nShop,Wood,5,EA',302)
        send(b'Room,Description,Quantity,Unit\nShop,Wood,=5,EA',400)
        self.assertIn('Shop · Wood',c.get(url).text)

    def test_exchange_invite(self):
        import re
        from portal.domain import insert,entry
        c,path,pid,users=self.build_trial('externalx')
        with c.session_transaction() as s:author=s['uid']
        with database(write=True) as db:
            bid=insert(db,pid,'bid','Deck',author,status='Issued',partner=users['trade'],audience='assigned',data=dict(target=5678888))
        def invite():
            page=self.post(c,path+'/exchange',dict(action='invite',bid=bid),200)
            return re.search(r'/invite/[\w-]+',page.text)[0]
        guest=app.test_client()
        old=invite()
        link=invite()
        self.assertEqual(guest.get(old).status_code,410)
        page=guest.get(link)
        self.assertIn('Deck',page.text)
        self.assertNotIn('5678888',page.text)
        self.post(guest,link,dict(quote_amount='0'),400)
        self.post(guest,link,dict(quote_amount='123.45'),200)
        self.post(guest,link,dict(quote_amount='1'),410)
        with database() as db:self.assertEqual(entry(db,bid)['data']['quotes'][0]['amount'],12345)

    def test_calendar_roundtrip(self):
        import re
        from portal.domain import insert,entry
        c,path,pid,users=self.build_trial('datesx')
        with c.session_transaction() as s:author=s['uid']
        with database(write=True) as db:
            task=insert(db,pid,'schedule','Delivery',author,status='Published',data=dict(start='2027-03-01',finish='2027-03-01'))
        cal=c.get(path+'/work?tab=calendar').data
        self.assertIn(task.encode(),cal)
        url=path+'/exchange'
        def send(raw,code=302):
            self.post(c,url,dict(action='calendar',file=(io.BytesIO(raw),'dates.ics')),code)
        send(b'bad',400)
        send(cal.replace(b'20270302',b'20270305').replace(b'20270301',b'20270304'))
        ver=re.search('name="version" value="(.*?)"',c.get(url).text)[1]
        self.post(c,url,dict(action='dates',version='old'),409)
        self.post(c,url,dict(action='dates',version=ver))
        with database() as db:self.assertEqual(entry(db,task)['data']['start'],'2027-03-04')
        self.assertEqual(c.get('/portfolio/plan?risk=105').status_code,400)

    def test_price_checker(self):
        import re
        from portal.price_checker import state,rate_options
        c=self.login('owner@example.test','owner-test-password')
        url='/company/price-checker'
        def stamp(path):
            page=c.get(path)
            self.assertEqual(page.status_code,200)
            return re.search('name="version" value="(.*?)"',page.text)[1]
        def act(path,action,**kw):
            return self.post(c,path,dict(action=action,version=stamp(path),**kw),200 if action=='review' else 302)
        items=url+'?view=items'
        act(items,'material',group='Plumbing',custom='Tub filler',tier='on',unit='EA')
        edit=url+'?view=edit'
        for level in ['Entry Level','Mid-Level','Upper-Level']:
            self.assertIn('Avg. '+level+' Tub filler',c.get(edit).text)
        preview=act(edit,'draft',item=['bar10','bar20'],newemail='abc@example.test',vendorname='ABC',
            intro='Hello there',outro='Thank you').location
        self.assertIn('1 EA  |  15 mm',c.get(preview).text)
        self.assertIn('Hello there',c.get(preview).text)
        self.assertIn('Thank you',c.get(preview).text)
        rid=preview.split('id=')[-1]
        with patch('portal.price_checker.smtp_ready',return_value=True),patch('portal.price_checker.delivery') as send:
            old=stamp(preview)
            act(preview,'send')
            self.post(c,preview,dict(action='send',version=old),409)
            send.assert_called_once()
        quote=url+'?view=quote&id='+rid
        import csv
        out=io.StringIO()
        template=list(csv.reader(io.StringIO(c.get(url+'?view=csv&id='+rid).text)))
        template[1][-1]='12.50'
        csv.writer(out).writerows(template)
        self.assertIn('Apply 1 price',act(quote,'review',upload=(io.BytesIO(out.getvalue().encode()),'quote.csv')).text)
        values={'cost:bar10':'12.50','ref':'Q-123'}
        self.assertIn('Apply 1 price',act(quote,'review',**values).text)
        rates=act(quote,'apply',**values).location
        self.assertIn('Partially priced',c.get(url).text)
        with database() as db:
            key=next(iter(state(db)['rates']))
        params=dict(rate=key,percent='-5',email='abc@example.test')
        self.assertIn('11.88',act(rates,'review',**params).text)
        act(rates,'apply',**params)
        self.assertIn('Q-123',c.get(url+'?view=history').text)
        self.assertIn('Repeat request',c.get(url+'?view=repeat&id='+rid).text)
        path=self.post(c,'/projects',dict(name='Vendor rates',closeout='10000')).location
        self.assertIn('pc:'+key,c.get(path+'/t/estimate/new').text)
        self.post(c,path+'/t/estimate/new',dict(title='Test rates',lines='15 mm fibreglass rebar · 10 ft',
            lines_unit='EA',lines_catalog_id='pc:'+key,lines_price='11.88',lines_quantity='2',
            category='Foundation',pricing='Markup',rate='0'))
        with database(write=True) as db:
            line=entries(db,path.split('/')[-1],'estimate')[0]['data']['lines'][0]
            self.assertEqual((line['vendor'],line['total']),('ABC',2495))
            self.assertEqual(line['contingency'],119)
            self.assertEqual(rate_options(db)['pc:'+key]['price'],1188)
            db.run("DELETE FROM settings WHERE key='price_checker'")

    def test_winter_transfer(self):
        import re
        c=self.login("owner@example.test","owner-test-password")
        path=self.post(c,"/projects",dict(name="Winter footing",closeout="10000")).location
        url=path+'/footings'
        def token():
            return re.search('name="version" value="(.*?)"',c.get(url).text)[1]
        self.post(c,url,dict(action='save',key='1',length1='10',steps1='1',
            when1='2027-03-31',version=token()))
        fields=dict(re.findall('name="(price[^"]+)"[^>]*value="([^"]*)"',c.get(url).text))
        self.post(c,url,dict(action='apply',version=token(),verify='on',**fields),409)
        fields={k:v or '20' for k,v in fields.items()}
        fields['pricesupply1']='300'
        self.post(c,url,dict(action='prices',version=token(),**fields))
        self.post(c,url,dict(action='apply',version=token(),verify='on',**fields))
        with database() as db:
            data=entries(db,path.split('/')[-1],'estimate')[0]['data']
            amounts={l['name']:l['total'] for l in data['lines']}
            self.assertEqual(amounts['Winter protection · 25% of winter supply and labour'],42250)
            self.assertEqual(sum(l['total'] for l in data['lines'] if l['cost_type']=='Labour'),49000)
            self.assertEqual(data['cost'],sum(amounts.values()))
            self.assertEqual(amounts['25 MPa concrete incl. delivery · pour 1'],126000)
            self.assertEqual(amounts['Overhead pump · pour 1'],175000)
            self.assertGreater(data['material_contingency'],6000)

    def test_lead_questions(self):
        c=self.login('owner@example.test','owner-test-password')
        self.post(c,'/company/lead',dict(intent='configure',labels='Road access\nDock location'))
        page=c.get('/company/lead').text
        self.assertIn('Dock location',page)
        for ref in ('newlead1','newlead2'):
            r=c.post('/api/website/leads',headers={'Authorization':'Bearer test-intake-key'},
                json=dict(first_name='June',last_name='Green',email='juneg@example.test',project_scope=['Tear Down','New Build'],
                          property_type=['Waterfront'],desired_start='1 Year',reference=ref))
            self.assertEqual(r.status_code,201)
        page=c.get('/company/lead').text
        for phrase in ['June Green','Tear Down, New Build','Waterfront','Check duplicate email','1 Year']:
            self.assertIn(phrase,page)
        self.post(c,'/company/lead',dict(intent='configure',labels=''))

    def test_design_workflow(self):
        import re
        owner=self.login("owner@example.test","owner-test-password")
        path=self.post(owner,'/projects',dict(name='Design steps',closeout='10000')).location
        pid=path.split('/')[-1]
        with database(write=True) as db:
            user=uid()
            db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                   (user,'design@steps.test','Homeowner','client',generate_password_hash('member-test-password')))
            db.run("INSERT INTO members VALUES(?,?)",(pid,user))
        client=self.login('design@steps.test')
        self.assertEqual(client.get('/standards/workflows').status_code,403)
        self.assertEqual(client.get(path+'/footings').status_code,403)
        self.assertEqual(client.get('/company/price-checker').status_code,403)
        proposal=self.post(owner,path+'/t/proposal/new?space=design',dict(title='Design',type='Design Services Proposal',
                          signatures='1',tax='13',fee='1500')).location.split("?")[0].split('/')[-1]
        self.act(owner,pid,proposal,'issue')
        self.act(client,pid,proposal,'sign',confirm_signature='yes')
        url=path+'/design-steps'
        def step(c,action,expected=302,**values):
            version=re.search('data-version="(.*?)"',owner.get(url).text)[1]
            return self.post(c,url,dict(action=action,version=version,**values),expected)
        def pay(ref,amount):
            with database() as db:
                invoice=next(r for r in entries(db,pid,'invoice',space='design') if r['status']=='Draft')
                self.assertEqual(invoice['data']['total'],amount*100)
            self.post_invoice(pid,invoice['id'],amount)
        step(owner,'offer',403,slot='2039-01-01T12:00')
        pay('visit-01',1695)
        step(owner,'offer',slot='2039-01-01T12:00')
        step(client,'book',slot='2039-01-01T12:00')
        step(owner,'complete',notes='private observation')
        step(owner,'publish',fee='8500',tax='13',hourly='250',included='2',scope='Initial concept')
        self.assertNotIn('private observation',client.get(url).text)
        self.assertIn('Initial concept',client.get(url).text)
        step(client,'Proceed')
        step(client,'Proceed',403)
        step(owner,'brief',403)
        pay('prelim-01',9605)
        step(owner,'brief',building='custom project')
        self.assertIn('custom project',owner.get(url).text)
        self.assertNotIn('custom project',client.get(url).text)

    def test_workflow_register_footings(self):
        import re
        from portal.workflow import RULES,STAGES
        self.assertEqual(len(RULES),250)
        self.assertEqual(len(STAGES),22)
        self.assertEqual([RULES[i-1]['answer'] for i in (11,21,49,107,108,162)],['A','Custom','A','A','A','D'])
        c=self.login("owner@example.test","owner-test-password")
        self.assertIn("250 of 250",c.get("/standards/workflows").text)
        self.assertIn("crosspiece",c.get("/standards/workflows?q=162").text.lower())
        self.assertIn("24″ × 24″",c.get("/standards/workflows?q=196").text)
        self.assertEqual(RULES[186]["answer"],"H")
        path=self.post(c,"/projects",dict(name="Footing trial",closeout="10000")).location
        def token(url):
            return re.search('name="version" value="(.*?)"',c.get(url).text)[1]
        stage=path+'/build-stages'
        fields={'status'+str(i):'Open' for i in range(1,23)}
        self.post(c,stage,{**fields,'status4':'Complete','version':token(stage)})
        self.assertIn('1 of 22',c.get(stage).text)
        url=path+'/footings'
        self.assertEqual(c.get(url+'?space=design').status_code,404)
        initial=token(url)
        self.post(c,url,dict(action='save',key='1',version=initial,length1='100'))
        self.post(c,url,dict(action='save',key='1',version=initial,length1='120'),409)
        page=c.get(url).text
        self.assertIn('26 × 23.0',page)
        self.assertIn('2 ROLL',page)
        self.assertIn('224.0',page)
        self.assertIn('Pricing incomplete',page)
        fields={key:'20' for key in re.findall('name="(price[^"]+)"',page)}
        self.post(c,url,dict(action='prices',version=token(url),**fields))
        self.post(c,url,dict(action='apply',version=token(url),verify='on',**fields))
        self.post(c,url,dict(action='apply',version=token(url),verify='on',**fields),409)
        self.assertIn('Footings',c.get(path+'/worksheet').text)
        with database() as db:
            rows=entries(db,path.split('/')[-1],'estimate')
            self.assertEqual(len(rows),1)
            self.assertGreater(rows[0]['data']['cost'],0)

    def test_footing_geometry(self):
        from portal.workflow import sources,estimate,read
        from werkzeug.datastructures import MultiDict
        geom=dict(scale=dict(points=[[0,0],[100,0]],feet=10),shapes=[
            dict(id='p',kind='Area takeoff',name='Pad',points=[[0,0],[30,0],[30,40],[0,40]])])
        traces=sources(dict(drawings={'d':dict(width=100,height=100,name='Foundation',geom=geom)}))
        form=MultiDict(dict(key='1',ref1='d/p',mode1='Pad',depth1='12',pads1='2'))
        result=estimate(read(form,traces),traces)
        self.assertEqual(result['concrete'],.68)
        self.assertEqual(result['boards'],2)
        self.assertEqual(result['fabric'],0)
        form=MultiDict(dict(key='1',length1='200',width1='20'))
        result=estimate(read(form,{}),{})
        self.assertEqual(result['fabric'],224.4)
        self.assertEqual(result['boards'],8)

    def test_labour(self):
        c=self.login("owner@example.test","owner-test-password")
        path=self.post(c,"/projects",dict(name="Labour",closeout="10000")).location
        pid=path.split("/")[-1]
        task=self.add(c,pid,"schedule","Framing",start="2027-03-05",workdays=2,audience="shared",progress=40)
        with database(write=True) as db:
            identifier=uid()
            db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                   (identifier,"crew@labour.test","Crew","field",generate_password_hash("member-test-password")))
            db.run("INSERT INTO members VALUES(?,?)",(pid,identifier))
            db.run("UPDATE entries SET status='Published' WHERE id=?",(task,))
        field=self.login("crew@labour.test")
        url=path+"/labour"
        self.assertEqual(field.get(url).status_code,403)
        self.assertEqual(field.get("/standards").status_code,403)
        self.assertIn("482 results",c.get("/standards").text)
        self.assertIn("30%",c.get("/standards?q=153").text)
        self.assertIn("$107.56",self.post(c,"/standards",dict(kind="fees",base="70"),200).text)
        self.assertIn("40% from schedule",c.get(url).text)
        self.post(c,url,dict(task=task,budget=10,rate=50,levels="75,90,100,110",remaining=5,confirmed=50,done=2,target=5))
        self.add(field,pid,"log","Daily",task=task,suggestion=55)
        self.post(field,path+"/hours",dict(task=task,intent="log",day=now()[:10],hours=8))
        page=c.get(url).text
        for phrase in ["75% threshold","50.0% confirmed","$150.00","suggested 55","40.0% by quantity"]:
            self.assertIn(phrase,page)
        with database() as db:
            item=entries(db,pid,"time")[0]
        self.assertIn("Select task",c.get(path+"/hours").text)
        self.post(c,path+"/hours",dict(intent="assign",id=item["id"],task=task))
        self.post(c,path+"/hours",dict(intent="Returned",id=item["id"]))
        self.assertNotIn("Budget alert",c.get(url).text)

    def setUp(self):
        # Tests share a temporary database. Keep throttle windows local to a test.
        with database(write=True) as db:
            db.run("DELETE FROM attempts")

    def login(self, email, password="member-test-password"):
        c = app.test_client()
        self.assertEqual(c.get("/login").status_code, 200)
        result = self.post(c, "/login", {"email": email, "password": password})
        self.assertEqual(result.status_code, 302)
        return c

    def post(self, client, path, form=(), expected=302):
        with client.session_transaction() as session:
            csrf = session.get("csrf")
        if not csrf:
            client.get("/")
            with client.session_transaction() as session:
                csrf = session["csrf"]
        result = client.post(path, data={"_csrf": csrf, **dict(form)})
        self.assertEqual(result.status_code, expected, result.get_data(as_text=True)[:1200])
        return result

    def add(self, c, pid, kind, title, **fields):
        response = c.get(f"/p/{pid}/t/{kind}/new")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[:1200])
        result = self.post(c, f"/p/{pid}/t/{kind}/new", {"title": title, **fields})
        self.assertIn("/r/", result.location)
        self.assertEqual(c.get(result.location).status_code, 200)
        return result.location.split("/")[-1]

    def act(self, c, pid, row, name, **form):
        return self.post(c, f"/p/{pid}/r/{row}/action", {"action": name, **form})

    def test_workbook_catalog_links(self):
        from portal.source_data import catalog_index,parse_item
        rows=[["09.0.1 - Primer","", "gal","Materials","","","","Lower","Room","Paint","Workbook"],
              ["09.0.1 - Primer","0.00","gal","Materials","","","","Upper","Room","Paint","Workbook"]]
        item=["Walls","Paint","",dict(links=[["Primer","0"],["Primer","1"],["Special",""]],
                retained_costs={"Special":dict(code="09.0.1",price=1999,unit="ea")})]
        lines=parse_item(item,catalog_index(rows))["lines"]
        self.assertEqual([r["price"] for r in lines],[None,0,1999])
        self.assertTrue(all(r["code"]=="09.0.1" for r in lines))
        self.assertEqual(lines[2]["review"],"Review match")
        self.assertEqual(lines[0]["quantity"],"")

    def test_ofc_and_pricing(self):
        import re
        owner=self.login("owner@example.test","owner-test-password")
        base=self.post(owner,"/projects",dict(name="OFC trial",address="On the lake",closeout="10000")).location
        pid=base.split("/")[-1]
        users={}
        with database(write=True) as db:
            for role in ("vendor","client"):
                users[role]=uid()
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                       (users[role],role+"@ofc.test",role,role,generate_password_hash("member-test-password")))
                db.run("INSERT INTO members VALUES(?,?)",(pid,users[role]))
        vendor=self.login("vendor@ofc.test")
        client=self.login("client@ofc.test")
        def token(path,key="version"):
            return re.search('name="'+key+'" value="([^"]+)"',owner.get(path).text)[1]
        group=self.add(owner,pid,"estimate","Framing",category="Shell",lines="Timber",lines_quantity="100",lines_price="1500",pricing="Markup",rate="10")
        self.assertEqual(client.get(base+"/ofc").status_code,403)
        self.assertEqual(owner.get(base+"/ofc?space=design").status_code,404)
        url=base+"/pricing"
        self.post(owner,url,dict(title="Lumber",version=token(url),partner=users["vendor"],line=group+"/0"))
        with database() as db:
            bid=entries(db,pid,"bid")[0]["id"]
        self.act(owner,pid,bid,"issue")
        page=vendor.get(base+"/r/"+bid).text
        self.assertIn("Timber",page)
        self.assertNotIn("150,000",page)
        self.act(vendor,pid,bid,"quote",unit_rate="1600")
        url=base+"/r/"+bid+"/pricing"
        self.post(owner,url,dict(version=token(url)))
        with database() as db:
            self.assertEqual(entries(db,pid,"estimate")[0]["data"]["sell"],17600000)
        url=base+"/ofc"
        draft=self.post(owner,url,dict(version=token(url),title="Trial OFC",include=group)).location
        self.assertEqual(owner.get(draft+"/download").mimetype,"application/pdf")
        self.act(owner,pid,draft.split("/")[-1],"issue",review_stamp=token(draft,"review_stamp"))
        self.assertEqual(client.get(draft+"/download").mimetype,"application/pdf")
        with patch("portal.auth.smtp_ready",return_value=True), patch("portal.auth.smtp_connection") as mail:
            self.post(owner,draft+"/notify")
            self.assertEqual(mail.return_value.__enter__.return_value.send_message.call_count,1)

    def test_plan_takeoff(self):
        import html,json,re
        from reportlab.pdfgen.canvas import Canvas
        from portal import rooms
        c=self.login('owner@example.test','owner-test-password')
        base=self.post(c,'/projects',dict(name='Plan test',address='Lake',closeout='10000')).location
        pid=base.split('/')[-1]
        path=base+'/takeoff'
        def read(path):
            return json.loads(html.unescape(re.search('data-(?:payload|state)="(.*?)"',c.get(path).text)[1]))
        def post(action,expected=200):
            return self.post(c,path,dict(action=action,version=state['version'],geometry=json.dumps(geometry)),expected).json
        state=read(path)
        pdf=io.BytesIO()
        canvas=Canvas(pdf,pagesize=(600,400))
        canvas.showPage()
        canvas.rect(100,100,300,200)
        canvas.drawString(175,180,"HOME OFFICE")
        canvas.save();pdf.seek(0)
        path=self.post(c,path,dict(action='upload',drawing=(pdf,'sample.pdf'),floor='Main floor',page=2,
                                   version=state['version']),200).json['url']
        state=read(path)
        self.assertEqual(state['sheet']['pages'],2)
        self.assertTrue(state['sheet']['boxes'])
        self.assertIn('HOME OFFICE',[label[2] for label in state['sheet']['labels']])
        self.assertEqual(c.get(state['image']).mimetype,'image/jpeg')
        obj=dict(id='a'*32,kind='Bedroom',name='Lake',points=[[0,0],[1200,0],[1200,1000],[0,1000]],
                 marks=[dict(kind='Window',type='Fixed',at=[700,0],w=36,h=48)],noCloset=True,frame='2×4')
        geometry=dict(scale=dict(points=[[0,0],[1200,0]],feet=12),height=9,shapes=[obj])
        saved=post('save')
        post('save',409)
        with database() as db:
            self.assertFalse(entries(db,pid,'estimate'))
            self.assertNotIn('builder',rooms.get(db,pid))
        state=saved
        state=post('sync')
        rid=state['links'][obj['id']]
        guide=read(base+'/builder')
        room=guide['results'][rid]
        self.assertEqual((room['area'],room['perimeter']),(120,44))
        self.assertTrue(any('Window installation'==l['name'] for l in room['lines']))
        obj['points'][1][0]=obj['points'][2][0]=1400
        state=post('save')
        self.assertEqual(state['summary'][obj['id']]['deltaArea'],20)
        data=guide['builder']['drafts'][rid]
        self.post(c,base+'/builder',dict(version=guide['version'],change=json.dumps(dict(action='ready',rid=rid,
            config={},answers=data['answers'],overrides={}))),409)
        state=post('sync')
        self.assertEqual(state['links'][obj['id']],rid)
        self.assertEqual(read(base+'/builder')['results'][rid]['area'],140)
        obj['points'][1],obj['points'][2]=obj['points'][2],obj['points'][1]
        post('save',422)

    def test_room_plan_roundtrip(self):
        import html,json,re
        from PIL import Image
        from portal import rooms
        c=self.login('owner@example.test','owner-test-password')
        base=self.post(c,'/projects',dict(name='Roundtrip',address='Lake',closeout='10000')).location
        path=base+'/takeoff'
        def page():
            return json.loads(html.unescape(re.search('data-payload="(.*?)"',c.get(path).text)[1]))
        def change(url,**data):
            token=re.search('name="version" value="([^"]+)"',c.get(url).text)[1]
            return self.post(c,url,dict(version=token,**data))
        detail=change(base+'/rooms',intent='add',floor='Main floor',kind='Kitchen',qty_Kitchen=1).location
        state=page()
        rid=next(iter(state['spaces']))
        pdf=io.BytesIO()
        Image.new('RGB',(500,500),'white').save(pdf,'PNG');pdf.seek(0)
        path=self.post(c,path,dict(action='upload',drawing=(pdf,'sample.png'),floor='Main floor',page=1,
                                   version=state['version']),200).json['url']
        obj=dict(id=uid(),place=rid,kind='Kitchen',name='Kitchen',points=[[0,0],[120,0],[120,100],[0,100]],
                 marks=[dict(kind='Window',type='Fixed',at=[70,0],w=36,h=48)],inputs={})
        geom=dict(height=9,scale=dict(points=[[0,0],[120,0]],feet=12),shapes=[obj])
        def trace(action='save',expected=200):
            return self.post(c,path,dict(action=action,geometry=json.dumps(geom),version=page()['version']),expected).json
        self.assertEqual(trace()['spaces'][rid]['inputs']['windows'],'1')
        self.assertIn('120.0 SF',c.get(detail).text)
        change(detail,intent='parameters',name='Lake kitchen',height='11',area='200',fixtures='5',parts=['Floor covering'])
        data=page()
        self.assertEqual(len(data['spaces']),1)
        geom=data['sheet']['geom']
        room=geom['shapes'][0]
        self.assertEqual((room['name'],room['height'],room['inputs']['fixtures']),('Lake kitchen','11','5'))
        self.assertEqual(data['spaces'][rid]['inputs']['area'],'120.0')
        self.assertEqual(trace('sync')['links'][obj['id']],rid)
        with database() as db:
            self.assertFalse(entries(db,base.split('/')[-1],'estimate'))
        geom['shapes']=[]
        trace('save',422)

    def test_traced_devices_and_closets(self):
        from portal import tracing,guide,rooms
        lib=rooms.defaults()
        sid=uid()
        for kind in ('Bedroom','Recreation room'):
            marks=[dict(kind='Light',type=t,at=[100,150]) for t in ['Ceiling light','Fan with light','Pot light']]
            marks.extend([dict(kind='Switch',type='Double',secondDimmer=True,at=[5,150]),
                          dict(kind='Switch',type='Single',dimmer=True,at=[5,190]),
                          dict(kind='Receptacle',type='Duplex',at=[500,50]),
                          dict(kind='Closet',type='Reach-in',frame='2×4',ends=[[0,0],[600,0]],at=[300,0],h=24)])
            obj=dict(id=uid(),name='Space',kind=kind,points=[[0,0],[1200,0],[1200,1000],[0,1000]],
                     inputs=dict(doors='0',windows='0'),marks=marks,noDoor=True)
            geom=dict(height=9,scale=dict(points=[[0,0],[1200,0]],feet=12),shapes=[obj])
            state=dict(rooms={},standards={},drawings={sid:dict(geom=geom,width=1200,height=1000,links={},floor='Main floor')})
            tracing.connect(state,sid,geom,lib)
            builder,links=tracing.project(state,sid,geom,lib)
            rid=links[obj['id']]
            inputs=state['rooms'][rid]['inputs']
            self.assertEqual([inputs[k] for k in ('fixtures','combos','pots','switches','dimmers','outlets','shelves')],['1','1','1','3','2','1','6.0'])
            results=guide.previews(builder,dict(**lib,pricing='Markup',rate=1000),[])[rid]
            lines={line['name']:line['qty'] for line in results['lines']}
            self.assertEqual(lines['Ceiling fan with light'],1)
            if kind=='Bedroom':
                self.assertEqual(lines['Decora dimmer'],2)
                self.assertEqual(lines['White Decora single pole'],1)
                self.assertEqual(lines['White Decora duplex'],1)
                self.assertEqual(lines['White steel rod'],6)
            else:
                self.assertEqual(lines['Switches'],1)
                self.assertEqual(lines['Dimmer switches'],2)
                self.assertEqual(lines['Receptacles'],1)
                self.assertEqual(lines['Closet shelving'],6)
            geom['scale']['feet']=16
            tracing.connect(state,sid,geom,lib)
            self.assertEqual(state['rooms'][rid]['inputs']['shelves'],'8.0')
            obj['marks']=[]
            tracing.connect(state,sid,geom,lib)
            self.assertNotIn('dimmers',state['rooms'][rid]['inputs'])

    def test_plan_generic_scope(self):
        from portal import tracing,rooms,guide
        sid=uid()
        lib=rooms.defaults()
        state={'drawings':{sid:dict(floor='Upper floor',width=1200,height=1100,links={})}}
        shapes=[dict(id=uid(),name='Office',kind='Home office',points=[[0,0],[1200,0],[1200,1000],[0,1000]],
            inputs=dict(fixtures='1',pots='4',switches='2',outlets='4')),
            dict(id=uid(),name='North siding',kind='Exterior wall',points=[[0,0],[1200,0]],unit='SF',trade='Exterior'),
            dict(id=uid(),name='Roof west',kind='Roof plane',points=[[0,0],[1200,0],[1200,1000],[0,1000]],pitch=9)]
        geom=dict(height=9,scale=dict(points=[[0,0],[1200,0]],feet=12),shapes=shapes)
        b,links=tracing.project(state,sid,geom,lib)
        v=guide.previews(b,dict(**lib,pricing='Markup',rate=1000),[])
        office,wall,roof=[v[links[o['id']]] for o in shapes]
        self.assertFalse(office['errors'])
        self.assertTrue(any(l['qty']==120 and l['name']=='Floor covering' for l in office['lines']))
        self.assertEqual(wall['lines'][0]['qty'],108)
        self.assertEqual(roof['lines'][0]['qty'],150)

    def test_guided_bedroom(self):
        import re,json,html
        c=self.login('owner@example.test','owner-test-password')
        base=self.post(c,'/projects',dict(name='Guided',address='Lake',closeout='10000')).location
        pid=base.split('/')[-1]
        path=base+'/builder'
        def get():
            return json.loads(html.unescape(re.search('data-state="(.*?)"',c.get(path).text)[1]))
        state=get()
        payload=dict(action='new',config={},answers={'Room':[dict(name='Guest',floor='Main floor',length='12',width='12',height='9')],
            'Doors':[dict(door='Single swing',frame='2×4')],'Closets':[dict(type='None')],'Electrical':[dict(pots=True)]},overrides={})
        def post(expected=200):
            return self.post(c,path,dict(change=json.dumps(payload),version=state['version']),expected).json
        created=post()
        post(409)
        rid=payload['rid']=created['rid']
        lines=created['results'][rid]['lines']
        self.assertEqual(next(l['qty'] for l in lines if l['name']=='4 in white slim LED'),6)
        self.assertEqual(next(l['price'] for l in lines if l['name']=='Ceiling fixture'),25000)
        with database() as db:
            self.assertFalse(entries(db,pid,'estimate'))
        state=get()
        payload.update(action='ready')
        state=post()
        self.assertIn(rid,state['ready'])
        payload.update(action='publish',confirm='Publish')
        state=post()
        post(400)
        with database() as db:
            self.assertEqual(len(entries(db,pid,'estimate')),len(lines))
            self.assertEqual(len(entries(db,pid,'spec')),len(lines)+1)
            tasks=[r for r in entries(db,pid,"schedule") if r["status"]=="Draft"]
            self.assertGreater(len(tasks),1)
            self.assertEqual(sum(bool(t["data"]["predecessors"]) for t in tasks),len(tasks)-1)
        for subpath in ('/rooms','/t/estimate','/t/spec','/builder','/t/schedule'):
            self.assertEqual(c.get(base+subpath).status_code,200)

    def test_guide_rates(self):
        from portal import guide
        data={'Room':[dict(name='Lake',floor='Upper floor',area='100',perimeter='40',style='Vaulted',height='14',surface='100')],
              'Closets':[dict(type='Reach-in',cw='6',frame='2×4')],
              'Windows':[dict(type='Fixed',w='36',h='48')],
              'Ceiling':[dict(type='Tongue and groove',strap='100')],
              'Feature walls':[dict(type='Stone veneer',length='10',height='10',corners='10')]}
        out=guide.evaluate(dict(answers=data),{},dict(pricing='Margin',rate=2000),{},lambda *args:True)
        self.assertFalse(out['errors'])
        lines={x['name']:x for x in out['lines']}
        self.assertEqual(lines['Window installation']['qty'],3.4375)
        self.assertEqual(lines['Stone veneer']['qty'],101.75)
        self.assertEqual(lines['Closet installation']['qty'],2.2)
        self.assertEqual(lines['Ceiling strapping']['qty'],8.1375)
        self.assertEqual(lines['Pine ceiling installation']['qty'],26.35)
        self.assertEqual(lines['Window shims and fasteners']['price'],1500)

    def test_room_takeoff(self):
        from werkzeug.datastructures import MultiDict
        from portal import rooms
        import re
        owner=self.login("owner@example.test","owner-test-password")
        base=self.post(owner,"/projects",dict(name="Room trial",address="Lake",closeout="10000")).location
        pid=base.split("/")[-1]
        url=base+"/rooms"
        def token(page,key="version"):
            return re.search('name="'+key+'" value="([^"]+)"',page.text)[1]
        def submit(path,**fields):
            fields["version"]=token(owner.get(path))
            with owner.session_transaction() as s:
                fields["_csrf"]=s["csrf"]
            return owner.post(path,data=MultiDict(fields))
        def apply(path):
            page=submit(path,intent="preview")
            self.assertEqual(page.status_code,200,page.location)
            self.assertEqual(submit(path,intent="apply",digest=token(page,"digest")).status_code,302)
        self.assertEqual(owner.get("/company/room-library?part=Flooring").status_code,200)
        submit("/company/room-library?part=Floor+covering",intent="part",trade="Flooring",unit="SF",expr="[area]*(1+[waste]/100)",rate="5",selection="on",finish="Flooring")
        submit(url,intent="add",kind="Bedroom",floor="Lower floor",qty_Bedroom="2")
        with database() as db:
            spaces=rooms.get(db,pid)["rooms"]
            self.assertEqual(len(spaces),2)
        rid=next(iter(spaces))
        path=url+"?room="+rid
        submit(url,intent="standards",floor="All",Flooring="Oak")
        fields=dict(intent="parameters",name="Guest",length="14",width="12",height="9",waste="10",
                    parts=["Floor covering","Shower tile","Acrylic shower"],shower="Tiled",shower_area="25")
        submit(path,**fields)
        with database() as db:
            ids={s["id"] for s in entries(db,pid,"spec")}
            self.assertEqual(len(ids),2)
        self.assertIn("Guest",owner.get(base+"/t/spec").text)
        fields.update(width="11")
        submit(path,**fields)
        with database() as db:
            self.assertEqual(ids,{s["id"] for s in entries(db,pid,"spec")})
            self.assertEqual(sum(r["data"]["sell"] for r in entries(db,pid,"estimate")),84700)
        fields.update(width="12")
        submit(path,**fields)
        with database() as db:
            groups=entries(db,pid,"estimate")
            self.assertEqual(len(groups),2)
            floor=next(r for r in groups if r["title"]=="Floor covering")
            self.assertEqual(floor["data"]["sell"],92400)
            self.assertIn("Oak",[r["body"] for r in entries(db,pid,"spec")])
        fields.update(shower="Acrylic",width="10")
        review=submit(path,**fields)
        self.assertIn("review=1",review.location)
        self.assertIn("Remove",owner.get(review.location).text)
        apply(path)
        with database() as db:
            groups=entries(db,pid,"estimate")
            self.assertEqual({r["title"] for r in groups},{"Acrylic shower","Floor covering"})
            self.assertEqual(sum(r["data"]["sell"] for r in groups),77000)
        self.assertEqual(owner.get(url+"?space=design").status_code,404)

        for view in rooms.VIEWS:
            self.assertIn("Guest",owner.get(base+"/t/estimate?by="+view).text)
            self.assertIn("Guest",owner.get(base+"/pricing?by="+view).text)
        with database(write=True) as db:
            for role in ["client","field","vendor"]:
                identifier=uid()
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                       (identifier,role+"@room.test",role,role,generate_password_hash("member-test-password")))
                db.run("INSERT INTO members VALUES(?,?)",(pid,identifier))
            spec=next(s for s in entries(db,pid,"spec") if s["title"]=="Floor covering")
            drawing=rooms.insert(db,pid,"plan","Sample plan",identifier,status="Published",audience="shared")
            db.run("INSERT INTO assets VALUES(?,?,?,?)",(drawing,"test.png","image/png",b"image"))
        client=self.login("client@room.test")
        self.assertEqual(client.get(path).status_code,404)
        self.assertEqual(self.login("vendor@room.test").get(url).status_code,404)
        self.act(owner,pid,spec["id"],"publish")
        submit(path,intent="map",plan=drawing,x="0",y="1",w="40",h="30")
        self.assertIn("Interactive plan",client.get(url).text)
        self.assertIn("Guest",client.get(path).text)
        self.assertNotIn("Review room takeoff",client.get(path).text)
        self.assertNotIn("$770",self.login("field@room.test").get(path).text)
        self.post(client,path,dict(intent="remove"),403)
        second=url+"?room="+list(spaces)[1]
        submit(second,intent="attach",shared="on",spec=spec["id"])
        self.assertIn("Shared",client.get(second).text)
        self.assertNotIn("$770",client.get(second).text)
        self.assertIn("Protected",submit(path,intent="preview").text)
        with database() as db:
            self.assertEqual(len(entries(db,pid,"estimate")),2)

    def test_sandbox_reset(self):
        import re
        from portal import sandbox_reset,records,rooms
        owner=self.login("owner@example.test","owner-test-password")
        base=self.post(owner,"/projects",dict(name="Test Project",address="Lake",closeout="10000")).location
        pid=base.split("/")[-1]
        path=base+"/reset-test"
        self.assertEqual(owner.get(path).status_code,404)
        with patch.object(sandbox_reset,"TEST_ID_HASH",records.version(pid)):
            with database(write=True) as db:
                records.save(db,"rooms."+pid,dict(rooms={"one":{}},plans={},standards={}))
                records.save(db,"sheet."+pid+".design",dict(values={}))
            self.assertIn("Reset test project",owner.get(base+"/manage").text)
            stamp=re.search('name="stamp" value="([^"]+)"',owner.get(path).text)[1]
            self.post(owner,path,dict(confirm="wrong",stamp=stamp))
            self.post(owner,path,dict(confirm="Test Project",stamp=stamp))
            with database() as db:
                self.assertEqual(len(entries(db,pid)),8)
                self.assertFalse(rooms.get(db,pid)["rooms"])
                self.assertTrue(db.one("SELECT * FROM sandbox_backups WHERE project=?",(pid,)))

    def test_library_navigation(self):
        from portal.library_views import split_name
        from portal.records import save
        self.assertEqual(split_name("0500.02 - Framing Stud"),("0500.02","Framing Stud"))
        self.assertEqual(split_name("100 mm Pipe"),("","100 mm Pipe"))
        owner=self.login("owner@example.test","owner-test-password")
        rows=[["0500.02 - Framing Stud","4.20","ea","Materials","01","","Wood"]]+[[f"0600 - Door {i}","5","ea","Materials","02","",""] for i in range(55)]
        from portal.source_data import source
        with database(write=True) as db:
            original=db.one("SELECT value FROM settings WHERE key='directory.catalog'")
            save(db,"catalog",rows)
        try:
            path="/company/records/catalog"
            self.assertIn('Next',owner.get(path).text)
            self.assertIn('Previous',owner.get(path+'?page=2').text)
            self.assertIn('0500.02',owner.get(path+'?view=codes').text)
            for suffix in ['?q=stud+framing','?item=0500.02','?account=01']:
                page=owner.get(path+suffix).text
                self.assertIn('>Framing Stud</a>',page)
                self.assertNotIn('>Door 1</a>',page)
                self.assertIn('/catalog/0/edit',page)
            page=owner.get(path+'/0/edit?item=0500.02').text
            self.assertIn('name="number" value="0500.02"',page)
            self.assertIn('name="field0" value="Framing Stud"',page)
            self.assertEqual(owner.get('/company/template').status_code,200)
        finally:
            with database(write=True) as db:
                if original:
                    db.run("UPDATE settings SET value=? WHERE key='directory.catalog'",(original["value"],))
                else:
                    db.run("DELETE FROM settings WHERE key='directory.catalog'")

    def test_remove_scope(self):
        import re
        owner=self.login("owner@example.test","owner-test-password")
        pid=self.post(owner,"/projects",dict(name="Removal test",address="Lake",closeout="10000")).location.split("/")[-1]
        base=f"/p/{pid}"
        def apply():
            self.post(owner,base+"/layout/spec",dict(layout="Preconstruction"))
        def rows():
            with database() as db:
                return entries(db,pid,"spec",space="build")
        def version(path):
            return re.search('name="version" value="([^"]+)"',owner.get(path).text)[1]
        apply()
        self.assertEqual(len(rows()),3)
        group=base+"/scope/remove?template=Preconstruction"
        old=version(group)
        first,second,third=rows()
        self.act(owner,pid,first["id"],"publish")
        self.post(owner,group,dict(version=old))
        self.assertEqual(len(rows()),3)
        item=base+"/scope/remove?item="+second["id"]
        self.assertEqual(owner.get(item+"&space=design").status_code,404)
        self.post(owner,item,dict(version=version(item)))
        self.assertEqual(len(rows()),2)
        self.post(owner,group,dict(version=version(group)))
        self.assertEqual([r["status"] for r in rows()],["Published"])
        apply()
        self.assertEqual(len(rows()),3)
        self.assertIn("Applied templates",owner.get(base+"/t/spec").text)

    def test_project_approval_ordering_and_accounting(self):
        owner = self.login("owner@example.test", "owner-test-password")
        self.assertEqual(owner.get("/").status_code, 200)
        self.assertEqual(owner.get("/company/people").status_code, 200)
        result = self.post(owner, "/projects", {"name": "Workflow pilot", "address": "Cedar Lake", "closeout": "10000"})
        pid = result.location.split("/")[-1]
        for path in [result.location, f"/p/{pid}/manage", f"/p/{pid}/t/spec", f"/p/{pid}/t/budget",
                     f"/p/{pid}/t/invoice"]:
            self.assertEqual(owner.get(path).status_code, 200, path)
        with database(write=True) as db:
            for email, name, role, access in (
                ("client1@example.test", "Client One", "client", True),
                ("client2@example.test", "Client Two", "client", True),
                ("outside@example.test", "Outside", "client", False),
                ("trade@example.test", "Assigned Trade", "trade", True),
                ("vendor@example.test", "Unassigned Trade", "trade", True),
            ):
                identifier = uid()
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                       (identifier, email, name, role, generate_password_hash("member-test-password")))
                if access:
                    db.run("INSERT INTO members VALUES(?,?)", (pid, identifier))
        one = self.login("client1@example.test")
        two = self.login("client2@example.test")
        outside = self.login("outside@example.test")
        trade = self.login("trade@example.test")
        unassigned = self.login("vendor@example.test")
        self.assertEqual(outside.get(f"/p/{pid}").status_code, 404)
        self.assertEqual(one.get(f"/p/{pid}/t/estimate").status_code, 404)
        self.assertEqual(one.post(f"/p/{pid}/authorize", data={}).status_code, 400)

        estimate = self.add(owner, pid, "estimate", "Build cost", category="0100",
                            lines="Scope", lines_quantity="1", lines_price="500000", pricing="Markup", rate="0")
        with database() as db:
            trade_id = db.one("SELECT id FROM users WHERE email='trade@example.test'")["id"]
        spec = self.add(owner, pid, "spec", "Fixtures", category="Plumbing", type="Selection", allowance="2000",
                        options="Fixtures A", options_price="2400", audience="client", partner=trade_id,
                        trade_notes="Private trade hint", client_notes="Private client note")
        self.assertEqual(one.get(f"/p/{pid}/r/{spec}").status_code, 404)
        proposal = self.add(owner, pid, "proposal", "Pilot OFC", type="Opinion of Forecasted Costs",
                            signatures="2", tax="13", estimate_ids=estimate, spec_ids=spec)
        self.assertEqual(owner.get(f"/p/{pid}/r/{proposal}/download").mimetype,"application/pdf")
        removal=f"/p/{pid}/scope/remove?item={spec}"
        self.assertEqual(one.get(removal).status_code,403)
        self.assertIn("In proposal",owner.get(removal).text)
        self.act(owner, pid, proposal, "issue")
        pdf = one.get(f"/p/{pid}/r/{proposal}/download")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF-"))
        self.act(one, pid, proposal, "sign", confirm_signature="yes")
        self.assertIn(b"1 of 2", two.get(f"/p/{pid}/r/{proposal}").data)
        self.act(two, pid, proposal, "sign", confirm_signature="yes")
        self.post(owner, f"/p/{pid}/authorize")
        self.assertEqual(trade.get(f"/p/{pid}/r/{spec}").status_code, 200)
        self.assertNotIn(b"Private client note", trade.get(f"/p/{pid}/r/{spec}").data)
        self.assertEqual(unassigned.get(f"/p/{pid}/r/{spec}").status_code, 404)
        self.post(trade, f"/p/{pid}/r/{spec}/comment", {"body": "Trade-only question"})
        self.assertNotIn(b"Trade-only question", one.get(f"/p/{pid}/r/{spec}").data)
        self.post(owner,f"/p/{pid}/r/{spec}/comment",dict(channel="trade",body="Reply to trade"))
        self.assertIn(b"Reply to trade",trade.get(f"/p/{pid}/r/{spec}").data)
        self.assertNotIn(b"Reply to trade",one.get(f"/p/{pid}/r/{spec}").data)
        self.act(one, pid, spec, "choose", option="0")
        self.act(owner, pid, spec, "release")
        self.assertIn(b"An accepted Client Request is required", owner.get(f"/p/{pid}/r/{spec}").data)
        mismatch = self.add(owner,pid,"change","Wrong amount",source="Selections",spec_id=spec,estimate_amount="1",tax="13")
        self.act(owner,pid,mismatch,"issue")
        self.assertEqual(one.get(f"/p/{pid}/r/{mismatch}").status_code,404)
        change = self.add(owner, pid, "change", "Fixture upgrade", source="Selections",
                          spec_id=spec, estimate_amount="400", tax="13")
        self.act(owner, pid, change, "issue")
        self.act(one, pid, change, "accept")
        self.act(owner, pid, spec, "release")
        self.assertIn(b"Confirm payment",owner.get(f"/p/{pid}/r/{spec}").data)
        credit = self.add(owner, pid, "change", "Allowance credit", source="Client Requests",
                          estimate_amount="-200", tax="13")
        self.act(owner, pid, credit, "issue")
        self.act(one, pid, credit, "accept")
        draft = self.post(owner, f"/p/{pid}/invoices", {"kind": "Draw", "milestone": "0"}).location.split("/")[-1]
        self.assertEqual(one.get(f"/p/{pid}/r/{draft}").status_code, 404)
        with database() as db:
            invoice = entries(db, pid, "invoice")[0]
            self.assertEqual(invoice["data"]["total"], 5_627_400)
            self.assertEqual(invoice["data"]["adjustments"], [credit])
        self.post_invoice(pid,draft,25000)
        self.assertEqual(one.get(f"/p/{pid}/r/{draft}").status_code, 200)
        self.post(owner,f"/p/{pid}/invoices?space=design",dict(kind="Design",title="Visit",amount="100",tax="13"))
        with database() as db:
            ref = entries(db,pid,"invoice",space="design")[0]["id"]
        self.post(owner,f"/p/{pid}/invoices/{ref}/reconcile",dict(reference="qb-100",amount="113",payments="20"),403)
        with database() as db:
            self.assertEqual(entries(db,pid,"invoice",space="design")[0]["status"],"Draft")
        with database() as db:
            result = finance_view(db, pid)[1]
        self.assertEqual(result["ofc"], 56_500_000)
        self.assertEqual(result["selections"], 45_200)
        self.assertEqual(result["requests"], -22_600)
        self.assertEqual(result["complete"], 54_022_600)
        self.assertEqual(result["due"], 3_127_400)
        monthly = self.post(owner, f"/p/{pid}/invoices", {"kind": "Monthly", "billing_month": now()[:7]})
        monthly_id = monthly.location.split("/")[-1]
        with database() as db:
            monthly_row = next(r for r in entries(db, pid, "invoice") if r["id"] == monthly_id)
        self.assertEqual(monthly_row["data"]["total"], 45_200)
        self.act(owner, pid, monthly_id, "discard")
        revised_monthly = self.post(owner, f"/p/{pid}/invoices", {"kind": "Monthly", "billing_month": now()[:7]})
        self.assertNotEqual(monthly.location, revised_monthly.location)
        for payment in ("451","452"):
            self.post_invoice(pid,revised_monthly.location.split("/")[-1],payment)
            self.act(owner,pid,spec,"release")
            if payment=="451":
                self.assertIn(b"Confirm payment",owner.get(f"/p/{pid}/r/{spec}").data)
        self.assertIn(b"Released", one.get(f"/p/{pid}/r/{spec}").data)
        index = self.add(owner, pid, "plan", "Foundation plan", revision="A", sheet="A01",
                         audience="shared", upload=(io.BytesIO(b"%PDF-minimal"), "test.pdf"))
        self.assertEqual(trade.get(f"/p/{pid}/r/{index}/download").status_code, 404)
        self.act(owner, pid, index, "publish")
        self.assertEqual(trade.get(f"/p/{pid}/r/{index}/download").status_code, 200)
        design = self.add(owner, pid, "proposal", "Final design drawings", type="Final Design Sign-off",
                          signatures="1", tax="13", drawing_ids=index)
        self.act(owner, pid, design, "issue")
        self.act(one, pid, design, "sign", confirm_signature="yes")
        revised = self.add(owner, pid, "plan", "Foundation plan B", revision="B", sheet="A01",
                           audience="shared", upload=(io.BytesIO(b"%PDF-revised"), "test.pdf"))
        self.act(owner, pid, revised, "publish")
        self.assertEqual(one.get(f"/p/{pid}/r/{index}/download").status_code, 404)
        self.assertEqual(one.get(f"/p/{pid}/r/{design}/drawings/{index}").data, b"%PDF-minimal")

    def test_parallel_workspaces(self):
        owner = self.login("owner@example.test", "owner-test-password")
        path = self.post(owner, "/projects", {"name":"Parallel", "closeout":"10000"}).location
        pid = path.split("/")[-1]
        self.assertEqual(owner.get("/company/template").status_code, 200)
        for kind, key, count in [("spec","2000 Main floor",21),("estimate","Construction cost codes",12),
                                 ("schedule","Construction sequence",16)]:
            for _ in range(2):
                self.post(owner,path+"/layout/"+kind,{"layout":key})
            with database() as db:
                rows = [r for r in entries(db,pid,kind) if r["data"].get("layout_row")]
                self.assertEqual(len(rows),count)
                self.assertTrue(all(r["status"]=="Draft" for r in rows))
            self.assertEqual(owner.get(path+"/t/"+kind).status_code,200)
            self.assertEqual(owner.get(path+"/r/"+rows[0]["id"]+"/edit").status_code,200)
        self.assertNotIn(b"Great room",owner.get(path+"/t/spec?space=design").data)
        self.assertIn(b"Design services",owner.get(path+"/t/invoice?space=design").data)
        self.assertIn(b"Design Services Proposal",owner.get(path+"/t/proposal/new?space=design").data)
        self.assertNotIn(b"Design Services Proposal",owner.get(path+"/t/proposal/new").data)
        draft = self.post(owner,path+"/invoices?space=design",dict(kind="Design",title="Survey",amount="100",tax="13"))
        self.assertIn(b"Survey",owner.get(draft.location).data)
        self.assertNotIn(b"Survey",owner.get(path+"/t/invoice").data)
        with database() as db:
            invoice = entries(db,pid,"invoice",space="design")[0]
            self.assertEqual(invoice["data"]["total"],11300)
        self.post_invoice(pid,invoice["id"],20)
        with database() as db:
            self.assertEqual(finance_view(db,pid,"design")[1]["due"],9300)
            self.assertEqual(finance_view(db,pid,"build")[1]["due"],0)
            self.assertEqual(finance_view(db,pid,"all")[1]["payments"],2000)
        self.assertIn(b"$93.00",owner.get(path+"?space=design").data)
        self.assertEqual(owner.get("/company/report").status_code,200)

    def test_single_use_owner_setup(self):
        client = app.test_client()
        code = "single-use-test-code"
        config = {"CEDAR_OWNER_RECOVERY_HASH": hashlib.sha256(code.encode()).hexdigest(),
                  "CEDAR_OWNER_RECOVERY_EXPIRES": str(int(time.time()) + 300)}
        with patch.dict(os.environ, config):
            self.assertEqual(client.get("/owner-setup").status_code, 200)
            password = "one-time-test-password"
            self.post(client, "/owner-setup", {"code": "incorrect", "password": password}, expected=400)
            result = self.post(client, "/owner-setup", {"code": code, "password": password})
            self.assertEqual(result.location, "/")
            self.assertEqual(client.get("/").status_code, 200)
            replay = app.test_client()
            self.assertEqual(replay.get("/owner-setup").status_code, 404)
            self.post(replay, "/owner-setup", {"code": code, "password": "other-password-test"}, expected=404)
        self.login("owner@example.test", password)
        with database(write=True) as db:
            from werkzeug.security import generate_password_hash
            db.run("UPDATE users SET password=? WHERE email=?",
                   (generate_password_hash("owner-test-password"), "owner@example.test"))

    def test_alternate_smtp_connection_keeps_tls_and_host(self):
        config = {"SMTP_HOST": "mail.example.test", "SMTP_PORT": "587", "SMTP_SECURE": "false"}
        error = smtplib.SMTPServerDisconnected()
        with patch.dict(os.environ, config):
            with patch("portal.auth.open_smtp", side_effect=[error, object()]) as smtp:
                smtp_connection()
                self.assertEqual([call.args for call in smtp.call_args_list],
                                 [("mail.example.test", 587, False), ("mail.example.test", 465, True)])
            denied = smtplib.SMTPAuthenticationError(535, b"test authentication failure")
            with patch("portal.auth.open_smtp", side_effect=denied) as smtp:
                with self.assertRaises(smtplib.SMTPAuthenticationError):
                    smtp_connection()
                self.assertEqual(smtp.call_count, 1)

    def test_field_planning(self):
        import re
        c=self.login("owner@example.test","owner-test-password")
        path=self.post(c,"/projects",{"name":"Planning pilot","closeout":"10000"}).location
        pid=path.split("/")[-1]
        one=self.add(c,pid,"schedule","Foundation",start="2027-03-05",workdays=2,audience="shared")
        two=self.add(c,pid,"schedule","Framing",predecessors=one,workdays=2,audience="shared")
        for page in ["/operations","/operations?period=messages",path+"/planning",path+"/planning?mode=calendar",
                     path+"/planning?mode=baseline",path+"/hours",path+"/t/bid",path+"/t/budget",path+"/t/invoice",
                     "/company/lead","/company/people","/company/template",path+"/t/estimate",path+"/t/proposal/new"]:
            self.assertEqual(c.get(page).status_code,200,page)
        url=path+"/planning"
        def field(page,key):
            return re.search(b'name="'+key+b'" value="([a-f0-9]+)"',page.data)[1].decode()
        post=dict(version=field(c.get(url),b"version"),anchor="2027-03-05",holidays="2027-03-08")
        preview=self.post(c,url,post,200)
        self.assertIn(b"2027-03-10",preview.data)
        self.post(c,url,dict(post,preview=field(preview,b"preview"),confirm="yes"))
        with database() as db:
            self.assertEqual(next(r for r in entries(db,pid,"schedule") if r["id"]==two)["data"]["finish"],"2027-03-11")
        self.post(c,path+"/hours",dict(intent="log",day="2025-03-05",hours="2.5",title="Field"))
        self.assertIn(b"2.5",c.get(path+"/hours").data)
        self.assertNotIn(b"2.5</td>",c.get(path+"/hours?space=design").data)
        self.post(c,"/company/lead",dict(title="Lake project",probability="20",revenue="1000"),302)
        self.assertIn(b"$200.00",c.get("/company/lead").data)
        self.post(c,"/operations")
        for role in ("vendor","trade"):
            with database(write=True) as db:
                identifier=uid()
                db.run("INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                       (identifier,role+"@bid.test",role,role,generate_password_hash("member-test-password")))
                db.run("INSERT INTO members VALUES(?,?)",(pid,identifier))
                if role=="vendor":
                    vendor=identifier
        bid=self.add(c,pid,"bid","Tender",partner=identifier,invite=vendor,category="Wall")
        with database() as db:
            bids=entries(db,pid,"bid")
            self.assertEqual(len(bids),2)
        for r in bids:
            self.act(c,pid,r["id"],"issue")
        trade=self.login("trade@bid.test")
        self.assertEqual(trade.get(path+"/worksheet").status_code,403)
        self.assertEqual(trade.get("/company/records/catalog").status_code,403)
        self.act(trade,pid,bid,"quote",quote_amount="999")
        self.assertIn(b"$999.00",c.get(path+"/t/bid").data)
        self.act(c,pid,bid,"award")
        with database() as db:
            self.assertEqual(entries(db,pid,"po")[0]["data"]["amount"],99900)
            self.assertEqual(sorted(r["status"] for r in entries(db,pid,"bid")),["Awarded","Closed"])
        self.assertEqual(c.get(path+"/t/po").status_code,200)

    def test_measurements(self):
        import re
        from portal.estimating import quantity
        self.assertEqual(quantity("ceil([Gross area]*1.10/32)",{"Gross area":"1500"}),"52")
        self.assertEqual(quantity("[Width]*2",{"Width":""}),"")
        for invalid in ("1/0","2**20","[Unknown]","x()","3-10"):
            with self.assertRaises(ValueError):
                quantity(invalid,{})
        c=self.login("owner@example.test","owner-test-password")
        path=self.post(c,"/projects",{"name":"Pricing pilot","closeout":"10000"}).location
        pid=path.split("/")[-1]
        rid=self.add(c,pid,"estimate","Floor",category="0100",lines="Panels",lines_price="30",lines_quantity="",pricing="Markup",rate="0")
        url=path+"/worksheet"
        def form(v):
            page=c.get(url)
            stamp=re.search(rb'name="version" value="([a-f0-9]+)"',page.data)[1].decode()
            return {"param":"Area","value":v,"tax":"13","area":"1500","version":stamp,
                    "q"+rid:"ceil([Area]/32)","p"+rid:"30","n"+rid:"Panels","apply_rates":"on","site":"10"}
        payload=form("1500")
        self.assertEqual(self.post(c,url,payload,200).json["lines"][0][0],"47")
        with database() as db:
            self.assertEqual(entries(db,pid,"estimate")[0]["data"]["cost"],0)
        self.assertEqual(self.post(c,url,dict(payload,save="yes"),200).json["summary"]["sell"],"$1,551.00")
        self.post(c,url,payload,409)
        self.assertEqual(self.post(c,url,form("1600"),200).json["lines"][0][0],"50")

    def test_private_import(self):
        from portal.source_data import prepare
        owner = self.login("owner@example.test", "owner-test-password")
        path = self.post(owner, "/projects", {"name":"Import example","closeout":"10000"}).location
        pid = path.split("/")[-1]
        data = {"catalog":[["Stud","$4.25","ea","Materials","01","",""]],
                "specs":[dict(name="Framing",items=[["Walls","Framing","Original Budget\nDescription\tAmount\nStud\t$8.50\nOther\t$5.00\nHST\t$1.75\nSpecification Information\nExample\nTrade Partner Notes\nPrivate"]])],
                "proposals":[dict(name="Design",sections=["Scope"],settings=[])],"team":[],"partners":[],"schedules":[]}
        with database(write=True) as db:
            counts=prepare(db,data)
            self.assertEqual((counts["matched"],counts["lines"],counts["fees"]),(1,2,1))
        for section in [*data,"contacts","specs?item=0"]:
            self.assertEqual(owner.get("/company/records/"+section).status_code,200)
        for kind in ["spec","estimate"]:
            self.post(owner,path+"/layout/"+kind,dict(layout="source-0"))
            with database() as db:
                row=entries(db,pid,kind)[0]
                self.assertEqual(row["data"]["lines"][0]["price"],425)
                self.assertEqual(row["data"]["lines"][0]["quantity"],"")
                self.assertIsNone(row["data"]["lines"][1]["price"])
                self.assertNotIn("Private",row["body"])
            self.assertEqual(owner.get(path+"/r/"+row["id"]+"/edit").status_code,200)
            self.assertEqual(owner.get(path+"/t/"+kind).status_code,200)

        import re
        from portal.source_data import source, parse_item, catalog_index
        def change(route, values):
            target="/company/records/"+route
            page=owner.get(target)
            self.assertEqual(page.status_code,200)
            stamp=re.search(rb'name="version" value="([a-f0-9]+)"',page.data)[1].decode()
            self.post(owner,target,dict(version=stamp,**values))
            return stamp

        for kind in ["team","partners","contacts"]:
            count=10 if kind=="partners" else 4
            fields={f"field{i}":"Example" for i in range(count)}
            change(kind+"/0/edit?new=1",fields)
            fields["field0"]="Updated"
            stamp=change(kind+"/0/edit",fields)
            self.post(owner,"/company/records/"+kind+"/0/edit",dict(version=stamp,**fields),expected=409)
            with database() as db:
                self.assertEqual(source(db,kind)[0][0],"Updated")
        change("catalog/0/edit",{f"field{i}":v for i,v in enumerate(["New stud","6.75","ea","Materials","02","",""])})
        with database() as db:
            updated=parse_item(source(db,"specs")[0]["items"][0],catalog_index(source(db,"catalog")))
            self.assertEqual(updated["lines"][0]["price"],675)
            self.assertEqual(entries(db,pid,"estimate")[0]["data"]["lines"][0]["price"],425)
        change("specs/0/edit",dict(name="Revised scope"))
        change("specs/0/edit?line=0",dict(category="A",title="Framing update",type="Selection",
            lines="New stud",lines_catalog_id="0",choice="Option",description="Choice details",body="Public description"))
        change("specs/0/edit?line=1",dict(category="B",title="New specification",type="Specification"))
        change("proposals/0/edit",dict(name="Updated design",type="Design proposal",section_text=["New scope","Conditions"],homework="Survey"))
        change("schedules/0/edit?new=1",dict(name="Construction",task=["Foundation","Walls"],
            days=["3","5"],after=["","1"],task_id=["",""]))
        self.assertIn(b"Construction",owner.get("/company/records/schedules").data)
        path=self.post(owner,"/projects",{"name":"New import","closeout":"10000"}).location
        self.post(owner,path+"/layout/schedule",dict(layout="schedule-0"))
        self.post(owner,path+"/layout/spec",dict(layout="source-0"))
        with database() as db:
            pid=path.split("/")[-1]
            tasks={r["title"]:r for r in entries(db,pid,"schedule")}
            self.assertEqual(tasks["Walls"]["data"]["predecessors"],[tasks["Foundation"]["id"]])
            self.assertEqual(tasks["Walls"]["data"]["workdays"],5)
            items=entries(db,pid,"spec")
            self.assertEqual(len(items),2)
            updated=next(r for r in items if r["title"]=="Framing update")
            self.assertEqual(updated["data"]["lines"][0]["quantity"],"")
            self.assertEqual(updated["data"]["options"][0]["name"],"Option")
            proposal=next(r for r in entries(db,kind="template") if r["title"]=="Updated design")
        page=owner.get(path+"/t/proposal/new?space=design&template="+proposal["id"])
        self.assertIn(b"New scope",page.data)
        self.assertIn(b"Survey",page.data)
        self.assertEqual(owner.get("/company/template").status_code,200)

    def test_website_intake(self):
        client = app.test_client()
        self.assertEqual(client.post("/api/website/leads", json={}).status_code, 401)
        data = {"name": "Website lead", "email": "lead@example.test", "reference": "test-form-1"}
        auth = {"Authorization": "Bearer test-intake-key"}
        self.assertEqual(client.post("/api/website/leads", headers=auth, json=data).status_code, 201)
        self.assertEqual(client.post("/api/website/leads", headers=auth, json=data).status_code, 200)
        with database() as db:
            self.assertEqual(len([row for row in entries(db, kind="lead") if row["title"] == "Website lead"]), 1)

if __name__ == "__main__":
    unittest.main()
