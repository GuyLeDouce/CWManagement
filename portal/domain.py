import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, g, has_request_context

SCOPED = {"estimate","proposal","change","invoice","bid","po","bill","spec","schedule","time"}

def workspace():
    return getattr(g, "space", "build") if has_request_context() else "build"

def account(row):
    if row["kind"] == "proposal":
        return "build" if row["data"].get("type") == "Opinion of Forecasted Costs" else "design"
    return row["data"].get("space", "build")


from .catalog import CREW, FINANCE, MANAGEMENT, MILESTONES, PARTNERS, tabs

TORONTO = ZoneInfo("America/Toronto")

def now():
    return datetime.now(TORONTO).isoformat(timespec="seconds")

def uid():
    return uuid4().hex

def integer_money(value):
    try:
        number = Decimal(str(value or 0))
        if not number.is_finite() or abs(number) > 100_000_000:
            raise ValueError
        return int((number * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid amount.")

def prorate(amount, basis):
    return int((Decimal(amount) * basis / 10_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))

def money(amount):
    return f"${Decimal(amount or 0) / 100:,.2f}"

def parse_entry(row):
    row["data"] = json.loads(row.pop("payload"))
    return row

def entry(db, identifier, project=None):
    row = db.one("SELECT * FROM entries WHERE id = ?", (identifier,))
    if not row or (project is not None and row["project"] != project):
        abort(404)
    return parse_entry(row)

def entries(db, project=None, kind=None, *, space=None):
    clause = "project = ?" if project else "project IS NULL"
    args = [project] if project else []
    if kind:
        clause += " AND kind = ?"
        args.append(kind)
    rows = [parse_entry(row) for row in db.all(f"SELECT * FROM entries WHERE {clause} ORDER BY created DESC, id", args)]

    selected = space or workspace()
    return [r for r in rows if selected == "all" or r["kind"] not in SCOPED or account(r) == selected]

def insert(db, project, kind, title, author, *, status="Draft", audience="management", partner=None,
           parent=None, body="", data=None):
    identifier = uid()
    if project and kind in SCOPED:
        data = {"space": workspace(), **(data or {})}
    timestamp = now()
    db.run(
        "INSERT INTO entries(id,project,kind,title,status,audience,partner,author,parent,body,payload,created,updated)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (identifier, project, kind, title, status, audience, partner, author, parent, body,
         json.dumps(data or {}), timestamp, timestamp),
    )
    return identifier

def update(db, row, *, status=None, audience=None, partner=None, title=None, body=None):
    db.run("UPDATE entries SET status=?,audience=?,partner=?,title=?,body=?,payload=?,updated=? WHERE id=?",
           (status or row["status"], audience or row["audience"], partner if partner is not None else row["partner"],
            title if title is not None else row["title"], body if body is not None else row["body"],
            json.dumps(row["data"]), now(), row["id"]))

def visible(row, user):
    role = user["role"]
    if row["kind"]=="invoice" and role=="client" and row["status"]!="Reconciled":return False
    if row["kind"] == "comment":
        return (role in MANAGEMENT or row["author"] == user["id"] or
                (role == "client" and row["audience"] in {"client", "shared"}) or
                (role in PARTNERS and row["partner"] == user["id"]) or
                (role in CREW and row["audience"]=="internal" and row["data"].get("from_role") in MANAGEMENT | CREW))
    if row["kind"] not in tabs(role):
        return False
    if role in MANAGEMENT:
        return True
    if row["author"] == user["id"] and row["kind"] in {"change", "message", "photo", "todo", "log", "warranty"}:
        return True
    if row["status"] in {"Draft", "Superseded"} and row["kind"] not in {"message", "todo"}:
        return False
    if row["kind"] == "todo" and row["partner"] == user["id"]:
        return True
    audience = row["audience"]
    if role == "client":
        return audience in {"client", "shared"}
    if role in CREW:
        return audience in {"shared", "internal"} or (audience == "client" and row["kind"] == "spec")
    if role in PARTNERS:
        if row["partner"] == user["id"] and (audience in {"assigned", "shared"} or (audience == "client" and row["kind"] == "spec")):
            return True
        return audience == "shared" and row["kind"] in {"schedule", "file", "photo", "plan"}
    return False

def finance_view(db, project, space=None):
    space = space or workspace()
    if space == "all":
        baseline, build = finance_view(db, project, "build")
        design = finance_view(db, project, "design")[1]
        return baseline, {k: build[k] + design[k] for k in build}
    all_rows = entries(db, project, space=space)
    baseline = next((r for r in all_rows if r["kind"] == "proposal" and r["status"] == "Acknowledged"), None)
    ofc = baseline["data"]["snapshot"]["total"] if baseline else 0
    if space == "design":
        ofc = sum(r["data"]["snapshot"]["total"] for r in all_rows
                  if r["kind"] == "proposal" and r["status"] == "Signed")
    if space=="design":
        ofc+=sum(r["data"]["total"] for r in all_rows if r["kind"]=="invoice" and (r["data"].get("preliminary") or r["data"].get("design_extra") and (r["status"]=="Reconciled" or has_request_context() and (g.get("user") or {}).get("role") in MANAGEMENT)) and r["status"]!="Voided")
    result = {"ofc": ofc, "selections": 0, "requests": 0, "invoiced": 0, "payments": 0, "due": 0, "pending": 0}
    for row in all_rows:
        data = row["data"]
        if row["kind"] == "change":
            amount = data.get("total", 0)
            if row["status"] == "Accepted":
                result["selections" if data.get("source") == "Selections" else "requests"] += amount
            elif row["status"] == "Issued":
                result["pending"] += amount
        if row["kind"] == "invoice" and row["status"] == "Reconciled":
            result["invoiced"] += data["posted_total"]
            result["payments"] += data.get("payments", 0)
            result["due"] += max(0, data["posted_total"] - data.get("payments", 0) - data.get("qb_credit", 0) - data.get("tm_credit",0))
    result["adjusted"] = ofc + result["selections"] + result["requests"]
    result["complete"] = result["adjusted"] - result["payments"]
    return baseline, result

def milestone_amounts(total, closeout):
    early = [prorate(total, share) for _, share in MILESTONES[:6]]
    if closeout > total - sum(early):
        raise ValueError("The move-in amount exceeds the amount available for the final two draws.")
    return early + [total - sum(early) - closeout, closeout]

def create_draw_schedule(db, project, user):
    rows = entries(db, project, "schedule")
    for index, (label, _) in enumerate(MILESTONES):
        if any(row["data"].get("milestone") == str(index) for row in rows):
            continue
        insert(db, project, "schedule", label, user, status="Published", audience="shared",
               data={"milestone": str(index)})

def draft_invoice(db, project, author, kind, reference):
    baseline, sums = finance_view(db, project["id"])
    if workspace() == "design" and kind != "Monthly":
        raise ValueError("Draws belong to Build.")
    if not baseline and workspace() == "build":
        raise ValueError("Acknowledge an OFC before preparing construction invoices.")
    existing = [row for row in entries(db, project["id"], "invoice") if row["status"] != "Voided"]
    if any(row["data"]["kind"] == kind and row["data"]["period"] == reference for row in existing):
        raise ValueError("An invoice draft already exists for that milestone or billing month.")
    used = {item for row in existing for item in row["data"].get("adjustments", [])}
    changes = [r for r in entries(db, project["id"], "change") if r["status"] == "Accepted" and r["id"] not in used and not r["data"].get("settled_credit")]
    lines = []
    if kind == "Draw":
        index = int(reference)
        if index < 0 or index >= len(MILESTONES):
            raise ValueError("Select a draw milestone.")
        scheduled = entries(db, project["id"], "schedule")
        completed = any(r["data"].get("milestone") == reference and r["status"] == "Complete" for r in scheduled)
        if index == 0:
            completed = bool(baseline["data"].get("accepted_at"))
        if not completed:
            raise ValueError("Mark the milestone complete before preparing its draft.")
        closeout = baseline["data"]["snapshot"]["closeout"]
        full = milestone_amounts(sums["ofc"], closeout)[index]
        tax = baseline["data"]["snapshot"]["tax_rate"]
        net = int((Decimal(full) * 10_000 / (10_000 + tax)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        lines.append({"title": MILESTONES[index][0], "amount": net, "tax": full - net, "total": full})
        label = f"Draw {index + 1} · {MILESTONES[index][0]}"
        included=[]
        credit_allocations={}
        for r in entries(db,project['id'],'change'):
            if r['status']!='Accepted' or r['data'].get('settled_credit') or r['data'].get('total',0)>=0:continue
            allocated=sum(i['data'].get('credit_allocations',{}).get(r['id'],0) for i in existing)
            if any(r['id'] in i['data'].get('adjustments',[]) and r['id'] not in i['data'].get('credit_allocations',{}) for i in existing):continue
            original=-r['data']['total']
            take=min(original-allocated,full)
            if take<=0:continue
            net=r['data']['estimate_amount']
            portion=round(net*(allocated+take)/original)-round(net*allocated/original)
            included.append(dict(r,data=dict(r['data'],total=-take,estimate_amount=portion)))
            credit_allocations[r['id']]=take
            full-=take
    elif kind == "Monthly":
        date.fromisoformat(reference + "-01")
        included = [r for r in changes if r["data"].get("total", 0) > 0
                    and r["data"].get("accepted_at", "")[:7] <= reference]
        if not included:
            raise ValueError("There are no approved, unbilled extras through that month.")
        label = f"Monthly extras · {reference}"
    else:
        raise ValueError("Select an invoice type.")
    grouped={}
    for row in included:
        net = row["data"]["estimate_amount"]
        total = row["data"]["total"]
        if kind=="Monthly" and row["data"].get("tm"):
            key=(row["data"]["category"],row["data"]["accepted_at"][:7])
            group=grouped.setdefault(key,dict(title=" · ".join(key),amount=0,tax=0,total=0,parts=[]))
            group["amount"]+=net
            group["tax"]+=total-net
            group["total"]+=total
            group["parts"].append(row["title"]+" "+money(net))
        else:lines.append({"adjustment":row["id"],"title": row["title"], "parts":row["data"].get("allowance_parts",[]), "amount": net, "tax": total - net, "total": total})
    lines.extend(grouped.values())
    return insert(db, project["id"], "invoice", label, author, data={
        "kind": kind, "period": reference, "lines": lines, "total": sum(line["total"] for line in lines),
        "adjustments": [r["id"] for r in included], "credit_allocations":credit_allocations if kind=="Draw" else {},
    })
