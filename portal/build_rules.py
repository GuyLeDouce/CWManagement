"""Company defaults and project-specific construction records."""
from datetime import date, timedelta
from flask import abort, g, request
from .domain import now, insert, update
from .source_data import source
from .records import save, version

ROLES={'pm':'Project Manager','operations':'Operations Manager','finance':'Financial Manager'}
EVENTS={'publish':'Schedule publication','change':'Date changes','week':'Seven-day reminder'}
CATEGORIES=[
 ('Clearing and grubbing','Site preparation','Clear vegetation and stumps within the work limits.','Work outside marked limits.',2,[]),
 ('Driveway and access','Site preparation','Prepare construction access and driveway base.','Final paving.',2,[0]),
 ('Foundation excavation','Foundation','Excavate trenches and pads including final preparation.','Blasting and imported fill.',3,[1]),
 ('Blasting','Foundation','Break rock within agreed excavation limits.','Rock hauling.',2,[2]),
 ('Rock removal and disposal','Foundation','Load and haul excavated rock.','Blasting.',2,[3]),
 ('Imported fill and aggregates','Foundation','Supply and deliver approved fill and aggregates.','Final landscaping.',1,[4]),
 ('Backfilling','After foundation','Place and compact approved backfill.','Imported materials.',2,[7]),
 ('Drainage','Before backfill','Install specified foundation drainage.','Off-site drainage work.',2,[5]),
 ('Final grading','Site finishing','Finish grades to project elevations.','Sod and planting.',2,[6])]
TYPE='Uncontrollable Allowance'
def defaults():
    return dict(reconcile=list(ROLES),approve=['operations','pm'],events=list(EVENTS),confirm='Optional',
        days=list('01234'),closed=[],trades={},general='',templates=[
        dict(name=n,stage=s,include=i,exclude=e,duration=d,prior=p,show=False) for n,s,i,e,d,p in CATEGORIES])

def config(db):
    return source(db,'build-master') or defaults()

def permitted(cfg,key):
    return g.user['role']=='owner' or g.user['role'] in cfg[key]

def check(ok,message='Review the submitted values.'):
    if not ok:abort(400,message)

def stamp(value):
    if request.method=='POST' and request.form.get('version')!=version(value):
        abort(409,'Records changed. Refresh before continuing.')
    return version(value)

def dates(text):
    days=text.replace(',',' ').split()
    return [date.fromisoformat(d).isoformat() for d in days]

def calendar_fields(f,prefix=''):
    days=f.getlist(prefix+'days')
    check(days and set(days)<=set('0123456'),'Select at least one working day.')
    return dict(days=days,closed=dates(f.get(prefix+'closed','')))

def preferences(f):
    confirm=f.get('confirm','Optional')
    check(confirm in ('Optional','Required','Off'))
    return dict(events=[k for k in EVENTS if k in f.getlist('events')],confirm=confirm)

def master(db,cfg):
    f=request.form
    if f['action']=='partner':
        key=f['trade']
        check(db.one("SELECT id FROM users WHERE id=? AND role IN ('trade','vendor')",(key,)))
        if 'reset' in f: cfg['trades'].pop(key,None)
        else: cfg['trades'][key]=dict(preferences(f),calendar=calendar_fields(f) if 'override' in f else None)
    else:
        cfg.update(calendar_fields(f),**preferences(f),general=f['general'])
        for k in ('reconcile','approve'):
            cfg[k]=[role for role in ROLES if role in f.getlist(k)]
        for i,t in enumerate(cfg['templates']):
            k=str(i)
            d=int(f['duration'+k])
            check(1<=d<=365)
            t.update(include=f['include'+k],exclude=f['exclude'+k],duration=d,show='show'+k in f,
                     prior=[int(j) for j in f.getlist('prior'+k)])
        validate(cfg['templates'])
    save(db,'build-master',cfg)

def validate(rows):
    pending=set(range(len(rows)))
    while pending:
        done={i for i in pending if not set(rows[i]['prior']) & pending}
        check(done and all(set(rows[i]['prior'])<=set(range(len(rows))) for i in done),'Check the task dependencies for a loop.')
        pending-=done

def calendar_for(cfg,settings,partner=None):
    return cfg['trades'].get(partner,{}).get('calendar') or settings.get('calendar') or cfg

def working(day,cal):
    return str(day.weekday()) in cal['days'] and str(day) not in cal['closed']

def shift(day,count,cal):
    check(0<=count<=4000)
    while not working(day,cal):day+=timedelta(days=1)
    while count:
        day+=timedelta(days=1)
        if working(day,cal):count-=1
    return day

def variance(a,b,cal):
    if not a or not b:return None
    x,y=sorted((date.fromisoformat(a),date.fromisoformat(b)))
    check((y-x).days<40000)
    return (1 if b>=a else -1)*sum(working(x+timedelta(days=i+1),cal) for i in range((y-x).days))

def settings(db,pid):
    return source(db,'coord.'+pid) or dict(baseline=False,client_notes=False,notices=[],responses=[],delays=[])

def notify(db,pid,row,event):
    if g.space!='build':return
    s=settings(db,pid)
    s['notices'].append(dict(task=row['id'],event=event,at=now(),title=row['title'],start=row['data'].get('start'),finish=row['data'].get('finish'),sent=[]))
    save(db,'coord.'+pid,s)
