"""Allocate each employee's nearest-quarter-hour day across original entries."""
from collections import defaultdict
from datetime import date,timedelta
import json

def allocate(rows):
    days=defaultdict(list)
    for row in rows:
        if row['status'] in ('Submitted','Approved'):
            days[row['author'],row['data']['day']].append(row)
    result={}
    for group in days.values():
        total=sum(r['data']['hours'] for r in group)
        if not total:
            continue
        rounded=(total+12)//25*25
        parts=[(*divmod(r['data']['hours']*rounded,total),r['id']) for r in group]
        # Give the last hundredths to the largest fractional remainders.
        left=rounded-sum(p[0] for p in parts)
        for index,(hours,_,key) in enumerate(sorted(parts,key=lambda p:(-p[1],p[2]))):
            result[key]=hours+int(index<left)
    return result

def cost_hours(db,rows):
    authors={r['author'] for r in rows}
    if not authors:
        return []
    all_rows=db.all("SELECT id,author,status,payload FROM entries WHERE kind='time' AND status IN ('Approved','Submitted')")
    for r in all_rows:
        if r['author'] in authors:
            r['data']=json.loads(r.pop('payload'))
    allocation=allocate(r for r in all_rows if r['author'] in authors)
    weeks=defaultdict(lambda:[0,0,0])
    for r in rows:
        if r['id'] not in allocation:
            continue
        data=r['data']
        day=date.fromisoformat(data['day'])
        monday=day-timedelta(days=day.weekday())
        r['allocated']=allocation[r['id']]
        line=weeks[monday,data['person'],r['author']]
        line[0]+=data['hours']
        line[1 if r['status']=='Approved' else 2]+=r['allocated']
    return [(start,start+timedelta(days=6),person,*values)
            for (start,person,_),values in sorted(weeks.items(),reverse=True)]
