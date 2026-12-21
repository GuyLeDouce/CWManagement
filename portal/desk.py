"""Personal workspaces. Every derived view starts with the user's visible project records."""
from datetime import date, timedelta
from flask import g, url_for
from .catalog import MANAGEMENT, FINANCE, tabs, LABELS
from .domain import now, visible, entry, entries, finance_view, money
from .source_data import source

PROFILES={
'owner':('Company briefing','Portfolio, cash flow and exceptions','schedule budget invoice log change todo','report lead settings'),
'operations':('Morning briefing','Schedule, labour and financial exceptions','schedule log todo po invoice change','report lead people'),
'pm':('Site coordination','Two-week lookahead and procurement','schedule po log plan spec warranty',''),
'architecture':('Design studio','Drawings, client reviews and sign-off','plan proposal spec schedule todo file',''),
'interior':('Finish studio','Selections, samples and order readiness','spec change photo plan po message',''),
'finance':('Financial inbox','Drafts, outstanding balances and commitments','invoice bill po budget finance change','report'),
'admin':('Client coordination','Consultations, proposals and outstanding documents','proposal todo schedule message file warranty','lead people template'),
'field':('On site','Daily assignments, drawings and observations','schedule plan log photo todo spec',''),
'shop':('Shop floor','Production, stock and deliveries','inventory todo schedule file plan log',''),
'trade':('My jobs','Assigned work, revisions and bids','schedule plan spec bid po message',''),
'vendor':('Supply desk','Pricing, purchases and fulfilment','bid po schedule file message',''),
'client':('My Cedar Winds','Your home, your decisions and your team','spec photo schedule invoice file warranty','')
}
# The first tuple controls creation. The second controls who can be assigned.
KINDS={
'Design handoff':('architecture pm','pm architecture'),
'Drawing review':('architecture interior pm','architecture interior pm client'),
'Design revision':('client architecture pm','architecture pm'),
'Sample request':('client interior pm','interior pm'),
'Inspection':('pm field','field pm trade'),
'Deficiency':('client field pm trade','field pm trade'),
'Material request':('field shop pm','shop pm'),
'Tool request':('field shop pm','shop pm'),
'Timber preparation':('shop pm','shop field pm'),
'Tool maintenance':('shop field','shop pm'),
'Delivery':('shop trade vendor pm','vendor shop trade pm'),
'Backorder':('vendor shop trade pm','pm shop'),
'Product substitution':('vendor interior pm','pm interior'),
'Quote follow-up':('vendor trade pm finance','vendor trade pm finance'),
'Invoice review':('trade vendor finance pm','finance pm'),
'Insurance or WSIB':('admin trade pm','admin trade pm'),
'Safety observation':('field shop trade pm','pm'),
'Time off':('field shop architecture interior admin finance pm','operations'),
'Consultation':('admin architecture','admin architecture client'),
'Document request':('admin pm client architecture','admin client architecture'),
'Payment review':('finance pm','finance pm'),
'Permit review':('architecture admin pm','architecture pm admin'),
'Home manual':('pm architecture interior admin','client'),
'Maintenance reminder':('pm admin client','client pm'),
'Warranty follow-up':('client pm admin','pm admin client')}
STATES=('Open','Confirmed','In progress','Blocked','Ready for review','Complete')
CHECKS={
'Timber preparation':['Sizes and quantities','Cut lengths','Surface preparation','Finish','Quality check','Ready for delivery'],
'Design handoff':['Client sign-off','Drawings','Engineering','Permit documents','Scope reviewed','Budget reviewed'],
'Inspection':['Appointment','Site ready','Result recorded'],
'Delivery':['Order acknowledged','Delivery scheduled','Received','Packing slip checked'],
'Deficiency':['Inspected','Corrected','Verified'],
'Home manual':['Product information','Care instructions','Warranty information']}

def types_for(role):
    return [k for k,(create,_) in KINDS.items() if role in ('owner','operations') or role in create.split()]

def may_see(item,user):
    return user['id'] in (item['author'],item['assignee']) or user['role'] in ('owner','operations') or (
        user['role']=='pm' and item['kind'] not in ('Time off','Payment review','Invoice review'))

def visible_items(db,pid):
    return [t for t in source(db,'work.'+pid) if may_see(t,g.user)]

def due(r):
    d=r['data']
    return d.get('due') or d.get('start') or d.get('finish') or ''

def project_data(db,p,rows):
    role=g.user['role']
    pid=p['id']
    title,sub,kinds,_=PROFILES[role]
    bykind={k:[] for k in tabs(role)}
    for r in rows:
        if r['kind'] in bykind and r['status'] not in ('Superseded','Voided','Replaced'):
            bykind[r['kind']].append(r)
    links=[(LABELS[k],url_for('module',pid=pid,kind=k),len(bykind[k])) for k in kinds.split() if k in bykind]
    today=now()[:10]
    tasks=[r for r in bykind.get('schedule',[]) if r['data'].get('milestone') in (None,'') and r['status'] in ('Published','Complete')]
    live=[r for r in tasks if r['status']!='Complete']
    end=str(date.fromisoformat(today)+timedelta(days=14))
    next_up=sorted([r for r in live if due(r) and due(r)<=end and (r['data'].get('finish') or due(r))>=today],key=due)
    choices=[r for r in bykind.get('spec',[]) if r['data'].get('type')=='Selection']
    flag=[r for r in bykind.get('log',[]) if r['data'].get('flag')]
    items=visible_items(db,pid)
    pending=[t for t in items if t['state']!='Complete']
    focus=[r for k in kinds.split() for r in bykind.get(k,[]) if r['status'] not in ('Released','Complete','Signed','Acknowledged','Reconciled','Declined') and
           not (k=='schedule' and r not in live) and (k!='spec' or r in choices)]
    focus.sort(key=lambda r:(r['partner']!=g.user['id'],r['status']=='Draft',due(r) or '9999'))
    counts=[('Next 14 days',len(next_up)),('Flagged logs',len(flag)),('Open requests',len(pending))]
    if role=='finance':
        inv=bykind['invoice']
        counts=[('Draft invoices',sum(r['status']=='Draft' for r in inv)),('Reconciled',sum(r['status']=='Reconciled' for r in inv)),('Bills',len(bykind['bill']))]
    elif role in ('interior','client'):
        counts=[('Selections',len(choices)),('Chosen',sum('choice' in r['data'] for r in choices)),('Released',sum(r['status']=='Released' for r in choices))]
    elif role in ('trade','vendor'):
        counts=[('Bid packages',len(bykind['bid'])),('Orders',len(bykind['po'])),('Requests',len(pending))]
    elif role in ('architecture','admin'):
        counts=[('Drawings',len(bykind['plan'])),('Proposals',len(bykind['proposal'])),('Open requests',len(pending))]
    elif role=='shop':
        counts=[('Stock records',len(bykind['inventory'])),('Out of stock',sum(not r['data'].get('quantity') for r in bykind['inventory'])),('Open requests',len(pending))]
    return dict(title=title,sub=sub,counts=counts,links=links,focus=focus[:6],pending=pending,items=items,
                upcoming=next_up,choices=choices,tasks=tasks,bykind=bykind,flags=flag)

def briefing(db,projects):
    role=g.user['role']
    title,subtitle,kinds,tools=PROFILES[role]
    metrics=[]
    today=now()[:10]
    for p in projects:
        rows=[r for r in entries(db,p['id'],space='all') if r['kind'] in kinds.split() and visible(r,g.user)]
        active=[r for r in rows if r['status'] in ('Open','Issued','Published','Requested','Submitted')
                and (r['kind']!='schedule' or r['data'].get('milestone') in (None,''))]
        late=[r for r in active if (r['data'].get('finish') or r['data'].get('due') or '9999')<today]
        cash=finance_view(db,p['id'],'all')[1] if role in FINANCE else {}
        items=[i for i in visible_items(db,p['id']) if i['state']!='Complete']
        metrics.append(dict(project=p,late=len(late),items=items,cash=cash))
    return dict(title=title,subtitle=subtitle,tools=tools.split(),metrics=metrics,
        overdue=sum(m['late'] for m in metrics),requests=sum(len(m['items']) for m in metrics),
        due=sum(m['cash'].get('due',0) for m in metrics),remaining=sum(m['cash'].get('complete',0) for m in metrics))

def calendar(panel,project):
    from .records import version
    from flask import Response
    def clean(value):
        return str(value).replace('\\','\\\\').replace('\n','\\n').replace('\r','').replace(',','\\,').replace(';','\\;')
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Cedar Winds//Schedule//EN']
    from datetime import datetime,timezone
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for row in panel['tasks']:
        if not row['data'].get('start'):continue
        start=date.fromisoformat(row['data']['start'])
        end=date.fromisoformat(row['data'].get('finish') or str(start))+timedelta(days=1)
        lines.extend(['BEGIN:VEVENT','UID:'+row['id']+'@thebetterwaytobuild.com','DTSTAMP:'+stamp,'X-CW-VERSION:'+version(row['data']),
                      'DTSTART;VALUE=DATE:'+start.strftime('%Y%m%d'),'DTEND;VALUE=DATE:'+end.strftime('%Y%m%d'),
                      'SUMMARY:'+clean(project['name']+' · '+row['title']),'END:VEVENT'])
    lines.append('END:VCALENDAR')
    return Response('\r\n'.join(lines)+'\r\n',mimetype='text/calendar',headers={'Content-Disposition':'attachment; filename=cedar-winds.ics'})
