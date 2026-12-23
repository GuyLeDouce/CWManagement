import hashlib
import hmac
import io
import json
import os
import re
import secrets
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from .auth import bp, check_configured_smtp, consume_rate, digest, issue_token, seed_owner, valid_email, verify_csrf
from .catalog import (AUDIENCES, COMPANY, COMPANY_FIELDS, CREW, DESIGN_OUTLINE, FIELDS, FINANCE,
                      LABELS, MANAGEMENT, MILESTONES, NAV, PARTNERS, PHASES, ROLES, may_create, tabs)
from .db import URL, database, initialize
from .domain import (create_draw_schedule, draft_invoice, entries, entry, finance_view, insert,
                     integer_money, milestone_amounts, money, now, prorate, uid, update, visible)
from .domain import SCOPED, account as record_account
from .layouts import apply_layout, layouts, FAMILIES
from .estimating import FEES, calculate, price_line, quantity, material_allowance
from .pdf_export import proposal_pdf
from .weather import latest_observation
from .time_cost import cost_hours

app = Flask(__name__)
app.secret_key = os.getenv("APP_SECRET") or os.getenv("SECRET_KEY") or secrets.token_hex(32)
PRODUCTION = bool(os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("CEDAR_PRODUCTION"))
if PRODUCTION and (not URL or not (os.getenv("APP_SECRET") or os.getenv("SECRET_KEY"))):
    raise RuntimeError("The production portal requires DATABASE_URL and APP_SECRET.")
if PRODUCTION:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(MAX_CONTENT_LENGTH=26 * 1024 * 1024, MAX_FORM_PARTS=30000, MAX_FORM_MEMORY_SIZE=6 * 1024 * 1024,
                  SESSION_COOKIE_SECURE=PRODUCTION, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=43200)
app.register_blueprint(bp)
from . import price_checker
app.register_blueprint(price_checker.bp)
initialize()
seed_owner()
check_configured_smtp(app.logger)

@app.url_defaults
def keep_space(endpoint, values):
    if "pid" in values and getattr(g, "space", None) == "design" and endpoint not in {"authorize","manage_project"}:
        values.setdefault("space", "design")

@app.before_request
def load_user():
    g.space = "design" if request.args.get("space") == "design" and request.endpoint not in {"authorize","manage_project","create_project","company"} else "build"
    if request.endpoint in {"static", "health", "website_lead"}:
        return
    g.app_logger = app.logger
    g.user = None
    if request.method == "POST":
        verify_csrf()
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
        session.permanent = True
    if session.get("uid"):
        with database() as db:
            account = db.one("SELECT id,email,name,role,password FROM users WHERE id=? AND disabled=0", (session["uid"],))
            if account and account["password"] and hmac.compare_digest(digest(account.pop("password")), session.get("auth", "")):
                g.user = account
                args = request.view_args or {}
                if args.get("pid") and account["role"]=="client":
                    g.guest=operations.state(db,args["pid"]).get("authority",{}).get(account["id"])=="Guest"
                    if g.guest and request.method=="POST":abort(403)
                if args.get("identifier") and args.get("pid"):
                    record = entry(db, args["identifier"], args["pid"])
                    if record["kind"] in SCOPED:
                        g.space = record_account(record)
    if not g.user and not (request.endpoint=="bid_reply" or request.blueprint == "auth" or request.endpoint=="help_page"):
        if request.endpoint=="detail" and request.method=="GET":
            session["record_after_login"]={key:request.view_args[key] for key in ("pid","identifier")}
        return redirect(url_for("auth.login"))

@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "media-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response

@app.context_processor
def shared():
    return {"labels": LABELS, "roles": ROLES, "nav": NAV, "role_tabs": tabs, "money": money,
            "milestones": MILESTONES, "csrf": session.get("csrf"), "audiences": AUDIENCES,
            "is_management": bool(g.get("user") and g.user["role"] in MANAGEMENT)}

@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(429)
def page_error(error):
    return render_template("error.html", code=error.code, message=error.description), error.code

@app.get("/api/health")
def health():
    with database() as db:
        db.one("SELECT COUNT(*) AS total FROM projects")
    return jsonify(status="ok", service="cedar-winds-portal")

def project_access(db, project_id):
    project = db.one("SELECT * FROM projects WHERE id=?", (project_id,))
    if not project:
        abort(404)
    if g.user["role"]=="field":
        if not workspaces.field_access(db,project):abort(404)
    elif g.user["role"] not in {"owner", "operations"} and not db.one(
        "SELECT uid FROM members WHERE project=? AND uid=?", (project_id, g.user["id"])
    ):
        abort(404)
    if g.user["role"]=="client" and request.method=="POST":
        if operations.state(db,project_id).get("authority",{}).get(g.user["id"])=="Guest":abort(403)
        if project["phase"] in ("Handover","Warranty","Complete") and request.endpoint in ("record_action","form_record") and (request.view_args or {}).get("kind") not in ("warranty","message","photo"):abort(403)
    if request.method=='POST' and request.endpoint in ('worksheet','ofc_workspace','apply_pricing','build_guide','build_stages','footing_takeoff','plan_takeoff','room_home','remove_scope','apply_starter'):
        db.lock(project_id)
        dc.check_ofc(dc.flow_for(db,project_id))
    return project

def decision_clients(db,pid):
    authority=operations.state(db,pid).get("authority",{})
    return [m for m in people(db,pid) if m["role"]=="client" and authority.get(m["id"])!="Guest"]

def people(db, project_id):
    return db.all("SELECT u.id,u.name,u.role FROM users u JOIN members m ON m.uid=u.id "
                  "WHERE m.project=? AND u.disabled=0 ORDER BY u.name", (project_id,))

def require_role(allowed):
    if g.user["role"] not in allowed:
        abort(403)

def read_text(key, limit=12000):
    return request.form.get(key, "").strip()[:limit]

def read_title(key="title"):
    value = read_text(key, 180)
    if not value:
        raise ValueError("Enter a title or name.")
    return value

def validated_date(value):
    if value:
        date.fromisoformat(value)
    return value

def fields_for(kind):
    return FIELDS.get(kind, COMPANY_FIELDS.get(kind, []))

def select_rows(db, kind, project, values):
    reference = kind.removesuffix("_multi")
    result = {row["id"]: row for row in entries(db, project, reference)}
    if any(value not in result for value in values):
        raise ValueError("Select records from this project.")
    return list(dict.fromkeys(values))

def read_list(key, mode):
    raw = request.form.getlist(key)
    if len(raw) > 3500:
        raise ValueError("A record can have up to 3500 rows.")
    data = []
    columns = {k: request.form.getlist(key + "_" + k) for k in
               ("quantity","price","unit","code","cost_type","catalog_id")}
    for number, value in enumerate(raw):
        name = value.strip()[:500]
        if not name:
            continue
        if mode == "lines":
            quantities = columns["quantity"]
            rates = columns["price"]
            value = quantities[number] if number < len(quantities) else "1"
            quantity = read_decimal(value or "0")
            price = integer_money(rates[number]) if number < len(rates) and rates[number] else None
            extra = {k: columns[k][number][:300] if number < len(columns[k]) else ""
                     for k in ("unit","code","cost_type","catalog_id")}
            data.append({**extra, "name": name, "quantity": format(quantity,"f") if value else "", "price": price,
                         "total": int((quantity * (price or 0)).quantize(Decimal(1), rounding="ROUND_HALF_UP"))})
        else:
            prices = request.form.getlist(key + "_price")
            texts = request.form.getlist(key + "_description")
            options = request.form.getlist(key + "_cost")
            pictures = request.form.getlist(key + "_image")
            value = prices[number] if number < len(prices) else ""
            cost_lines = []
            for line in (options[number].splitlines() if number < len(options) else [])[:150]:
                label, separator, amount = line.rpartition("|")
                if not separator or not label.strip():
                    raise ValueError("Option cost lines use one label | amount per line.")
                cost_lines.append({"name": label.strip()[:180], "total": integer_money(amount.strip())})
            data.append({"name": name, "price": integer_money(value) if value else None,
                         "description": texts[number][:3000] if number < len(texts) else "",
                         "cost_lines": cost_lines, "image": pictures[number] if number < len(pictures) else ""})
    return data

def read_decimal(raw):
    try:
        qty = Decimal(raw or "1")
        if not qty.is_finite() or qty < 0 or qty > 1_000_000:
            raise ValueError
        return qty.quantize(Decimal("0.0001")).normalize()
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid quantity.")

def design_agreement(db,pid):
    proposals=[r for r in entries(db,pid,"proposal",space="design")
               if r["data"].get("type")=="Design Services Proposal"]
    return next((r for status in ("Draft","Issued","Signed") for r in proposals if r["status"]==status),None)

def design_rates(db):
    return source(db,"design_rates") or {"fee":150000,"continuation":850000}

def stage_amount(value):
    if not str(value).strip():
        raise ValueError("Enter both fees. Use zero to waive a fee.")
    amount=integer_money(value)
    if amount<0:
        raise ValueError("Fees cannot be negative.")
    return amount

def read_fields(db, kind, project, old=None):
    payload = dict(old or {})
    for key, label, mode, options in fields_for(kind)+(lead_fields(db) if kind=="lead" else []):
        value = read_text(key)
        if mode in {"money", "percent"}:
            value = integer_money(value)
            if mode == "percent" and not 0 <= value <= 10000:
                raise ValueError(f"{label} must be between 0 and 100.")
        elif mode == "integer":
            value = int(value or (1 if key == "signatures" else 0))
            if not 0 <= value <= 100_000:
                raise ValueError(f"Enter a valid value for {label}.")
        elif mode in {"lines", "options"}:
            value = read_list(key, mode)
        elif mode in {"date", "datetime-local"}:
            if mode == "date":
                validated_date(value)
        elif mode == "select":
            if key=="treatment" and not value:
                value="Automatic"
            if value not in options:
                raise ValueError(f"Choose {label.lower()}.")
        elif mode in {"spec", "bid", "po", "estimate_multi", "spec_multi", "schedule_multi", "plan_multi"}:
            valid = select_rows(db, mode, project, [v for v in request.form.getlist(key) if v])
            value = valid if mode.endswith("_multi") else (valid[0] if valid else "")
        elif mode == "milestone" and value not in {"", *(str(i) for i in range(len(MILESTONES)))}:
            raise ValueError("Choose a valid milestone.")
        payload[key] = value
    if kind=="proposal" and payload["type"]=="Design Services Proposal":
        if read_text("program_editor"):
            payload["program"]=design_program.parse(db)
            if not payload.get("sections"):raise ValueError("Include the preliminary design scope.")
        rates=design_rates(db)
        payload["fee"]=0 if read_text("waive_visit")=="yes" else stage_amount(request.form.get("fee",rates["fee"]/100))
        payload["continuation"]=stage_amount(request.form.get("continuation",payload.get("continuation",rates["continuation"])/100))
    if kind=="proposal" and "order" in request.form:
        payload["room_order"]=read_text("order")=="room"
    if kind == "proposal" and "space" in request.args and (payload["type"] == "Opinion of Forecasted Costs") != (g.space == "build"):
        raise ValueError("Choose a proposal for the current workspace.")
    if kind == "schedule" and g.space == "design" and payload.get("milestone"):
        raise ValueError("Use Build to schedule draws.")
    if kind in {"spec","estimate","change"}:
        catalog = source(db,"catalog")
        vendor_options=None
        for line in payload.get("lines",[]):
            idx = line.get("catalog_id","")
            if idx.startswith('mi:') and kind=='estimate':
                if vendor_options is None:vendor_options=price_checker.estimate_options(db)
                if idx not in vendor_options:raise ValueError('Reload the material list.')
                line['tags']='Material Items'
            if idx.startswith('pc:') and g.user['role'] in MANAGEMENT:
                if vendor_options is None:vendor_options=price_checker.estimate_options(db)
                option=vendor_options.get(idx)
                if option and option['name']==line['name'] and option['unit']==line['unit']:
                    line.update(vendor=option['vendor'],tags='Price Checker')
                else:line['catalog_id']=''
            if idx.isdecimal() and len(idx)<8 and int(idx)<len(catalog):
                origin = catalog[int(idx)]
                if origin[0] == line["name"]:
                    line.update(vendor=origin[5],tags=origin[6])
                else:
                    line["catalog_id"] = ""
    if kind == "spec":
        for option in payload["options"]:
            picture_id = option["image"]
            if picture_id:
                picture = entry(db, picture_id, project)
                if picture["kind"] != "photo" or not picture["data"].get("media", "").startswith("image/"):
                    raise ValueError("Choose a photo from this project.")
        for option in payload["options"]:
            if option["cost_lines"] and option["price"] is None:
                option["price"] = sum(line["total"] for line in option["cost_lines"])
    if kind == "estimate":
        calculate(payload)
    if kind in {"change","spec","estimate"} and not payload.get("room_id") and any(l["price"] is None and Decimal(l["quantity"] or 0) for l in payload.get("lines",[])):
        raise ValueError("Enter a unit cost for each quantity.")
    if kind == "change":
        if payload["lines"]:
            payload["estimate_amount"] = sum(line["total"] for line in payload["lines"])
        subtotal = payload["estimate_amount"]
        payload["total"] = subtotal + prorate(subtotal, payload["tax"])
    return payload

def set_record_visibility(db, project, kind):
    role = g.user["role"]
    partner = read_text("partner", 80)
    if partner and not any(member["id"] == partner for member in people(db, project)):
        raise ValueError("Choose someone assigned to this project.")
    if role == "client":
        return ("client", partner if kind == "todo" else None)
    if role in CREW | PARTNERS:
        return "internal", None
    audience = read_text("audience")
    if kind in {"estimate", "bill", "inventory"}:
        audience = "management"
    if kind in {"proposal", "change", "warranty"}:
        audience = "client"
    if kind in {"bid", "po"}:
        audience = "assigned"
    if audience not in AUDIENCES:
        audience = "internal"
    if audience == "assigned" and not partner:
        raise ValueError("Select the partner who will receive this item.")
    return audience, partner

def item_options(db, project, kind):
    refs = {field[2].removesuffix("_multi") for field in fields_for(kind)} & {"spec", "schedule", "estimate", "bid", "po", "plan"}
    result = {ref: [{"id": row["id"], "title": ((row["data"].get("room") or "")+" · " if row["data"].get("room") else "")+row["title"]} for row in entries(db, project, ref)
                    if visible(row, g.user) and (ref != "plan" or row["status"] == "Published"
                        and row["audience"] in {"client", "shared"})] for ref in refs}
    if kind == "spec":
        result["pictures"] = [row for row in entries(db, project, "photo")
                              if row["data"].get("media", "").startswith("image/") and row["status"] == "Published"]
    return result

def project_defaults(db, pid):
    record = db.one("SELECT payload FROM project_defaults WHERE project=?", (pid,))
    return json.loads(record["payload"]) if record else {"categories": [], "pricing": "Markup", "rate": 0}

from . import workspaces, design_program, design_control as dc, design_terms
design_program.install(app,project_access)

@app.get("/find")
def find_records():
    q=request.args.get("q","").strip()[:80]
    with database() as db:
        results=[dict(label=p["name"],hint=p["phase"],url=url_for("project_home",pid=p["id"],space="all"))
                 for p in workspaces.projects_for(db) if q.casefold() in (p["name"]+" "+(p["address"] or "")).casefold()]
        if len(q)>=2:
            for r in workspaces.project_rows(db,sorted(tabs(g.user["role"])),q):
                results.append(dict(label=r["title"],hint=r["project_name"]+" · "+LABELS[r["kind"]],
                                    url=url_for("detail",pid=r["project"],identifier=r["id"])))
                if len(results)>=60:
                    break
    return jsonify(results)

@app.get("/")
def portfolio():
    with database() as db:
        projects=workspaces.projects_for(db)
        if len(projects)==1 and g.user["role"] not in MANAGEMENT and "list" not in request.args:
            return redirect(url_for("project_home",pid=projects[0]["id"],space="all"))
        items=list(workspaces.project_rows(db,["todo","proposal","change","spec","photo","bid","po","warranty"]))
        queue=workspaces.priorities(items)
        briefing=desk.briefing(db,projects)
        covers={}
        for r in items:
            if workspaces.cover([r]):
                covers.setdefault(r["project"],r)
        leads = entries(db, kind="lead") if g.user["role"] in COMPANY else []
        templates = entries(db, kind="template") if g.user["role"] in COMPANY else []
    return render_template("portfolio.html", projects=projects, leads=leads, templates=templates, briefing=briefing,queue=queue, covers=covers, today=now()[:10],
                           may_create_project=g.user["role"] in COMPANY, phases=PHASES)

def new_project(db, name, address, due, closeout, template=None):
    identifier = uid()
    if closeout < 0:
        raise ValueError("The move-in amount must be zero or higher.")
    db.run("INSERT INTO projects(id,name,address,phase,due,closeout,created) VALUES(?,?,?,?,?,?,?)",
           (identifier, name, address, "Design", due, closeout, now()))
    db.run("INSERT INTO members VALUES(?,?)", (identifier, g.user["id"]))
    create_draw_schedule(db, identifier, g.user["id"])
    if template:
        defaults = {"categories": [line.strip() for line in template["data"].get("categories", "").splitlines() if line.strip()],
                    "pricing": "Markup", "rate": 0}
        db.run("INSERT INTO project_defaults VALUES(?,?)", (identifier, json.dumps(defaults)))
        for task in template["data"].get("tasks", "").splitlines():
            if task.strip():
                insert(db, identifier, "schedule", task.strip()[:180], g.user["id"])
    return identifier

@app.post("/projects")
def create_project():
    require_role(COMPANY)
    try:
        with database(write=True) as db:
            template = entry(db, read_text("template")) if read_text("template") else None
            if template and (template["kind"] != "template" or template["data"].get("template_type") != "Project"):
                abort(400)
            pid = new_project(db, read_title("name"), read_text("address", 350), validated_date(read_text("due")),
                              integer_money(read_text("closeout") or 10000), template)
        return redirect(url_for("project_home", pid=pid))
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("portfolio"))

def allowed_entry(db, pid, identifier):
    row = entry(db, identifier, pid)
    if not visible(row, g.user):
        abort(404)
    if row["parent"] and row["kind"] in {"file", "photo"}:
        linked = entry(db, row["parent"], pid)
        if not visible(linked, g.user):
            abort(404)
    return row

@app.get("/p/<pid>")
def project_home(pid):
    with database() as db:
        project = project_access(db, pid)
        role = g.user["role"]
        overview=request.args.get("space")=="all"
        rows=[r for r in entries(db,pid,space="all" if overview else g.space) if visible(r,g.user)]
        rows=[r for r in rows if not (r["parent"] and r["kind"] in {"file","photo"}) or visible(entry(db,r["parent"],pid),g.user)]
        schedule=sorted((r for r in rows if r["kind"]=="schedule" and r["status"] in {"Published","Complete"}
                         and r["data"].get("milestone") in (None,"")),key=lambda r:r["data"].get("start") or "9999")
        panel=desk.project_data(db,project,rows)
        design_stage=rooms.get(db,pid).get('design_flow',{}).get('status') if role in MANAGEMENT|{'client'} else None
        first_selection=design_program.selection(db,pid)
        reminders=[]
        if role in MANAGEMENT|{'client'} and (design_stage or project['phase']=='Design' or g.space=='design'):
            f=dc.flow_for(db,pid)
            inv=next((r for r in entries(db,pid,'invoice',space='design') if r['id']==f.get('invoice')),None)
            da=design_agreement(db,pid)
            reminders=dc.alerts(f,inv,dc.settled(inv),role in MANAGEMENT,first_selection,da)
        agreement=design_agreement(db,pid) if may_create(role,"proposal") and (project["phase"]=="Design" or g.space=="design") else None
        actions=workspaces.priorities(rows)
        updates = [row for row in rows if row["kind"] in {"log", "message"}][:4]
        photos = [row for row in rows if row["kind"] == "photo"][:4]
        combined = finance_view(db, pid, "all")[1] if "finance" in tabs(role) else None
        finances = finance_view(db, pid)[1] if "finance" in tabs(role) else None
        settings = settings_values(db)
    return render_template("home.html", reminders=reminders,first_selection=first_selection,agreement=agreement,can_design=may_create(role,"proposal"),panel=panel,design_stage=design_stage,project=project, finance=combined if overview else finances, combined=combined, schedule=schedule,
                           stock=[r for r in rows if r["kind"]=="inventory"][:5],partner_records=[r for r in rows if r["kind"] in {"bid","po"}][:8],overview=overview,cover=workspaces.cover(rows),shortcuts=workspaces.shortcuts(pid),
                           today=now()[:10],
                           actions=actions, updates=updates, photos=photos,
                           may_authorize=role in settings["construction_roles"],
                           early_due=bool(project["due"] and project["due"] <= now()[:10] and not project["construction_authorized"]))

@app.route("/p/<pid>/manage", methods=["GET", "POST"])
def manage_project(pid):
    require_role({"owner", "operations", "pm", "admin"})
    with database(write=request.method == "POST") as db:
        project = project_access(db, pid)
        if request.method == "POST":
            db.lock(pid)
            project = project_access(db, pid)
            try:
                if read_text("intent") == "member":
                    user_id = read_text("user")
                    if not db.one("SELECT id FROM users WHERE id=? AND disabled=0", (user_id,)):
                        raise ValueError("Choose an active account.")
                    db.run("INSERT INTO members VALUES(?,?) ON CONFLICT DO NOTHING", (pid, user_id))
                elif read_text("intent") == "remove":
                    db.run("DELETE FROM members WHERE project=? AND uid=?", (pid, read_text("user")))
                else:
                    phase = read_text("phase")
                    closeout = integer_money(read_text("closeout"))
                    if phase not in PHASES or closeout < 0:
                        raise ValueError("Choose a valid phase and move-in amount.")
                    if phase in PHASES[2:] and not project["construction_authorized"]:
                        raise ValueError("Authorize construction from the project overview first.")
                    if finance_view(db, pid)[0] and closeout != project["closeout"]:
                        raise ValueError("The move-in amount is locked by the acknowledged OFC.")
                    name, address, new_due = read_title("name"), read_text("address", 350), validated_date(read_text("due"))
                    defaults = project_defaults(db, pid)
                    if g.user["role"] in FINANCE:
                        pricing, rate = read_text("pricing") or defaults["pricing"], integer_money(read_text("rate"))
                        if pricing not in {"Markup", "Margin"} or rate < 0 or (pricing == "Margin" and rate >= 10000):
                            raise ValueError("Choose a valid default markup or margin.")
                        defaults.update(pricing=pricing, rate=rate)
                    latitude, longitude = read_text("latitude"), read_text("longitude")
                    if latitude or longitude:
                        lat, lon = float(latitude), float(longitude)
                        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                            raise ValueError("Enter valid project coordinates.")
                        db.run("INSERT INTO project_locations VALUES(?,?,?) ON CONFLICT(project) DO UPDATE SET "
                               "latitude=excluded.latitude,longitude=excluded.longitude", (pid, lat, lon))
                    else:
                        db.run("DELETE FROM project_locations WHERE project=?", (pid,))
                    db.run("UPDATE projects SET name=?,address=?,phase=?,due=?,closeout=? WHERE id=?",
                           (name, address, phase, new_due, closeout, pid))
                    db.run("INSERT INTO project_defaults VALUES(?,?) ON CONFLICT(project) DO UPDATE SET payload=excluded.payload",
                           (pid, json.dumps(defaults)))
                flash("Project saved.", "success")
            except ValueError as error:
                flash(str(error), "error")
            return redirect(url_for("manage_project", pid=pid))
        members = people(db, pid)
        accounts = db.all("SELECT id,name,role FROM users WHERE disabled=0 ORDER BY name")
        location = db.one("SELECT * FROM project_locations WHERE project=?", (pid,)) or {}
        defaults = project_defaults(db, pid)
    return render_template("manage.html", can_reset=g.user["role"] in sandbox_reset.ROLES and sandbox_reset.eligible(project), project=project, members=members, accounts=accounts, phases=PHASES, location=location, defaults=defaults, can_price=g.user["role"] in FINANCE)

@app.post("/p/<pid>/authorize")
def authorize(pid):
    with database(write=True) as db:
        project_access(db, pid)
        db.lock(pid)
        require_role(settings_values(db)["construction_roles"])
        if not finance_view(db, pid)[0]:
            flash("Acknowledge the OFC before authorizing construction.", "error")
        else:
            db.run("UPDATE projects SET construction_authorized=?,authorized_by=?,phase=? "
                   "WHERE id=? AND construction_authorized IS NULL", (now(), g.user["id"], "Construction", pid))
    return redirect(url_for("project_home", pid=pid))

def settings_values(db):
    saved = db.one("SELECT value FROM settings WHERE key='portal'")
    return json.loads(saved["value"]) if saved else {"construction_roles": ["owner", "operations", "pm"]}

@app.get("/p/<pid>/t/<kind>")
def module(pid, kind):
    if kind not in tabs(g.user["role"]):
        abort(404)
    with database() as db:
        project = project_access(db, pid)
        rows = [row for row in entries(db, pid, kind) if visible(row, g.user)]
        rows = [row for row in rows if not row["parent"] or kind not in {"file", "photo"}
                or visible(entry(db, row["parent"], pid), g.user)]
        first_selection=design_program.selection(db,pid) if kind=="spec" else None
        stages={}
        if kind == "schedule" and g.space=='build':
            for r in entries(db,pid,'schedule'):
                d=r['data']
                if d.get('stage') and r['status'] in ('Published','Complete') and d.get('start') and g.user['role'] in MANAGEMENT|{'client'}:
                    stages.setdefault(d['stage'],[]).extend([d['start'],d.get('finish') or d['start']])
        if kind == "schedule":
            rows.sort(key=lambda row: (row["data"].get("start") or "9999", row["data"].get("milestone") or "9"))
        elif kind == "spec":
            rows.sort(key=lambda row: (row["data"].get("category") or "General", row["title"]))
        finance = finance_view(db, pid)[1] if kind in {"finance", "budget", "invoice"} else None
        partners={m["id"]:m["name"] for m in people(db,pid)} if kind=="bid" and g.user["role"] in MANAGEMENT else {}
        uncovered=[]
        if kind=="bid" and g.user["role"] in FINANCE:
            covered={i for r in rows if r["status"] not in {"Closed","Voided"} for i in r["data"].get("estimate_ids",[])}
            uncovered=[r for r in entries(db,pid,"estimate") if r["id"] not in covered]
        starters = layouts(db, kind) if g.user["role"] in MANAGEMENT else {}
        starters = dict(sorted(starters.items(),key=lambda pair:natural(pair[1][0])))
        if kind in {"estimate","schedule"}:
            rows.sort(key=lambda r: (r["data"].get("start") or "9999", r["data"].get("sequence", 999)))
        applied={}
        if kind=="spec" and g.user["role"] in MANAGEMENT:
            for row in rows:
                key=spec_template(row)
                if key:
                    name=row["data"].get("source_name") or starters.get(key,(row["data"].get("category") or key,))[0]
                    group=applied.setdefault(key,dict(name=name,total=0,drafts=0))
                    group["total"]+=1
                    group["drafts"]+=int(row["status"]=="Draft")
        budget = budget_totals(db, pid) if kind == "budget" else []
    mode=request.args.get("by","")
    if kind=="spec" and g.space=="build":
        for r in rows:
            r["display_room"]=r["data"].get("room") or "General construction"
        if not mode and any(r["data"].get("room_id") for r in rows):
            mode="room"
    return render_template("module.html",first_selection=first_selection,stages=stages,views=rooms.VIEWS,mode=mode,takeoff=rooms.takeoff(rows,mode) if kind=="estimate" and mode in rooms.VIEWS else [], applied=applied, editable=lambda r: g.user["role"] in MANAGEMENT and may_create(g.user["role"],r["kind"]) and can_edit_record(r), project=project, kind=kind, rows=rows, finance=finance, budget=budget, starters=starters,partners=partners,uncovered=uncovered,
                           may_create=may_create(g.user["role"], kind), may_invoice=g.user["role"] in FINANCE)

def budget_totals(db, pid):
    totals = defaultdict(lambda: {"original": 0, "changes": 0, "open": 0, "actual": 0, "committed": 0})
    baseline, _ = finance_view(db, pid)
    if baseline:
        for group in baseline["data"]["snapshot"].get("budget_groups", []):
            totals[group["category"]]["original"] += group["cost"]
    if g.space == "design":
        for r in entries(db, pid, "proposal"):
            if r["status"] == "Signed":
                for group in r["data"]["snapshot"].get("budget_groups", []):
                    totals[group["category"]]["original"] += group["cost"]
    orders = {}
    matches = defaultdict(int)
    for row in entries(db, pid):
        data = row["data"]
        category = data.get("category") or "Unallocated"
        if row["kind"] == "change" and row["status"] == "Accepted":
            totals[category]["changes"] += data.get("internal_delta",0)
        if row["kind"] == "po" and row["status"] in {"Issued", "Acknowledged", "Delivered"}:
            orders[row["id"]] = (category, data["amount"])
            totals[category]["committed"] += data["amount"]
        if row["kind"]=="inventory" and g.space=="build":totals[category]["actual"]+=data.get("stock_cost",0)
        if row["kind"] == "bill" and row["status"] == "Posted":
            totals[category]["actual"] += data["amount"]
            if data.get("po_id"):
                matches[data["po_id"]] += data["amount"]
    for identifier, (category, value) in orders.items():
        totals[category]["open"] += max(0, value - matches[identifier])
    if g.space=='build':
        for t in controls.ledger(db,pid)['transfers']:
            if t['from']:totals[t['from']]['changes']-=t['amount']
            totals[t['to']]['changes']+=t['amount']
    return sorted(totals.items())

ASSET_TYPES = {
    ".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".docx": "application/octet-stream", ".xlsx": "application/octet-stream",
}

def store_asset(db, identifier, uploaded, kind):
    filename = secure_filename(uploaded.filename)
    extension = os.path.splitext(filename)[1].lower()
    mime = ASSET_TYPES.get(extension)
    if not mime or (kind == "photo" and not mime.startswith(("image/", "video/"))):
        raise ValueError("Choose a supported PDF, Office document, image, or video for this section.")
    content = uploaded.read(25 * 1024 * 1024 + 1)
    if not content or len(content) > 25 * 1024 * 1024:
        raise ValueError("Files must be between 1 byte and 25 MB.")
    signatures = {".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8",
                  ".jpeg": b"\xff\xd8", ".docx": b"PK", ".xlsx": b"PK", ".webm": b"\x1a\x45\xdf\xa3"}
    if extension in signatures and not content.startswith(signatures[extension]):
        raise ValueError("The file content does not match its extension.")
    if extension == ".webp" and not (content.startswith(b"RIFF") and content[8:12] == b"WEBP"):
        raise ValueError("Invalid WebP file.")
    if extension in {".mp4", ".mov"} and content[4:8] not in {b"ftyp", b"moov", b"mdat", b"wide"}:
        raise ValueError("Invalid video file.")
    db.run("INSERT INTO assets VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
           "filename=excluded.filename,mime=excluded.mime,content=excluded.content", (identifier, filename, mime, content))

def schedule_checks(db, project, data, identifier=None, partner=None):
    if data.get("progress",0) > 99:
        raise ValueError("Use Mark complete for 100% so predecessors and milestones are checked.")
    if data.get("start") and data.get("workdays"):
        remaining = data["workdays"]
        cursor = date.fromisoformat(data["start"])
        if remaining > 3650 or cursor.year > 9984:
            raise ValueError("Check the task date and duration.")
        cal=rules.calendar_for(rules.config(db),rules.settings(db,project),partner)
        cal=dict(cal,closed=cal['closed']+(source(db,'holidays.'+project) or []))
        data['start']=str(rules.shift(cursor,0,cal))
        data['finish']=str(rules.shift(cursor,remaining-1,cal))
    if data.get("finish") and data.get("start") and data["finish"] < data["start"]:
        raise ValueError("Finish must be on or after the start date.")
    records = {r["id"]: r for r in entries(db, project, "schedule")}
    if data.get("milestone") and any(
        r["id"] != identifier and r["data"].get("milestone") == data["milestone"] for r in records.values()
    ):
        raise ValueError("That draw already has a schedule milestone.")
    pending = list(data.get("predecessors", []))
    seen = set()
    while pending:
        other = pending.pop()
        if other == identifier:
            raise ValueError("A schedule dependency cannot loop back to this item.")
        if other not in seen and other in records:
            seen.add(other)
            pending.extend(records[other]["data"].get("predecessors", []))

@app.route("/p/<pid>/t/<kind>/new", methods=["GET", "POST"])
@app.route("/p/<pid>/r/<identifier>/edit", methods=["GET", "POST"])
def form_record(pid, kind=None, identifier=None):
    link_record = request.args.get("parent") or read_text("parent")
    role = g.user["role"]
    try:
        with database(write=request.method == "POST") as db:
            project = project_access(db, pid)
            if request.method == "POST":
                db.lock(pid)
            row = entry(db, identifier, pid) if identifier else None
            if row:
                kind = row["kind"]
                if role not in MANAGEMENT or kind not in tabs(role):
                    abort(403)
                if kind=="estimate" and any(l.get("price_lock") or l.get("qty_lock") for l in row["data"].get("lines",[])):
                    raise ValueError("Unlock protected lines under Purchasing & costs → Takeoff before editing this group.")
                can_edit = can_edit_record(row)
                if not can_edit:
                    raise ValueError("This record is locked. Create a new revision or use its available actions.")
            if request.method=='POST' and kind=='estimate':dc.check_ofc(dc.flow_for(db,pid))
            if not may_create(role, kind):
                abort(403)
            parent = allowed_entry(db, pid, link_record) if link_record else None
            if parent and kind not in {"file", "photo"}:
                abort(400)
            if request.method == "POST":
                token=read_text("design_token")
                if token and kind=="proposal" and g.space=="design" and not row and not read_text("preview"):
                    existing=next((r for r in entries(db,pid,"proposal") if r["data"].get("design_token")==token and r["author"]==g.user["id"]),None)
                    if existing:
                        return redirect(url_for("detail",pid=pid,identifier=existing["id"]))
                title = read_title()
                body = read_text("body")
                payload = read_fields(db, kind, pid, row["data"] if row else None)
                if kind=="proposal" and payload.get("program") and read_text("preview")=="pdf":
                    preview=dict(id=identifier,title=title,data=payload,body=body)
                    issue_proposal(db,project,preview,preview=True)
                    return send_file(design_document(db,preview,project),mimetype="application/pdf",download_name="design-preview.pdf")
                if token and kind=="proposal" and g.space=="design" and not row:
                    payload["design_token"]=token
                if kind=="log" and "suggestion" in request.form:
                    task=read_text("task")
                    value=read_text("suggestion")
                    if task and task not in build_tasks(db,pid):
                        abort(400)
                    if value and (not task or not 0<=integer_money(value)<=10000):
                        raise ValueError("Choose a Build task and suggest progress between 0 and 100%.")
                    payload.update(task=task,suggestion=integer_money(value) if value else None)
                if row and row["data"].get("room_id"):
                    payload["room_id"]=row["data"]["room_id"]
                    payload["room"]=row["data"]["room"]
                if row and kind=="spec" and row["data"].get("linked_estimate"):
                    for field in ("lines","allowance"):
                        payload[field]=row["data"][field]
                if row and kind=="estimate":
                    previous=row["data"]["lines"]
                    for line,old in zip(payload["lines"],previous):
                        if line["name"]==old["name"] and line["quantity"]==old["quantity"]:
                            line.update(formula=old.get("formula",""),note=old.get("note",""))
                audience, partner = set_record_visibility(db, pid, kind)
                if kind=="bid" and row and row["data"].get("pricing_lines"):
                    for field in ("estimate_ids","target","category"):
                        payload[field]=row["data"][field]
                if kind=="bid" and not row:
                    payload["package"]=uid()
                    if payload.get("estimate_ids"):
                        payload["target"]=sum(entry(db,i,pid)["data"]["cost"] for i in payload["estimate_ids"])
                    invited=set(request.form.getlist("invite"))-{partner}
                    eligible={m["id"] for m in people(db,pid) if m["role"] in PARTNERS}
                    if not (invited|{partner})<=eligible:
                        raise ValueError("Choose assigned trade partners or suppliers for bidding.")
                    for other in invited:
                        insert(db,pid,"bid",title,g.user["id"],partner=other,audience="assigned",body=body,data=payload)
                if kind == "schedule":
                    schedule_checks(db, pid, payload, identifier, partner)
                    if row and row['data'].get('tm_task') and partner!=row['partner']:
                        raise ValueError('Assign the excavation contractor in T&M allowances.')
                    if row and row['data'].get('tm_task') and partner and audience=='internal':audience='assigned'
                    if row and row['data'].get('tm_task') and partner and audience=='client':audience='shared'
                    if row:
                        for k in ('baseline','weather_days','sequence','stage','tm_task','layout_row'):
                            if k in row['data']:payload[k]=row['data'][k]
                        if row['status']=='Published' and any(row['data'].get(k)!=payload.get(k) for k in ('start','finish')):
                            if not rules.permitted(rules.config(db),'approve'):abort(403)
                            if not any(payload.get('baseline',[])):
                                first=row['data'] if row['data'].get('start') else payload
                                payload['baseline']=[first.get('start') or '',first.get('finish') or first.get('start') or '']
                            rules.notify(db,pid,dict(row,title=title,data=payload),'change')
                if row and kind=="po" and row["data"].get("selection_ref"):
                    payload["selection_ref"]=row["data"]["selection_ref"]
                if kind == "change" and payload.get("spec_id"):
                    linked = allowed_entry(db, pid, payload["spec_id"])
                    if linked["kind"] != "spec":
                        abort(400)
                if kind == "change" and role == "client":
                    payload = {"source": "Client Requests", "total": 0}
                if kind == "message" and role in PARTNERS | CREW:
                    payload["from_role"] = role
                if kind == "log" and role not in MANAGEMENT:
                    audience = "internal"
                if row:
                    row["data"] = payload
                    update(db, row, title=title, body=body, audience=audience, partner=partner or "")
                else:
                    status = "Draft"
                    if kind in {"message", "todo", "warranty"}:
                        status = "Open"
                    if kind == "change" and role == "client":
                        status = "Requested"
                    if role not in MANAGEMENT and kind in {"log", "photo", "inventory"}:
                        status = "Published"
                    identifier = insert(db, pid, kind, title, g.user["id"], status=status, audience=audience,
                                        partner=partner, parent=link_record or None, body=body, data=payload)
                if kind=="estimate":
                    sync_scope(db,pid,entries(db,pid,"estimate"))
                upload = request.files.get("upload")
                if kind in {"file", "photo", "plan"}:
                    if upload and upload.filename:
                        store_asset(db, identifier, upload, kind)
                        if kind == "photo":
                            media = entry(db, identifier, pid)
                            media["data"]["media"] = ASSET_TYPES[os.path.splitext(secure_filename(upload.filename))[1].lower()]
                            update(db, media)
                    elif not row:
                        raise ValueError("Choose a file to upload.")
                if not row and kind in {"file","photo"}:
                    for extra in request.files.getlist("upload")[1:]:
                        extra_data=dict(payload)
                        if kind=="photo":
                            extra_data["media"]=ASSET_TYPES.get(os.path.splitext(secure_filename(extra.filename))[1].lower(),"")
                        other=insert(db,pid,kind,extra.filename[:180],g.user["id"],status=status,audience=audience,
                            partner=partner,parent=link_record or None,body=body,data=extra_data)
                        store_asset(db,other,extra,kind)
                flash("Saved.", "success")
                return redirect(url_for("detail", pid=pid, identifier=identifier))
            default = {**design_rates(db), "tax": 1300, "signatures": 1, "sections": DESIGN_OUTLINE} if kind == "proposal" else {}
            if kind == "proposal" and g.space == "build":
                default.update(tax=(source(db,f"sheet.{pid}.{g.space}") or {}).get("tax",1300),type="Opinion of Forecasted Costs", sections="Scope and allowances\nExclusions\nMilestone payments", fee=0)
            if kind == "change":
                default = {"tax": 1300}
    except ValueError as error:
        flash(str(error), "error")
        if request.method == "POST":
            if row:
                return redirect(url_for("form_record", pid=pid, identifier=identifier))
            return redirect(url_for("form_record", pid=pid, kind=kind, parent=link_record))
        return redirect(url_for("detail", pid=pid, identifier=identifier))
    with database() as db:
        members = people(db, pid)
        options = item_options(db, pid, kind)
        if kind=="log":
            options["tasks"]=build_tasks(db,pid)
        defaults = project_defaults(db, pid)
        options["categories"] = defaults["categories"]
        if role in MANAGEMENT and kind in {"spec","estimate","change"}:
            choices=price_checker.estimate_options(db) if kind=='estimate' else price_checker.rate_options(db)
            options["catalog"] = list(choices.values()) + picker(source(db,"catalog"))
        if kind == "estimate":
            default.update(pricing=defaults["pricing"], rate=defaults["rate"])
        templates = [template for template in entries(db, kind="template")
                     if template["data"].get("template_type") == ("Design proposal" if g.space == "design" else "Construction OFC")] if kind == "proposal" and not row else []
        selected_template = next((template for template in templates if template["id"] == request.args.get("template")), None)
        if selected_template:
            form_data = selected_template["data"]
            ofc = form_data["template_type"] == "Construction OFC"
            default.update(sections=form_data.get("categories", ""), homework=form_data.get("tasks", ""),
                           conditions=selected_template["body"], type="Opinion of Forecasted Costs" if ofc else "Design Services Proposal")
        if kind=="proposal" and g.space=="design":
            default.update(design_rates(db))
            quick=(row["data"].get("type")=="Design Services Proposal" if row else request.args.get("mode")!="signoff")
            if quick:
                master=design_program.master(db)
                if not row:
                    for key in ("title","vision","body","signatures","tax","sections","homework","conditions"):
                        if not selected_template or key not in ("sections","homework","conditions"):
                            default[key]=master[key]
                if row and request.args.get("standard")=="yes":
                    row["title"]=master["title"]
                    if re.search(r"\{\{(?!ClientNames\}\}|ProjectName\}\}|ProjectAddress\}\})[^{}]+\}\}",row["body"] or ""):
                        row["body"]=master["body"]
                    for key in ("sections","conditions","homework","vision"):row["data"][key]=master[key]
                    row["data"]["program"]={**(row["data"].get("program") or {}),**{k:master[k] for k in design_program.EXTRA}}
                settings=master | ((row["data"].get("program") or {}) if row else {})
                names=", ".join(c["name"] for c in decision_clients(db,pid))
                return render_template("design_offer.html",project=project,kind=kind,row=row,default=default,
                    options=options,fields=fields_for(kind),templates=templates,selected=selected_template,
                    recipient=names,program=settings,extra=design_program.EXTRA,covers=design_program.covers(db),token=uid(),existing=None if row else design_agreement(db,pid))
            default.update(type="Final Design Sign-off",sections="")
            templates=[]
    if role == "client" and kind == "todo":
        members = [member for member in members if member["id"] == g.user["id"] or member["role"] in MANAGEMENT]
    if role not in MANAGEMENT and not (role == "client" and kind == "todo"):
        members = []
    form_fields = [] if role == "client" and kind == "change" else fields_for(kind)
    if kind=="spec" and row and row["data"].get("linked_estimate"):
        form_fields=[f for f in form_fields if f[0] not in {"lines","allowance"}]
    if kind == "proposal":
        if g.space=="design":
            form_fields=[(key,label,mode,["Final Design Sign-off"] if key=="type" else choices) for key,label,mode,choices in form_fields]
        form_fields = [(key,label,mode,[v for v in choices if (v == "Opinion of Forecasted Costs") == (g.space == "build")] if key == "type" else choices)
                       for key,label,mode,choices in form_fields if key != "fee"]
    if g.space == "design":
        form_fields = [f for f in form_fields if f[0] != "milestone"]
    return render_template("form.html", project=project, row=row, kind=kind, fields=form_fields,
                           options=options, members=members, default=default, parent=parent, templates=templates)

def can_edit_record(row):
    if row["data"].get("delay_log") or row["data"].get("tm") or row["data"].get("tm_doc"):return False
    return row["status"] in {"Draft", "Requested"} or (
        row["kind"] in {"todo", "warranty", "message", "inventory", "log", "schedule"} and row["status"] != "Complete"
    )

@app.get("/p/<pid>/r/<identifier>")
def detail(pid, identifier):
    with database() as db:
        project = project_access(db, pid)
        row = allowed_entry(db, pid, identifier)
        children = [child for child in entries(db, pid) if child["parent"] == identifier and visible(child, g.user)]
        actor = db.one("SELECT name FROM users WHERE id=?", (row["author"],))
        assigned = db.one("SELECT name FROM users WHERE id=?", (row["partner"],)) if row["partner"] else None
        related = []
        if row["kind"] == "spec":
            related = [change for change in entries(db, pid, "change")
                       if change["data"].get("spec_id") == identifier and visible(change, g.user)]
        allowed_pictures = {}
        if row["kind"] == "spec":
            for option in row["data"].get("options", []):
                if option.get("image"):
                    picture = entry(db, option["image"], pid)
                    if visible(picture, g.user) and (not picture["parent"] or visible(entry(db, picture["parent"], pid), g.user)):
                        allowed_pictures[option["image"]] = picture
        predecessors = []
        if row["kind"] == "schedule":
            predecessors = [prior for prior in (entry(db, item, pid) for item in row["data"].get("predecessors", []))
                            if visible(prior, g.user)]
        actions=actions_for(row)
        preview_error=""
        preview_info=None
        if row["kind"]=="proposal" and row["status"]=="Draft" and row["data"].get("type") in (ofc.OFC,"Design Services Proposal") and g.user["role"] in MANAGEMENT:
            import copy
            if row["data"]["type"]=="Design Services Proposal" and len(decision_clients(db,pid)) < row["data"].get("signatures",1):
                actions.pop("issue",None)
            draft=copy.deepcopy(row)
            try:
                issue_proposal(db,project,draft,preview=True)
                preview_info=draft["data"]["snapshot"]
            except ValueError as error:
                preview_error=str(error)
    return render_template("detail.html",preview_info=preview_info,preview_error=preview_error, project=project, row=row, children=children, related=related,
                           author=actor["name"] if actor else "Website", assigned=assigned,
                           actions=actions, can_edit=g.user["role"] in MANAGEMENT and can_edit_record(row),
                           may_comment=row["kind"] in {"spec", "plan", "schedule", "message", "bid", "po", "warranty"},
                           pictures=allowed_pictures, predecessors=predecessors)

@app.get("/p/<pid>/r/<identifier>/download")
def download(pid, identifier):
    with database() as db:
        project = project_access(db, pid)
        row = allowed_entry(db, pid, identifier)
        if row["kind"]=="proposal" and row["status"]=="Draft" and g.user["role"] in MANAGEMENT:
            try:
                issue_proposal(db,project,row,preview=True)
            except ValueError as error:
                flash(str(error),"error")
                return redirect(url_for("detail",pid=pid,identifier=identifier))
            return send_file(design_document(db,row,project),mimetype="application/pdf",download_name="draft-preview.pdf")
        if row["kind"] == "proposal" and row["data"].get("snapshot"):
            return send_file(design_document(db,row,project), mimetype="application/pdf", as_attachment=True,
                             download_name=secure_filename(row["title"]) + ".pdf")
        asset = db.one("SELECT * FROM assets WHERE id=?", (identifier,))
        if not asset:
            abort(404)
    inline = request.args.get("inline") == "1" and asset["mime"].startswith(("image/", "video/","application/pdf"))
    return send_file(io.BytesIO(asset["content"]), mimetype=asset["mime"], as_attachment=not inline,
                     download_name=asset["filename"], conditional=True)

def design_document(db,row,project):
    program=row["data"]["snapshot"].get("program")
    if program:
        from .design_book import render
        return render(row,design_program.photo(db,program["cover"]))
    return proposal_pdf(row,project)

def issue_proposal(db, project, row, preview=False):
    data = row["data"]
    is_ofc = data["type"] == "Opinion of Forecasted Costs"
    flow=dc.flow_for(db,project['id'])
    if is_ofc and not preview:dc.check_ofc(flow,True)
    if data['type']=='Final Design Sign-off' and flow.get('managed') and not preview:
        raise ValueError("Use Design steps to sign the presented drawing version.")
    eligible = len(decision_clients(db,project["id"]))
    if not preview and not 1 <= data["signatures"] <= eligible:
        raise ValueError("Assign enough client accounts for the required signatures before issuing.")
    proposal_rows = entries(db, project["id"], "proposal")
    if not preview and data["type"]=="Design Services Proposal":
        if any(p["id"]!=row["id"] and p["id"]!=data.get("replaces") and p["status"] in {"Signed","Issued"}
               and p["data"].get("type")==data["type"] for p in proposal_rows):
            raise ValueError("Revise the active design proposal instead of issuing a second agreement.")
    if not preview and is_ofc and any(r["status"] in {"Issued", "Acknowledged"} and
                      r["data"].get("type") == data["type"] and r["id"] != row["id"]
                      for r in proposal_rows):
        raise ValueError("Void the earlier draft issue or use Client Requests if the OFC is already acknowledged.")
    raw_specs = [entry(db, ref, project["id"]) for ref in data.get("spec_ids", [])]
    specs = []
    for item in raw_specs:
        item_data = item["data"]
        specs.append({"title": item["title"], "body": item["body"], "category": item_data.get("category"),
                      "room": item_data.get("room"), "type": item_data.get("type"), "due": item_data.get("due"),
                      "notes": item_data.get("client_notes"), "allowance": ofc.allowance(item_data) if is_ofc else item_data.get("allowance",0),
                      "treatment": item_data.get("treatment") if item_data.get("treatment")!="Automatic" else None,
                      "options": [{key: option.get(key) for key in ("name", "price", "description")}
                                  for option in item_data.get("options", [])]})
    drawings = []
    for identifier in data.get("drawing_ids", []):
        drawing = entry(db, identifier, project["id"])
        if drawing["kind"] != "plan" or drawing["status"] != "Published" or drawing["audience"] not in {"client", "shared"}:
            raise ValueError("Referenced drawings must be current and published to clients.")
        if not db.one("SELECT id FROM assets WHERE id=?", (drawing["id"],)):
            raise ValueError("A referenced drawing has no uploaded file.")
        drawings.append({"id": identifier, "title": drawing["title"], "revision": drawing["data"].get("revision", ""),
                         "sheet": drawing["data"].get("sheet", "")})
    if data["type"] == "Final Design Sign-off" and not drawings:
        raise ValueError("Choose the published design drawings to send for final sign-off.")
    groups = [entry(db, ref, project["id"]) for ref in data.get("estimate_ids", [])]
    if any(r["kind"]!="estimate" for r in groups) or any(r["kind"]!="spec" for r in raw_specs):
        raise ValueError("Check the proposal references.")
    if any(record_account(r) != g.space for r in groups + raw_specs):
        raise ValueError("Choose scope and costs from this workspace.")
    if not preview and any(r["data"].get("linked_estimate") and r["data"]["linked_estimate"] not in data.get("estimate_ids",[]) for r in raw_specs) and is_ofc:
        raise ValueError("Include the estimate group for every linked specification.")
    if not preview and any(line.get("quantity") == "" for r in groups+raw_specs for line in r["data"].get("lines",[])):
        raise ValueError("Complete the template quantities before issuing. Use 0 for unused lines.")
    if is_ofc and not preview:
        if any(r['data'].get('layout_row','').startswith('source-guide-') and
               any(l.get('price') is None and Decimal(l.get('quantity') or 0) for l in r['data'].get('lines',[])) for r in groups):
            raise ValueError('Fill unpriced bedroom lines before issuing the OFC.')
        room_state=rooms.get(db,project["id"])
        active_rooms=room_state["rooms"]
        for r in groups+raw_specs:
            if r["data"].get("component"):
                space=active_rooms.get(r["data"].get("room_id"))
                if space and space.get("applied")!=rooms.config_stamp(room_state,space):
                    raise ValueError("Review the updated room takeoff before issuing the OFC.")
    if is_ofc and not groups:
        raise ValueError("Choose at least one estimate group to build the OFC subtotal.")
    subtotal = sum(group["data"]["sell"] for group in groups) if is_ofc else (
        0 if data["type"] == "Final Design Sign-off" else data["fee"])
    if subtotal < 0:
        raise ValueError("The proposal subtotal must be zero or higher.")
    tax = prorate(subtotal, data["tax"])
    total = subtotal + tax
    draws = [{"label": item[0], "amount": amount} for item, amount in zip(
        MILESTONES, milestone_amounts(total, project["closeout"]))] if is_ofc else []
    if not preview and is_ofc and any(s["allowance"]<0 for s in specs):
        raise ValueError("Check negative allowances before issuing.")
    if is_ofc and sum(item["allowance"] for item in specs) > subtotal:
        raise ValueError("The allowances included in scope exceed the OFC subtotal.")
    snapshot = {key: data.get(key) for key in ("type", "signatures", "due", "vision", "sections", "homework", "conditions")}
    if data["type"]=="Design Services Proposal":
        snapshot["recipient"]=", ".join(c["name"] for c in decision_clients(db,project["id"]))
        if data.get("program"):
            snapshot["program"]=design_program.merge(data["program"],project,snapshot["recipient"],preview)
        if snapshot.get("program",{}).get("guide"):
            snapshot['due']=snapshot.get('due') or design_terms.after(30)
            signers=flow.get('roles',{}).get('signers')
            if signers:
                if not preview and not set(signers)<=dc.ids(decision_clients(db,project['id'])):raise ValueError('Review signing parties in Design steps.')
                snapshot.update(signers=signers,signatures=len(signers))
        additional=data.get("continuation",design_rates(db)["continuation"])
        snapshot.update(continuation=additional,continuation_tax=prorate(additional,data["tax"]))
        snapshot["sections"]=(snapshot.get("sections") or "").replace(" · $8,500 before tax, payable", ", payable")
    for field in ("vision","sections","homework","conditions"):
        snapshot[field]=(snapshot.get(field) or "").replace("{{ProjectName}}",project["name"]).replace("{{ProjectAddress}}",project["address"])
    if data["type"]=="Design Services Proposal":
        snapshot["body"]=(row["body"] or "").replace("{{ProjectName}}",project["name"]).replace("{{ProjectAddress}}",project["address"])
        if not preview and re.search(r"\{\{[^{}]+\}\}",snapshot["body"].replace("{{ClientNames}}","")):
            raise ValueError("Replace unresolved template placeholders before issuing.")
    if snapshot.get("program"):
        for k in ("body","vision","sections","homework","conditions"):
            snapshot[k]=snapshot[k].replace("{{ClientNames}}",snapshot["recipient"])
    if not preview and not is_ofc and any(re.search(r"\{\{[^{}]+\}\}",snapshot[f]) for f in ("vision","sections","homework","conditions")):
        raise ValueError("Replace unresolved template placeholders before issuing.")
    snapshot.update(preview=preview,project_name=project["name"], address=project["address"], issued=now(), body=snapshot.get("body",row["body"]),
                    specs=specs, subtotal=subtotal, tax=tax, total=total, tax_rate=data["tax"],
                    closeout=project["closeout"], draws=draws, drawings=drawings,
                    budget_groups=[{"category": r["data"].get("category") or "Unallocated", "cost": r["data"]["cost"]}
                                   for r in groups])
    if is_ofc:
        names=", ".join(m["name"] for m in decision_clients(db,project["id"]))
        if data.get("room_order"):
            def room_key(spec):
                name=spec.get("room") or "General construction"
                floor=name.split(" / ")[0]
                return (rooms.FLOORS.index(floor) if floor in rooms.FLOORS else 6,natural(name),natural(spec["title"]))
            specs.sort(key=room_key)
            snapshot["room_order"]=True
        snapshot["procurement"]=supply.raw_lines(groups)
        snapshot.update(categories=ofc.summary(groups,data["tax"],project["closeout"])["categories"],
                        recipient=names,presenter=g.user["name"])
        for field in ("vision","sections","homework","conditions","body"):
            snapshot[field]=(snapshot[field] or "").replace("{{ProjectName}}",project["name"]).replace("{{ProjectAddress}}",project["address"]).replace("{{ClientName}}",names)
            if not preview and re.search(r"\{\{[^{}]+\}\}",snapshot[field]):
                raise ValueError("Resolve all proposal placeholders before issuing.")
        if not preview and any(line.get("price") is None and Decimal(line.get("quantity") or 0)
                              for r in groups+raw_specs for line in r["data"].get("lines",[])):
            raise ValueError("Complete missing unit prices before issuing.")
    if not preview and (is_ofc or data.get("program")) and data.get("due") and data["due"]<now()[:10]:
        raise ValueError("The response deadline has passed. Edit the proposal before issue.")
    if is_ofc and not preview:allowances.freeze(db,project["id"],data)
    data["snapshot"] = snapshot
    data["scope_version"]="v2:"+scope_digest(raw_specs)

def scope_digest(items):
    return records.version([[r["id"],r["title"],r["body"],r["data"]] for r in items])

def actions_for(row):
    role, kind, status = g.user["role"], row["kind"], row["status"]
    data = row["data"]
    actions = {}
    if data.get('tm') or data.get('tm_doc'):return actions
    if role in MANAGEMENT:
        if kind=="proposal" and status=="Issued" and data.get("snapshot",{}).get("program") and role in FINANCE and not data.get("signed"):
            actions["extend_design"]="Extend response date"
        if status in {"Draft", "Requested"} and kind in {"proposal", "change", "bid", "po"}:
            actions["issue"] = "Issue"
        if status == "Draft" and kind in {"spec", "schedule", "log", "file", "photo", "plan"}:
            actions["publish"] = "Publish"
        if kind in {"proposal", "change", "bid", "po"} and status in {"Issued", "Acknowledged"} and not (
            kind == "proposal" and status == "Acknowledged"
        ):
            actions["void"] = "Void"
        if kind == "proposal" and status in {"Issued", "Voided", "Signed"} or (kind == "spec" and status in {"Published","Released"}):
            actions["revision"] = "Copy to new draft"
        if kind in {"schedule", "todo", "warranty"} and status in {"Published", "Open"}:
            actions["complete"] = "Mark complete"
        if kind == "spec" and status in {"Published", "Selected"} and data.get("options") and not data.get("approved_change"):
            actions["choose"] = "Record client selection"
        if kind == "spec" and status in {"Selected", "Published"}:
            actions["release"] = "Release for ordering or work"
        if kind == "bill" and status == "Draft" and role == "finance":
            actions["post"] = "Mark posted"
        if kind == "po" and status == "Acknowledged":
            actions["deliver"] = "Mark delivered"
        if kind == "plan" and status == "Published":
            actions["supersede"] = "Supersede revision"
        if kind == "bid" and status == "Issued":
            if data.get("pricing_lines") and role in FINANCE and not data.get("applied_at"):
                actions["quote"]="Record received quote"
            if data.get("quotes"):
                actions["award"] = "Award latest quote and draft PO"
        if kind=="spec" and status=="Selected" and data.get("needs_approval") and choices_price(data) is not None and not data.get("approved_change"):
            actions["variation"]="Prepare Client Request"
        if kind=="bill" and status=="Posted" and not data.get("ap") and role in FINANCE and not data.get("paid_at"):
            actions["paid"]="Record payment confirmed in QuickBooks"
        if kind == "invoice" and status == "Draft" and role in FINANCE:
            actions["discard"] = "Discard draft"
    if role == "client":
        if kind == "proposal" and status == "Issued" and not any(
            x["id"] == g.user["id"] for x in data.get("signed", [])
        ):
            snap=data.get("snapshot",{})
            if snap.get("signers") and g.user["id"] not in snap["signers"]:return actions
            if snap.get("program") and snap.get("due") and snap["due"]<now()[:10]:return actions
            actions["sign"] = "Acknowledge OFC" if data["type"] == "Opinion of Forecasted Costs" else "Sign proposal"
        if kind == "change" and status == "Issued" and row["audience"] == "client":
            if g.user["id"] not in data.get("approvals",{}):actions["accept"] = "Accept Client Request"
            actions["decline"] = "Decline request"
        if kind == "spec" and status == "Published" and data.get("options"):
            actions["choose"] = "Confirm selection"
    if kind == "todo" and status == "Open" and g.user["id"] in {row["author"], row["partner"]}:
        actions["complete"] = "Mark complete"
    if role in PARTNERS and row["partner"] == g.user["id"]:
        if kind == "bid" and status == "Issued" and not data.get("applied_at"):
            actions["quote"] = "Submit quote"
        if kind == "po" and status == "Issued":
            actions["acknowledge"] = "Acknowledge order"
    return actions

def sign_proposal(db, project, row):
    version=row["data"].get("scope_version")
    items = [entry(db,i,project["id"]) for i in row["data"].get("spec_ids",[])]
    current = "v2:"+scope_digest(items) if (version or "").startswith("v2:") else records.version([r["data"] for r in items])
    if version and version != current:
        raise ValueError("Scope changed after issue. Ask Cedar Winds to reissue the proposal.")
    signed = row["data"].setdefault("signed", [])
    snapshot = row["data"]["snapshot"]
    if snapshot.get("due") and snapshot["due"] < now()[:10]:
        raise ValueError("The response deadline passed. Ask Cedar Winds to send you a new proposal.")
    if snapshot.get("type")==ofc.OFC:dc.check_ofc(dc.flow_for(db,project["id"]),True)
    if snapshot.get("signers") and g.user["id"] not in snapshot['signers']:abort(403)
    signed.append({"id": g.user["id"], "name": g.user["name"], "at": now()})
    if len(signed) < snapshot["signatures"]:
        return "Issued"
    if row["data"].get("replaces"):
        prior=entry(db,row["data"]["replaces"],project["id"])
        if prior["status"]!="Signed" or prior["data"]["type"]!=snapshot["type"]:
            raise ValueError("This revision no longer matches the active signed version.")
        if snapshot["type"]=="Design Services Proposal":
            original=prior["data"]["snapshot"]
            flow=rooms.get(db,project["id"]).get("design_flow",{})
            if flow.get("selection_proposal") and flow.get("status") in ("Pending","Proceed","Decline"):
                raise ValueError("The design selection is already published or decided. Resolve it before revising.")
            if (original["subtotal"],original["tax_rate"])!=(snapshot["subtotal"],snapshot["tax_rate"]):
                raise ValueError("The signed visit has an existing commitment. Use a separate adjustment.")
            if rooms.get(db,project["id"]).get("design_flow",{}).get("status") in ("Proceed","Pending","Decline") and original.get("continuation")!=snapshot.get("continuation"):
                raise ValueError("The second stage is already issued or decided.")
        update(db,prior,status="Replaced")
    row["data"]["accepted_at"] = now()
    if snapshot["type"]=="Design Services Proposal" and snapshot["total"]>0 and not row["data"].get("replaces"):
        previous=entries(db,project["id"],"invoice",space="design")
        if not any(i["data"].get("site_proposal") and i["status"]!="Voided" for i in previous):
            design_invoice(db,project["id"],"Site visit",snapshot["subtotal"],snapshot["tax"],site_proposal=row["id"])
    if snapshot["type"] == "Opinion of Forecasted Costs":
        db.run("UPDATE projects SET phase=? WHERE id=? AND phase=?", ("Pre-construction", project["id"], "Design"))
        for item in entries(db, project["id"], "schedule"):
            if item["data"].get("milestone") == "0":
                update(db, item, status="Complete")
        for identifier in row["data"].get("spec_ids", []):
            spec = entry(db, identifier, project["id"])
            if spec["status"] == "Draft":
                update(db, spec, status="Published")
        return "Acknowledged"
    return "Signed"

def act_record(db, project, row, action):
    data = row["data"]
    pid = project["id"]
    if action=="publish" and row["kind"]=="plan":
        for old in entries(db,pid,"plan"):
            if old["status"]=="Published" and old["id"]!=row["id"] and old["title"].strip().casefold()==row["title"].strip().casefold():
                old["data"]["replaced_by"]=row["id"]
                update(db,old,status="Superseded")
    if action=="extend_design":
        until=read_text("extension")
        validated_date(until)
        if until<=max(now()[:10],data["snapshot"].get("due") or ""):raise ValueError("Choose a later response date.")
        data.setdefault("extensions",[]).append(dict(previous=data["snapshot"].get("due"),until=until,**dc.stamp()))
        data["due"]=data["snapshot"]["due"]=until
        return "Issued"
    if action=="paid":
        data.update(paid_at=now(),paid_by=g.user["name"])
        return "Posted"
    if action=="award":
        group=data.get("package",row["id"])
        others=[r for r in entries(db,pid,"bid") if r["data"].get("package",r["id"])==group and r["id"]!=row["id"]]
        if any(r["status"]=="Awarded" for r in others):
            raise ValueError("Another quote already won this package.")
        for r in others:
            if r["status"] in {"Issued","Draft"}:
                update(db,r,status="Closed")
        data["purchase_order"]=insert(db,pid,"po",row["title"],g.user["id"],partner=row["partner"],audience="assigned",
            body=row["body"],data=dict(bid_id=row["id"],amount=data["quotes"][-1]["amount"],category=data.get("category",""),due=""))
        return "Awarded"
    if action=="post" and data.get("po_id"):
        order=entry(db,data["po_id"],pid)
        if order["status"] not in {"Issued","Acknowledged","Delivered"} or order["data"].get("category")!=data.get("category"):
            raise ValueError("Choose a released PO and match its cost code.")
        total=sum(r["data"]["amount"] for r in entries(db,pid,"bill") if r["status"]=="Posted" and r["data"].get("po_id")==order["id"])
        if total+data["amount"]>order["data"]["amount"] and not read_text("variance"):
            raise ValueError("Enter a variance explanation before posting above the PO value.")
        data["variance"]=read_text("variance")
    if action == "issue":
        if row["kind"]=="po":
            if data.get("limit") and data["amount"]>data["limit"]:raise ValueError("Order exceeds the authorized ceiling.")
            controls.check_order(db,pid,row,budget_totals)
        if row["kind"]=="po" and data.get("selection_ref"):
            if not connect.order_ready(db,pid,entry(db,data["selection_ref"],pid)):
                raise ValueError("Recheck selection approval and payment before issuing.")
        if row["kind"]=="po" and data.get("bid_id"):
            bid=entry(db,data["bid_id"],pid)
            if bid["status"]!="Awarded" or bid["partner"]!=row["partner"] or bid["data"].get("purchase_order",row["id"])!=row["id"]:
                raise ValueError("Use the awarded bid's draft PO and assigned partner.")
        if row["kind"] == "change" and data.get("source")=="Selections":
            verify_delta(db,pid,row)
        if row["kind"] == "proposal":
            issue_proposal(db, project, row)
            if data.get("assembled") and read_text("review_stamp")!=ofc_stamp(data["snapshot"]):
                raise ValueError("The proposal changed. Review the current figures and preview again.")
            if data.get("type")==ofc.OFC:
                proposal_pdf(row,project)
        return "Issued"
    if action == "publish":
        if row["kind"]=="spec" and any(l.get("price") is None and Decimal(l.get("quantity") or 0) for l in data.get("lines",[])):
            raise ValueError("Enter missing unit prices before publishing.")
        if row["kind"] == "schedule":
            data.setdefault('baseline',[data.get('start') or '',data.get('finish') or ''])
            rules.notify(db,pid,row,'publish')
        if row["kind"] == "spec" and any(line.get("quantity")=="" for line in data.get("lines",[])):
            raise ValueError("Complete quantities first. Use 0 for unused lines.")
        if row["kind"] == "plan" and data.get("sheet"):
            for other in entries(db, pid, "plan"):
                if other["id"] != row["id"] and other["status"] == "Published" and other["data"].get("sheet") == data["sheet"]:
                    update(db, other, status="Superseded")
        return "Published"
    if action == "sign":
        if read_text("confirm_signature") != "yes":
            raise ValueError("Confirm that you intend to sign this proposal.")
        return sign_proposal(db, project, row)
    if action == "decline":
        data.update(declined_by=g.user["name"],declined_at=now())
        return "Declined"
    if action == "accept":
        if data.get("source")=="Selections":
            verify_delta(db,pid,row)
        if data.get("total"):
            required=data.setdefault("required_approvals",operations.state(db,pid).get("required",1))
            votes=data.setdefault("approvals",{})
            eligible={m["id"] for m in decision_clients(db,pid)}
            if g.user["id"] not in eligible or g.user["id"] in votes:abort(403)
            votes[g.user["id"]]=dict(name=g.user["name"],at=now())
            if len(eligible.intersection(votes))<required:return "Issued"
        data["accepted_at"] = now()
        data["accepted_by"] = g.user["id"]
        data["accepted_name"] = g.user["name"]
        return "Accepted"
    if action == "choose":
        index = int(read_text("option") or "-1")
        choices = data.get("options", [])
        if not 0 <= index < len(choices):
            raise ValueError("Choose a published selection option.")
        data.setdefault("decisions", []).append(dict(option=choices[index]["name"], by=g.user["name"],
                                                     at=now(), delegated=g.user["role"] in MANAGEMENT))
        data["decision_id"] = uid()
        data["choice"] = index
        data["chosen_at"] = now()
        data["chosen_by"] = g.user["name"]
        data["on_behalf"] = g.user["role"] in MANAGEMENT
        data["needs_approval"] = choices[index].get("price") is None or choices[index]["price"] != data["allowance"]
        return "Selected"
    if action == "release":
        if data.get("options") and row["status"] != "Selected":
            raise ValueError("Confirm a selection before releasing this item.")
        if data.get("needs_approval") and not any(
            change["data"].get("spec_id") == row["id"] and change["status"] == "Accepted"
            and change["data"].get("source")=="Selections"
            and change["data"].get("decision_id")==data.get("decision_id")
            and choices_price(data) is not None
            and change["data"].get("estimate_amount")==choices_price(data)-data["allowance"]
            and change["data"].get("accepted_at", "") >= data.get("chosen_at", "")
            for change in entries(db, pid, "change")
        ):
            raise ValueError("An accepted Client Request is required for this price adjustment.")
        if data.get("needs_approval") and choices_price(data)>data["allowance"]:
            paid=connect.settled(db,pid)
            if not any(c["id"] in paid and c["status"]=="Accepted" and c["data"].get("spec_id")==row["id"]
                       and c["data"].get("decision_id")==data.get("decision_id") for c in entries(db,pid,"change")):
                raise ValueError("Confirm payment of the selection invoice before releasing for ordering.")
        data["released_at"] = now()
        data["released_by"] = g.user["name"]
        return "Released"
    if action == "complete" and row["kind"] == "schedule":
        if data.get("milestone") == "1" and not project["construction_authorized"]:
            raise ValueError("Management must authorize construction first.")
        for identifier in data.get("predecessors", []):
            if entry(db, identifier, pid)["status"] != "Complete":
                raise ValueError("Complete predecessor tasks first.")
        data["progress"] = 100
        data["completed_at"] = now()
    if action == "quote":
        if data.get("applied_at"):
            raise ValueError("Pricing already applied. Create a new request to revise the quote.")
        rates=[]
        if data.get("pricing_lines"):
            values=request.form.getlist("unit_rate")
            if len(values)!=len(data["pricing_lines"]) or not all(v.strip() for v in values):
                raise ValueError("Enter each unit rate before submitting.")
            rates=[integer_money(v) for v in values]
            if min(rates)<0:
                raise ValueError("Unit rates must be nonnegative.")
            amount=sum(quote_total(l["quantity"],rate) for l,rate in zip(data["pricing_lines"],rates))
        else:
            amount = integer_money(read_text("quote_amount"))
        if amount <= 0:
            raise ValueError("Enter a positive quote amount.")
        data.setdefault("quotes", []).append({"amount": amount, "rates":rates, "notes": read_text("quote_notes"),
                                              "from": g.user["name"], "at": now()})
        return "Issued"
    return {"void": "Voided", "complete": "Complete", "post": "Posted", "supersede": "Superseded",
            "acknowledge": "Acknowledged", "award": "Awarded", "deliver": "Delivered", "discard": "Voided"}[action]

@app.post("/p/<pid>/r/<identifier>/action")
def record_action(pid, identifier):
    action = read_text("action")
    try:
        with database(write=True) as db:
            project = project_access(db, pid)
            db.lock(pid)
            row = allowed_entry(db, pid, identifier)
            if action not in actions_for(row):
                abort(403)
            if action=="variation":
                data=row["data"]
                related=[r for r in entries(db,pid,"change") if r["data"].get("spec_id")==identifier
                         and r["data"].get("source")=="Selections" and r["status"] in {"Issued","Draft","Accepted"}
                         and r["data"].get("decision_id")==data.get("decision_id")]
                if related:
                    change=related[0]["id"]
                else:
                    amount=choices_price(data)-data["allowance"]
                    baseline=finance_view(db,pid)[0]
                    rate=baseline["data"]["snapshot"]["tax_rate"] if baseline else 1300
                    change=insert(db,pid,"change",row["title"],g.user["id"],audience="client",
                        body=data["options"][data["choice"]]["name"],data=dict(spec_id=identifier,source="Selections",
                        category=data.get("category",""),decision_id=data.get("decision_id"),tax=rate,estimate_amount=amount,
                        total=amount+prorate(amount,rate),lines=[],internal_delta=0))
                return redirect(url_for("detail",pid=pid,identifier=change))
            if action == "revision":
                preserved = {key: value for key, value in row["data"].items()
                             if key not in {"snapshot", "signed", "decisions", "layout_row", "accepted_at", "choice", "chosen_at", "chosen_by", "on_behalf", "needs_approval", "released_at", "released_by"}}
                if row["kind"]=="proposal":
                    preserved["replaces"]=row["id"] if row["status"]=="Signed" else preserved.get("replaces")
                for key in ("approved_change","decision_id"):
                    preserved.pop(key,None)
                copy = insert(db, pid, row["kind"], row["title"] + " · revision", g.user["id"],
                              audience=row["audience"], partner=row["partner"], body=row["body"], data=preserved)
                return redirect(url_for("form_record", pid=pid, identifier=copy))
            status = act_record(db, project, row, action)
            update(db, row, status=status)
            connect.handoff(db,pid,row,status)
        flash("Updated.", "success")
    except (ValueError, InvalidOperation) as error:
        flash(str(error), "error")
    return redirect(url_for("detail", pid=pid, identifier=identifier))

@app.post("/p/<pid>/r/<identifier>/comment")
def comment(pid, identifier):
    with database(write=True) as db:
        project_access(db, pid)
        parent = allowed_entry(db, pid, identifier)
        if parent["kind"] not in {"spec", "plan", "schedule", "message", "bid", "po", "warranty"}:
            abort(400)
        content = read_text("body", 8000)
        if not content:
            abort(400, "Enter a comment.")
        audience = "internal"
        recipient=None
        channel=read_text("channel")
        if parent["kind"]!="message":
            if g.user["role"] in PARTNERS:
                recipient=g.user["id"]
                audience="assigned"
            elif g.user["role"] in MANAGEMENT and channel=="trade" and parent["partner"]:
                recipient=parent["partner"]
                audience="assigned"
            elif (g.user["role"]=="client" or (g.user["role"] in MANAGEMENT and channel=="client")) and parent["audience"] in {"client","shared"}:
                audience="client"
        if parent["kind"] == "message" and g.user["role"] in MANAGEMENT | {"client"}:
            audience = parent["audience"]
        insert(db, pid, "comment", g.user["name"], g.user["id"], status="Posted", audience=audience,
               parent=identifier, body=content, partner=(parent["partner"] or parent["author"]) if parent["kind"]=="message" else recipient,
               data={"from_role": g.user["role"]})
    return redirect(url_for("detail", pid=pid, identifier=identifier))

@app.post("/p/<pid>/invoices")
def invoices(pid):
    require_role(FINANCE)
    try:
        with database(write=True) as db:
            project = project_access(db, pid)
            db.lock(pid)
            kind = read_text("kind")
            if kind == "Design" and g.space == "design":
                title = read_title()
                amount = integer_money(read_text("amount"))
                rate = integer_money(read_text("tax"))
                if amount <= 0 or not 0 <= rate <= 10000:
                    raise ValueError("Enter a positive service fee and valid tax percentage.")
                tax = prorate(amount, rate)
                line = dict(title=title, amount=amount, tax=tax, total=amount+tax)
                result = insert(db, pid, "invoice", title, g.user["id"],
                                data=dict(kind=kind, period=now()[:10], lines=[line], total=amount+tax, adjustments=[]))
            else:
                result = draft_invoice(db, project, g.user["id"], kind,
                                       read_text("billing_month" if kind == "Monthly" else "milestone"))
        return redirect(url_for("detail", pid=pid, identifier=result))
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("module", pid=pid, kind="invoice"))

@app.post("/p/<pid>/invoices/<identifier>/reconcile")
def reconcile(pid, identifier):
    require_role({'finance'})
    return redirect(url_for('controls',pid=pid))

@app.route("/company/<kind>", methods=["GET", "POST"])
def company(kind):
    require_role(COMPANY)
    if kind not in {"lead", "template", "people", "report", "settings"}:
        abort(404)
    invitation = None
    try:
        with database(write=request.method == "POST") as db:
            if request.method == "POST":
                intent = read_text("intent")
                if kind in {"lead", "template"}:
                    company_record_change(db, kind, intent)
                    return redirect(url_for("company", kind=kind))
                if kind == "people":
                    require_role({"owner", "operations", "admin"})
                    invitation = manage_accounts(db, intent)
                if kind == "settings":
                    require_role({"owner", "operations"})
                    if intent=="design_rates":
                        records.save(db,"design_rates",{k:stage_amount(read_text(k)) for k in ("fee","continuation")})
                        flash("Design defaults updated for new proposals.","success")
                        return redirect(url_for("company",kind=kind))
                    allowed = [r for r in request.form.getlist("construction_roles") if r in MANAGEMENT]
                    if not allowed:
                        raise ValueError("Select at least one management role.")
                    data = json.dumps({"construction_roles": allowed})
                    db.run("INSERT INTO settings VALUES('portal',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (data,))
                    flash("Settings saved.", "success")
                    return redirect(url_for("company", kind=kind))
            rows = entries(db, kind=kind) if kind in {"lead", "template"} else []
            extra=lead_fields(db) if kind=="lead" else []
            if kind=='lead':
                for lead in rows:
                    lead["status"]={"Closed":"Lost","Qualified":"Contacted","Consultation booked":"Contacted"}.get(lead["status"],lead["status"])
            accounts = db.all("SELECT id,name,email,role,disabled FROM users ORDER BY name") if kind == "people" else []
            settings = settings_values(db)
            settings["rates"]=design_rates(db)
            report = []
            if kind == "report":
                projects = db.all("SELECT * FROM projects ORDER BY name") if g.user["role"] in {"owner", "operations"} else db.all(
                    "SELECT p.* FROM projects p JOIN members m ON m.project=p.id WHERE m.uid=? ORDER BY p.name", (g.user["id"],))
                for project in projects:
                    pid = project["id"]
                    financial = finance_view(db, pid, "all")[1] if g.user["role"] in FINANCE else None
                    selections = [r for r in entries(db, pid, "spec", space="all") if r["data"].get("type") == "Selection"]
                    completed = sum(r["status"] in {"Selected", "Released"} for r in selections)
                    schedule = [r for r in entries(db,pid,"schedule",space="all") if r["data"].get("milestone") in ("",None) and r["status"] in ("Published","Complete")]
                    progress = sum(r["status"] == "Complete" for r in schedule)
                    report.append((project, financial, completed, len(selections), progress, len(schedule)))
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("company", kind=kind))
    return render_template("company.html", kind=kind, rows=rows, accounts=accounts, fields=fields_for(kind)+extra,extra=extra,
                           invitation=invitation, settings=settings, report=report, management=MANAGEMENT)

def lead_fields(db):
    return [(item["key"],item["label"],"textarea",()) for item in source(db,"lead_fields")]

def company_record_change(db, kind, intent):
    if kind=="lead" and intent=="configure":
        require_role({"owner","operations","admin"})
        labels=[s.strip() for s in read_text("labels",5000).splitlines() if s.strip()]
        if len(labels)>40 or any(len(s)>80 for s in labels) or len(set(x.casefold() for x in labels))!=len(labels):
            raise ValueError("Use up to 40 distinct field names, each up to 80 characters.")
        records.save(db,"lead_fields",[dict(key="custom_"+records.version(label.casefold())[:20],label=label) for label in labels])
        return
    identifier = read_text("id")
    if identifier:
        row = entry(db, identifier)
        if row["project"] or row["kind"] != kind:
            abort(404)
        if kind=="lead" and intent=="edit" and row["status"]!="Converted":
            row["data"].update(read_fields(db,kind,None))
            update(db,row,title=read_title(),body=read_text("body"))
        elif kind=="template" and intent=="edit":
            if row["author"]=="migration":
                abort(403)
            row["data"]=read_fields(db,kind,None)
            update(db,row,title=read_title(),body=read_text("body"))
        elif intent == "convert":
            if kind != "lead":
                abort(400)
            if row["status"] == "Converted":
                raise ValueError("This lead is already linked to a project.")
            identifier = new_project(db, row["title"], row["data"].get("address", ""), "", 1000000)
            row["data"]["project"] = identifier
            update(db, row, status="Converted")
            insert(db, identifier, "message", "Consultation notes", g.user["id"], status="Open", audience="management",
                   body=row["body"]+"\n"+"\n".join(label+" · "+str(row["data"][key]) for key,label,mode,_ in fields_for("lead")+lead_fields(db) if row["data"].get(key) and mode not in {"money","percent"}))
        elif intent == "stage" and kind == "lead":
            status = read_text("status")
            if row["status"]=="Converted" or status not in {"New", "Contacted", "Lost"}:
                abort(400)
            row["data"]["consult"] = read_text("consult")
            row["data"]["stage_updated_by"] = g.user["name"]
            update(db, row, status=status)
    else:
        payload = read_fields(db, kind, None)
        insert(db, None, kind, read_title(), g.user["id"], status="New" if kind == "lead" else "Available",
               body=read_text("body"), data=payload)
    flash("Saved.", "success")

def manage_accounts(db, intent):
    if intent == "invite":
        email = read_text("email", 254).lower()
        role = read_text("role")
        if not valid_email(email) or role not in ROLES or role == "owner":
            raise ValueError("Enter a valid email and choose a role.")
        if role in MANAGEMENT and g.user["role"] == "admin":
            abort(403)
        person = db.one("SELECT id,role,disabled FROM users WHERE email=?", (email,))
        if person:
            if person["disabled"] or person["role"] == "owner" or person["role"] != role:
                raise ValueError("An account exists with a different role or is disabled.")
            key = person["id"]
        else:
            key = uid()
            db.run("INSERT INTO users(id,email,name,role) VALUES(?,?,?,?)", (key, email, read_title("name"), role))
        token = issue_token(db, key, "invite", 96)
        return url_for("auth.setup", token=token, _external=True)
    if intent == "disable":
        key = read_text("id")
        person = db.one("SELECT id,role,disabled FROM users WHERE id=?", (key,))
        if not person or person["role"] == "owner" or key == g.user["id"]:
            abort(403)
        if person["role"] in MANAGEMENT and g.user["role"] == "admin":
            abort(403)
        db.run("UPDATE users SET disabled=? WHERE id=?", (int(not person["disabled"]), key))
        db.run("DELETE FROM tokens WHERE uid=?", (key,))
    return None

@app.post("/api/website/leads")
def website_lead():
    key = os.getenv("CEDAR_WEBSITE_LEAD_SECRET")
    if not key or not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + key):
        abort(401)
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    def clean(key, limit):
        return str(data.get(key) or "").strip()[:limit]
    name, email = clean("name", 180), clean("email", 254).lower()
    if not name:
        name=" ".join(x for x in (clean("first_name",90),clean("last_name",90)) if x)
    if not name or not valid_email(email):
        return jsonify(error="Valid name and email required"), 400
    reference = clean("reference", 120)
    with database(write=True) as db:
        if not consume_rate(db, "website-intake", 240, 3600):
            return jsonify(error="Intake temporarily rate limited"), 429
        if reference:
            if any(row["data"].get("reference") == reference for row in entries(db, kind="lead")):
                return jsonify(status="received"), 200
        def checkboxes(key):
            values=data.get(key)
            return ", ".join(str(v) for v in values)[:350] if isinstance(values,list) else clean(key,350)
        duplicate=any(r["data"].get("email","").lower()==email for r in entries(db,kind="lead"))
        insert(db, None, "lead", name, "website", status="New", body=clean("message", 12000),
               data={"email": email, "phone": clean("phone", 80), "address": clean("address", 350) or clean("project_address",350),
                     "source": "thebetterwaytobuild.com", "reference": reference,"possible_duplicate":duplicate,
                     "property_type":checkboxes("property_type"),"scope":checkboxes("project_scope") or checkboxes("scope"),
                     "desired_start":clean("desired_start",120) or clean("desired_start_date",120)})
    return jsonify(status="received"), 201

@app.get("/how-to")
def help_page():
    return render_template("help.html")

@app.get("/p/<pid>/weather")
def weather(pid):
    with database() as db:
        project_access(db, pid)
        if not may_create(g.user["role"], "log"):
            abort(403)
        location = db.one("SELECT * FROM project_locations WHERE project=?", (pid,))
    if not location:
        return jsonify(observation=None)
    return jsonify(observation=latest_observation(location["latitude"], location["longitude"]))

@app.get("/p/<pid>/r/<identifier>/drawings/<drawing_id>")
def proposal_drawing(pid, identifier, drawing_id):
    with database() as db:
        project_access(db, pid)
        row = allowed_entry(db, pid, identifier)
        found = (any(item["id"] == drawing_id for item in row["data"].get("snapshot", {}).get("drawings", []))
                 if row["kind"] == "proposal" else False)
        if not found:
            abort(404)
        original = entry(db, drawing_id, pid)
        asset = db.one("SELECT * FROM assets WHERE id=?", (drawing_id,))
        if original["kind"] != "plan" or not asset:
            abort(404)
    return send_file(io.BytesIO(asset["content"]), mimetype=asset["mime"], as_attachment=True,
                     download_name=asset["filename"], conditional=True)

def spec_template(row):
    return "" if row["data"].get("room_id") else row["data"].get("layout_row","").rpartition("/")[0]

@app.route("/p/<pid>/scope/remove",methods=["GET","POST"])
def remove_scope(pid):
    require_role(MANAGEMENT)
    single, template = request.args.get("item"), request.args.get("template")
    if bool(single)==bool(template):
        abort(400)
    writing=request.method=="POST"
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:
            db.lock(pid)
        scope=[r for r in entries(db,pid,"spec") if (r["id"]==single if single else spec_template(r)==template)]
        if any(r["data"].get("tm") for r in scope):abort(409)
        if not scope:
            abort(404)
        protected={}
        for r in entries(db,pid,space="all"):
            if r["parent"]:
                protected[r["parent"]]="Has attached records or discussion"
            if r["kind"]=="proposal":
                for ref in r["data"].get("spec_ids",[]):
                    protected[ref]="In proposal · "+r["title"]
            if r["kind"]=="change":
                protected[r["data"].get("spec_id")]="Linked client request · "+r["title"]
        remove,keep=[],[]
        for r in scope:
            reason=r["status"] if r["status"]!="Draft" else protected.get(r["id"])
            if r["data"].get("component"):
                reason="Edit components in Rooms & spaces to remove this scope and its cost together."
            if reason:
                keep.append((r,reason))
            else:
                remove.append(r)
        version=records.version(sorted((r["id"],records.version(r)) for r in remove))
        back=url_for("module",pid=pid,kind="spec")
        if writing:
            if not remove or request.form.get("version")!=version:
                flash("Nothing removed. Review the current drafts before confirming.","error")
            else:
                for r in remove:
                    db.run("DELETE FROM entries WHERE id=? AND project=? AND kind='spec' AND status='Draft'",(r["id"],pid))
                flash(f"Removed {len(remove)} draft(s). Estimates and master templates are unchanged.","success")
            return redirect(back)
        return render_template("remove_scope.html",project=project,remove=remove,keep=keep,back=back,version=version)

@app.post("/p/<pid>/layout/<kind>")
def apply_starter(pid, kind):
    require_role(MANAGEMENT)
    if kind not in FAMILIES or not may_create(g.user["role"], kind):
        abort(403)
    try:
        with database(write=True) as db:
            project_access(db, pid)
            db.lock(pid)
            keys=request.form.getlist("layout")
            count=0
            for key in dict.fromkeys(keys):
                count+=apply_layout(db,pid,g.user["id"],kind,key)
                if kind=="estimate" and key.startswith("source-") and request.form.get("scope"):
                    count+=apply_layout(db,pid,g.user["id"],"spec",key)
            if kind in {"estimate","spec"}:
                sync_scope(db,pid,entries(db,pid,"estimate"))
        flash(f"{count} drafts added. Existing items were preserved.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("module", pid=pid, kind=kind))

from .library_views import picker, split_name, catalog_view, natural
from .source_data import LABELS as DIRECTORY, source, catalog_line, catalog_index, parse_item

@app.route("/company/records/<section>")
def directory(section):
    require_role(COMPANY)
    if section not in DIRECTORY:
        abort(404)
    query = request.args.get("q","").strip().casefold()
    with database() as db:
        rows = source(db,section)
        detail = None
        if section=="specs" and request.args.get("item",type=int) is not None:
            n = request.args.get("item",type=int)
            if not 0 <= n < len(rows):
                abort(404)
            index = catalog_index(source(db,"catalog"))
            detail = [parse_item(item,index) for item in rows[n]["items"]]
    total = len(rows)
    indexed = [(i,r) for i,r in enumerate(rows) if not DIRECTORY[section][1] or not query or query in " ".join(r).casefold()]
    if section in {"specs","schedules","proposals"}:
        indexed.sort(key=lambda pair:natural(pair[1] if isinstance(pair[1],str) else pair[1]["name"]))
    if detail is not None:
        for pos,it in enumerate(detail):
            it["position"]=pos
        detail.sort(key=lambda it:(natural(it["category"]),natural(it["title"])))
    return render_template("directory.html", library=catalog_view(rows,request.args) if section=="catalog" else None, split_name=split_name, section=section, sections=DIRECTORY, rows=rows,
                           query=query, total=total, detail=detail, indexed=indexed)

from . import records

@app.route("/company/records/<section>/<int:pos>/edit", methods=["GET","POST"])
def edit_directory(section,pos):
    require_role(COMPANY)
    if section not in DIRECTORY:
        abort(404)
    item = request.args.get("line",type=int)
    creating = request.args.get("new")=="1"
    with database(write=request.method=="POST") as db:
        if URL and request.method=="POST":
            db.run("SELECT pg_advisory_xact_lock(8325616)")
        rows = source(db,section)
        if pos>len(rows) or (pos==len(rows))!=creating:
            abort(409)
        record = records.default(section) if creating else rows[pos]
        if section=="schedules":
            record = records.schedule(record)
        catalog = []
        parsed = None
        if item is not None:
            if section!="specs" or creating or not 0<=item<=len(record["items"]):
                abort(404)
            catalog = source(db,"catalog")
            raw = record["items"][item] if item<len(record["items"]) else ["","",""]
            parsed = parse_item(raw,catalog_index(catalog))
        version = records.version(record)
        back = url_for("directory",section=section,**({"item":pos} if section=="specs" and not creating else {}),
                       q=request.args.get("q") or None, **({k:request.args[k] for k in ("account","type","sort","page","item","category","sub") if k in request.args} if section=="catalog" else {}))
        if request.method=="POST":
            if version!=request.form.get("version"):
                abort(409,"This record has changed. Reload before editing again.")
            try:
                records.edit(db,section,rows,pos,item,catalog)
            except ValueError as error:
                abort(400,str(error))
            flash("Saved to Cedar Winds. Existing project records are unchanged.","success")
            return redirect(url_for("directory",section=section,item=pos) if section=="specs" else back)
        options = dict(catalog=picker(catalog))
    return render_template("record_edit.html",split_name=split_name,section=section,meta=DIRECTORY[section],record=record,
                           parsed=parsed,version=version,options=options,back=back,
                           creating=creating or (item is not None and item==len(record["items"])))

def choices_price(data):
    if "choice" in data:
        return data["options"][data["choice"]].get("price")


def verify_delta(db,pid,row):
    change=row["data"]
    if not change.get("spec_id"):
        raise ValueError("Choose a selection first.")
    spec=entry(db,change["spec_id"],pid)
    data=spec["data"]
    price=choices_price(data)
    if spec["kind"]!="spec" or spec["status"]!="Selected" or price is None or record_account(spec)!=g.space:
        raise ValueError("Confirm a priced selection in this workspace first.")
    if price-data["allowance"]!=change["estimate_amount"]:
        raise ValueError("The request must equal the selected price less its allowance, before tax.")
    if change.get("decision_id",data.get("decision_id"))!=data.get("decision_id") or data.get("approved_change"):
        raise ValueError("Selection changed or already approved. Review the current decision.")
    change["decision_id"]=data.get("decision_id")
    if row["status"]=="Issued":
        data["approved_change"]=row["id"]
        update(db,spec)

def sheet_state(db,pid):
    key=f"sheet.{pid}.{g.space}"
    state=source(db,key) or {"values":{},"area":"","tax":1300,"history":[]}
    library=source(db,"measurements") or {}
    rows=entries(db,pid,"estimate")
    rows.sort(key=lambda r:(r["data"].get("source_name",""),r["data"].get("sequence",999),r["title"]))
    for r in rows:
        for line in r["data"].get("lines",[]):
            for param in re.findall(r"\[([^\[\]]+)\]",line.get("formula","")):
                state["values"].setdefault(param.strip(),"")
        for name in library.get(r["data"].get("source_name"),[]):
            state["values"].setdefault(name,"")
    return key,state,library,rows

def sync_scope(db,pid,rows):
    groups={r["data"]["layout_row"]:r for r in rows if r["data"].get("layout_row","").startswith("source-")}
    by_id={r["id"]:r for r in rows}
    for spec in entries(db,pid,"spec"):
        data=spec["data"]
        group=by_id.get(data.get("linked_estimate")) or groups.get(data.get("layout_row"))
        if not group or spec["status"]!="Draft":
            continue
        if not data.get("linked_estimate") and (data.get("allowance") or any(l.get("quantity") for l in data.get("lines",[]))):
            continue
        estimate=group["data"]
        data.update(lines=estimate["lines"],allowance=estimate["sell"],linked_estimate=group["id"])
        update(db,spec)

@app.route("/p/<pid>/worksheet",methods=["GET","POST"])
def worksheet(pid):
    require_role(FINANCE)
    with database(write=request.method=="POST") as db:
        project=project_access(db,pid)
        if request.method=="POST":
            db.lock(pid)
        key,state,library,rows=sheet_state(db,pid)
        version=records.version([state,rows])
        if request.method=="GET":
            return render_template("worksheet.html",project=project,kind="estimate",rows=rows,state=state,
                                   library=library,fees=FEES,version=version)
        form=request.form
        if version!=form.get("version"):
            return jsonify(error="The estimate changed in another tab. Reload before saving."),409
        try:
            values={}
            for name,amount in zip(form.getlist("param"),form.getlist("value"),strict=True):
                name=name.strip()
                if not name and not amount:
                    continue
                if not name or len(name)>180 or "[" in name or "]" in name or name in values:
                    raise ValueError("Use unique measurement names without brackets.")
                values[name]=format(read_decimal(amount),"f") if amount else ""
            for group in form.getlist("library"):
                for name in library.get(group,[]):
                    values.setdefault(name,"")
            area=read_decimal(form["area"]) if form.get("area") else 0
            tax=integer_money(form["tax"])
            if not 0<=tax<=10000:
                raise ValueError("Check the tax percentage.")
            before=sum(r["data"]["sell"] for r in rows)
            result=[]
            for row in rows:
                data=row["data"]
                rid=row["id"]
                if form.get("apply_rates"):
                    for k in FEES:
                        if form.get(k):
                            data[k]=integer_money(form[k])
                            if not 0<=data[k]<=10000:
                                raise ValueError("Enter percentages from 0 to 100.")
                            compound=set(data.get("compound",[]))
                            (compound.add if form.get(k+"_base") else compound.discard)(k)
                            data["compound"]=sorted(compound)
                for line,expr,price,note in zip(data["lines"],form.getlist("q"+rid),form.getlist("p"+rid),form.getlist("n"+rid),strict=True):
                    try:
                        if line.get("qty_lock"):expr=str(line["quantity"])
                        if line.get("price_lock"):price=str(Decimal(line.get("price") or 0)/100)
                        if data.get("room_id") and not price.strip():
                            price_line(line,expr.strip(),"0",values)
                            line["price"]=None
                        else:
                            price_line(line,expr.strip(),price,values)
                        line["note"]=note[:500]
                    except ValueError as e:
                        raise ValueError(f'{row["title"]} · {line["name"]} — {e}')
                    material_allowance(line)
                    result.append([line["quantity"],money(line["total"]) if line["price"] is not None else "Unpriced"])
                calculate(data)
            after=sum(r["data"]["sell"] for r in rows)
            cost=sum(r["data"]["cost"] for r in rows)
            total=after+prorate(after,tax)
            summary=dict(before=money(before),cost=money(cost),sell=money(after),total=money(total),
                         delta=money(after-before),area=money(round(total/area)) if area else "—",
                         missing=sum(not q for q,_ in result))
            if form.get("save")=="yes":
                state.update(values=values,area=str(area) if area else "",tax=tax)
                state["history"]=([dict(at=now(),by=g.user["name"],**summary)]+state["history"])[:50]
                records.save(db,key,state)
                for row in rows:
                    update(db,row)
                sync_scope(db,pid,rows)
            return jsonify(summary=summary,lines=result,groups=[money(r["data"]["sell"]) for r in rows])
        except (ValueError,InvalidOperation,KeyError) as error:
            return jsonify(error=str(error) or "Check the worksheet values."),400

from .planning import plan,calendar_view

@app.route("/p/<pid>/planning",methods=["GET","POST"])
def planning(pid):
    if "schedule" not in tabs(g.user["role"]):
        abort(403)
    month=request.args.get("month") or now()[:7]
    preview=None
    mode=request.args.get("mode","timeline")
    with database(write=request.method=="POST") as db:
        project=project_access(db,pid)
        if request.method=="POST":
            require_role(MANAGEMENT)
            db.lock(pid)
        rows=[r for r in entries(db,pid,"schedule") if visible(r,g.user)]
        rows.sort(key=lambda r:(r["data"].get("start") or "9999",r["data"].get("sequence",999)))
        key="holidays."+pid
        holidays=source(db,key) or []
        cfg=rules.config(db)
        s=rules.settings(db,pid)
        compare=g.user['role'] in MANAGEMENT or (g.user['role']=='client' and s['baseline'])
        if mode=='baseline' and not compare:mode='timeline'
        calendars={r['id']:rules.calendar_for(cfg,s,r['partner']) for r in rows}
        version=records.version([rows,holidays,cfg,s])
        anchor=request.form.get("anchor",now()[:10])
        if request.method=="POST":
            if request.form.get("version")!=version:
                abort(409,"Schedule changed. Refresh the preview.")
            holidays=read_text("holidays").replace(","," ").split()
            try:
                for day in holidays:
                    date.fromisoformat(day)
                preview=plan(rows,date.fromisoformat(anchor),holidays,calendars)
            except (ValueError,OverflowError) as error:
                abort(400,str(error))
            if request.form.get("confirm")=="yes":
                if records.version([preview,holidays])!=request.form.get("preview"):
                    abort(409,"Dates changed. Preview again.")
                if not rules.permitted(cfg,'approve'):abort(403)
                for row,start,finish in preview:
                    if row['status']=='Published' and row['data'].get('start'):
                        row['data'].setdefault('baseline',[row['data'].get('start'),row['data'].get('finish') or row['data']['start']])
                    row["data"].update(start=start,finish=finish)
                    if row['status']=='Published':
                        if not any(row['data'].get('baseline',[])):row['data']['baseline']=[start,finish]
                        rules.notify(db,pid,row,'change')
                    update(db,row)
                records.save(db,key,holidays)
                flash(f"{len(preview)} dates updated. Published tasks are visible immediately.","success")
                return redirect(url_for("planning",pid=pid,month=anchor[:7]))
        try:
            weeks,slots=calendar_view(rows,month)
        except (ValueError,OverflowError):
            abort(400)
        names={p["id"]:p["name"] for p in people(db,pid)} if g.user["role"] in MANAGEMENT else {}
    preview_stamp=records.version([preview,holidays])
    before=[]
    after=[]
    for r in rows:
        d=r['data']
        previous=d.get('baseline') or ['','']
        finish=d.get('finish') or d.get('start')
        if previous[-1]:before.append(previous[-1])
        if finish:after.append(finish)
        cal=calendars[r['id']]
        r['variance']=rules.variance(previous[-1],finish,dict(cal,closed=cal['closed']+holidays)) if compare else None
    original=max(before,default='')
    current=max(after,default='')
    pc=rules.calendar_for(cfg,s)
    delta=rules.variance(original,current,dict(pc,closed=pc['closed']+holidays)) if compare else None
    return render_template("planning.html",project=project,kind="schedule",mode=mode,rows=rows,month=month,
        compare=compare,original=original,current=current,delta=delta,
        weeks=weeks,slots=slots,version=version,preview=preview,stamp=preview_stamp,
        anchor=anchor,holidays=holidays,names=names)

@app.route("/operations",methods=["GET","POST"])
def operations():
    role=g.user["role"]
    today=date.fromisoformat(now()[:10])
    alerts=[]
    tasks=[]
    period=request.args.get("period","open")
    counts=defaultdict(int)
    with database(write=request.method=="POST") as db:
        view_key="queue_views."+g.user["id"]
        saved=source(db,view_key) or {}
        if request.method=="POST" and request.form.get("intent") in ("save-view","remove-view"):
            label=read_text("label",50)
            query=read_text("query",100)
            if request.form["intent"]=="remove-view":
                saved.pop(label,None)
            else:
                if period not in {"review","drafts","open","mine","overdue","week","unbilled","unread","messages","activity"} or not label:
                    abort(400)
                if len(saved)>=20 and label not in saved:
                    flash("Remove a saved view before adding another.","error")
                    return redirect(url_for("operations",period=period))
                saved[label]=dict(period=period,query=query)
            records.save(db,view_key,saved)
            return redirect(url_for("operations",period=period,q=query))
        marker="inbox."+g.user["id"]
        if request.method=="POST":
            records.save(db,marker,now())
            return redirect(url_for("operations",period="messages"))
        read_at=source(db,marker) or ""
        projects=sorted(workspaces.projects_for(db), key=lambda p:p["name"])
        for project in projects:
            rows=entries(db,project["id"],space="all")
            alerts.extend((project,r,label) for r,label in coordination.inbox(db,project['id'],rows,g.user,today))
            by_id={r["id"]:r for r in rows}
            used={v for r in rows if r["kind"]=="invoice" and r["status"]!="Voided" for v in r["data"].get("adjustments",[])}
            for r in rows:
                kind=r["kind"]
                if kind=="comment":
                    parent=by_id.get(r["parent"])
                    if not parent or not visible(parent,g.user) or not visible(r,g.user):
                        continue
                    target=parent
                elif visible(r,g.user) and kind in {"proposal","change","spec","schedule","todo","invoice","bid","bill","po","warranty","message","log"}:
                    target=r
                else:
                    continue
                data=r["data"]
                if kind=="spec" and data.get("type")!="Selection":
                    continue
                status=r["status"]
                due=data.get("due") or data.get("finish") or data.get("start") or ""
                active=status in {"Open","Issued","Requested","Selected","Published","Acknowledged","Draft"}
                if kind=="proposal" and status=="Acknowledged":
                    active=False
                if kind=="log":
                    active=bool(data.get("flag"))
                if kind=="change" and status=="Accepted" and r["id"] not in used and not data.get("settled_credit") and role in FINANCE:
                    status="Unbilled"
                    active=True
                if kind=="invoice" and status=="Reconciled":
                    active=data["posted_total"]>data.get("payments",0)+data.get("qb_credit",0)+data.get("tm_credit",0)
                    status="Outstanding" if active else "Settled"
                filters=["activity"]
                if status=="Draft":
                    filters.append("drafts")
                if active and status!="Draft" and kind!="schedule" and kind!="comment":
                    filters.append("review")
                if active:
                    filters.append("open")
                    if due and due<str(today):
                        filters.append("overdue")
                    if str(today)<=due<=str(today+timedelta(days=7)):
                        filters.append("week")
                    if r["partner"]==g.user["id"]:
                        filters.append("mine")
                    if status=="Unbilled":
                        filters.append("unbilled")
                if kind in {"message","comment"}:
                    filters.append("messages")
                    if r["author"]!=g.user["id"] and r["created"]>read_at:
                        filters.append("unread")
                for f in filters:
                    counts[f]+=1
                if period in filters:
                    tasks.append(dict(project=project["name"],pid=project["id"],kind=kind,
                        title=target["title"],id=target["id"],status=status,space=record_account(target) if target["kind"] in SCOPED else "shared",
                        due=due,updated=r["updated"],author=r["title"] if kind=="comment" else ""))
    if period in {"activity","messages","unread"}:
        tasks.sort(key=lambda r:r["updated"],reverse=True)
    else:
        tasks.sort(key=lambda r:r["due"] or "9999")
    return render_template("operations.html",saved=saved,alerts=alerts,counts=counts,tasks=tasks,period=period,today=str(today),finance=role in FINANCE)

def build_tasks(db, pid):
    if g.space != "build" or g.user["role"] not in MANAGEMENT | CREW:
        return {}
    return {r["id"]: r for r in entries(db,pid,"schedule") if visible(r,g.user)}


def labour_plan():
    plan = {}
    for key in ("budget","rate","remaining","done","target","confirmed"):
        value = read_text(key)
        amount = integer_money(value) if value else None
        if amount is not None and amount < 0:
            raise ValueError
        plan[key] = amount
    if not plan["budget"] or not plan["rate"] or (plan["confirmed"] or 0)>10000:
        raise ValueError
    if plan["done"] is not None and not plan["target"]:
        raise ValueError
    levels = sorted(set(int(v) for v in read_text("levels").split(",")))
    if not 0 < levels[0] <= levels[-1] <= 10000:
        raise ValueError
    plan.update(levels=levels, unit=read_text("unit",30), by=g.user["name"], at=now())
    return plan


@app.route("/p/<pid>/labour",methods=["GET","POST"])
def labour(pid):
    require_role(FINANCE)
    if g.space != "build":
        abort(404)
    with database(write=request.method=="POST") as db:
        project=project_access(db,pid)
        if request.method=="POST":
            db.lock(pid)
        tasks=build_tasks(db,pid)
        plans={r["task"]:json.loads(r["plan"]) for r in db.all(
            "SELECT task,plan FROM labour_plans JOIN entries ON entries.id=task WHERE project=?", (pid,))}
        if request.method=="POST":
            task=read_text("task")
            if task not in tasks:
                abort(400)
            try:
                plan=labour_plan()
            except ValueError:
                abort(400,"Check positive hours, rate, thresholds and quantities. Progress must be 0–100%.")
            plan["version"]=uid()
            if read_text("version") != plans.get(task,{}).get("version",""):
                abort(409,"Another manager changed this activity. Refresh before saving.")
            db.run("INSERT INTO labour_plans VALUES(?,?) ON CONFLICT(task) DO UPDATE SET plan=excluded.plan",
                   (task,json.dumps(plan)))
            return redirect(url_for("labour",pid=pid,_anchor=task))
        hours_by_task=defaultdict(lambda:[0,0])
        time_rows=entries(db,pid,"time")
        cost_hours(db,time_rows)
        for row in time_rows:
            if row["status"] in {"Approved","Submitted"}:
                hours_by_task[row["data"].get("task")][int(row["status"]=="Submitted")]+=row.get("allocated",0)
        suggestions=defaultdict(list)
        for log in entries(db,pid,"log"):
            if log["data"].get("suggestion") is not None:
                suggestions[log["data"].get("task")].append(log)
        for key,t in tasks.items():
            p=plans.get(key,{})
            approved,pending=hours_by_task[key]
            scheduled=100 if t["status"]=="Complete" else t["data"].get("progress",0)
            t.update(alert=0,plan=p,approved=approved,pending=pending,scheduled=scheduled,logs=suggestions[key],
                     physical=p["confirmed"]/100 if p.get("confirmed") is not None else scheduled)
            if p:
                used=approved+pending
                remaining=p["remaining"]
                delta=used+(remaining or 0)-p["budget"]
                t.update(used=used*100/p["budget"],alert=max((v for v in p["levels"] if used*100>=v*p["budget"]),default=0),
                         delta=delta,impact=Decimal(delta)*p["rate"]/100)
        unlinked=sum(sum(v) for k,v in hours_by_task.items() if k not in tasks)
    return render_template("labour.html",project=project,tasks=tasks.values(),unlinked=unlinked)

@app.route("/p/<pid>/hours",methods=["GET","POST"])
def hours(pid):
    require_role(MANAGEMENT|CREW)
    with database(write=request.method=="POST") as db:
        project=project_access(db,pid)
        if request.method=="POST":
            db.lock(pid)
        manager=g.user["role"] in {"owner","pm","operations","finance"}
        tasks=build_tasks(db,pid)
        user=g.user["id"]
        rows=[r for r in entries(db,pid,"time") if manager or r["author"]==user]
        if request.method=="POST":
            intent=read_text("intent")
            if intent=="log":
                try:
                    day=date.fromisoformat(read_text("day"))
                    duration=integer_money(read_text("hours"))
                    if str(day)>now()[:10] or not 0<duration<=2400:
                        raise ValueError
                    total=sum(r["data"]["hours"] for r in entries(db,pid,"time",space="all")
                              if r["author"]==user and r["data"]["day"]==str(day) and r["status"]!="Returned")
                    if total+duration>2400:
                        raise ValueError
                    task=read_text("task")
                    if task and task not in tasks:
                        abort(400)
                    title=read_text("title",180) or (tasks[task]["title"] if task else read_title())
                    insert(db,pid,"time",title,user,status="Submitted",body=read_text("body"),
                           data=dict(task=task,category=read_text("category",100),allocation=read_text("allocation",50) or "Project",floor=read_text("floor",80),room=read_text("room",80),day=str(day),hours=duration,person=g.user["name"]))
                except ValueError:
                    abort(400,"Enter a work date through today, activity and positive hours up to 24 per day.")
            elif manager and intent=="allocate":
                row=next((r for r in rows if r["id"]==read_text("id") and r["status"]=="Submitted"),None)
                if not row or not read_text("category"):abort(400)
                row["data"].update(category=read_text("category",100),allocation="Project",allocated_by=user)
                update(db,row)
            elif manager and intent=="assign":
                task=read_text("task")
                row=next((r for r in rows if r["id"]==read_text("id")),None)
                if not row or task not in tasks or row["status"]=="Returned":
                    abort(400)
                row["data"].update(task=task,assigned_by=user,assigned_at=now())
                update(db,row)
            elif manager and intent in {"Approved","Returned"}:
                row=next((r for r in rows if r["id"]==read_text("id") and r["status"]=="Submitted"),None)
                if not row or row["author"]==user:
                    abort(403)
                if intent=="Approved" and row["data"].get("allocation") in ("Shared","Unallocated"):abort(400,"Allocate these hours before approving.")
                row["data"].update(reviewer=g.user["name"],reviewed=now())
                update(db,row,status=intent)
            else:
                abort(403)
            return redirect(url_for("hours",pid=pid))
        weeks=cost_hours(db,rows)
        totals=defaultdict(lambda:[0,0])
        for r in rows:
            if r["status"]!="Returned":
                totals[r["title"]][int(r["status"]=="Approved")]+=r["data"]["hours"]
    return render_template("hours.html",weeks=weeks,tasks=tasks,project=project,rows=rows,totals=totals,manager=manager,today=now()[:10])

from . import ofc

@app.route("/p/<pid>/ofc",methods=["GET","POST"])
def ofc_workspace(pid):
    require_role(FINANCE)
    if g.space!="build":
        abort(404)
    writing=request.method=="POST"
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:
            db.lock(pid)
        members=people(db,pid)
        clients=[m for m in members if m["role"]=="client"]
        info=ofc.review(db,project,clients)
        covered=[x for x in dc.flow_for(db,pid).get('extras',[]) if x['state']=='Completed']
        if writing and covered and not read_text('checked_design'):abort(400,'Review previously completed Design work before preparing the OFC.')
        tax=(source(db,f"sheet.{pid}.build") or {}).get("tax",1300)
        templates=[t for t in entries(db,kind="template") if t["data"].get("template_type")=="Construction OFC"]
        template=next((t for t in templates if t["id"]==request.args.get("template")),None)
        version=records.version([info["groups"],info["specs"],tax,project["closeout"],clients])
        if writing:
            try:
                if version!=read_text("version"):
                    raise ValueError("The project changed. Review the updated figures before continuing.")
                selected=set(request.form.getlist("include"))
                groups=[r for r in info["groups"] if r["id"] in selected]
                specs=[r for _,rs in info["buckets"] for r in rs if r["kind"]=="spec" and r["id"] in selected]
                if not groups:
                    raise ValueError("Include at least one estimate group.")
                if any(s["data"].get("linked_estimate") and s["data"]["linked_estimate"] not in selected for s in specs):
                    raise ValueError("Include the cost group for every linked specification.")
                count=int(read_text("signatures") or 1)
                if not 1<=count<=20:
                    raise ValueError("Choose between 1 and 20 required signatures.")
                payload=dict(type=ofc.OFC,tax=tax,signatures=count,due=validated_date(read_text("due")),
                    estimate_ids=[r["id"] for r in groups],spec_ids=[s["id"] for s in specs],drawing_ids=[],
                    vision=read_text("vision"),sections=read_text("sections"),homework=read_text("homework"),
                    conditions=read_text("conditions"),fee=0,assembled=True,room_order=read_text("order")=="room")
                identifier=insert(db,pid,"proposal",read_title(),g.user["id"],audience="client",body=read_text("body"),data=payload)
                return redirect(url_for("detail",pid=pid,identifier=identifier))
            except ValueError as error:
                flash(str(error),"error")
                return redirect(url_for("ofc_workspace",pid=pid))
        return render_template("ofc.html",covered=covered,kind="estimate",project=project,version=version,templates=templates,
            template=template,rate=tax,summary=ofc.summary(info["groups"],tax,project["closeout"]),
            allowance=ofc.allowance,**info)


def ofc_stamp(snapshot):
    return records.version({k:v for k,v in snapshot.items() if k not in {"issued","preview"}})

app.jinja_env.globals["ofc_stamp"]=ofc_stamp

@app.route("/p/<pid>/pricing",methods=["GET","POST"])
def pricing_pack(pid):
    require_role(FINANCE)
    if g.space!="build":
        abort(404)
    writing=request.method=="POST"
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:
            db.lock(pid)
        groups=entries(db,pid,"estimate")
        groups.sort(key=lambda r:(natural(r["data"].get("category","")),natural(r["title"])))
        partners=[m for m in people(db,pid) if m["role"] in PARTNERS]
        version=records.version(groups)
        if writing:
            try:
                if version!=read_text("version"):
                    raise ValueError("The estimate changed. Review your quantities again.")
                recipients=set(request.form.getlist("partner"))
                if not recipients or not recipients<={m["id"] for m in partners}:
                    raise ValueError("Choose project trade partners or suppliers.")
                chosen=set(request.form.getlist("line"))
                lines=[]
                for r in groups:
                    for n,line in enumerate(r["data"]["lines"]):
                        if r["id"]+"/"+str(n) in chosen:
                            if Decimal(line["quantity"] or 0)<=0:
                                raise ValueError("Enter positive quantities before requesting itemized pricing.")
                            lines.append(dict(group=r["id"],index=n,stamp=records.version(line),
                                name=line["name"],room=r["data"].get("room",""),unit=line.get("unit",""),quantity=line["quantity"],total=line["total"]))
                if not lines or len(lines)!=len(chosen):
                    raise ValueError("Choose estimate lines.")
                ids=list(dict.fromkeys(l["group"] for l in lines))
                categories={r["data"].get("category","") for r in groups if r["id"] in ids}
                data=dict(package=uid(),pricing_lines=lines,estimate_ids=ids,due=validated_date(read_text("due")),
                          target=sum(l["total"] for l in lines),category=categories.pop() if len(categories)==1 else "Multiple categories")
                title=read_title()
                for recipient in recipients:
                    insert(db,pid,"bid",title,g.user["id"],partner=recipient,audience="assigned",body=read_text("body"),data=data)
                flash(f"Created {len(recipients)} private bid drafts. Review and issue each request.","success")
                return redirect(url_for("module",pid=pid,kind="bid"))
            except ValueError as error:
                flash(str(error),"error")
        mode=request.args.get("by","trade")
        return render_template("pricing_pack.html",kind="bid",views=rooms.VIEWS,mode=mode,takeoff=rooms.takeoff(groups,mode,request.args.get("room","")),groups=groups,partners=partners,version=version,project=project)

def quote_effect(db,pid,row):
    from copy import deepcopy
    data=row["data"]
    if row["kind"]!="bid" or row["status"] not in {"Issued","Awarded"} or not data.get("pricing_lines") or not data.get("quotes"):
        abort(404)
    if data.get("applied_at"):
        raise ValueError("Pricing has already been applied.")
    if any(r["status"] in {"Issued","Acknowledged"} for r in entries(db,pid,"proposal")):
        raise ValueError("This OFC is issued or acknowledged. Review a Client Request before changing pricing.")
    quote=data["quotes"][-1]
    if not quote.get("rates"):
        raise ValueError("Itemized unit rates are required.")
    groups={r["id"]:r for r in entries(db,pid,"estimate") if r["id"] in data["estimate_ids"]}
    revised=deepcopy(groups)
    for ref,rate in zip(data["pricing_lines"],quote["rates"],strict=True):
        group=revised.get(ref["group"])
        if not group or group["status"]!="Draft" or ref["index"]>=len(group["data"]["lines"]):
            raise ValueError("The original estimate group is no longer available.")
        line=group["data"]["lines"][ref["index"]]
        if records.version(line)!=ref["stamp"]:
            raise ValueError("A quoted line changed. Confirm scope and request updated pricing.")
        line.update(price=rate,total=quote_total(line["quantity"],rate),quote_id=row["id"],quoted_at=quote["at"])
    for r in revised.values():
        calculate(r["data"])
    return groups,revised,records.version([row,groups])

def quote_total(quantity,rate):
    return int((Decimal(quantity)*rate).quantize(Decimal(1),rounding="ROUND_HALF_UP"))

@app.route("/p/<pid>/r/<identifier>/pricing",methods=["GET","POST"])
def apply_pricing(pid,identifier):
    require_role(FINANCE)
    if g.space!="build":
        abort(404)
    writing=request.method=="POST"
    try:
        with database(write=writing) as db:
            project=project_access(db,pid)
            if writing:
                db.lock(pid)
            row=allowed_entry(db,pid,identifier)
            before,after,version=quote_effect(db,pid,row)
            if not writing:
                return render_template("pricing_pack.html",kind="bid",row=row,before=before,after=after,version=version,project=project)
            if version!=read_text("version"):
                raise ValueError("Estimate or quote changed. Preview again.")
            for group in after.values():
                update(db,group)
            sync_scope(db,pid,list(after.values()))
            row["data"].update(applied_at=now(),applied_by=g.user["id"],prior_costs={k:r["data"]["cost"] for k,r in before.items()})
            update(db,row)
        flash("Updated estimate and linked draft specifications. No purchase order was issued.","success")
    except ValueError as error:
        flash(str(error),"error")
    return redirect(url_for("detail",pid=pid,identifier=identifier))

@app.post("/p/<pid>/r/<identifier>/notify")
def notify_record(pid,identifier):
    from .auth import smtp_ready,smtp_connection
    from email.message import EmailMessage
    import smtplib
    require_role(MANAGEMENT)
    with database() as db:
        project=project_access(db,pid)
        row=allowed_entry(db,pid,identifier)
        if row["kind"] not in {"proposal","bid"} or row["status"]!="Issued":
            abort(403)
        recipients=[m for m in people(db,pid) if visible(row,m) and
                    (m["role"]=="client" if row["kind"]=="proposal" else m["role"] in PARTNERS and m["id"]==row["partner"])]
        addresses=[db.one("SELECT email FROM users WHERE id=?",(m["id"],))["email"] for m in recipients]
    base=os.getenv("PORTAL_PUBLIC_URL") or os.getenv("APP_URL") or "https://cwmanagement-production.up.railway.app"
    target=url_for("detail",pid=pid,identifier=identifier)
    sent=0
    if smtp_ready() and addresses:
        try:
            with smtp_connection() as server:
                for address in addresses:
                    msg=EmailMessage()
                    msg["From"]=os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER")
                    msg["To"]=address
                    msg["Subject"]="Cedar Winds | "+("Proposal for review" if row["kind"]=="proposal" else "Request for pricing")
                    msg.set_content(f"Please sign in to review {row['title']} for {project['name']}.\n\n{base.rstrip('/')}{target}\n\nCedar Winds Design-Build")
                    server.send_message(msg)
                    sent+=1
        except (smtplib.SMTPException,OSError,ValueError):
            pass
    flash(f"Email accepted for {sent} of {len(addresses)} recipients." if sent else "No email sent. Check assigned accounts and mail settings.",
          "success" if sent and sent==len(addresses) else "error")
    return redirect(target)

from . import rooms

@app.route("/company/room-library",methods=["GET","POST"])
def room_library():
    require_role(FINANCE)
    writing=request.method=="POST"
    with database(write=writing) as db:
        if writing and URL:
            db.run("SELECT pg_advisory_xact_lock(8325616)")
        lib=rooms.library(db)
        catalog=source(db,"catalog")
        version=records.version([lib,catalog])
        part=request.args.get("part")
        kind=request.args.get("kind")
        if writing:
            try:
                if version!=read_text("version"):
                    raise ValueError("The library changed. Reload before saving.")
                if read_text("intent")=="recipe":
                    name=kind if kind in lib["recipes"] else read_title("name")
                    if not kind and name in lib["recipes"]:
                        raise ValueError("That room type already exists.")
                    lib["recipes"][name]=[n for n in lib["parts"] if n in request.form.getlist("parts")]
                    kind=name
                else:
                    name=part if part in lib["parts"] else read_title("name")
                    if not part and name in lib["parts"]:
                        raise ValueError("That component already exists.")
                    expr=read_title("expr")
                    quantity(expr,{k:"" for k in [*rooms.MEASURES,"trim"]})
                    ref=read_text("ref")
                    if ref and (not ref.isdecimal() or int(ref)>=len(catalog)):
                        raise ValueError("Choose an existing catalog item.")
                    rate=read_text("rate")
                    if rate and integer_money(rate)<0:
                        raise ValueError("Use a nonnegative cost.")
                    component=dict(trade=read_title("trade"),unit=read_title("unit"),expr=expr,selection=bool(request.form.get("selection")),
                        body=read_text("body"),finish=read_text("finish"),ref=ref,rate=rate,catalog_name=catalog[int(ref)][0] if ref else "")
                    rooms.create_line(name,component,catalog)
                    lib["parts"][name]=component
                    part=name
                records.save(db,"room_library",lib)
                flash("Saved for future takeoffs. Existing estimates were preserved.","success")
                return redirect(url_for("room_library",part=part,kind=kind))
            except ValueError as error:
                flash(str(error),"error")
        return render_template("room_library.html",lib=lib,part=part,roomtype=kind,catalog=catalog,version=version,
                               measures=rooms.MEASURES,finishes=rooms.FINISHES)

def linked_rooms(db,pid):
    state=rooms.get(db,pid)
    for sid,s in state.get('drawings',{}).items():
        if 'spaces' not in s and not s.get('compare') and s['geom']['shapes']:
            tracing.connect(state,sid,s['geom'],rooms.library(db),legacy=True)
    return state

@app.route("/p/<pid>/rooms",methods=["GET","POST"])
def room_home(pid):
    if g.space!="build" or g.user["role"] not in MANAGEMENT|CREW|{"client"}:
        abort(404)
    writing=request.method=="POST"
    manage=g.user["role"] in FINANCE
    rid=request.args.get("room","")
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:
            require_role(FINANCE)
            db.lock(pid)
        state=linked_rooms(db,pid)
        spaces=state["rooms"]
        placed=tracing.placements(state)
        drafts=state.get('builder',{}).get('drafts',{})
        managed={k for k in placed if not spaces[k].get('roomScope')}
        protected={k for k in placed if drafts.get(k,{}).get('published')}
        fixed={k:tracing.locked_inputs(obj) for k,(_,obj) in placed.items()}
        if rid and rid not in spaces:
            abort(404)
        lib=rooms.library(db) if manage else {}
        rows=entries(db,pid)
        specs=[r for r in rows if r["kind"]=="spec" and visible(r,g.user) and r["status"] not in {"Superseded","Voided"}]
        costs=[r for r in rows if r["kind"]=="estimate"] if manage else []
        images={a["id"] for a in db.all("SELECT a.id FROM assets a JOIN entries e ON e.id=a.id WHERE e.project=? AND substr(a.mime,1,6)='image/'",(pid,))}
        drawings=[r for r in rows if r["kind"] in {"photo","plan"} and not r["parent"] and r["status"]=="Published"
                  and visible(r,g.user) and r["audience"] in {"client","shared"} and
                  r["id"] in images]
        version=records.version([state,lib,rows]) if manage else ""
        if manage and not writing and request.args.get("check")=="1":return jsonify(version=version)
        room=spaces.get(rid)
        preview=None
        if writing:
            try:
                if version!=read_text("version"):
                    raise ValueError("This project changed. Review the current room list and try again.")
                intent=read_text("intent")
                prior={k:rooms.config_stamp(state,v) for k,v in spaces.items()}
                if rid in placed and intent=="remove":raise ValueError("Remove the plan trace before deleting this room.")
                if rid in protected and intent=="parameters":raise ValueError("Published plan rooms are locked.")
                if rid in managed and intent in {"attach","import"}:raise ValueError("Use Project builder for a traced room.")
                before_inputs={k:r["inputs"].copy() for k,r in spaces.items()}
                if intent=="add":
                    added=[]
                    for k in request.form.getlist("kind"):
                        count=1 if request.form.get("single")=="1" else int(request.form.get("qty_"+k) or 0)
                        if count<0 or len(added)+count>80:
                            raise ValueError("Add up to 80 rooms at once.")
                        for _ in range(count):
                            added.append(rooms.add(state,lib,read_text("floor"),k))
                    if not added:
                        raise ValueError("Enter a quantity beside at least one room.")
                    rid=added[0] if len(added)==1 else ""
                elif intent=="grid":
                    for key,r in spaces.items():
                        for k in rooms.GRID:
                            if key+"_"+k in request.form:
                                rooms.set_measure(r,k,request.form[key+"_"+k])
                        rooms.measurements(r)
                elif intent=="standards":
                    floor=read_text("floor")
                    if floor not in (*rooms.FLOORS,"All"):
                        abort(400)
                    state["standards"][floor]={k:read_text(k,160) for k in rooms.FINISHES}
                elif intent=="parameters" and room:
                    rooms.change(room,request.form,lib)
                    if any(r["floor"]==room["floor"] and r["name"].casefold()==room["name"].casefold() for k,r in spaces.items() if k!=rid):
                        raise ValueError("Room names must be unique on each floor.")
                    if any(r["data"].get("room_id")==rid and r["data"].get("room")!=rooms.label(room) and
                           (r["status"]!="Draft" or r["id"] in rooms.proposal_protection(rows)) for r in specs+costs):
                        raise ValueError("Issued or referenced scope prevents renaming this room.")
                    for r in specs+costs:
                        if r["data"].get("room_id")==rid and r["data"].get("room")!=rooms.label(room):
                            r["data"]["room"]=rooms.label(room)
                            update(db,r)
                elif intent=="copy" and room:
                    import copy
                    new_id=rooms.add(state,lib,read_text("floor"),room["kind"])
                    name=spaces[new_id]["name"]
                    spaces[new_id]=dict(copy.deepcopy(room),name=name,floor=read_text("floor"),shared=[])
                    spaces[new_id].pop("applied",None)
                    spaces[new_id].pop("roomScope",None)
                    rid=new_id
                elif intent=="remove" and room:
                    if any(r["data"].get("room_id")==rid for r in rows) or room["shared"]:
                        raise ValueError("Only rooms without attached scope or costs can be removed.")
                    state["plans"].pop(rid,None)
                    del spaces[rid]
                    rid=""
                elif intent=="unlink" and room:
                    if read_text("spec") in room["shared"]:
                        room["shared"].remove(read_text("spec"))
                elif intent=="attach" and room:
                    selected=next((r for r in specs if r["id"]==read_text("spec")),None)
                    if not selected:
                        raise ValueError("Choose a project spec.")
                    if request.form.get("shared"):
                        room["shared"]=list(dict.fromkeys(room["shared"]+[selected["id"]]))
                    else:
                        targets=[selected]+[r for r in costs if r["id"]==selected["data"].get("linked_estimate")]
                        locked=rooms.proposal_protection(rows)
                        if any(r["data"].get("room_id") or r["id"] in locked or r["status"]!="Draft" for r in targets):
                            raise ValueError("This scope is already assigned or locked. Use a shared reference.")
                        for r in targets:
                            r["data"].update(room=rooms.label(room),room_id=rid)
                            update(db,r)
                elif intent=="import" and room:
                    group=request.args.get("source","")
                    templates=source(db,"specs")
                    if not group.isdigit() or int(group)>=len(templates):
                        abort(400)
                    template=templates[int(group)]
                    catalog=source(db,"catalog")
                    if records.version([catalog,template])!=read_text("library_version"):
                        raise ValueError("Catalog or template changed. Review the current items.")
                    index=catalog_index(catalog)
                    defaults=project_defaults(db,pid)
                    titles={s["title"].casefold() for s in specs if s["data"].get("room_id")==rid}
                    imported=0
                    for i in dict.fromkeys(request.form.getlist("item")):
                        if not i.isdecimal() or int(i)>=len(template["items"]):
                            abort(400)
                        parsed=parse_item(template["items"][int(i)],index)
                        title=parsed.pop("title")
                        body=parsed.pop("body")
                        parsed.pop("raw",None)
                        if title.casefold() in titles:
                            continue
                        titles.add(title.casefold())
                        parsed.update(room=rooms.label(room),room_id=rid,layout_row=f"source-space-{rid}-{group}/{i}",
                                      source_name=template["name"],allowance=0,due="")
                        if parsed["lines"]:
                            data={k:parsed[k] for k in ("room","room_id","layout_row","category","source_name","lines")}
                            data.update(pricing=defaults["pricing"],rate=defaults["rate"])
                            calculate(data)
                            parsed["linked_estimate"]=insert(db,pid,"estimate",title,g.user["id"],data=data)
                        insert(db,pid,"spec",title,g.user["id"],body=body,data=parsed,audience="management")
                        imported+=1
                    flash(f"Added {imported} template items as private drafts. Existing titles were skipped. Review worksheet quantities and scope.","success")
                    return redirect(url_for("room_home",pid=pid,room=rid))
                elif intent=="map" and room:
                    plan_id=read_text("plan")
                    if plan_id:
                        if plan_id not in {r["id"] for r in drawings}:
                            abort(400)
                        coords=[float(read_text(k)) for k in ("x","y","w","h")]
                        x,y,w,h=coords
                        if not (0<=x<x+w<=100.001 and 0<=y<y+h<=100.001):
                            raise ValueError("Draw a rectangle within the plan.")
                        state["plans"][rid]=dict(plan=plan_id,coords=coords)
                    else:
                        state["plans"].pop(rid,None)
                elif intent in {"preview","apply"}:
                    catalog=source(db,"catalog")
                    defaults=project_defaults(db,pid)
                    preview=[(rooms.label(r),rooms.plan(state,k,lib,defaults,catalog,rows)) for k,r in spaces.items() if k not in managed and (not rid or k==rid)]
                    digest=records.version(preview)
                    if intent=="apply":
                        if read_text("digest")!=digest:
                            raise ValueError("The takeoff changed. Preview it again.")
                        for _,changes in preview:
                            rooms.apply(db,pid,g.user["id"],changes)
                        for key,space in spaces.items():
                            if key not in managed and (not rid or rid==key):
                                space["applied"]=rooms.config_stamp(state,space)
                        rooms.store(db,pid,state)
                        flash("Takeoff saved. Check unpriced items in OFC readiness.","success")
                        return redirect(url_for("room_home",pid=pid,room=rid or None))
                    return render_template("room_review.html",kind="rooms",project=project,preview=preview,version=version,digest=digest,rid=rid)
                else:
                    abort(400)
                targets=[]
                if intent=="parameters":
                    targets=[rid]
                elif intent in {"standards","grid"}:
                    targets=[k for k,r in spaces.items() if prior[k]!=rooms.config_stamp(state,r)
                             and (intent=="grid" or r.get("applied"))]
                if intent in {"grid","parameters"}:
                    for key in targets:
                        if key not in placed:continue
                        original=before_inputs[key]
                        r=spaces[key]
                        if key in protected:raise ValueError("Published plan rooms are locked.")
                        for k in fixed[key]:
                            if k in original:r["inputs"][k]=original[k]
                            else:r["inputs"].pop(k,None)
                        sid,obj=placed[key]
                        tracing.reflect(r,obj)
                        if key in managed:
                            obj['roomConfig']=rooms.config_stamp(state,r)
                sync_only=bool(targets) and all(key in managed for key in targets)
                targets=[key for key in targets if key not in managed]
                if targets:
                    catalog=source(db,"catalog")
                    defaults=project_defaults(db,pid)
                    added=updated=protected=pending=0
                    for key in targets:
                        changes=rooms.plan(state,key,lib,defaults,catalog,rows)
                        if any(c["action"]=="Remove" or c.get("duplicate") for c in changes):
                            pending+=1
                            spaces[key].pop("applied",None)
                            continue
                        rooms.apply(db,pid,g.user["id"],changes)
                        spaces[key]["applied"]=rooms.config_stamp(state,spaces[key])
                        added+=sum(c["action"]=="Add" for c in changes)
                        updated+=sum(c["action"]=="Update" for c in changes)
                        protected+=sum(c["action"] in {"Existing scope","Protected","Override"} for c in changes)
                    flash(f"Saved. Specs & selections · {added} created, {updated} refreshed, {protected} existing or protected items kept. Linked estimate groups updated.","success")
                    if pending:
                        flash(f"{pending} room(s) need review for removals or potential duplicates. Those estimates are unchanged.","error")
                else:
                    flash("Saved to Plan takeoff. Update builder drafts there before publishing." if sync_only else "Saved.","success")
                rooms.store(db,pid,state)
                if targets and pending and rid:
                    return redirect(url_for("room_home",pid=pid,room=rid,review=1))
                return redirect(url_for("room_home",pid=pid,room=rid or None))
            except (ValueError,InvalidOperation) as error:
                db.connection.rollback()
                flash(str(error) if isinstance(error,ValueError) else "Check the room measurements.","error")
                return redirect(url_for("room_home",pid=pid,room=rid or None))
        if manage and rid and rid not in managed and request.args.get("review")=="1":
            preview=[(rooms.label(room),rooms.plan(state,rid,lib,project_defaults(db,pid),source(db,"catalog"),rows))]
            return render_template("room_review.html",kind="rooms",project=project,preview=preview,version=version,digest=records.version(preview),rid=rid)
        cards={}
        for key,r in sorted(spaces.items(),key=lambda p:(rooms.FLOORS.index(p[1]["floor"]),natural(p[1]["name"]))):
            items=[s for s in specs if s["data"].get("room_id")==key or s["id"] in r["shared"]]
            if not items and g.user["role"] not in MANAGEMENT:
                continue
            choices=[s for s in items if s["data"].get("type")=="Selection"]
            chosen=sum("choice" in s["data"] for s in choices)
            owned=[c for c in costs if c["data"].get("room_id")==key]
            missing=sum(1 for c in owned for l in c["data"].get("lines",[]) if not l.get("quantity")
                        or (l.get("price") is None and Decimal(l["quantity"])))
            cards[key]=dict(name=r["name"],floor=r["floor"],scope=items,selected=chosen,count=len(choices),
                            pending=r.get("applied")!=rooms.config_stamp(state,r),missing=missing,
                            due=any(s["data"].get("due") and s["data"]["due"]<=now()[:10] and "choice" not in s["data"] for s in choices),
                            costs=owned,sell=sum(c["data"]["sell"] for c in owned),
                            allowance=sum(ofc.allowance(s["data"]) for s in items if s["data"].get("room_id")==key))
        if rid and rid not in cards:
            abort(404)
        templates=source(db,"specs") if manage and rid else []
        idx=request.args.get("source",type=int)
        master=templates[idx] if idx is not None and 0<=idx<len(templates) else None
        return render_template("rooms.html",project=project,kind="rooms",placed=placed,managed=managed,protected=protected,fixed=fixed,cards=cards,rid=rid,room=room,manage=manage,
            grid=rooms.GRID,templates=templates,master=master,library_version=records.version([source(db,"catalog"),master]) if master else "",
            lib=lib,floors=rooms.FLOORS,suggest=rooms.SUGGEST,measures=rooms.MEASURES,finishes=rooms.FINISHES,
            state=state,version=version,specs=specs,drawings=drawings,values=rooms.measurements(room) if room else {},
            defaults={k:rooms.finish(state,room,k) for k in rooms.FINISHES} if room else {})

from . import sandbox_reset

@app.route("/p/<pid>/reset-test",methods=["GET","POST"])
def reset_test(pid):
    require_role(sandbox_reset.ROLES)
    writing=request.method=="POST"
    with database(write=writing) as db:
        project=project_access(db,pid)
        data=sandbox_reset.inspect(db,project)
        if writing:
            if read_text("confirm")!=project["name"]:
                flash("No changes made. Enter the project name exactly.","error")
                return redirect(url_for("reset_test",pid=pid))
            sandbox_reset.reset(db,pid,g.user["id"],read_text("stamp"))
            flash("Test project reset. Default milestones restored.","success")
            return redirect(url_for("project_home",pid=pid))
        return render_template("reset_test.html",project=project,data=data)

from . import guide

@app.route('/p/<pid>/builder',methods=['GET','POST'])
def build_guide(pid):
    require_role(FINANCE)
    if g.space!='build': abort(404)
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing: db.lock(pid)
        state=linked_rooms(db,pid)
        room_version = None if writing else records.version([state, rooms.library(db), entries(db,pid)])
        b=state.setdefault('builder',dict(drafts={},config={}))
        if writing and URL and '"action":"template"' in request.form.get('change',''):
            db.run('SELECT pg_advisory_xact_lock(8325617)')
        templates=source(db,'guide_templates') or {}
        catalog=source(db,'catalog')
        defaults=project_defaults(db,pid)
        defaults['tax']=(source(db,'sheet.'+pid+'.build') or {}).get('tax',1300)
        defaults.update(rooms.library(db),standards=state['standards'])
        drafts=b['drafts']
        stale=set()
        for drawing in state.get('drawings',{}).values():
            for obj in drawing['geom']['shapes']:
                ref=drawing['links'].get(obj['id'])
                if ref in drafts and drafts[ref].get('drawingStamp')!=tracing.source_stamp(obj,drawing['geom']):
                    stale.add(ref)
        def revision():
            return records.version([b,templates,defaults,catalog,sorted(stale)])
        if not writing:
            results=guide.previews(b,defaults,catalog)
            current=revision()
            for key,value in results.items():
                if key in stale or drafts[key].get('ready')!=guide.stamp(drafts[key],value): drafts[key].pop('ready',None)
            return render_template('guide.html',project=project,kind='builder',room_version=room_version,
                floors=rooms.FLOORS,recipes=sorted(defaults['recipes']),spaces=state['rooms'],payload=dict(builder=b,templates=templates,
                version=current,steps=guide.STEPS,results=results,catalog=guide.catalog(catalog)))
        if request.form.get('version')!=revision():
            return jsonify(error='Another edit or pricing change occurred. Reload before continuing.'),409
        try:
            raw=request.form['change']
            if len(raw)>180000:raise ValueError('Split this room into smaller sections.')
            data=json.loads(raw)
            action=data['action']
            rid=data.get('rid','')
            if action=='new':
                rid=uid()
                drafts[rid]=dict(order=max([d['order'] for d in drafts.values()]+[0])+1,answers={},overrides={})
            if action in ('new','save','ready','template'):
                d=drafts[rid]
                if d.get('takeoff') and data.get('answers')!=d['answers']:abort(409)
                if d.get('published'):abort(409)
                answers=data['answers']
                if not isinstance(answers,dict):abort(400)
                for k,rows in answers.items():
                    if k not in guide.STEPS or not isinstance(rows,list) or not 1<=len(rows)<=60:abort(400)
                    for obj in rows:
                        if not isinstance(obj,dict) or any(type(v) not in (str,bool) or len(str(v))>360 for v in obj.values()):abort(400)
                if answers['Room'][0].get('floor') not in rooms.FLOORS:abort(400)
                step=int(data.get('step',0))
                if not 0<=step<=len(guide.STEPS) or not isinstance(data['overrides'],dict):abort(400)
                d.update(answers=answers,overrides=data['overrides'],step=step)
                b['config']=data['config']
                if action=='template':
                    title=data['title'].strip()[:80]
                    if not title:raise ValueError('Enter a template name.')
                    templates[title]={k:v for k,v in answers.items() if k in data['keys']}
                    if 'Room' in templates[title]:
                        templates[title]['Room']=[{**answers['Room'][0],'name':''}]
            elif action=='remove':
                if drafts[rid].get('published'):abort(409)
                sheet=state.get('drawings',{}).get(drafts[rid].get('drawing'))
                if sheet:sheet['links']={k:v for k,v in sheet['links'].items() if v!=rid}
                del drafts[rid]
            elif action!='publish':abort(400)
            if action=='template' and data.get('pricing'):
                templates[title]['_links']=b['config'].get('links',{})
                templates[title]['_rates']=b['config'].get('rates',{})
            results=guide.previews(b,defaults,catalog)
            if (action=='ready' and rid in stale) or (action=='publish' and stale):
                raise ValueError('Traced measurements have changed. Update builder drafts from Plan takeoff first.')
            if action=='ready':
                if results[rid]['errors']:raise ValueError('Resolve the required fields first.')
                d['ready']=guide.stamp(d,results[rid])
            if action=='publish':
                if not results or data.get('confirm')!='Publish':abort(400)
                guide.publish(db,pid,g.user['id'],state,b,results)
                results={}
            for key,result in results.items():
                draft=drafts[key]
                if draft.get('ready')!=guide.stamp(draft,result):draft.pop('ready',None)
            if action=='template': records.save(db,'guide_templates',templates)
            rooms.store(db,pid,state)
            return jsonify(version=revision(),rid=rid,results=results,ready=[k for k,v in drafts.items() if v.get('ready')])
        except (ValueError,TypeError,AttributeError,KeyError,IndexError,ArithmeticError) as exc:
            # Abort the transaction even when publication has already begun.
            abort(422,str(exc) if isinstance(exc,ValueError) else 'Check the entered measurements and rates.')

from . import tracing

@app.route('/p/<pid>/takeoff',methods=['GET','POST'])
def plan_takeoff(pid):
    require_role(FINANCE)
    if g.space!='build':abort(404)
    action=request.form.get('action','')
    writing=request.method=='POST'
    upload=None
    if writing and action=='upload':
        with database() as db:project_access(db,pid)
        try:
            file=request.files.get('drawing')
            if not file:raise ValueError('Choose an image or PDF first.')
            blob=file.read(25*1024**2+1)
            if len(blob)>25*1024**2:raise ValueError('Maximum drawing size is 25 MB.')
            page=int(request.form.get('page','1'))
            meta,upload=tracing.raster(blob,page)
        except ValueError as e:return jsonify(error=str(e)),422
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:db.lock(pid)
        state=linked_rooms(db,pid)
        sheets=state.setdefault('drawings',{})
        placed=tracing.placements(state)
        focus=request.args.get('room','')
        focus_floor=state['rooms'].get(focus,{}).get('floor')
        sid=request.args.get('sheet') or (placed[focus][0] if focus in placed else next((k for k,v in sheets.items() if v['floor']==focus_floor and not v.get('compare')),next(iter(sheets),'')))
        if sid and sid not in sheets:abort(404)
        sheet=sheets.get(sid)
        lib=rooms.library(db)
        catalog=source(db,'catalog')
        defaults=project_defaults(db,pid)
        defaults.update(lib,standards=state['standards'],tax=(source(db,'sheet.'+pid+'.build') or {}).get('tax',1300))
        def revision():
            return records.version([sheet,state.get('builder'),defaults,catalog,state['rooms'],sorted(tracing.placements(state))])
        def room_list():
            locations=tracing.placements(state)
            return {k:dict(**tracing.room_fields(state,k),sheet=page,shape=obj['id'] if obj else '',scope=bool(r.get('roomScope')))
                    for k,r in state['rooms'].items() if r['kind'] in lib['recipes']
                    for page,obj in [locations.get(k,('',None))]}
        if not writing:
            if request.args.get('check')=='1':return jsonify(version=revision())
            choices=[dict(id=k,name=x['name'],floor=x['floor'],compare=bool(x.get('compare'))) for k,x in sheets.items()]
            return render_template('plan_takeoff.html',project=project,kind='builder',payload=dict(
                sheet=sheet,sid=sid,choices=choices,spaces=room_list(),focus=focus,roomsUrl=url_for("room_home",pid=pid),version=revision(),floors=rooms.FLOORS,recipes=list(lib['recipes']),
                measures=rooms.MEASURES,extra=sorted(tracing.EXTRA),guide=url_for('build_guide',pid=pid),
                image=url_for('sheet_image',pid=pid,sid=sid) if sid else ''))
        if request.form.get('version')!=revision():return jsonify(error='Sheet or estimate changed elsewhere. Reload before saving.'),409
        try:
            if action=='upload':
                floor=read_text('floor')
                if floor not in rooms.FLOORS:raise ValueError('Choose a floor.')
                title=read_text('title',90) or secure_filename(file.filename)[:90] or floor
                if request.form.get('compare'):
                    if not sheet or sheet.get('compare') or not sheet['links'] or floor!=sheet['floor']:
                        raise ValueError('Select the same floor and update the original drawing drafts first.')
                    for obj in sheet['geom']['shapes']:
                        ref=sheet['links'].get(obj['id'])
                        if not ref or state['builder']['drafts'][ref].get('drawingStamp')!=tracing.source_stamp(obj,sheet['geom']):
                            raise ValueError('Update the original sheet drafts before comparing revisions.')
                ident=insert(db,pid,'plan',title,g.user['id'],data=dict(sheet='',revision='',due=''),body=f'Internal takeoff · {floor} · page {page}')
                db.run('INSERT INTO assets VALUES(?,?,?,?)',(ident,'takeoff.jpg','image/jpeg',upload))
                sheets[ident]=dict(**meta,name=title,page=page,floor=floor,links={},digest=hashlib.sha256(upload).hexdigest(),
                                  geom=dict(height='9',shapes=[]))
                if request.form.get('compare'):
                    baseline=state['builder']
                    results=guide.previews(baseline,defaults,catalog)
                    def snapshot(ref):
                        return results.get(ref) or baseline['drafts'][ref]['snapshot']
                    sheets[ident].update(compare=sid,baselineLinks=sheet['links'],original=sheet['geom'],
                        before={k:dict(sell=snapshot(v)['sell'],area=snapshot(v)['area'],missing=snapshot(v)['missing']) for k,v in sheet['links'].items()})
                rooms.store(db,pid,state)
                return jsonify(url=url_for('plan_takeoff',pid=pid,sheet=ident,room=focus or None))
            if not sheet:abort(404)
            raw=request.form['geometry']
            if len(raw)>350000:raise ValueError('Limit sheet data to 350 KB.')
            geom=json.loads(raw)
            if action not in ('preview','save','sync'):abort(400)
            if sheet.get('compare') and action=='sync':abort(409)
            original_version=revision()
            if not sheet.get('compare'):
                if any(o.get('place') for o in geom['shapes']):
                    attached={e['data'].get('room_id') for e in entries(db,pid) if e['kind'] in ('spec','estimate')}
                    for obj in geom['shapes']:
                        ref=obj.get('place')
                        if ref in state['rooms'] and ref not in placed and (ref in attached or state['rooms'][ref].get('applied')):
                            state['rooms'][ref]['roomScope']=True
                tracing.connect(state,sid,geom,lib)
            builder,links=tracing.project(state,sid,geom,lib)
            results=guide.previews(builder,defaults,catalog)
            previous=state.get('builder',dict(config={},drafts={}))
            prior=guide.previews(previous,defaults,catalog) if sheet['links'] else {}
            overview={}
            for key,ident in links.items():
                draft=builder['drafts'][ident]
                result=results.get(ident) or draft['snapshot']
                old=sheet.get('before',{}).get(key) or prior.get(ident)
                overview[key]=dict(delta=result['sell']-old['sell'] if old else None,
                    deltaArea=result['area']-old['area'] if old else None,cost=result['cost'],sell=result['sell'],missing=result['missing'],
                    errors=result['errors'],flags=result['flags'],published=bool(draft.get('published')),
                    selections=sum(l['selection'] for l in result['lines'] if not l['excluded']),
                    lines=[dict(name=l['name'],qty=l['qty'],unit=l['unit'],cost=l['total'],priced=l['price'] is not None,trade=l['trade'])
                           for l in result['lines'] if not l['excluded']])
            existing_room=''
            if action=='sync':
                if not links:raise ValueError('Trace a room or scope first.')
                for key,ref in list(links.items()):
                    if state['rooms'].get(ref,{}).get('roomScope'):
                        existing_room=ref
                        del links[key]
                        builder['drafts'].pop(ref,None)
                state['builder']=builder
                sheet['links']=links
            if action!='preview':
                sheet['geom']=geom
                rooms.store(db,pid,state)
            return jsonify(version=original_version if action=='preview' else revision(),summary=overview,links=sheet['links'],spaces=room_list(),reviewRoom=existing_room if not links else '')
        except (TypeError,ValueError,KeyError,AttributeError,IndexError,ArithmeticError) as e:
            return jsonify(error=str(e) if isinstance(e,ValueError) else 'Check the drawing inputs.'),422

@app.get('/p/<pid>/takeoff/<sid>/image')
def sheet_image(pid,sid):
    require_role(FINANCE)
    with database() as db:
        project_access(db,pid)
        sheet=rooms.get(db,pid).get('drawings',{}).get(sid)
        if not sheet:abort(404)
        asset=db.one('SELECT content FROM assets WHERE id=?',(sid,))
        if not asset or sheet['digest']!=hashlib.sha256(asset['content']).hexdigest():abort(409)
    return send_file(io.BytesIO(asset['content']),mimetype='image/jpeg')

@app.route('/standards', methods=['GET','POST'])
def standards():
    from .standards import DECISIONS, SECTIONS, FLOORS, ROOFS, check
    require_role(FINANCE)
    section=request.args.get('section','')
    query=request.args.get('q','').strip().casefold()
    rows=[r for r in DECISIONS if (not section or r['section']==section)
          and (str(r['number'])==query if query.isdigit() else query in (r['title']+' '+r['answer']).casefold())]
    result={}
    if request.method=='POST':
        try:
            result=check(request.form)
        except (InvalidOperation,ValueError,KeyError):
            flash('Check the quantities and select the applicable options.', 'error')
    return render_template('standards.html',rows=rows,sections=SECTIONS.values(),floors=FLOORS,
                           roofs=ROOFS,section=section,result=result)

from . import workflow

@app.get('/standards/workflows')
def workflow_register():
    require_role(FINANCE)
    term=request.args.get('q','').strip().lower()
    group=request.args.get('group','')
    rows=[r for r in workflow.RULES if (not group or r['group']==group) and
          (str(r['n'])==term if term.isdigit() else term in (r['title']+' '+r['body']).lower())]
    return render_template('workflow.html',total_rules=len(workflow.RULES),rows=rows,groups=workflow.GROUPS.values(),group=group)

@app.route('/p/<pid>/build-stages',methods=['GET','POST'])
def build_stages(pid):
    require_role(FINANCE)
    if g.space!='build':abort(404)
    with database(write=request.method=='POST') as db:
        project=project_access(db,pid)
        if request.method=='POST':db.lock(pid)
        state=rooms.get(db,pid)
        stages=state.get('stages',{})
        version=records.version(stages)
        if request.method=='POST':
            if request.form.get('version')!=version:abort(409,'Review the latest stage changes.')
            for i in range(1,len(workflow.STAGES)+1):
                key=str(i)
                status=read_text('status'+key)
                note=read_text('note'+key,500)
                if status not in ('Open','In progress','Review','Complete','N/A'):abort(400)
                old=stages.get(key,{})
                if status!=old.get('status','Open') or note!=old.get('note',''):
                    stages[key]=dict(status=status,note=note,by=g.user['name'],at=now())
            state['stages']=stages
            rooms.store(db,pid,state)
            return redirect(url_for('build_stages',pid=pid))
        total=sum(r['data']['cost'] for r in entries(db,pid,'estimate'))
        done=sum(v['status'] in ('Complete','N/A') for v in stages.values())
        return render_template('stages.html',project=project,stages=stages,names=workflow.STAGES,
                               version=version,total=total,done=done)

@app.route('/p/<pid>/footings',methods=['GET','POST'])
def footing_takeoff(pid):
    require_role(FINANCE)
    if g.space!='build':abort(404)
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:db.lock(pid)
        state=rooms.get(db,pid)
        shapes=workflow.sources(state)
        saved=state.get('footings',{})
        plan=saved.get('plan')
        existing=next((r for r in entries(db,pid,'estimate') if r['data'].get('footing_package')),None)
        vendor_rates=price_checker.state(db)['rates']
        material_items=price_checker.materials(db,{'custom':{}})
        version=records.version([saved,shapes,existing,vendor_rates,500])
        action=read_text('action') if writing else ''
        if writing and request.form.get('version')!=version:
            abort(409,'Drawing, pricing or estimate changed. Reload before saving.')
        prices=saved.get('prices',{}).copy()
        if writing:
            try:
                if action=='save':
                    plan=workflow.read(request.form,shapes)
                elif action not in ('prices','apply') or not plan:abort(400)
            except (ValueError,TypeError,OverflowError):
                abort(400,'Check run length, dimensions, stakes and drawing references. Use each trace only once.')
        result=None
        stamp=None
        total=0
        lines=[]
        missing=[]
        if plan:
            try:
                result=workflow.estimate(plan,shapes)
            except ValueError:
                if writing:abort(400,'Check traces, counts, cuts and pad courses (required over 12 inches). Match dates and pump options within each pour.')
                flash('Review or replace missing traces and save to recalculate.','error')
            if result:
                stamp=records.version([plan,result,[shapes.get(x['ref']) for x in plan['runs']]])
                winter_base=0
                result['contingency']=0
                for line in result['lines']:
                    k=line['key']
                    item_key='supply' if k.startswith('supply') else k
                    line['choices']=[r for r in vendor_rates.values() if r['item']==item_key and r['unit']==line['unit']]
                    if action in ('prices','apply'):
                        val=read_text('price'+k)
                        try:
                            if val and not 0<integer_money(val)<=100000000:raise ValueError
                        except ValueError:abort(400,'Enter a positive price or leave it pending.')
                        prices[k]=val
                    val=prices.get(k,line['default'])
                    line['rate']=val if val is not None else ''
                    if not val:
                        missing.append(line['name'])
                        continue
                    rate=integer_money(val)
                    cost=int((Decimal(line['quantity'])*rate).quantize(Decimal('1'),rounding='ROUND_HALF_UP'))
                    if line.get('winter'):winter_base+=cost
                    lines.append(dict(name=line['name'],quantity=line['quantity'],price=rate,total=cost,
                        unit=line['unit'],code='',catalog_id='mi:'+item_key if item_key in material_items else '',
                        cost_type=line.get('kind','Material'),note='Footing takeoff',formula=''))
                    line['contingency']=material_allowance(lines[-1])
                    result['contingency']+=line['contingency']
                    line['amount']=lines[-1]['total']
                    total+=line['amount']
                if winter_base:
                    protection=(winter_base+2)//4
                    result['protection']=protection
                    total+=protection
                    lines.append(dict(name='Winter protection · 25% of winter supply and labour',
                        quantity='1',price=protection,total=protection,unit='LS',code='',catalog_id='',
                        cost_type='Material',note='Recalculate if winter scope changes',formula=''))
        if writing:
            if action=='apply':
                if any(str(saved.get('prices',{}).get(l['key'],l['default']))!=str(l['rate']) for l in result['lines']):
                    abort(409,'Save changed prices and review the new total first.')
                if missing or not request.form.get('verify') or saved.get('stamp')!=stamp:
                    abort(409,'Save the current drawing measurements, confirm quantities and enter all unit prices first.')
                if existing or project.get('construction_authorized') or any(r['status'] not in ('Draft','Voided','Replaced') for r in entries(db,pid,'proposal')):
                    abort(409,'Already added or proposal protected. Review the estimate worksheet.')
                defaults=project_defaults(db,pid)
                data=dict(footing_package=True,category='Foundation',lines=lines,pricing=defaults['pricing'],
                          rate=defaults['rate'],verified_by=g.user['name'],verified_at=now(),snapshot=stamp)
                calculate(data)
                insert(db,pid,'estimate','Footings · forms, reinforcement, concrete and labour',g.user['id'],data=data)
                flash('Added one draft cost group. Review codes, labour and other scope in the worksheet.','success')
            if action=='save':
                saved['stamp']=stamp
            saved.update(plan=plan,prices=prices,by=g.user['name'],at=now())
            state['footings']=saved
            rooms.store(db,pid,state)
            return redirect(url_for('footing_takeoff',pid=pid))
        return render_template('footings.html',project=project,shapes=shapes,plan=plan or dict(cfg=workflow.DEFAULTS,runs=[{}]),
            rails=workflow.RAILS,result=result,version=version,existing=existing,total=total,missing=missing,
            stale=stamp!=saved.get('stamp'),saved=saved)

def design_invoice(db,pid,title,amount,tax,**refs):
    line=dict(title=title,amount=amount,tax=tax,total=amount+tax)
    return insert(db,pid,'invoice',title,g.user['id'],data=dict(space='design',kind='Design',
        period=now()[:10],lines=[line],total=amount+tax,adjustments=[],**refs))

@app.route('/p/<pid>/design-steps',methods=['GET','POST'])
def design_steps(pid):
    from datetime import datetime
    require_role(MANAGEMENT|{'client'})
    g.space='design'
    staff=g.user['role'] in MANAGEMENT
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:db.lock(pid)
        state=rooms.get(db,pid)
        flow=state.get('design_flow',{})
        clients=decision_clients(db,pid)
        primary=flow.get('primary',clients[0]['id'] if len(clients)==1 else '')
        active=any(c['id']==primary for c in clients)
        booking=active and primary==g.user['id'] and not getattr(g,'guest',False)
        decision=dc.can_vote(flow,clients,primary)
        invoices=entries(db,pid,'invoice',space='design')
        agreement=design_agreement(db,pid) if staff else None
        proposal=next((p for p in entries(db,pid,'proposal',space='design') if p['status']=='Signed'
                       and p['data'].get('type')=='Design Services Proposal'),None)
        visit=next((i for i in invoices if i['data'].get('site_proposal') and i['status']!='Voided'),None)
        design=next((i for i in invoices if i['id']==flow.get('invoice')),None)
        def paid(i):
            return bool(i and i['status']=='Reconciled' and i['data']['posted_total']==i['data']['total']
                and i['data'].get('payments',0)+i['data'].get('qb_credit',0)>=i['data']['total'])
        released=bool(proposal and (not proposal['data']['snapshot']['total'] or paid(visit) or flow.get('override')))
        quote=proposal["data"]["snapshot"] if proposal else {}
        quoted=quote.get("continuation",design_rates(db)["continuation"])
        ready=paid(design) or (flow.get("status")=="Proceed" and flow.get("fee")==0)
        phase='meeting' if ready else 'visit' if released and not flow.get('completed') else ''
        version=records.version([flow,proposal,visit,design,primary,sorted(dc.ids(clients))])
        if writing:
            if read_text('version')!=version:abort(409,'Status changed. Refresh before continuing.')
            action=read_text('action')
            if action=='primary' and g.user['role'] in FINANCE and not flow.get('invoice') and not flow.get('votes'):
                if read_text('primary') not in [c['id'] for c in clients]:abort(400)
                flow['primary']=read_text('primary')
            elif action=='override' and g.user['role'] in {'owner','operations'} and proposal and not released:
                if not read_text('reason'):abort(400)
                flow['override']=dict(reason=read_text('reason'),by=g.user['name'],at=now())
            elif action=='offer' and staff and phase and not flow.get(phase):
                try:
                    slots=[datetime.strptime(v,'%Y-%m-%dT%H:%M').isoformat(timespec='minutes')
                           for v in request.form.getlist('slot') if v]
                except ValueError:abort(400)
                if not slots or len(slots)>5 or min(slots)<=now()[:16]:abort(400,'Offer future times.')
                flow[phase+'_slots']=sorted(set(slots))
            elif action=='book' and booking and phase and not flow.get(phase):
                slot=read_text('slot')
                if slot not in flow.get(phase+'_slots',[]) or slot<=now()[:16]:abort(409)
                flow[phase]=slot
            elif action=='complete' and staff and released and not flow.get('completed'):
                if not read_text('notes'):abort(400)
                flow.update(notes=read_text('notes'),completed=now())
                flow.setdefault('research',dc.stamp())
                if quote.get("program"):
                    flow.update(status="Draft",scope=quote["sections"],terms=quote.get("conditions",""),
                                included=quote["program"]["included"],hourly=quote["program"]["hourly"])
            elif action in ('draft','publish') and staff and flow.get('completed') and flow.get('status','Draft') in ('Draft','Discussion'):
                try:
                    fee=integer_money(read_text('fee'))
                    tax=integer_money(read_text('tax'))
                    hourly=integer_money(read_text('hourly'))
                    included=workflow.count(read_text('included'),100)
                    if fee<0 or hourly<0 or not 0<=tax<=10000:raise ValueError
                except ValueError:abort(400,'Check pricing and revision count.')
                if "continuation" in quote and (fee!=quoted or tax!=quote["tax_rate"]):
                    abort(400,"Fees must match the signed offer. Revise the proposal before changing the quote.")
                if quote.get("program"):
                    if included!=quote["program"]["included"] or hourly!=quote["program"]["hourly"]:abort(400,"Match revision terms to the signed proposal.")
                    if action=="publish" and (not read_text("summary") or not read_text("reviewed")):
                        abort(400,"Share the findings and confirm the property review before publishing.")
                if action=='publish' and (not active or not read_text('scope')):abort(400,'Choose the primary client and enter a scope.')
                if action=='publish':
                    if flow.get('until') and flow['until']<dc.today():flow['returned']=True
                    dc.reset_votes(flow)
                    flow.update(until=design_terms.after(quote.get("program",{}).get("selection_days",90)),primary=primary,selection_proposal=proposal["id"],published_at=now())
                    flow.setdefault('offers',[]).append(dict(summary=read_text("summary"),scope=read_text("scope"),
                        primary=primary,at=flow["published_at"],fee=fee,tax=tax,proposal=proposal["id"]))
                flow.update(fee=fee,tax=tax,hourly=hourly,included=included,scope=read_text('scope'),
                    timeline=read_text('timeline'),summary=read_text('summary'),terms=read_text('terms'),
                    status='Pending' if action=='publish' else 'Draft')
            elif action in ('Proceed','Discussion','Decline') and decision and flow.get('status')=='Pending':
                if not proposal or flow.get("selection_proposal",proposal["id"])!=proposal["id"]:abort(409,"Review the revised agreement first.")
                if action=="Proceed" and quote.get("program") and read_text("confirm_design")!="yes":abort(400,"Confirm the design fee first.")
                if action=="Proceed" and any(i["data"].get("preliminary") and i["status"]!="Voided" for i in invoices):abort(409)
                actor=g.user['id']
                flow.setdefault('responses',[]).append(dict(action=action,by=actor,at=now(),response=read_text('response')))
                if action=='Proceed' and not dc.vote(db,pid,flow,clients,primary):
                    action='Pending'
                elif action in ('Discussion','Decline'):dc.reset_votes(flow)
                flow['status']=action
                flow['response']=read_text('response')
                if action!='Pending':
                    flow['decision_at']=now()
                    flow['decision_by']=actor
                if action=='Proceed':
                    flow['managed']=bool(quote.get('program',{}).get('guide'))
                if action=='Proceed' and flow['fee']:
                    flow['invoice']=design_invoice(db,pid,'Preliminary design',flow['fee'],prorate(flow['fee'],flow['tax']),
                        preliminary=True,design_proposal=proposal['id'],authorized_by=actor,authorized_at=now())
            elif action=='brief' and staff and ready:
                flow['brief']={k:read_text(k,3000) for k in ('building','rooms','finishes','systems','preferences','budget','notes_brief')}
            else:dc.process(db,pid,flow,clients,primary,staff,ready,quote,invoices,design_invoice)
            flow.setdefault('history',[]).append(dict(action=action,by=g.user['name'],at=now()))
            state['design_flow']=flow
            rooms.store(db,pid,state)
            return redirect(url_for('design_steps',pid=pid))
        return render_template('design_steps.html',dc=dc,booking=booking,plans=dc.files(db,pid) if staff and ready else [],
                base_price=dc.draft_price(db,pid) if staff and ready else 0,
                reminders=dc.alerts(flow,design,ready,staff,decision,agreement),agreement=agreement,project=project,flow=flow,primary=primary,decision=decision,
                clients=clients,staff=staff,proposal=proposal,visit=visit,design=design,released=released,ready=ready,
                version=version,phase=phase,quote=quote,quoted=quoted,at=now()[:16],tax_due=prorate(flow.get('fee',quoted),flow.get('tax',1300)))

from . import build_rules as rules, allowances

@app.route('/company/build-settings',methods=['GET','POST'])
def build_settings():
    require_role({'operations','owner'})
    writing=request.method=='POST'
    with database(write=writing) as db:
        if writing:
            db.run("INSERT INTO settings(key,value) VALUES('directory.build-master','{}') ON CONFLICT(key) DO NOTHING")
            db.run("UPDATE settings SET value=value WHERE key='directory.build-master'")
        cfg=rules.config(db)
        stamp=rules.stamp(cfg)
        if writing:
            try:rules.master(db,cfg)
            except (ValueError,OverflowError):abort(400,'Check working days and exclusions.')
            return redirect(url_for('build_settings'))
        partners=db.all("SELECT id,name FROM users WHERE role IN ('trade','vendor') AND disabled=0 ORDER BY name")
        return render_template('build_settings.html',cfg=cfg,version=stamp,partners=partners,roleset=rules.ROLES,events=rules.EVENTS)

@app.route('/p/<pid>/allowances',methods=['GET','POST'])
def tm_allowances(pid):
    require_role(FINANCE)
    if g.space!='build':abort(404)
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:db.lock(pid)
        cfg=rules.config(db)
        state=allowances.load(db,pid,cfg)
        partners={m['id']:m['name'] for m in people(db,pid) if m['role']=='trade'}
        for key,item in state['active'].items():
            if 'original' not in item or not item.get('frozen'):
                est=entry(db,item['group'],pid)['data']
                item.update(original=est['cost'],markup=est['sell']-est['cost'])
        refunds={}
        for k,item in state['active'].items():
            if item.get('change'):
                adj=entry(db,item['change'],pid)['data']
                if adj.get('refund_due') and not adj.get('refund_reference'):refunds[k]=adj['refund_due']
        stamp=rules.stamp([cfg,state,partners,refunds])
        if writing:
            action=request.form.get('action')
            if action in ('exception','publish'):
                item=state['active'].get(request.form.get('item'))
                if not item or item['stage']!='Internal Review':abort(400)
                fingerprint=records.version([item['actual'],item['original'],item['docs']])
                if action=='exception':
                    require_role(controls.OPS)
                    item.update(ops_review=fingerprint,ops_by=g.user['name'],ops_at=now())
                    records.save(db,'tm.'+pid,state)
                    return redirect(url_for('tm_allowances',pid=pid))
                require_role({'finance'})
                diff=item['actual']-item['original']
                p=controls.policy(db,pid)
                if (diff>p['review'] or diff*10000>p['threshold']*item['original']) and item.get('ops_review')!=fingerprint:
                    abort(409,'Operations review required.')
            try:allowances.operate(db,project,state,cfg,partners)
            except (ValueError,InvalidOperation) as e:abort(400,str(e))
            return redirect(url_for('tm_allowances',pid=pid))
        return render_template('allowances.html',project=project,kind='spec',s=state,version=stamp,
            partners=partners,refunds=refunds,authorized=rules.permitted(cfg,'reconcile'),tax=project_defaults(db,pid).get('tax',1300))

from . import coordination

@app.route('/p/<pid>/coordination',methods=['GET','POST'])
def coordinate(pid):
    if g.space!='build':abort(404)
    require_role(MANAGEMENT|CREW|PARTNERS)
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:db.lock(pid)
        cfg=rules.config(db)
        s=rules.settings(db,pid)
        members=people(db,pid)
        rows=entries(db,pid,'schedule')
        tasks={r['id']:r for r in rows}
        logs={r['id']:r for r in entries(db,pid,'log') if r['data'].get('delay_log') and visible(r,g.user)}
        extra=source(db,'holidays.'+pid) or []
        s['extra_dates']=extra
        stamp=rules.stamp([s,cfg,rows,logs,members])
        changes=None
        if writing:
            try:changes=coordination.process(db,project,s,cfg,rows,members,logs)
            except (ValueError,OverflowError,IndexError,KeyError) as e:abort(400,str(e))
            if changes is None:return redirect(url_for('coordinate',pid=pid))
        notices=[]
        if g.user['role'] in MANAGEMENT:
            seen=set()
            for i,n in reversed(list(enumerate(s['notices']))):
                if n['task'] not in tasks or n['task'] in seen:continue
                seen.add(n['task'])
                if not n['sent']:
                    notices.append((i,n,list(coordination.audiences(tasks[n['task']],members,cfg,s,n['event']))))
        return render_template('coordination.html',project=project,kind='schedule',s=s,cfg=cfg,version=stamp,
            notices=notices,approver=rules.permitted(cfg,'approve'),changes=changes,digest=records.version(changes),
            tasks=[r for r in rows if (r['status']=='Published' or r['id'] in logs.get(request.args.get('edit'),{}).get('data',{}).get('affected',[])) and visible(r,g.user)],today=now()[:10],
            partner=g.user['role'] in PARTNERS,logs=logs,edit=logs.get(request.args.get('edit'),{}).get('data',{}),
            prefs=coordination.preferences(cfg,g.user['id']))

# Staff and client workspaces remain separate from contractual approval endpoints.
from . import desk, connect, controls, supply, operations
operations.install(app,project_access,store_asset)
supply.install(app,project_access)
app.jinja_env.globals["invoice_summary"]=supply.invoice_summary
controls.install(app,project_access,budget_totals)
connect.install(app,project_access,act_record,store_asset)

@app.route('/p/<pid>/work',methods=['GET','POST'])
def project_work(pid):
    user=g.user
    role=user['role']
    manager=role in MANAGEMENT
    writing=request.method=='POST'
    with database(write=writing) as db:
        project=project_access(db,pid)
        if writing:
            db.lock(pid)
        members=people(db,pid)
        names={p['id']:p['name'] for p in members}
        key='work.'+pid
        if writing:
            items=source(db,key) or []
            intent=read_text('intent')
            if intent=='add':
                kind=read_text('kind')
                if kind not in desk.types_for(role):abort(403)
                assigned=read_text('assignee')
                if assigned and (not manager or not any(p['id']==assigned and p['role'] in desk.KINDS[kind][1].split()+['owner','operations'] for p in members)):
                    abort(403)
                try:
                    due=read_text('due')
                    if due:date.fromisoformat(due)
                    title=read_title()
                except ValueError:abort(400,'Enter a title and valid date.')
                item=dict(id=uid(),kind=kind,title=title,due=due,author=user['id'],assignee=assigned,
                    body=read_text('body',3500),state='Open',history=[],checks=[])
                items.insert(0,item)
            elif intent=='update':
                item=next((i for i in items if i['id']==read_text('id')),None)
                if not item or not desk.may_see(item,user):abort(404)
                if records.version(item)!=read_text('version'):abort(409,'This request changed. Refresh and try again.')
                state=read_text('state')
                if state not in desk.STATES:abort(400)
                if not manager and user['id']!=item['assignee'] and state!=item['state']:abort(403)
                if state=='Complete' and not manager:abort(403)
                checks=desk.CHECKS.get(item['kind'],[])
                if manager or user['id']==item['assignee']:
                    item['checks']=[s for s in checks if s in request.form.getlist('check')]
                    if state=='Complete' and len(item['checks'])!=len(checks):abort(400,'Finish the checklist first.')
                if manager and 'assignee' in request.form:
                    target=read_text('assignee')
                    if target and not any(p['id']==target and p['role'] in desk.KINDS[item['kind']][1].split()+['owner','operations'] for p in members):abort(403)
                    item['assignee']=target
                item['state']=state
            else:abort(400)
            item['history'].append(dict(at=now(),by=user['name'],state=item['state'],note=read_text('note',1500),
                assignee=names.get(item['assignee'],'Cedar Winds'),checks=list(item['checks'])))
            records.save(db,key,items)
            return redirect(url_for('project_work',pid=pid,tab='requests',_anchor='work-'+item['id']))
        rows=[r for r in entries(db,pid,space="all") if visible(r,user) and
              (not r['parent'] or r['kind'] not in ('file','photo') or visible(entry(db,r['parent'],pid),user))]
        panel=desk.project_data(db,project,rows)
        tab=request.args.get('tab','requests')
        if tab=='calendar':
            return desk.calendar(panel,project)
        required={'plans':'plan','studio':'spec','stock':'inventory','finance':'estimate','manual':'warranty'}
        if tab in required and required[tab] not in tabs(role):abort(403)
        if tab=='studio' and role not in MANAGEMENT|{'client'}:abort(403)
        if tab=='manual' and role not in MANAGEMENT|{'client'}:abort(403)
        if tab=='finance' and role not in FINANCE:abort(403)
        team=[p for p in members if p['role'] in MANAGEMENT]
        return render_template('desk.html',project=project,tab=tab,panel=panel,manager=manager,
            drawings=[r for r in rows if r["kind"]=="plan"] if manager else [],members=members if manager else [],team=team,types=desk.types_for(role),rules=desk.KINDS,
            states=desk.STATES,checks=desk.CHECKS,names=names,stamp=records.version,today=now()[:10],
            finance=finance_view(db,pid,'all')[1] if role in FINANCE else None)

@app.route('/p/<pid>/clock',methods=['GET','POST'])
def crew_clock(pid):
    from datetime import datetime
    require_role(MANAGEMENT|CREW)
    with database(write=request.method=='POST') as db:
        project=project_access(db,pid)
        user=g.user['id']
        key='clock.'+user
        if request.method=='POST':
            db.run('UPDATE users SET name=name WHERE id=?',(user,))
        timer=source(db,key) or {}
        if timer and timer['pid']!=pid:
            abort(409,'Finish your open shift in its original project first.')
        if request.method=='POST':
            if read_text('version')!=records.version(timer):abort(409)
            if read_text('intent')=='start' and not timer:
                if not read_text('title'):abort(400)
                records.save(db,key,dict(pid=pid,start=now(),title=read_title(),space=g.space))
            elif read_text('intent')=='stop' and timer:
                finish=now()
                try:
                    pause=int(read_text('break') or '0')
                    duration=(datetime.fromisoformat(finish)-datetime.fromisoformat(timer['start'])).total_seconds()-pause*60
                    amount=round(duration/36)
                except ValueError:abort(400)
                total=sum(r['data']['hours'] for r in entries(db,pid,'time',space='all') if r['author']==user and r['status']!='Returned' and r['data']['day']==timer['start'][:10])
                if pause<0 or amount<=0 or total+amount>2400 or finish[:10]!=timer['start'][:10]:
                    abort(400,'Check breaks or use manual hours for a shift crossing midnight. No hours submitted.')
                insert(db,pid,'time',timer['title'],user,status='Submitted',body=read_text('body'),
                    data=dict(task='',floor='',room='',person=g.user['name'],day=timer['start'][:10],hours=amount,
                              space=timer['space'],start=timer['start'],end=finish,break_minutes=pause))
                records.save(db,key,{})
                return redirect(url_for('hours',pid=pid,space=timer['space']))
            elif read_text('intent')=='cancel' and timer and read_text('confirm')=='yes':
                records.save(db,key,{})
            else:abort(400)
            return redirect(url_for('crew_clock',pid=pid))
        return render_template('clock.html',project=project,timer=timer,version=records.version(timer))

@app.get('/p/<pid>/drawing/<identifier>/compare')
def compare_drawing(pid,identifier):
    require_role(MANAGEMENT)
    with database() as db:
        project_access(db,pid)
        if allowed_entry(db,pid,identifier)['kind']!='plan':abort(404)
        asset=db.one('SELECT content FROM assets WHERE id=?',(identifier,))
        if not asset:abort(404)
    try:
        _,image=tracing.raster(bytes(asset['content']),request.args.get('page',1,type=int))
    except ValueError as e:abort(400,str(e))
    return send_file(io.BytesIO(image),mimetype="image/jpeg")

@app.get('/p/<pid>/stock/<identifier>/label')
def stock_label(pid,identifier):
    from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel
    from PIL import Image,ImageDraw
    with database() as db:
        project_access(db,pid)
        if allowed_entry(db,pid,identifier)['kind']!='inventory':abort(404)
    qr=QRCode(None,QRErrorCorrectLevel.M)
    qr.addData(url_for('detail',pid=pid,identifier=identifier,_external=True))
    qr.make()
    size=qr.getModuleCount()
    image=Image.new('1',((size+8)*6,)*2,1)
    draw=ImageDraw.Draw(image)
    for y in range(size):
        for x in range(size):
            if qr.isDark(y,x):
                draw.rectangle(((x+4)*6,(y+4)*6,(x+5)*6-1,(y+5)*6-1),fill=0)
    buf=io.BytesIO()
    image.save(buf,'PNG')
    buf.seek(0)
    return send_file(buf,mimetype='image/png')

@app.get('/portfolio/plan')
def resource_plan():
    require_role(MANAGEMENT)
    g.space='build'
    start=date.fromisoformat(now()[:10])
    try:start=date.fromisoformat(request.args.get('from',str(start)))
    except ValueError:abort(400)
    if not 1900<=start.year<=2200:abort(400)
    days=[start+timedelta(days=i) for i in range(14)]
    calendar,forecast=[],[]
    loads=defaultdict(int)
    capacity={}
    try:
        hours=int(request.args.get('hours',8))
        risk=int(request.args.get('risk',5))
        if not 1<=hours<=16 or not 0<=risk<=100:abort(400)
    except ValueError:abort(400)
    with database() as db:
        for p in workspaces.projects_for(db):
            cfg=rules.config(db)
            prefs=rules.settings(db,p['id'])
            holidays=source(db,'holidays.'+p['id'])
            people_by_id={r['id']:r['name'] for r in people(db,p['id'])}
            for r in entries(db,p['id'],'schedule',space='all'):
                d=r['data']
                if not d.get('start') or r['status']!='Published' or d.get('milestone') not in ('',None):continue
                cal=rules.calendar_for(cfg,prefs,r['partner'])
                available=[day for day in days if rules.working(day,cal) and str(day) not in holidays]
                span=[day for day in available if d['start']<=str(day)<=(d.get('finish') or d['start'])]
                if not span:continue
                if r['partner']:
                    person=capacity.setdefault(r['partner'],dict(name=people_by_id.get(r['partner'],'Assigned'),days=set(),count=0))
                    person['days'].update(available)
                    person['count']+=len(span)
                for day in span:
                    if r['partner']:loads[r['partner'],day]+=1
                calendar.append((p,r,people_by_id.get(r['partner'],'Unassigned'),span))
            if g.user['role'] in FINANCE:
                baseline,totals=finance_view(db,p['id'],'build')
                budget=budget_totals(db,p['id'])
                projected=sum(max(b['original']+b['changes'],b['actual']+b['open']) for _,b in budget)
                revenue=None
                if baseline:
                    revenue=baseline['data']['snapshot']['subtotal']+sum(r['data'].get('estimate_amount',0) for r in entries(db,p['id'],'change') if r['status']=='Accepted')
                exposed=sum(max(0,b['original']+b['changes']-b['actual']-b['open']) for _,b in budget)
                forecast.append((p,totals,projected,revenue,projected+round(exposed*risk/100)))
    return render_template('resource_plan.html',start=start,days=days,calendar=calendar,loads=loads,
                            forecast=forecast,capacity=capacity,hours=hours,risk=risk,before=start-timedelta(days=14),after=start+timedelta(days=14))

# A separate interpreter never inherits production database, mail or integration settings.
from threading import Lock
_design_review_lock = Lock()

@app.post("/company/design-program/walkthrough")
def design_walkthrough():
    import subprocess, sys
    from pathlib import Path
    require_role({"owner"})
    if not _design_review_lock.acquire(blocking=False):
        return "A design walkthrough is already running. Try again shortly.", 409
    try:
        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            [sys.executable, "tests/design_rehearsal.py"], cwd=root,
            env={"PYTHONPATH":".:tests","PYTHONDONTWRITEBYTECODE":"1"},
            timeout=55, capture_output=True, check=True, text=True,
        )
        return render_template("walkthrough.html", pages=json.loads(result.stdout))
    except (subprocess.SubprocessError, ValueError):
        app.logger.exception("Design walkthrough did not finish")
        return "The isolated design checks did not finish. Review the release before issuing.", 503
    finally:
        _design_review_lock.release()
