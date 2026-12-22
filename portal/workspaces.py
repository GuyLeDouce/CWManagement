"""Role-specific navigation and read-only projections for the portal."""
from flask import g, url_for
from .domain import parse_entry, visible, entry
from .catalog import MANAGEMENT, CREW, FINANCE, LABELS, tabs

def field_access(db,p):
    from .source_data import source
    policy=(source(db,"operations."+p["id"]) or {}).get("field_access","Active construction")
    if policy=="No field access" or p["phase"] in ("Warranty","Complete"):return False
    if policy=="Active construction" and p["phase"]=="Construction" and p["construction_authorized"]:return True
    return bool(db.one("SELECT uid FROM members WHERE project=? AND uid=?",(p["id"],g.user["id"])))

def projects_for(db):
    if g.user["role"]=="field":
        return [p for p in db.all("SELECT * FROM projects ORDER BY created DESC") if field_access(db,p)]
    if g.user["role"] in {"owner", "operations"}:
        return db.all("SELECT * FROM projects ORDER BY created DESC")
    return db.all("SELECT p.* FROM projects p JOIN members m ON m.project=p.id "
                  "WHERE m.uid=? ORDER BY p.created DESC", (g.user["id"],))

def project_rows(db, kinds, query=None):
    # Match project membership before applying the same record rules as the detail page.
    args = list(kinds)
    where = "e.kind IN (" + ",".join("?" for _ in kinds) + ")"
    if g.user["role"]=="field":
        ids=[p["id"] for p in projects_for(db)]
        if not ids:return
        where+=" AND p.id IN ("+",".join("?" for _ in ids)+")"
        args.extend(ids)
    elif g.user["role"] not in {"owner","operations"}:
        where += " AND EXISTS (SELECT 1 FROM members m WHERE m.project=p.id AND m.uid=?)"
        args.append(g.user["id"])
    if query:
        where += " AND lower(e.title) LIKE ?"
        args.append("%" + query.lower() + "%")
    rows = db.all("SELECT e.id,e.project,e.parent,e.title,e.author,e.audience,e.partner,e.status,e.kind,"
                  "e.payload,p.name AS project_name FROM entries e JOIN projects p ON p.id=e.project "
                  "WHERE " + where + " ORDER BY e.updated DESC,e.id",args)
    for raw in rows:
        row=parse_entry(raw)
        if row["parent"] and row["kind"] in {"file","photo"} and not visible(entry(db,row["parent"],row["project"]),g.user):
            continue
        if visible(row,g.user):
            yield row

def priorities(rows):
    result=[]
    for r in rows:
        kind, data = r["kind"], r["data"]
        if kind=="spec" and data.get("type")!="Selection":
            continue
        if kind in {"proposal","todo","spec","change","po","bid","warranty"} and r["status"] in {
                "Issued","Open","Requested","Published","Selected","Sent","Submitted"}:
            result.append(r)
    return sorted(result,key=lambda r:(r["partner"]!=g.user["id"],r["data"].get("due") or "9999"))

def cover(rows):
    return next((r for r in rows if r["kind"]=="photo" and
                 r["data"].get("media","").startswith("image/")),None)

def shortcuts(pid):
    role=g.user["role"]
    choices={
      "field":["hours","+photo","+log","plan","schedule","spec"],
      "shop":["inventory","+inventory","hours","plan","file","+log"],
      "trade":["schedule","plan","bid","po","+photo","+message"],
      "vendor":["bid","po","file","schedule","+message"],
      "client":["spec","photo","schedule","finance","+message","file"],
      "finance":["invoice","budget","bill","finance","po"],
      "interior":["spec","plan","photo","change","message"],
      "architecture":["plan","proposal","spec","schedule","file"],
    }.get(role,["schedule","spec","estimate","budget","log","message"])
    links=[]
    for key in choices:
        if key=="hours":
            links.append(("schedule","Log hours",url_for("hours",pid=pid)))
            continue
        kind=key.lstrip("+")
        if kind not in tabs(role):
            continue
        label={"+photo":"Add photo","+log":"Site update","+message":"Write message",
               "+inventory":"Add stock","spec":"Selections" if role=="client" else "Specs & selections"}.get(key,LABELS[kind])
        links.append((kind,label,url_for("form_record" if key.startswith("+") else "module",pid=pid,kind=kind)))
    return links
