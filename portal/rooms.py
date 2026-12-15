"""Room recipes generate linked draft scope, never a second accounting ledger."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from .domain import uid, entries, insert, update, integer_money
from .source_data import source, catalog_line
from .records import save, version
from .estimating import quantity, calculate
from .library_views import natural

FLOORS=("General construction","Lower floor","Main floor","Upper floor","Exterior & outdoor","Additional structures")
BATHS=["2-piece bathroom","3-piece bathroom","4-piece bathroom","5-piece bathroom","Primary ensuite"]
COMMON=["Bedroom","Laundry room",*BATHS[:3],"Linen closet","Bar"]
SUGGEST={
 FLOORS[0]:["Administration","Permits & approvals","Design & engineering","Site services","Earthworks","Septic","Water supply","Foundation","Structural framing","Roofing","Exterior finishes","Windows & exterior doors","Mechanical systems","Insulation","Interior construction","Project completion"],
 FLOORS[1]:["Stairs","Lower hall","Recreation room","Storage area",*COMMON],
 FLOORS[2]:["Main entry","Great room","Kitchen","Dining room","Screened porch","Primary bedroom","Primary ensuite","Primary closet","Home office","Main stairs","Main hall",*COMMON],
 FLOORS[3]:["Upper hall","Recreation room",*[x for x in COMMON if x!="Laundry room"]],
 FLOORS[4]:["Deck","Screened porch","Patio","Landscaping"],
 FLOORS[5]:["Garage","Bunkie","Boathouse","Shed"]}
MEASURES={"length":"Length · ft","width":"Width · ft","height":"Wall height · ft","area":"Floor area override · SF",
          "perimeter":"Perimeter override · LF","ceiling":"Ceiling area override · SF","openings":"Openings · SF",
          "trim_gap":"Gaps in baseboard · LF","fixtures":"Light fixtures","pots":"Pot lights","outlets":"Receptacles",
          "switches":"Switches","windows":"Windows","doors":"Doors owned here","shelves":"Shelving · LF",
          "counter":"Countertop · SF","cabinets":"Cabinets · LF","sinks":"Sinks","vanity":"Vanity · LF",
          "backsplash":"Backsplash · SF","shower_area":"Shower tile · SF","heated_area":"Heated floor · SF",
          "tubs":"Tubs","treads":"Stair treads","rail":"Railing · LF","wall":"Net wall override · SF","waste":"Floor waste · %"}
MEASURES.update(fans="Ceiling fans",combos="Fans with light",dimmers="Dimmers (included in switches)")
PLAN_PARTS={"Ceiling fan":"fans","Ceiling fan with light":"combos","Fan installation":"fans",
            "Dimmer switches":"dimmers"}
FINISHES=["Flooring","Wall paint","Ceiling finish","Baseboard","Door hardware","Cabinetry","Plumbing fixtures","Lighting"]
# Name, trade, unit, quantity expression, selection, finish standard
DEFS=[
 ("Floor covering","Flooring","SF","[area]*(1+[waste]/100)",1,"Flooring"),
 ("Floor installation","Flooring","SF","[area]",0,""),
 ("Wall drywall","Drywall","SF","[wall]",0,""),("Ceiling drywall","Drywall","SF","[ceiling]",0,""),
 ("Taping and finishing","Drywall","SF","[wall]+[ceiling]",0,""),
 ("Wall paint","Painting","SF","[wall]",1,"Wall paint"),("Ceiling finish","Painting","SF","[ceiling]",0,"Ceiling finish"),
 ("Baseboard","Trim","LF","[trim]",0,"Baseboard"),("Window casing","Trim","EA","[windows]",0,""),
 ("Interior doors","Doors","EA","[doors]",1,""),("Door hardware","Doors","EA","[doors]",1,"Door hardware"),
 ("Light fixtures","Electrical","EA","[fixtures]",1,"Lighting"),("Light installation","Electrical","EA","[fixtures]",0,""),
 ("Pot lights","Electrical","EA","[pots]",0,""),("Receptacles","Electrical","EA","[outlets]",0,""),
 ("Switches","Electrical","EA","[switches]",0,""),("Closet shelving","Millwork","LF","[shelves]",0,""),
 ("Cabinetry","Millwork","LF","[cabinets]",1,"Cabinetry"),("Countertops","Millwork","SF","[counter]",1,""),
 ("Sink","Plumbing","EA","[sinks]",1,"Plumbing fixtures"),("Faucet","Plumbing","EA","[sinks]",1,"Plumbing fixtures"),
 ("Sink connections","Plumbing","EA","[sinks]",0,""),("Backsplash","Tile","SF","[backsplash]",1,""),
 ("Vanity","Millwork","LF","[vanity]",1,"Cabinetry"),("Toilet","Plumbing","EA","1",1,"Plumbing fixtures"),
 ("Toilet installation","Plumbing","EA","1",0,""),("Mirror","Accessories","EA","1",1,""),
 ("Bath accessories","Accessories","LS","1",1,""),("Exhaust fan","Electrical","EA","1",1,""),
 ("Tub","Plumbing","EA","[tubs]",1,"Plumbing fixtures"),("Shower controls","Plumbing","EA","1",1,"Plumbing fixtures"),
 ("Waterproofing","Tile","SF","[shower_area]",0,""),("Shower tile","Tile","SF","[shower_area]",1,""),
 ("Shower tile installation","Tile","SF","[shower_area]",0,""),("Shower glass","Glass","EA","1",1,""),
 ("Acrylic shower","Plumbing","EA","1",1,""),("Shower installation","Plumbing","EA","1",0,""),
 ("Heated floor","Electrical","SF","[heated_area]",0,""),("Stair treads","Trim","EA","[treads]",1,""),
 ("Handrails and guards","Trim","LF","[rail]",1,""),("Laundry connections","Plumbing","LS","1",0,""),
 ("Cabinet hardware","Millwork","LS","1",1,""),("Appliance connections","Electrical","LS","1",0,"")]
def defaults():
    parts={n:dict(trade=t,unit=u,expr=e,selection=bool(s),finish=f,body="",ref="",rate="") for n,t,u,e,s,f in DEFS}
    standard=[r[0] for r in DEFS[:16]]
    recipes={}
    for name in dict.fromkeys(sum(SUGGEST.values(),[])+["Bunk room","Walk-in closet","Pantry","Mudroom","Mechanical room","Custom room",*BATHS]):
        items=standard.copy()
        if name in SUGGEST[FLOORS[0]]+SUGGEST[FLOORS[4]]+SUGGEST[FLOORS[5]]:
            parts[name]=dict(trade=name,unit="LS",expr="1",selection=False,finish="",body="",ref="",rate="")
            items=[name]
        elif name in BATHS:
            items+= [d[0] for d in DEFS[18:22]+DEFS[23:38]]+["Cabinet hardware"]
        elif name in ("Kitchen","Bar","Laundry room"):
            items+=[d[0] for d in DEFS[17:23]]+["Cabinet hardware","Appliance connections"]
            if name=="Laundry room":
                items+=["Laundry connections"]
        elif name in ("Main stairs","Stairs"):
            items=["Stair treads","Handrails and guards","Light fixtures","Light installation","Wall paint"]
        elif "closet" in name.lower() or name in ("Bedroom","Primary bedroom","Pantry","Bunk room"):
            items+=["Closet shelving"]
        elif name=="Custom room":
            items=[]
        recipes[name]=items
    for name,key in PLAN_PARTS.items():
        parts[name]=dict(trade="Electrical",unit="EA",expr="[fans]+[combos]" if name=="Fan installation" else "["+key+"]",
            selection=name.startswith("Ceiling"),finish="",body="",ref="",rate="")
    return dict(parts=parts,recipes=recipes)

def library(db):
    lib=source(db,"room_library") or defaults()
    base=defaults()
    for name in PLAN_PARTS:lib["parts"].setdefault(name,base["parts"][name])
    return lib

def get(db,pid):
    return source(db,"rooms."+pid) or dict(rooms={},standards={},plans={})

def store(db,pid,state):
    save(db,"rooms."+pid,state)

def add(state,lib,floor,kind):
    if floor not in FLOORS or kind not in lib["recipes"]:
        raise ValueError("Choose a valid floor and template.")
    existing={r["name"].casefold() for r in state["rooms"].values() if r["floor"]==floor}
    n=1
    while True:
        name=f"{kind} #{n}" if n>1 or kind in COMMON else kind
        if name.casefold() not in existing:
            break
        n+=1
    rid=uid()
    state["rooms"][rid]=dict(name=name,floor=floor,kind=kind,inputs={},overrides={},parts=lib["recipes"][kind].copy(),
        shower="Tiled" if kind in BATHS and kind!=BATHS[0] else "None",heated=False,shared=[])
    return rid

def label(room):
    return room["floor"]+" / "+room["name"]

def measurements(room):
    raw=room["inputs"]
    values={k:raw.get(k,"") for k in MEASURES}
    for k in ("openings","trim_gap","waste","fans","combos","dimmers"):
        values[k]=values[k] or "0"
    for k,expr in [("area","[length]*[width]"),("perimeter","2*([length]+[width])"),("ceiling","[area]"),
                   ("wall","[perimeter]*[height]-[openings]"),("trim","[perimeter]-[trim_gap]")]:
        values[k]=values.get(k) or quantity(expr,values)
    if Decimal(values["dimmers"])>Decimal(values["switches"] or "0"):
        raise ValueError("Dimmer count cannot exceed total switch controls.")
    return values

def component_qty(name,part,values):
    if name=="Switches" and values.get("switches") and Decimal(values.get("dimmers") or "0"):
        values=dict(values,switches=str(Decimal(values["switches"])-Decimal(values["dimmers"])))
    return quantity(part["expr"],values)

GRID=("length","width","height","area","openings","trim_gap","fixtures","doors","windows","waste")

def set_measure(room,k,v):
    v=v.strip()
    if not v:
        room["inputs"].pop(k,None)
        return
    d=Decimal(v)
    if not d.is_finite() or not 0<=d<=1000000 or len(v)>18 or "e" in v.lower():
        raise ValueError("Check the measurements.")
    room["inputs"][k]=str(d)

def change(room,form,lib):
    name=form.get("name","").strip()[:90]
    if not name:
        raise ValueError("Enter a room name.")
    room["name"]=name
    room["inputs"]={}
    for k in MEASURES:
        set_measure(room,k,form.get(k,""))
    room["overrides"]={k:form.get("finish_"+k,"").strip()[:160] for k in FINISHES}
    room["shower"]=form.get("shower","None")
    room["heated"]=bool(form.get("heated"))
    room["parts"]=[p for p in lib["parts"] if p in form.getlist("parts")]
    measurements(room)

def active(room):
    hidden=set()
    if room["shower"]!="Tiled":
        hidden.update(d[0] for d in DEFS[31:35])
    if room["shower"]!="Acrylic":
        hidden.add("Acrylic shower")
    if room["shower"]=="None":
        hidden.update(["Shower controls","Shower installation"])
    if not room["heated"]:
        hidden.add("Heated floor")
    parts=list(room["parts"])
    for name,k in PLAN_PARTS.items():
        if Decimal(room["inputs"].get(k) or "0") or (name=="Fan installation" and Decimal(room["inputs"].get("combos") or "0")):
            parts.append(name)
    return list(dict.fromkeys(p for p in parts if p not in hidden))

def finish(state,room,k):
    return room["overrides"].get(k) or state["standards"].get(room["floor"],{}).get(k) or state["standards"].get("All",{}).get(k,"")

def create_line(name,part,catalog):
    if part["ref"]:
        i=int(part["ref"])
        if i>=len(catalog) or catalog[i][0]!=part.get("catalog_name"):
            raise ValueError("Refresh the master catalog link for "+name)
        line=catalog_line(i,catalog[i])
        if line["unit"] and line["unit"].casefold().replace(".","")!=part["unit"].casefold().replace(".",""):
            raise ValueError("Catalog and takeoff units differ for "+name)
        line["unit"]=part["unit"]
    else:
        line=dict(name=name,unit=part["unit"],price=integer_money(part["rate"]) if part["rate"] else None,
                  code="",catalog_id="",cost_type="",total=0,quantity="")
    return line

def line_total(line):
    line["total"]=int((Decimal(line["quantity"] or 0)*(line["price"] or 0)).quantize(Decimal(1),rounding=ROUND_HALF_UP))

def proposal_protection(rows):
    locked=set()
    for r in (r for r in rows if r["kind"]=="proposal"):
        if r["status"] not in {"Voided","Replaced"}:
            for key in ("spec_ids","estimate_ids"):
                locked.update(r["data"].get(key,[]))
    for r in (r for r in rows if r["kind"]=="bid"):
        if r["status"] not in {"Voided","Closed"}:
            locked.update(r["data"].get("estimate_ids",[]))
    for r in rows:
        locked.update([r.get("parent"),r["data"].get("spec_id")])
    return locked

def plan(state,rid,lib,defaults,catalog,rows):
    room=state["rooms"][rid]
    values=measurements(room)
    scope=[r for r in rows if r["kind"]=="spec"]
    costs=[r for r in rows if r["kind"]=="estimate"]
    existing={r["data"]["component"]:r for r in costs if r["data"].get("room_id")==rid and r["data"].get("component")}
    specs={r["data"].get("linked_estimate"):r for r in scope if r["data"].get("room_id")==rid and r["data"].get("component")}
    protected=proposal_protection(rows)
    protected.update(i for r in state["rooms"].values() for i in r["shared"])
    chosen=active(room)
    duplicates={r["title"].casefold() for r in scope+costs if (not r["data"].get("room") or r["data"].get("room")==label(room))}
    changes=[]
    for name in dict.fromkeys(chosen+list(existing)):
        old=existing.get(name)
        spec=specs.get(old["id"]) if old else None
        if not old and any((r["data"].get("room_id")==rid or r["id"] in room["shared"]) and
                           r["title"].casefold()==name.casefold() for r in scope+costs):
            changes.append(dict(name=name,action="Existing scope",old=None,spec=None))
            continue
        if old and (not spec or spec["status"]!="Draft" or old["status"]!="Draft" or
                    spec["id"] in protected or old["id"] in protected):
            changes.append(dict(name=name,action="Protected",old=old,spec=spec))
            continue
        if name not in chosen:
            if old and (old["data"].get("original")!=fingerprint(old,spec)):
                raise ValueError("Edited work cannot be removed automatically. Keep "+name+" selected.")
            changes.append(dict(name=name,action="Remove",old=old,spec=spec))
            continue
        part=old["data"]["recipe"] if old else lib["parts"][name]
        line=old["data"]["lines"][0].copy() if old and old["data"]["lines"] else create_line(name,part,catalog)
        qty=component_qty(name,part,values)
        manual=bool(old and (len(old["data"]["lines"])!=1 or line.get("formula") or line["quantity"]!=old["data"].get("room_qty") or line.get("quote_id")))
        if manual:
            changes.append(dict(name=name,action="Override",old=old,spec=spec))
            continue
        line["quantity"]=qty
        line_total(line)
        standard=finish(state,room,part["finish"])
        body="\n".join(x for x in (part["body"],standard) if x)
        if old and spec["body"]!=spec["data"].get("room_body"):
            body=spec["body"]
        data=old["data"].copy() if old else dict(pricing=defaults["pricing"],rate=defaults["rate"],category=part["trade"],
                layout_row="source-room-"+rid+"/"+version(name)[:24],component=name,recipe=part,room_id=rid,space="build")
        data.update(lines=[line],room=label(room),room_qty=qty)
        calculate(data)
        scope_data=spec["data"].copy() if spec else dict(type="Selection" if part["selection"] else "Specification",
                options=[],client_notes="",trade_notes="",due="",category=part["trade"],layout_row=data["layout_row"],
                component=name,room_id=rid,space="build")
        scope_data.update(room=label(room),room_body=body,lines=[line],allowance=data["sell"])
        if old and data==old["data"] and scope_data==spec["data"] and body==spec["body"]:
            changes.append(dict(name=name,action="Unchanged",old=old,spec=spec))
            continue
        changes.append(dict(name=name,action="Update" if old else "Add",old=old,spec=spec,data=data,scope=scope_data,
                       body=body,duplicate=not old and name.casefold() in duplicates))
    return changes

def fingerprint(cost,spec):
    return version([{**cost,"data":{k:v for k,v in cost["data"].items() if k!="original"},"updated":""},
                    {**spec,"updated":""}])

def apply(db,pid,author,changes):
    from .domain import entry
    for c in changes:
        action=c["action"]
        if action=="Add":
            eid=insert(db,pid,"estimate",c["name"],author,data=c["data"])
            c["scope"]["linked_estimate"]=eid
            sid=insert(db,pid,"spec",c["name"],author,data=c["scope"],body=c["body"],audience="client")
            cost=entry(db,eid,pid)
            cost["data"]["original"]=fingerprint(cost,entry(db,sid,pid))
            update(db,cost)
        elif action=="Update":
            pristine=c["old"]["data"].get("original")==fingerprint(c["old"],c["spec"])
            c["old"]["data"]=c["data"]
            c["spec"]["data"]=c["scope"]
            c["spec"]["body"]=c["body"]
            if pristine:
                c["old"]["data"]["original"]=fingerprint(c["old"],c["spec"])
            update(db,c["old"])
            update(db,c["spec"],body=c["body"])
        elif action=="Remove":
            for row in (c["old"],c["spec"]):
                db.run("DELETE FROM entries WHERE id=? AND project=? AND status='Draft'",(row["id"],pid))

VIEWS={"room":"Room","floor":"Floor","trade":"Trade / category","code":"Cost code","supplier":"Supplier","status":"Pricing status","type":"Cost type"}

def takeoff(groups,mode,only=""):
    buckets=defaultdict(list)
    for r in groups:
        d=r["data"]
        if only and only!=d.get("room_id"):
            continue
        room=d.get("room") or "General construction"
        for i,line in enumerate(d["lines"]):
            status="Missing quantity" if not line.get("quantity") else "Missing price" if line.get("price") is None else (
                "Quoted" if line.get("quote_id") else "Catalog" if line.get("catalog_id") else "Estimated")
            key={"room":room,"floor":room.split(" / ")[0],"trade":d.get("category"),"code":line.get("code"),
                 "supplier":line.get("vendor"),"status":status,"type":line.get("cost_type")}.get(mode)
            buckets[key or "Unassigned"].append(dict(rid=r["id"],index=i,line=line,room=room,trade=d.get("category"),
                                                       status=status,title=r["title"]))
    result=[]
    for name,items in sorted(buckets.items(),key=lambda p:natural(p[0])):
        units=defaultdict(Decimal)
        for item in items:
            line=item["line"]
            if line.get("unit") and line.get("quantity"):
                units[line["unit"]]+=Decimal(line["quantity"])
        result.append(dict(name=name,lines=items,units={k:format(v,"f") for k,v in units.items()},
                           cost=sum(i["line"]["total"] for i in items)))
    return result


def config_stamp(state,room):
    return version([room["inputs"],room["parts"],room["shower"],room["heated"],
                    {k:finish(state,room,k) for k in FINISHES}])
