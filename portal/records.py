"""Company record editing, separate from login and project administration."""
import hashlib
import json
from flask import abort, request
from .domain import entries, insert, integer_money, update, uid
from .source_data import LABELS, source, catalog_index, parse_item


def version(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def save(db, section, rows):
    db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           ("directory."+section,json.dumps(rows)))


def required(value):
    value = value.strip()
    if not value:
        raise ValueError("Enter a name or title.")
    return value


def schedule(value):
    return {"name":value,"tasks":[]} if isinstance(value,str) else value


def default(section):
    if LABELS[section][1]:
        return [""]*len(LABELS[section][1])
    return {"specs":{"name":"","items":[]}, "proposals":{"name":"","sections":["",""],"settings":[]},
            "schedules":{"name":"","tasks":[]}}[section]


def preserve_links(db, catalog):
    # Pin previously matched lines by immutable catalog position before names change.
    templates = source(db,"specs")
    index = catalog_index(catalog)
    for template in templates:
        for raw in template["items"]:
            if len(raw)==3:
                parsed = parse_item(raw,index)
                raw.append({"links":[[line["name"],line.get("catalog_id","")] for line in parsed["lines"]]})
    save(db,"specs",templates)


def sync_proposal(db, record, old_name):
    matches = [r for r in entries(db,kind="template") if r["author"]=="migration" and
               (r["id"]==record["entry"] if record.get("entry") else old_name and r["title"]==old_name)]
    data = dict(template_type=record["type"],categories=record["sections"][0],tasks=record["homework"])
    body = "\n".join(record["sections"][1:])
    if matches:
        row = matches[0]
        record["entry"] = row["id"]
        row["data"].update(data)
        update(db,row,title=record["name"],body=body)
    else:
        record["entry"] = insert(db,None,"template",record["name"],"migration",status="Available",body=body,data=data)


def edit_item(record, pos, catalog):
    form = request.form
    raw = record["items"][pos] if pos < len(record["items"]) else ["","",""]
    from .estimating import quantity
    import re
    formulas=[]
    expressions=form.getlist("formula")
    links = []
    index = catalog_index(catalog)
    for name, ref in zip(form.getlist("lines"), form.getlist("lines_catalog_id"), strict=True):
        if not name.strip():
            continue
        if ref and (not ref.isdigit() or int(ref)>=len(catalog) or catalog[int(ref)][0]!=name):
            raise ValueError("A catalog name changed. Reload and select the line again.")
        if not ref and not (len(raw)>3 and name in raw[3].get("retained_costs",{})):
            matches = index.get(" ".join(name.casefold().split()),[])
            if len(matches)==1:
                ref = str(matches[0][0])
                name = matches[0][1][0]
        expr=expressions[len(links)].strip() if len(expressions)>len(links) else ""
        if expr:
            params=re.findall(r"\[([^\[\]]+)\]",expr)
            if not params:
                raise ValueError("Template formulas must use a bracketed measurement. Enter fixed quantities in the project.")
            quantity(expr,{k.strip():"" for k in params})
        formulas.append(expr)
        links.append([name.strip(),ref])
    options = [dict(name=name.strip(),description=desc,price=None,image="",cost_lines=[])
               for name,desc in zip(form.getlist("choice"),form.getlist("description"),strict=True) if name.strip()]
    fields = {key:form.get(key,"").strip() for key in ("body","client_notes","trade_notes","room","internal_notes")}
    item_type = form.get("type")
    if item_type not in {"Specification","Selection","Actual cost allowance"}:
        raise ValueError("Choose an item type.")
    fields.update(type=item_type,links=links,options=options,formulas=formulas)
    if len(raw)>3 and raw[3].get("retained_costs"):
        fields["retained_costs"]={name:raw[3]["retained_costs"][name] for name,ref in links
                                  if not ref and name in raw[3]["retained_costs"]}
    record["items"][pos:pos+1] = [[required(form["category"]),required(form["title"]),raw[2],fields]]


def edit_schedule(record):
    form = request.form
    tasks = []
    valid = {task["id"] for task in record["tasks"]}
    visibility=iter(form.getlist("visibility"))
    for name,days,after,identifier in zip(*(form.getlist(k) for k in ("task","days","after","task_id")),strict=True):
        show=next(visibility,"internal")=="shared"
        if not name.strip():
            continue
        if identifier and identifier not in valid:
            abort(400)
        valid.discard(identifier)
        days = int(days or 0)
        prior = [int(s.strip()) for s in after.split(",") if s.strip()]
        if not 0<=days<=3650 or any(i<1 or i>len(tasks) for i in prior):
            raise ValueError("Use 0–3650 workdays and only earlier task numbers as predecessors.")
        tasks.append(dict(id=identifier or uid(),title=name.strip(),workdays=days,after=prior,show=show))
    record["tasks"] = tasks


def edit(db, section, rows, pos, item, catalog):
    form = request.form
    record = rows[pos] if pos<len(rows) else default(section)
    if item is not None:
        edit_item(record,item,catalog)
    elif LABELS[section][1]:
        values = [form[f"field{i}"].strip() for i in range(len(LABELS[section][1]))]
        if not any(values[:3] if section=="partners" else values[:1]):
            raise ValueError("Enter a name or description.")
        if section=="catalog":
            if "number" in form:
                from .library_views import split_name
                import re
                number=form["number"].strip()
                if number and number!=split_name(record[0])[0] and not (re.fullmatch(r"[A-Za-z0-9.-]+",number) and any(c.isdigit() for c in number)):
                    raise ValueError("Enter a numeric item code such as 0500 or 0500.01, or leave it blank.")
                if (number,values[0])==split_name(record[0]):
                    values[0]=record[0]
                elif number:
                    combined=number+" - "+values[0]
                    values[0]=combined if split_name(combined)==(number,values[0]) else f"[{number}] "+values[0]
            if values[1]:
                cents = integer_money(values[1].replace("$","").replace(",",""))
                values[1] = f"{cents/100:.2f}"
            if record[0]!=values[0]:
                preserve_links(db,rows)
            if len(record)>9 or any(form.get(k) for k in ("category","sub","code_label")):
                extra=[form.get(k,record[j] if len(record)>j else "").strip() for j,k in enumerate(("category","sub","code_label"),7)]
                values.extend(extra+["Edited" if record[1]!=values[1] or len(record)<11 else record[10]])
        record = values
    else:
        if section=="schedules":
            record = schedule(record)
        old_name = record["name"]
        record["name"] = required(form["name"])
        if section=="schedules":
            edit_schedule(record)
        if section=="proposals":
            record["sections"] = form.getlist("section_text")
            if not record["sections"] or form["type"] not in {"Design proposal","Construction OFC"}:
                abort(400)
            record.update(type=form["type"],homework=form.get("homework",""))
            for i, pair in enumerate(record["settings"]):
                pair[1] = form.get(f"setting{i}")=="yes" if isinstance(pair[1],bool) else form.get(f"setting{i}",pair[1])
                if pair[0]=="Title":
                    pair[1] = record["name"]
            sync_proposal(db,record,old_name)
    rows[pos:pos+1] = [record]
    save(db,section,rows)
