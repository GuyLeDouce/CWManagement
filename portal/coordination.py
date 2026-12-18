"""Schedule previews, recipient review, trade responses and Job Log impact."""
from datetime import date,timedelta
from flask import abort,g,request
from .domain import entry,insert,update,now,visible,uid
from .catalog import MANAGEMENT,PARTNERS,CREW
from .build_rules import calendar_for,check,shift,variance,permitted,calendar_fields,settings,config
from .records import save,version
from .source_data import source

def preferences(cfg,partner):
    return cfg['trades'].get(partner,cfg)

def preview(rows,cfg,s,starts,extensions):
    pending={r['id']:r for r in rows}
    dates={}
    changes=[]
    while pending:
        ready=[r for r in pending.values() if all(i in dates for i in r['data'].get('predecessors',[]))]
        check(ready,'Missing or circular predecessor.')
        for r in ready:
            k=r['id']
            d=r['data']
            del pending[k]
            old=d.get('start')
            end=d.get('finish') or old
            prior=[dates[i] for i in d.get('predecessors',[])]
            affected=any(v[1] for v in prior)
            if r['status']=='Complete' or (not affected and k not in starts and k not in extensions):
                dates[k]=(end,False)
                continue
            cal=calendar_for(cfg,s,r['partner'])
            cal=dict(cal,closed=cal['closed']+s.get('extra_dates',[]))
            choices=[x for x in [starts.get(k,old)] if x]
            choices.extend(str(date.fromisoformat(v[0])+timedelta(days=1)) for v in prior if v[0])
            check(choices,'Set task dates before approving a delay.')
            start=shift(date.fromisoformat(max(choices)),0,cal)
            duration=d.get('workdays') or max(1,1+(variance(old,end,cal) or 0))
            duration+=extensions.get(k,0)
            finish=str(shift(start,duration-1,cal))
            changed=(str(start),finish)!=(old,end)
            dates[k]=(finish,changed)
            if changed:
                changes.append(dict(id=k,title=r['title'],old=old,end=end,start=str(start),finish=finish,duration=duration))
    return changes


def audiences(row,members,cfg,s,event):
    for m in members:
        role=m['role']
        if role in PARTNERS:
            if m['id']!=row['partner'] or event not in preferences(cfg,m['id'])['events']:continue
        elif role=='client':
            if not (s['client_notes'] and event=='change' and row['data'].get('milestone')):continue
        elif role not in MANAGEMENT|CREW:continue
        if visible(row,m):yield m


def inbox(db,pid,rows,user,today):
    s=settings(db,pid)
    cfg=config(db)
    result=[]
    for r in rows:
        if r['kind']!='schedule' or r['data'].get('space','build')!='build' or not visible(r,user):continue
        k=r['id']
        for n in s['notices']:
            if n['task']==k and user['id'] in n['sent']:
                result.append((r,n['event']+' · '+(n.get('start') or 'Undated')))
        if r['partner']==user['id'] and r['status']=='Published':
            prefs=preferences(cfg,user['id'])
            if 'week' in prefs['events'] and str(today)<= (r['data'].get('start') or '') <=str(today+timedelta(days=7)):
                result.append((r,'Starting within seven days'))
            if prefs['confirm']!='Off' and not any(x['task']==k and x['by']==user['id'] and x['date']==r['data'].get('start') and x['reply']!='Comment' for x in s['responses']):
                result.append((r,'Confirmation '+prefs['confirm'].lower()))
    return result


def weather_log(db,project,s,tasks):
    from .app import store_asset
    pid=project['id']
    f=request.form
    day=date.fromisoformat(f['day']).isoformat()
    affected=[k for k,r in tasks.items() if r['status']=='Published' and visible(r,g.user)
              and (r['data'].get('start') or '9999')<=day<=(r['data'].get('finish') or r['data'].get('start') or '')]
    selected=affected if f.get('all') else f.getlist('affected')
    if f.get('all') and g.user['role'] in CREW:
        selected=[k for k,r in tasks.items() if r['status']=='Published' and (r['data'].get('start') or '9999')<=day<=(r['data'].get('finish') or r['data'].get('start') or '')]
        affected=selected
    previous=entry(db,f['log'],pid) if f.get('log') else None
    if previous and previous['data'].get('applied'):
        if not permitted(config(db),'approve'):abort(403)
        affected=list(set(affected)|set(previous['data']['affected']))
        if f.get('all') and not selected:selected=previous['data']['affected']
    check(selected and set(selected)<=set(affected),'Select published tasks active on the delay date.')
    fields={k:f.get(k,'').strip()[:3000] for k in ('day','location','weather','rain','wind','hours','staff','trades','notes')}
    for k in ('hours','staff','trades'):check(0<=float(fields[k])<=100000)
    check(float(fields['hours'])>0)
    identifier=f.get('log')
    data=dict(fields,affected=selected,project_wide=bool(f.get('all')),delay_log=True,delays='Weather · '+fields['hours']+' hours')
    title='Weather delay · '+day
    if identifier:
        row=entry(db,identifier,pid)
        check(row['kind']=='log' and row['data'].get('delay_log'))
        if row['data'].get('applied'):
            data.update({k:row['data'][k] for k in ('applied','lost_days','approver')})
            data.update(corrected=now(),corrected_by=g.user['name'],approved_tasks=row['data'].get('approved_tasks',row['data']['affected']))
        if g.user['role'] not in MANAGEMENT and row['author']!=g.user['id']:abort(403)
        row['data']=data
        update(db,row,title=title,body=fields['notes'])
    else:
        identifier=insert(db,pid,'log',title,g.user['id'],audience='internal',status='Published',body=fields['notes'],data=data)
        s['delays'].append(identifier)
    for photo in request.files.getlist('photo'):
        if not photo:continue
        k=insert(db,pid,'photo',title,g.user['id'],parent=identifier,audience='internal',status='Published',data={'media':photo.mimetype})
        store_asset(db,k,photo,'photo')


def process(db,project,s,cfg,rows,members,logs):
    f=request.form
    pid=project['id']
    role=g.user['role']
    action=f['action']
    tasks={r['id']:r for r in rows}
    if action=='weather':
        if role not in MANAGEMENT|CREW:abort(403)
        weather_log(db,project,s,tasks)
    elif action=='respond':
        r=tasks.get(f['task'])
        if role not in PARTNERS or not r or r['partner']!=g.user['id'] or not visible(r,g.user) or r['status']!='Published':abort(403)
        reply=f['reply']
        check(reply in ('Confirm','Decline','Propose dates','Comment'))
        proposed=date.fromisoformat(f['proposed']).isoformat() if reply=='Propose dates' else ''
        s['responses'].append(dict(id=uid(),by=g.user['id'],name=g.user['name'],at=now(),task=r['id'],title=r['title'],
            date=r['data'].get('start'),reply=reply,proposed=proposed,comment=f.get('comment','')[:2000]))
    elif role not in MANAGEMENT:abort(403)
    elif action=='settings':
        s.update(baseline='baseline' in f,client_notes='client_notes' in f)
        s['calendar']=calendar_fields(f) if 'override' in f else None
    elif action=='send':
        n=s['notices'][int(f['index'])]
        recipients=set(f.getlist('recipient'))
        check(not any(v['task']==n['task'] for v in s['notices'][int(f['index'])+1:]),'Use the latest schedule notice.')
        check(not n['sent'] and recipients and recipients<={m['id'] for m in audiences(tasks[n['task']],members,cfg,s,n['event'])})
        n.update(sent=sorted(recipients),sent_at=now())
    elif action in ('preview','confirm','decline'):
        if not permitted(cfg,'approve'):abort(403)
        response=next((x for x in s['responses'] if x['id']==f.get('response') and x['proposed'] and not x.get('decision')),None)
        log=logs.get(f.get('delay'))
        starts={}
        delays={}
        if response:
            check(response['task'] in tasks and tasks[response['task']]['partner']==response['by'] and tasks[response['task']]['status']=='Published','Assignment changed. Review the current schedule.')
            if action=='decline':
                response.update(decision='Declined',reviewed=now())
                save(db,'coord.'+pid,s)
                return
            check(tasks[response['task']]['data'].get('start')==response['date'],'Schedule changed. Request a new proposal.')
            starts[response['task']]=response['proposed']
        elif log and not log['data'].get('applied'):
            days=int(f['lost_days'])
            check(0<=days<=365)
            delays={k:days for k in log['data']['affected']}
            check(all(k in tasks and tasks[k]['status']!='Complete' for k in delays))
        else:abort(409)
        affected=preview(rows,cfg,s,starts,delays)
        for item in affected:
            if f.get('move'+item['id']):starts[item['id']]=f['move'+item['id']]
        changes=preview(rows,cfg,s,starts,delays)
        if response:check(any(x['id']==response['task'] for x in changes),'Choose a different allowable date or decline this proposal.')
        if action=='preview':return changes
        check(version(changes)==f.get('hash'),'Preview your edits again before approving.')
        for item in changes:
            row=tasks[item['id']]
            d=row['data']
            d.update(start=item['start'],finish=item['finish'],workdays=item['duration'])
            if log:d['weather_days']=d.get('weather_days',0)+delays.get(row['id'],0)
            update(db,row)
            if row['status']=='Published':
                s['notices'].append(dict(task=row['id'],title=row['title'],event='change',start=d['start'],finish=d['finish'],sent=[],at=now()))
        if response:response.update(decision='Approved',reviewed=now(),approver=g.user['name'])
        if log:
            log['data'].update(applied=now(),lost_days=days,approver=g.user['name'])
            update(db,log)
    else:abort(400)
    save(db,'coord.'+pid,s)
