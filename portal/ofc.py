"""Build-only review and proposal assembly. All money is integer cents."""
from collections import defaultdict
from decimal import Decimal
from .domain import entries, prorate, milestone_amounts
from .library_views import natural

OFC = "Opinion of Forecasted Costs"

def allowance(data):
    treatment=data.get("treatment")
    if treatment=="Fixed price":
        return 0
    if treatment in {"Allowance","Actual cost"} or data.get("type") in {"Selection","Actual cost allowance"} or not data.get("linked_estimate"):
        return data.get("allowance",0)
    return 0

def review(db,project,clients):
    pid=project["id"]
    groups=entries(db,pid,"estimate")
    specs=[s for s in entries(db,pid,"spec") if s["status"] not in {"Superseded","Voided"}]
    bids=entries(db,pid,"bid")
    waiting=[b for b in bids if b["status"]=="Issued" and not b["data"].get("quotes")]
    drafts=[r for r in entries(db,pid,"proposal") if r["status"]=="Draft"]
    issues=defaultdict(list)
    buckets=defaultdict(list)
    def add(label,row,text):
        issues[label].append((row,text))
    for r in groups+specs:
        data=r["data"]
        buckets[data.get("category") or "General"].append(r)
        if r["kind"]=="spec" and not r["body"].strip():
            add("Missing scope description",r,r["title"])
        if r["kind"]=="spec" and data.get("linked_estimate"):
            continue
        for line in data.get("lines",[]):
            label=r["title"]+" / "+line["name"]
            if line.get("quantity","")=="":
                add("Missing quantity",r,label)
            if line.get("price") is None and (line.get("quantity","")=="" or Decimal(line["quantity"])):
                add("Missing unit price",r,label)
            if line.get("review"):
                add("Catalog match to review",r,label)
    for r in waiting:
        add("Awaiting quote",r,r["title"])
    ordered=sorted(buckets.items(),key=lambda pair:natural(pair[0]))
    for _,rs in ordered:
        rs.sort(key=lambda r:(r["data"].get("sequence",99999),natural(r["title"]),r["kind"]))
    return dict(groups=groups,specs=specs,buckets=ordered,issues=issues,drafts=drafts,clients=clients)

def summary(groups,rate,closeout):
    totals=defaultdict(int)
    for r in groups:
        totals[r["data"].get("category") or "General"]+=r["data"]["sell"]
    subtotal=sum(totals.values())
    tax=prorate(subtotal,rate)
    try:
        milestone_amounts(subtotal+tax,closeout)
        warning=""
    except ValueError as error:
        warning=str(error)
    return dict(categories=sorted(totals.items(),key=lambda p:natural(p[0])),subtotal=subtotal,tax=tax,total=subtotal+tax,warning=warning)
