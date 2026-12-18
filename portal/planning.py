from datetime import date,timedelta
from calendar import Calendar
from .domain import update, entries

def workday(day,holidays):
    while day.weekday()>4 or day.isoformat() in holidays:
        day+=timedelta(days=1)
    return day

def end_date(start,days,holidays):
    cursor=workday(start,holidays)
    for _ in range(max(0,days-1)):
        cursor=workday(cursor+timedelta(days=1),holidays)
    return cursor

def plan(rows, anchor, holidays, calendars=None):
    dates={}
    pending={row["id"]:row for row in rows}
    output=[]
    while pending:
        ready=[r for r in pending.values() if all(p in dates for p in r["data"].get("predecessors",[]))]
        if not ready:
            raise ValueError("A dependency is missing or circular.")
        for row in ready:
            data=row["data"]
            rid=row["id"]
            del pending[rid]
            prior=[dates[p] for p in data.get("predecessors",[])]
            if row["status"]=="Complete":
                value=data.get("completed_at") or data.get("finish")
                dates[rid]=date.fromisoformat(value[:10]) if value else anchor-timedelta(days=1)
                continue
            if not (data.get("workdays") or data.get("start") or prior):
                dates[rid]=None
                continue
            if None in prior:
                raise ValueError(f'Plan the undated predecessor of {row["title"]} first.')
            start=max([anchor]+[day+timedelta(days=1) for day in prior])
            if data.get("start"):
                start=max(start,date.fromisoformat(data["start"]))
            from .build_rules import shift
            cal=dict((calendars or {}).get(rid,dict(days=list("01234"),closed=[])))
            cal["closed"]=list(set(cal["closed"])|set(holidays))
            start=shift(start,0,cal)
            days=data.get("workdays") or 0
            if not days and data.get("finish") and data.get("start"):
                old=date.fromisoformat(data["start"])
                span=(date.fromisoformat(data["finish"])-old).days
                if span>5000:
                    raise ValueError("Check the task duration.")
                days=sum((old+timedelta(days=i)).weekday()<5 for i in range(span+1))
            finish=shift(start,(days or 1)-1,cal)
            dates[rid]=finish
            if data.get("start")!=str(start) or data.get("finish")!=str(finish):
                output.append((row,str(start),str(finish)))
    return output

def calendar_view(rows,month):
    start=date.fromisoformat(month+"-01")
    weeks=Calendar().monthdatescalendar(start.year,start.month)
    days=[day for week in weeks for day in week]
    slots={day.isoformat():[] for day in days}
    for r in rows:
        d=r["data"]
        if d.get("start"):
            for day in slots:
                if d["start"]<=day<=(d.get("finish") or d["start"]):
                    slots[day].append(r)
    return weeks,slots
