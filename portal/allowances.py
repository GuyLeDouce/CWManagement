from decimal import Decimal, ROUND_HALF_UP
from flask import abort, g, request
from .build_rules import TYPE, check, validate, permitted
from .domain import entries, entry, insert, update, now, integer_money, prorate, finance_view, money
from .estimating import calculate
from .records import save
from .source_data import source


def allocation(amount,tax,inclusive,weights,percent):
    check(amount>0 and 0<=tax<=10000 and weights and min(weights.values())>0)
    net=int((Decimal(amount)*10000/(10000+tax)).quantize(Decimal(1),rounding=ROUND_HALF_UP)) if inclusive else amount
    check(net>0 and sum(weights.values())==(10000 if percent else net),'Allocations must total 100% or the pre-tax subtotal.')
    if not percent:return net,weights
    amounts={k:v*net//10000 for k,v in weights.items()}
    for k in sorted(weights,key=lambda k:-(weights[k]*net%10000))[:net-sum(amounts.values())]:
        amounts[k]+=1
    return net,amounts


def load(db,pid,cfg):
    return source(db,'tm.'+pid) or dict(rows=cfg['templates'],general=cfg['general'],partner='',active={},bills=[],built=False)


def build(db,project,cfg,state,partners):
    from .app import project_defaults
    pid=project['id']
    f=request.form
    check(not any(r['status'] in ('Issued','Acknowledged') for r in entries(db,pid,'proposal')),'Scope is locked after issue.')
    extra=f['action']=='custom'
    partner=f.get('partner','')
    check(partner in partners or not partner)
    if extra:
        check(f['name'].strip() and partner,'Choose a subcontractor and enter a name.')
        rows=[dict(name=f['name'].strip(),include=f['include'],exclude=f.get('exclude',''),mode='Include',cost=integer_money(f['cost']))]
    else:
        check(not state['built'])
        state.update(partner=partner,general=f.get('general',''))
        rows=state['rows']
        for i,t in enumerate(rows):
            k=str(i)
            mode=f.get('mode'+k,'Exclude')
            check(mode in ('Include','Exclude','N/A'))
            t.update(mode=mode,cost=integer_money(f.get('cost'+k)),include=f.get('include'+k,t['include']),
                     exclude=f.get('exclude'+k,t['exclude']),duration=int(f.get('duration'+k,t['duration'])),
                     prior=[int(x) for x in f.getlist('prior'+k)],show='show'+k in f)
            check(1<=t['duration']<=365)
        validate(rows)
        if f['action']=='save':return
        check(any(t['mode']=='Include' for t in rows),'Include at least one excavation category before creating drafts.')
        state['built']=True
    defaults=project_defaults(db,pid)
    category=f.get('category','').strip() if extra else 'Excavation'
    check(category and (not extra or category.casefold()!='excavation'),'Use the excavation builder for excavation work.')
    tasks={}
    for i,t in enumerate(rows):
        if t['mode']!='Include':continue
        amount=t['cost']
        check(amount>0 and t['include'].strip(),'Enter positive net costs and scope for every included item.')
        title=t['name']
        line=dict(name=title,price=amount,total=amount,quantity='1',unit='LS',code='',cost_type='Subtrade',catalog_id='',formula='',note='')
        est=dict(category=category,lines=[line],pricing=defaults['pricing'],rate=defaults['rate'],tm=True)
        calculate(est)
        group=insert(db,pid,'estimate',title,g.user['id'],data=est)
        body=t['include']+('\nExcluded: '+t['exclude'] if t['exclude'] else '')
        spec=insert(db,pid,'spec',title,g.user['id'],body=body,audience='client',
            data=dict(tm=True,type=TYPE,treatment='Actual cost',category=category,linked_estimate=group,
                      allowance=est['sell'],lines=[line],options=[],work_status='Pending'))
        state['active'][spec]=dict(title=title,category=category,group=group,partner=partner,stage='Pending',actual=0,docs=[])
        if not extra:
            tasks[i]=insert(db,pid,'schedule',title,g.user['id'],partner=partner or None,
                audience='shared' if t['show'] else ('assigned' if partner else 'internal'),
                data=dict(stage=t['stage'],sequence=[1,2,3,4,5,6,9,8,22][i],workdays=t['duration'],tm_task=True,predecessors=[]))
            state['active'][spec]['task']=tasks[i]
    if not extra:
        def ancestors(i):
            if i in tasks:return [tasks[i]]
            return [x for j in rows[i]['prior'] for x in ancestors(j)]
        for i,task in tasks.items():
            row=entry(db,task,pid)
            row['data']['predecessors']=list(dict.fromkeys(x for j in rows[i]['prior'] for x in ancestors(j)))
            update(db,row)
        excluded=[t['name'] for t in rows if t['mode']=='Exclude']
        body='\n'.join(filter(None,[state['general'],'Excluded: '+', '.join(excluded) if excluded else '']))
        if body:insert(db,pid,'spec','Excavation exclusions',g.user['id'],audience='client',body=body,
            data=dict(type='Specification',category=category,options=[],lines=[],allowance=0))


def record_bill(db,pid,state,partners):
    from .app import store_asset
    f=request.form
    vendor=f['vendor']
    reference=f['reference'].strip()
    check(vendor in partners and reference and not any(b['vendor']==vendor and b['ref'].casefold()==reference.casefold() for b in state['bills']),'Choose an assigned contractor and unique invoice reference.')
    weights={k:integer_money(f.get('alloc'+k)) for k in state['active'] if f.get('alloc'+k)}
    rate=integer_money(f['tax'])
    amount=integer_money(f['amount'])
    net,parts=allocation(amount,rate,f.get('basis')=='gross',weights,f.get('method')=='percent')
    upload=request.files.get('document')
    doc=None
    if upload:
        doc=insert(db,pid,'file','Invoice '+reference,g.user['id'],status='Published',audience='management',data={'tm_doc':True})
        store_asset(db,doc,upload,'file')
    bill=dict(ref=reference,vendor=vendor,at=now(),parts=parts,net=net,tax=amount-net if f.get('basis')=='gross' else prorate(net,rate),doc=doc)
    for key,cost in parts.items():
        item=state['active'][key]
        check(item['partner']==vendor and item['stage'] in ('Pending','In Progress','Awaiting Final Costs') and cost>0,'Allocate only to open items for this contractor.')
        item['actual']+=cost
        if doc:item['docs'].append(doc)
        insert(db,pid,'bill',reference+' · '+item['title'],g.user['id'],status='Posted',partner=vendor,
               data=dict(category=item['category'],amount=cost,tm=True,reference=reference))
    state['bills'].append(bill)


def advance(db,pid,state,cfg):
    from .app import store_asset
    f=request.form
    key=f['item']
    item=state['active'].get(key)
    if not item:abort(404)
    spec=entry(db,key,pid)
    action=f['action']
    if action=='document':
        check(item['stage'] not in ('Reconciled','Invoiced'))
        doc=insert(db,pid,'file','Cost support · '+item['title'],g.user['id'],status='Published',audience='management',data={'tm_doc':True})
        store_asset(db,doc,request.files['document'],'file')
        item['docs'].append(doc)
        return
    if not permitted(cfg,'reconcile'):abort(403)
    if action=='refund':
        check(item.get('change'))
        adj=entry(db,item['change'],pid)
        check(adj['data'].get('refund_due') and not adj['data'].get('refund_reference') and f['reference'].strip())
        adj['data'].update(refund_reference=f['reference'].strip(),refund_at=now(),refund_by=g.user['name'])
        update(db,adj)
        item['stage']='Invoiced'
        spec['data']['work_status']='Invoiced'
        update(db,spec)
        return
    stages={'start':('Pending','In Progress'),'finish':('In Progress','Awaiting Final Costs'),
        'review':('Awaiting Final Costs','Internal Review'),'return':('Internal Review','Awaiting Final Costs'),
        'publish':('Internal Review','Reconciled')}
    check(action in stages and stages[action][0]==item['stage'])
    item.update(stage=stages[action][1],by=g.user['name'],at=now())
    if action=='publish':
        check(item['docs'] and f.get('verify'),'Confirm final costs and attach supporting documentation.')
        baseline=finance_view(db,pid)[0]
        check(baseline and key in baseline['data'].get('spec_ids',[]) and item['group'] in baseline['data'].get('estimate_ids',[]),'The acknowledged OFC must include this scope and estimate.')
        original=item['original']
        diff=item['actual']-original
        tax=baseline['data']['snapshot']['tax_rate']
        total=diff+prorate(diff,tax)
        shared=set(f.getlist('share'))
        check(shared<=set(item['docs']))
        for identifier in shared:
            doc=entry(db,identifier,pid)
            update(db,doc,audience='client')
        item.update(shared=list(shared),delta=diff)
        spec['data'].update(actual_cost=item['actual'],final_price=item['actual']+item['markup'],shared_docs=list(shared))
        if not diff:item['stage']='Invoiced'
        if diff:
            item['change']=insert(db,pid,'change',item['category']+' · '+item['title'],g.user['id'],status='Accepted',audience='client',
                data=dict(tm=True,source='Selections',category=item['category'],spec_id=key,accepted_at=now(),tax=tax,
                    estimate_amount=diff,internal_delta=diff,total=total,lines=[]))
            if total<0:
                final_credit(db,pid,item['change'],-total)
                credit=entry(db,item['change'],pid)['data']
                if credit.get('settled_credit') and not credit.get('refund_due'):item['stage']='Invoiced'
    spec['data']['work_status']='Awaiting Final Costs' if item['stage']=='Internal Review' else item['stage']
    update(db,spec,status='Published' if action=='publish' else None)


def final_credit(db,pid,change,credit):
    invoices=entries(db,pid,'invoice')
    if entry(db,change,pid)['data'].get('settled_credit'):return
    if not any(r['data'].get('kind')=='Draw' and r['data'].get('period')=='7' and r['status']=='Reconciled' for r in invoices):return
    remaining=credit
    splits=[]
    for row in sorted(invoices,key=lambda r:r['created']):
        if row['status']!='Reconciled':continue
        d=row['data']
        applied=min(remaining,max(0,d['posted_total']-d.get('payments',0)-d.get('qb_credit',0)-d.get('tm_credit',0)))
        if applied:
            d['tm_credit']=d.get('tm_credit',0)+applied
            d.setdefault('adjustments',[]).append(change)
            splits.append((row['title'],applied))
            remaining-=applied
            update(db,row)
    adj=entry(db,change,pid)
    adj['data'].update(refund_due=remaining,credits=splits,settled_credit=True)
    update(db,adj)


def operate(db,project,state,cfg,partners):
    pid=project['id']
    action=request.form['action']
    if action in ('build','custom','save'):build(db,project,cfg,state,partners)
    elif action=='bill':record_bill(db,pid,state,partners)
    elif action=='assign':
        partner=request.form['partner']
        check(partner in partners and not any(b for b in state['bills'] if any(state['active'][k].get('task') for k in b['parts'])))
        state['partner']=partner
        for item in state['active'].values():
            if item.get('task'):
                item['partner']=partner
                task=entry(db,item['task'],pid)
                update(db,task,partner=partner,audience='assigned' if task['audience']=='internal' else None)
    else:advance(db,pid,state,cfg)
    save(db,'tm.'+pid,state)


def freeze(db,pid,proposal):
    state=source(db,'tm.'+pid)
    if not state:return
    for key,item in state['active'].items():
        if (key in proposal.get('spec_ids',[])) != (item['group'] in proposal.get('estimate_ids',[])):
            raise ValueError('Include the allowance and its linked estimate together.')
        if key not in proposal.get('spec_ids',[]):continue
        estimate=entry(db,item['group'],pid)['data']
        spec=entry(db,key,pid)['data']
        if item['group'] not in proposal.get('estimate_ids',[]) or estimate['sell']!=spec['allowance']:
            raise ValueError('Include the matching excavation estimate and refresh its scope before issue.')
        item.update(frozen=True,original=estimate['cost'],markup=estimate['sell']-estimate['cost'])
    save(db,'tm.'+pid,state)


def sync_invoice(db,pid,row):
    state=source(db,'tm.'+pid)
    if not state:return
    for key,item in state['active'].items():
        if item.get('change') in row['data'].get('adjustments',[]):
            item['stage']='Invoiced'
            spec=entry(db,key,pid)
            spec['data']['work_status']='Invoiced'
            update(db,spec)
    save(db,'tm.'+pid,state)
