"""Private directory and reusable template records. Never create login accounts here."""
import json
import re
from collections import defaultdict
from .domain import integer_money, insert, entries

LABELS = {
    "contacts": ("Contacts", ["Name","Company","Email","Phone"]),
    "partners": ("Trade Partners", ["Nickname","Contact","Company","Email","Phone","Listed","Source web access","Summary","WSIB expiry","Liability insurance"]),
    "team": ("Team Members", ["Name","Email","Source projects","Source admin"]),
    "catalog": ("Cost Catalog", ["Description","Unit cost","Unit","Cost type","Accounting code","Trade partner","Tags"]),
    "specs": ("Spec/Selection Templates", []),
    "proposals": ("Proposal Templates", []),
    "schedules": ("Schedule Templates", []),
}
FEES = {"architectural design","interior design","administration","operating costs","site maintenance",
        "site maintenance fees","site maintenanace","shell fee","overhead","covid contingency",
        "window discount fee","mgmt fees","hst","total","subtotal","sub-total","management fees","tax"}

def source(db, key):
    row = db.one("SELECT value FROM settings WHERE key=?", ("directory."+key,))
    return json.loads(row["value"]) if row else []

def normalize(s):
    return " ".join(s.casefold().split())

def catalog_index(rows):
    index = defaultdict(list)
    for i, row in enumerate(rows):
        index[normalize(row[0])].append((i,row))
    return index

def catalog_line(i, row):
    try:
        price = integer_money(row[1].replace("$","").replace(",","").strip()) if row[1].strip() else None
    except ValueError:
        price = None
    return dict(name=row[0], price=price, quantity="", total=0, unit=row[2],
                cost_type=row[3], code=(row[0].split(" - ",1)[0] if len(row)>9 and " - " in row[0] else row[4]), vendor=row[5], tags=row[6], catalog_id=str(i))

def parse_item(item, index):
    category, title, raw = item[:3]
    lines, fees, options = [], [], []
    parts = re.split(r"(?m)^(Specification Information|Client Notes|Trade Partner Notes|Original Budget|Choices|Internal Notes|Builder Notes)\s*$",raw)
    fields = dict(zip(parts[1::2], [x.strip() for x in parts[2::2]]))
    for text in raw.splitlines():
        name, sep, amount = text.rpartition("\t")
        name = name.strip()
        if not sep or not name or not re.fullmatch(r"[-($\d,. )]+|TBD",amount.strip()):
            continue
        key = normalize(name)
        if re.fullmatch(r"-+",key):
            continue
        if key in FEES:
            fees.append([name,amount])
            continue
        matches = index.get(key,[])
        if len(matches)==1:
            lines.append(catalog_line(*matches[0]))
        else:
            lines.append(dict(name=name, quantity="", total=0, price=None, code="", unit="",
                              cost_type="", review="Multiple matches" if matches else "No exact match"))
    for option in re.split(r"(?m)^#\d+\s*$",fields.get("Choices",""))[1:]:
        text = option.strip().splitlines()
        if text:
            options.append(dict(name=text[0], description="\n".join(text[1:-1]), price=None, image="",cost_lines=[]))
    result = dict(category=category,title=title,raw=raw,lines=lines,fees=fees,options=options,
                body=fields.get("Specification Information",""),client_notes=fields.get("Client Notes",""),
                trade_notes=fields.get("Trade Partner Notes",""),type="Selection" if "Choices" in fields else "Specification")

    if len(item)>3:
        custom = item[3]
        by_id = {str(i):row for group in index.values() for i,row in group}
        result.update({k:v for k,v in custom.items() if k not in {"links","retained_costs"}})
        result["lines"] = [catalog_line(int(ref),by_id[ref]) if ref in by_id else
                           dict(name=name,quantity="",total=0,price=None,unit="",code="",cost_type="",review="Choose catalog line")
                           for name,ref in custom["links"]]
        for line in result["lines"]:
            retained=custom.get("retained_costs",{}).get(line["name"])
            if retained and not line.get("catalog_id"):
                line.update(retained,review="Review match")
        for line,formula in zip(result["lines"],custom.get("formulas",[])):
            line["formula"]=formula
    return result

def prepare(db, bundle):
    index = catalog_index(bundle["catalog"])
    counts = {key:len(rows) for key,rows in bundle.items()}
    items = [parse_item(item,index) for template in bundle["specs"] for item in template["items"]]
    counts["items"] = len(items)
    counts["lines"] = sum(len(r["lines"]) for r in items)
    counts["matched"] = sum("catalog_id" in line and line["price"] is not None for r in items for line in r["lines"])
    counts["fees"] = sum(len(r["fees"]) for r in items)
    for key, rows in bundle.items():
        db.run("INSERT INTO settings(key,value) VALUES(?,?)",("directory."+key,json.dumps(rows)))
    for prop in bundle["proposals"]:
        design = any(term in prop["name"].lower() for term in ("design","site visit"))
        insert(db,None,"template",prop["name"],"migration",status="Available",
               body="\n".join(prop["sections"][1:]),data=dict(template_type="Design proposal" if design else "Construction OFC",
               categories=prop["sections"][0] if prop["sections"] else "",tasks=""))
    return counts

def apply_source(db,pid,author,kind,key):
    identifier = int(key.split("-")[1])
    templates = source(db,"specs")
    if not 0 <= identifier < len(templates) or kind not in {"estimate","spec"}:
        raise ValueError("Invalid template.")
    index = catalog_index(source(db,"catalog"))
    seen = {r["data"].get("layout_row") for r in entries(db,pid,kind)}
    count = 0
    for n, raw in enumerate(templates[identifier]["items"]):
        token = f"{key}/{n}"
        if token in seen:
            continue
        item = parse_item(raw,index)
        from .library_views import split_name
        for line in item["lines"]:
            if line.get("review") and line.get("code"):
                line["name"]=split_name(line["name"])[1]
        title = item.pop("title")
        body = item.pop("body")
        if kind=="estimate":
            if not item["lines"]:
                continue
            item = dict(lines=item["lines"],category=item["category"],cost=0,sell=0,rate=0,pricing="Markup")
            body = ""
        else:
            item.pop("raw")
            item.update(allowance=0,due="")
            item.setdefault("room","")
        item.update(layout_row=token,sequence=n,source_name=templates[identifier]["name"])
        insert(db,pid,kind,title,author,body=body,data=item)
        count += 1
    return count
