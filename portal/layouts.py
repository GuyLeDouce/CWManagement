"""Company starters. Only explicit application writes project drafts."""
from .source_data import source, apply_source
from .domain import entries, insert, integer_money, workspace

FAMILIES = {"estimate": "Cost catalog", "spec": "Specs & selections", "schedule": "Schedule"}
DESIGN = ["Site visit", "Site constraints and survey", "Initial design and budget",
          "Revision meeting and budget impact", "Design review 1", "Design review 2",
          "Design review 3", "Final drawing sign-off"]
BUILD = ["0100 Permits and engineering", "0200 Site services", "0300 Excavation and septic",
         "0400 Foundation", "0500 Framing", "0540 Windows and doors", "0600 Exterior",
         "0700 Mechanical", "0730 Electrical", "0800 Insulation", "0900 Flooring", "1000 Trim"]
ROOMS = {"1000 Lower floor": ["Recreation", "Bedroom", "Bath"],
         "2000 Main floor": ["Entry", "Great room", "Kitchen", "Dining", "Primary bedroom", "Main bath", "Stairs"],
         "3000 Upper floor": ["Landing", "Bedroom", "Bath"]}


def layouts(db, kind):
    if kind not in FAMILIES:
        return {}
    design = workspace() == "design"
    if kind == "schedule":
        choices = {"Design reviews": DESIGN} if design else {
            "Preconstruction": ["Confirm scope", "Permit submission", "Trade coordination", "Mobilization"],
            "Construction sequence": BUILD + ["Cabinetry", "Final finishes", "Deficiency review", "Handover"]}
    elif kind == "estimate":
        choices = {"Design services": DESIGN} if design else {"Construction cost codes": BUILD}
    elif design:
        choices = {"Design services": DESIGN, "Garage design": ["Site restrictions", "Garage layout", "Exterior elevations"]}
    else:
        choices = {"Preconstruction": ["Survey", "Permit requirements", "Site access"],
                   "Construction specifications": BUILD,
                   "Garage construction": ["Foundation slab", "Overhead doors", "Garage electrical"],
                   "Cabinetry and countertops": ["Cabinet finish", "Hardware", "Countertop material"]}
        for floor, rooms in ROOMS.items():
            choices[floor] = [f"{room} | {item}" for room in rooms for item in ("Flooring", "Wall finish", "Lighting")]
    result = {name: (name, lines, "") for name, lines in choices.items()}
    for template in entries(db, kind="template"):
        data = template["data"]
        if data["template_type"] == FAMILIES[kind]:
            raw = data.get("tasks" if kind == "schedule" else "categories", "")
            result[template["id"]] = (template["title"], [x.strip() for x in raw.splitlines() if x.strip()], template["body"])
    if kind == "schedule":
        for n, template in enumerate(source(db,"schedules")):
            if isinstance(template,dict) and template["tasks"]:
                result[f"schedule-{n}"] = (template["name"],[task["title"] for task in template["tasks"]],"")
    if kind in {"spec","estimate"}:
        for n, template in enumerate(source(db,"specs")):
            result[f"source-{n}"] = (template["name"], [item[1] for item in template["items"]],
                "Imported scope · Quantities start blank. Review notes, unmatched costs and pricing before publishing.")
    return result


def apply_layout(db, pid, author, kind, key):
    if kind=="schedule" and key.startswith("schedule-"):
        n = int(key.split("-")[1])
        schedules = source(db,"schedules")
        if not 0<=n<len(schedules) or not isinstance(schedules[n],dict):
            raise ValueError("Choose a schedule with tasks.")
        existing = {r["data"].get("layout_row"):r["id"] for r in entries(db,pid,kind)}
        ids = []
        count = 0
        for i,task in enumerate(schedules[n]["tasks"]):
            token = key+"/"+task["id"]
            if token not in existing:
                data = dict(sequence=i,layout_row=token,workdays=task["workdays"],milestone="",start="",finish="",
                            predecessors=[ids[j-1] for j in task["after"]])
                existing[token] = insert(db,pid,kind,task["title"],author,data=data,audience="shared" if task.get("show") else "internal")
                count += 1
            ids.append(existing[token])
        return count
    if key.startswith("source-"):
        return apply_source(db,pid,author,kind,key)
    choice = layouts(db, kind).get(key)
    if not choice or not 1 <= len(choice[1]) <= 150:
        raise ValueError("Choose a template with 1–150 items.")
    name, lines, body = choice
    existing = {r["data"].get("layout_row"): r["id"] for r in entries(db, pid, kind)}
    previous = None
    count = 0
    for index, raw in enumerate(lines):
        token = f"{key}/{index}"
        if token in existing:
            previous = existing[token]
            continue
        parts = [part.strip() for part in raw.split("|")]
        title = parts[0]
        data = dict(layout_row=token, sequence=index)
        if kind == "schedule":
            data.update(predecessors=[previous] if previous else [], milestone="", start="", finish="")
        elif kind == "spec":
            room = ""
            if len(parts) > 1:
                room, title = parts[:2]
            data.update(category=name, room=room, type="Selection" if room else "Specification",
                        allowance=0, lines=[], options=[], due="", client_notes="", trade_notes="")
        else:
            amount = integer_money(parts[2]) if len(parts) > 2 else 0
            line = dict(name=title, quantity="", unit=parts[1] if len(parts)>1 else "",
                        code=title.split(" ")[0], price=amount, total=0)
            data.update(category=title, pricing="Markup", rate=0, lines=[line], cost=0, sell=0)
        if not title:
            raise ValueError("Every template row needs a title.")
        previous = insert(db, pid, kind, title[:180], author, body=body, data=data)
        count += 1
    return count
