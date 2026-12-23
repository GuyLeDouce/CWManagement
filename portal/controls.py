"""Project financial controls. External transfers require human verification."""
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from io import BytesIO
import json
from flask import g,abort,request,redirect,render_template,url_for,send_file
from .db import database
from .domain import entries,entry,insert,update,integer_money,money,now,uid,prorate,visible,finance_view
from .source_data import source
from . import records,connect,allowances
from .catalog import FINANCE,MANAGEMENT

OPS={'owner','operations'}
PM=OPS|{'pm'}
FM={'finance'}
def need(test,reason='Review the submitted values.',code=400):
    if not test:abort(code,reason)
def permit(roles):
    if g.user['role'] not in roles:abort(403)
def field(key,default=''):
    return request.form.get(key,default).strip()[:4000]
def num(key,default='0'):
    return integer_money(field(key,default))
def today():
    return date.fromisoformat(now()[:10])
def stamp(note):
    return dict(at=now(),by=g.user['name'],action=note)
def policy(db,pid):
    return dict(dict(independent=250000,manager=1000000,variance=100000,percent=500,
                     review=250000,threshold=1000,terms=14,instructions='Contact Cedar Winds for payment instructions.',
                     limits={},routing={},terms_by_type={},alerts=[80,90,100],reminders=[-3,0,7,14,30]),
                **(source(db,'policy') or {})) | (source(db,'policy.'+pid) or {})
def ledger(db,pid):
    return dict(dict(transfers=[],log=[],items={},batches=[],credits=[],assign={},notices=[]),**(source(db,'control.'+pid) or {}))
def fresh(db,pid):
    return entries(db,pid,'invoice',space='all')
def sequence(db):
    year=today().year
    r=db.one("INSERT INTO settings(key,value) VALUES(?,'1') ON CONFLICT(key) DO UPDATE SET value=CAST(CAST(settings.value AS INTEGER)+1 AS TEXT) RETURNING value",('cw.invoice.'+str(year),))
    return f"CW-{year}-{int(r['value']):04d}"
def costs(db,pid,s,totals):
    result={k:b.copy() for k,b in totals(db,pid)}
    for b in result.values():
        b['budget']=b['original']+b['changes']
        b['free']=b['budget']-b['open']-b['actual']
    return result
def gate(r,budgets,p):
    d=r['data']
    b=budgets.get(d.get('category') or 'Unallocated',{})
    amount=d['amount']
    limit=p['limits'].get(r['author'],p['limits'].get(r.get('author_role'),p['independent']))
    level=2 if amount>p['manager'] else int(amount>limit)
    base=b.get('budget',0)
    over=max(0,amount-b.get('free',0))
    if base<=0:return 'Allocate budget',None
    if over:level=max(level,2 if over>p['variance'] or over*10000>base*p['percent'] else 1)
    sig=records.version([b,amount,d.get('category'),r['partner'],r['title'],r['body'],d.get('due'),level])
    return ['Ready','Project Manager','Operations Manager'][level],sig
def check_order(db,pid,row,totals):
    row['author_role']=(db.one('SELECT role FROM users WHERE id=?',(row['author'],)) or {}).get('role')
    level,sig=gate(row,costs(db,pid,ledger(db,pid),totals),policy(db,pid))
    if not sig or level!='Ready' and row['data'].get('authorization')!=sig:
        raise ValueError('Purchasing review required · '+level+'. Open Financial controls.')
def invoice_pdf(project,r):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import simpleSplit
    buf=BytesIO()
    c=Canvas(buf,pagesize=(612,792))
    d=r['data']
    y=0
    def line(text,bold=False):
        nonlocal y
        for part in simpleSplit(str(text),'Helvetica',11,485):
            if y<60:
                if y:c.showPage()
                c.setFillColorRGB(.09,.24,.20);c.rect(0,710,612,82,fill=1,stroke=0)
                c.setFillColorRGB(1,1,1);c.setFont('Helvetica-Bold',18);c.drawString(48,746,'CEDAR WINDS   /   DESIGN-BUILD')
                c.setFillColorRGB(.09,.19,.16);y=678
            c.setFont('Helvetica-Bold' if bold else 'Helvetica',11);c.drawString(48,y,part);y-=19
    line(('RECONCILIATION   ' if r['kind']=='change' else 'INVOICE   ')+d.get('reference','DRAFT'),True)
    line(project['name']+'   '+project['address']);line(r['title'],True)
    line('Issued '+d.get('published','Pending')[:10]+'    Due '+d.get('due','On publication + terms'))
    from .supply import invoice_summary
    for x in invoice_summary(d):
        line(x['title'],True)
        line(f"Subtotal {money(x['amount'])}    Tax {money(x['tax'])}    Total {money(x['total'])}")
        for a in x.get('parts',[]):line(a)
    line('TOTAL CAD   '+money(d['total']),True)
    for t in (d.get('note',''),d.get('instructions','')):
        for part in t.splitlines():line(part)
    c.save();buf.seek(0)
    return send_file(buf,mimetype='application/pdf',download_name=d.get('reference','draft')+'.pdf')
def paid_actions(db,pid,r,s):
    d=r['data']
    paid=num('payments');credit=num('qb_credit')
    need(min(paid,credit)>=0 and paid+credit+d.get('tm_credit',0)<=max(0,d['posted_total']))
    delta=paid-d.get('payments',0)
    reversal=delta<0 or credit<d.get('qb_credit',0)
    if reversal:need(field('reason'),'Explain the reversal.')
    d.setdefault('history',[]).append(dict(**stamp('Payment reversal' if reversal else 'QuickBooks allocation'),payments=paid,credit=credit,reason=field('reason')))
    d.update(payments=paid,qb_credit=credit)
    if d.get("preliminary"):
        if paid+credit>=d["posted_total"]:d.setdefault("design_received",now())
        else:d.pop("design_received",None)
    if delta or reversal:
        d['receipt']=f"{d['reference']} · Payment change {money(delta)} · Paid to date {money(paid)}"
        s['notices'].insert(0,stamp(('Operations + PM · Review existing commitments after reversal ' if reversal else 'PM · Payment recorded ')+d['reference']))
    update(db,r)
    connect.handoff(db,pid,r,'Reconciled')
def publish(db,pid,r):
    d=r['data']
    need(r['status']=='Verified','Verify the accounting transfer first.',409)
    due=str(today()+timedelta(days=d['terms']))
    need(field('due')==due,'Confirm the same due date in QuickBooks.')
    d.update(due=due,published=now(),posted_total=d['total'],payments=0,qb_credit=0,published_by=g.user['name'])
    update(db,r,status='Reconciled',audience='client')
    if d.get('space','build')=='build':
        allowances.sync_invoice(db,pid,r)
        if d.get('kind')=='Draw' and d.get('period')=='7':
            used={k for inv in fresh(db,pid) if inv['status']!='Voided' for k in inv['data'].get('adjustments',[])}
            for adj in entries(db,pid,'change'):
                a=adj['data']
                if a.get('tm') and a['total']<0 and not a.get('settled_credit') and adj['id'] not in used:
                    allowances.final_credit(db,pid,adj['id'],-a['total'])
def bill_action(db,pid,r,s,p,action):
    permit(FM)
    d=r['data']; status=r['status']
    need(r['kind']=='invoice' and status!='Voided',code=409)
    if action=='defer':
        need(status=='Draft' and d['kind']=='Monthly' and len(d['lines'])>1)
        line=next((x for x in d['lines'] if x.get('adjustment')==field('adjustment') and x.get('adjustment')),None)
        need(line)
        d['lines'].remove(line);d['adjustments'].remove(line['adjustment']);d['total']-=line['total']
        update(db,r)
    elif action in ('save','approve'):
        need(status=='Draft',code=409)
        terms=int(field('terms',str(p['terms_by_type'].get(d['kind'],p['terms']))))
        need(0<=terms<=365)
        for i,x in enumerate(d['lines']):
            if 'line'+str(i) in request.form:
                x['title']=field('line'+str(i));need(x['title'])
        d.update(terms=terms,instructions=field('instructions',p['instructions']),note=field('note'),draft_ref=r['id'][:8])
        need(sum(x['total'] for x in d['lines'])==d['total'])
        if action=='approve':
            need(d['total']>=0)
            d.update(reference=sequence(db),approved=now(),approved_by=g.user['name'])
        update(db,r,title=field('title',r['title']),status='Approved' if action=='approve' else 'Draft',audience='management')
    elif action=='verify':
        need(status=='Approved',code=409)
        if field('reference')!=d['reference'] or num('total')!=d['total']:
            d['conflict']='Mismatch · Review QuickBooks before publication'
            update(db,r);return
        d.update(verified=now(),conflict='',verification=field('method','Manual'))
        update(db,r,status='Verified')
    elif action=='publish':publish(db,pid,r)
    elif action=='void':
        need(status in ('Approved','Verified') and field('reason'),code=409)
        d['void_reason']=field('reason');update(db,r,status='Voided')
    elif action=='payment':
        need(status=='Reconciled',code=409);paid_actions(db,pid,r,s)
    elif action=='message':
        need(status=='Reconciled' and field('text'))
        d.setdefault('published_messages',[]).append(dict(at=now(),text=field('text')))
        if field('step'):d['last_notice']=int(field('step'))
        d['receipt']='';update(db,r)
    elif action=='mute':
        d['mute']=not d.get('mute');update(db,r)
    elif action=='combine':
        other=entry(db,field('other'),pid)
        a=other['data']
        need(status==other['status']=='Draft' and other['kind']=='invoice' and d['kind']=='Draw' and a['kind']=='Monthly',code=409)
        d['lines']+=a['lines'];d['total']+=a['total'];d['adjustments']+=a['adjustments']
        d.setdefault('combined',[]).append(other['id'])
        a['combined_into']=r['id'];update(db,other,status='Voided');update(db,r)
    else:abort(400)

def projection(a):
    price=sum(x['retail'] for x in a['rows'])
    if a.get('method')=='Margin':
        sell=int((Decimal(price)*10000/(10000-a['markup'])).quantize(Decimal(1),rounding=ROUND_HALF_UP))
    else:sell=price+prorate(price,a['markup'])
    return sell,sell-a['base']
def pricing():
    method=field('method','Markup')
    need(method in ('Margin','Markup') and 0<=num('markup')<=(9999 if method=='Margin' else 100000) and 0<=num('tax')<=10000)
    return method

def risk(a,p):
    v=projection(a)[1]
    return v>p['review'] or v*10000>a['base']*p['threshold']
def allowance(db,pid,s,p,action):
    if action=='open':
        permit(PM)
        need(num('base')>0 and field('title') and field('code'))
        s['items'][uid()]=dict(title=field('title'),code=field('code'),base=num('base'),method=pricing(),markup=num('markup'),
            tax=num('tax'),rows=[],versions=[],recognized=0,stage='Working',forecast=0,committed=0,notes='')
        return
    a=s['items'][field('key')]
    if action in ('cost','review','revise','remove'):
        permit(PM)
        if action=='revise':
            a['stage']='Working';return
        need(a['stage']=='Working',code=409)
        if action=='remove':
            i=int(field('index'));need(0<=i<len(a['rows']) and not a['rows'][i].get('locked'))
            x=a['rows'][i]
            need(x['net']<0 or not any(y['ref']==x['ref'] and y['type']=='Return' for y in a['rows']),'Remove linked returns first.')
            a['rows'].pop(i);return
        if action=='cost':
            ref=field('ref');kind=field('type');net=num('net')
            need(ref and net>0 and field('title'))
            if kind in ('Return','Rebate'):
                matches=[x for x in a['rows'] if x['ref']==ref and x['net']>0]
                if kind=='Return' and len(matches)!=1:
                    s['notices'].insert(0,stamp('Finance · Unmatched return '+ref+' · '+money(net)));return
                net=-net;rate=0;source_name='Internal credit'
                if kind=='Return':
                    original=matches[0]
                    need(sum(x['net'] for x in a['rows'] if x['ref']==ref and x['type']!='Rebate')+net>=0)
                    if not original.get('locked'):
                        rate=round(original['retail']*net/original['net']);source_name='Matched return'
                qty=1
            else:
                need(not any(x['ref']==ref and x['net']>0 for x in a['rows']))
                qty=Decimal(field('qty','1'));need(0<qty<=1000000)
                rate=num('retail');source_name='Supplier'
                if not rate and num('material'):
                    rate=num('material');source_name='Material Items'
                if rate:rate=int((qty*rate).quantize(Decimal(1),rounding=ROUND_HALF_UP))
                elif field('discount'):
                    discount=num('discount');need(0<=discount<10000)
                    rate=round(net*10000/(10000-discount));source_name='Discount '+field('discount')+'%'
                else:source_name='Unverified'
                need(rate>=0)
            a['rows'].append(dict(title=field('title'),net=net,retail=rate,source=source_name,qty=str(qty),ref=ref,type=kind,at=now()))
            return
        need(a['rows'] and field('title') and not any(x['source']=='Unverified' for x in a['rows']),'Resolve missing retail prices first.')
        a.update(title=field('title'),method=pricing(),markup=num('markup'),tax=num('tax'),notes=field('notes'),forecast=num('forecast'),
                 committed=num('committed'),final=bool(field('final')),early=False)
        need(0<=a['markup']<=100000 and 0<=a['tax']<=10000)
        for i,x in enumerate(a['rows']):
            if 'desc'+str(i) in request.form:
                x['title']=field('desc'+str(i));need(x['title'])
                if x['net']>0:
                    x['retail']=num('price'+str(i));need(x['retail']>=0)
        need(projection(a)[0]>=0)
        a.pop('exception',None)
        a['stage']='Operations' if risk(a,p) or field('early') else 'Finance'
        a['early']=bool(field('early'))
    elif action=='exception':
        permit(OPS);need(a['stage']=='Operations' and field('reason'))
        a['exception']=stamp(field('reason'));a['stage']='Finance'
    elif action=='release':
        permit(FM);need(a['stage']=='Finance',code=409)
        if risk(a,p):need(a.get('exception'),'Operations approval required.',409)
        sell,variance=projection(a)
        recognized=variance if a['final'] or a['early'] else max(a['recognized'],variance)
        diff=recognized-a['recognized']
        total=recognized+prorate(recognized,a['tax'])
        change=total-a.get('gross',0)
        parts=[x['title']+' · '+x['qty']+' × '+money(round(x['retail']/Decimal(x['qty'])))+' · '+money(x['retail']) for x in a['rows'] if x['retail']]
        parts+=['Original '+money(a['base']),a.get('method','Markup')+' '+str(a['markup']/100)+'%','Revised '+money(sell),a['notes']]
        version=len(a['versions'])+1
        if change:
            adjustment=insert(db,pid,'change',a['title']+' · Revision '+str(version),g.user['id'],status='Accepted',audience='client',body='\n'.join(parts),
                   data=dict(space='build',source='Selections',category=a['code'],accepted_at=now(),accepted_name='Finance review',
                   estimate_amount=diff,total=change,internal_delta=0,tax=a['tax'],lines=[],allowance_parts=parts))
        a['versions'].append(dict(adjustment=adjustment if change else '',at=now(),title=a['title'],parts=parts,change=change,rows=[dict(x) for x in a['rows']]))
        a.update(recognized=recognized,gross=total,stage='Published')
        for x in a['rows']:x['locked']=True
    else:abort(400)

def candidates(db,pid,project,rows):
    items={}
    for r in rows+entries(db,pid,'po',space='all')+entries(db,pid,'bill',space='all')+entries(db,pid,'time',space='all'):
        kind=r['kind'];d=r['data']
        if r['status'] not in {'invoice':['Approved'],'po':['Issued','Acknowledged','Delivered'],'bill':['Posted'],'time':['Approved']}[kind]:continue
        value=d.get('total',d.get('amount',d.get('hours',0)))
        items[r['id']]=[kind,r['id'],d.get('reference',''),r['title'],d.get('category',''),format(value/100,'.2f'),'Hours' if kind=='time' else 'CAD',d.get('person',''),d.get('day','')]
    items[pid]=['job',pid,'',project['name'],'','','','','']
    for u in db.all("SELECT u.id,u.name,u.role,u.email FROM users u JOIN members m ON u.id=m.uid WHERE m.project=? AND u.role IN ('trade','vendor','client') AND u.disabled=0",(pid,)):
        items[u['id']]=['customer' if u['role']=='client' else 'vendor',u['id'],'',u['name'],'','','',u['email'],'']
    return items

def install(app,access,totals):
    @app.get('/p/<pid>/billing/<rid>.pdf')
    def invoice_document(pid,rid):
        with database() as db:
            project=access(db,pid);r=entry(db,rid,pid)
            if not visible(r,g.user):abort(404)
            if r['kind']=='change' and r['data'].get('allowance_parts'):
                d=r['data']
                d.update(reference=r['id'][:8],published=d['accepted_at'],due='See invoice',lines=[dict(title=r['title'],amount=d['estimate_amount'],total=d['total'],tax=d['total']-d['estimate_amount'],parts=d['allowance_parts'])])
            elif r['kind']!='invoice':abort(404)
            return invoice_pdf(project,r)

    @app.route('/p/<pid>/controls',methods=['GET','POST'])
    def controls(pid):
        permit(FINANCE)
        g.space='build'
        writing=request.method=='POST'
        with database(write=writing) as db:
            project=access(db,pid)
            if writing:db.lock(pid)
            s=ledger(db,pid);p=policy(db,pid)
            budgets=costs(db,pid,s,totals)
            rows=fresh(db,pid)
            orders=entries(db,pid,'po',space='build')
            staff=db.all("SELECT u.name,u.id,u.role FROM members m JOIN users u ON u.id=m.uid WHERE m.project=? AND u.disabled=0 AND u.role IN ('pm','shop','interior','operations','owner','architecture','admin')",(pid,))
            selections=[r for r in entries(db,pid,'spec') if r['data'].get('type')=='Selection' and r['status'] in ('Released','Selected')]
            for sel in selections:
                code=sel['data'].get('category','')
                target=p['routing'].get(code,'interior' if any(t in code.lower() for t in ['tile','cabinet','fixture','floor','lighting']) else 'shop' if 'timber' in code.lower() else 'pm')
                sel['responsible']=s['assign'].get(sel['id'],next((u['id'] for u in staff if u['role']==target),''))
                sel['ready']=connect.order_ready(db,pid,sel)
            batchable=candidates(db,pid,project,rows) if g.user['role']=='finance' else {}
            for order in orders:order['author_role']=next((m['role'] for m in staff if m['id']==order['author']),None)
            version=records.version([s,p,rows,orders,budgets,batchable])
            if writing:
                need(field('version')==version,'Records changed. Reload this page.',409)
                act=field('action')
                try:
                    if act=='policy':
                        permit(OPS)
                        for k in ['independent','manager','variance','percent','review','threshold']:
                            p[k]=num(k);need(p[k]>=0)
                        p.update(terms=int(field('terms')),instructions=field('instructions'))
                        need(0<=p['terms']<=365 and p['manager']>=p['independent'])
                        for k in ('limits','routing','terms_by_type','alerts','reminders'):
                            v=json.loads(field(k))
                            need(type(v)==type(p[k]))
                            if isinstance(v,list):need(v and all(type(i)==int and -365<=i<=365 for i in v))
                            elif k!='routing':need(all(type(i)==int and 0<=i<=(365 if k=='terms_by_type' else 100000000) for i in v.values()))
                            else:need(all(isinstance(i,str) for i in v.values()))
                            p[k]=v
                        records.save(db,'policy.'+pid if field('scope')=='project' else 'policy',p)
                    elif act=='assign':
                        permit(PM)
                        need(field('rid') in {r['id'] for r in selections} and field('staff') in {u['id'] for u in staff})
                        s['assign'][field('rid')]=field('staff')
                        tasks=source(db,'work.'+pid)
                        for t in tasks:
                            if t.get('origin','').startswith(field('rid')) and t['kind']=='Material request':t['assignee']=field('staff')
                        records.save(db,'work.'+pid,tasks)
                    elif act=='transfer':
                        permit(OPS)
                        src=field('from');dest=field('to');amount=num('amount')
                        need(amount>0 and dest and dest!=src and field('reason') and num('remaining')>=0)
                        if src:need(budgets[src]['free']>=amount+num('remaining'),'Insufficient uncommitted funds after remaining work.')
                        s['transfers'].append({'from':src,'to':dest,'amount':amount,'remaining':num('remaining'),**stamp(field('reason'))})
                        s['notices'].insert(0,stamp('Finance · Budget adjustment '+dest+' '+money(amount)))
                    elif act=='authorize':
                        order=entry(db,field('rid'),pid)
                        need(order['kind']=='po' and order['status']=='Draft')
                        order['author_role']=next((m['role'] for m in staff if m['id']==order['author']),None)
                        label,sig=gate(order,budgets,p);need(sig)
                        permit(OPS if label=='Operations Manager' else PM)
                        order['data'].update(authorization=sig,authorized=stamp(label));update(db,order)
                    elif act in ('open','cost','review','exception','release','revise','remove'):
                        allowance(db,pid,s,p,act)
                    elif act=='batch':
                        permit(FM)
                        chosen=request.form.getlist('batch')
                        need(chosen)
                        batch=[batchable[k] for k in set(chosen)]
                        need(len(batch)==len(chosen))
                        prior={records.version(x) for b in s['batches'] for x in b['rows']}
                        need(not any(records.version(x) in prior for x in batch),'Already exported. Download the original batch again.',409)
                        s['batches'].insert(0,dict(**stamp('Approved export'),rows=batch))
                    elif act=='credit':
                        permit(FM);need(field('reason') and num('amount')>0)
                        amount=num('amount')*(1 if field('type')=='Received' else -1)
                        need(sum(x['amount'] for x in s['credits'])+amount>=0)
                        s['credits'].append(dict(**stamp(field('type')+' · '+field('reason')),amount=amount))
                    else:bill_action(db,pid,entry(db,field('rid'),pid),s,p,act)
                except (ValueError,KeyError,InvalidOperation,IndexError):abort(400,'Check amounts and required fields.')
                s['log'].insert(0,stamp(act+' '+field('rid')+' '+field('reason')))
                records.save(db,'control.'+pid,s)
                return redirect(url_for('controls',pid=pid,tab=request.args.get('tab','billing')))
            if 'batch' in request.args:
                permit(FM)
                need(request.args['batch'].isdigit() and int(request.args['batch'])<len(s['batches']))
                return connect.download('approved-records',[['Type','Portal ID','Reference','Title','Cost code','Value','Unit','Contact','Date']]+s['batches'][int(request.args['batch'])]['rows'])
            for r in rows:
                d=r['data'];d.setdefault('terms',p['terms_by_type'].get(d.get('kind'),p['terms']))
                d['expected']=str(today()+timedelta(days=min(d['terms'],365)))
                if d.get('due') and r['status']=='Reconciled':
                    balance=d['posted_total']-d.get('payments',0)-d.get('qb_credit',0)-d.get('tm_credit',0)
                    age=(today()-date.fromisoformat(d['due'])).days
                    if balance>0 and not d.get('mute') and age>=min(p['reminders']):
                        milestone=max(x for x in p['reminders'] if age>=x)
                        if milestone>d.get('last_notice',-366) and age<max(p['reminders']):
                            d['step']=milestone
                            d['reminder']=f"Invoice {d['reference']} · {money(balance)} outstanding · due {d['due']}"
                        d['escalate']=age>=max(p['reminders'])
            for a in s['items'].values():
                sell,diff=projection(a);a['variance']=diff
                a['exposure']=max(sell+a['committed'],a['forecast'])*100//a['base']
                a['alert']=max([x for x in p['alerts'] if a['exposure']>=x] or [0])
            return render_template('controls.html',project=project,s=s,p=p,rows=rows,batchable=batchable,orders=[(r,*gate(r,budgets,p)) for r in orders if r['status']=='Draft'],
                budgets=budgets,staff=staff,selections=selections,ver=version,tab=request.args.get('tab','billing'),fm=g.user['role']=='finance',ops=g.user['role'] in OPS)
