"""Build preview. All effects are local. Costs in cents, quantities in decimal units."""

from datetime import date, timedelta
from decimal import Decimal as D, InvalidOperation, ROUND_HALF_UP
from collections import defaultdict
from calendar import monthrange
from statistics import median
import re, csv, io, json, base64, hashlib
from flask import g, request, abort, render_template, url_for, redirect, send_file, flash
from .db import database
from .domain import entries, entry, insert, update, integer_money, money, now, uid, finance_view
from .source_data import source
from . import records, estimating, price_checker, bill_lines
from .controls import today, need

OPS = {"operations", "owner"}
FM = {"finance"}
MAN = OPS | FM | {"pm"}
ALLOC = FM | {"pm"}
STAFF = MAN | {"admin", "shop", "field", "architecture", "interior"}
PARTNER = {"trade", "vendor"}
TABS = {
    "Bills": MAN | {"admin"} | PARTNER,
    "Mappings": FM | {"admin"},
    "Payments": FM,
    "Forecast": OPS | FM,
    "Stock": MAN | {"shop"},
    "Prices": MAN,
    "Bid packages": MAN,
    "Takeoff": STAFF,
    "Activity": MAN,
}
RESPONSES = [
    "Verified",
    "Partially verified",
    "Incorrect pricing",
    "Incorrect quantity",
    "Work incomplete",
    "Materials not received",
    "Deficiency identified",
    "Incorrect allocation",
    "More information required",
    "Rejected",
]


def rounded(n):
    return int(D(str(n)).quantize(D("1"), rounding=ROUND_HALF_UP))


def day(d=None):
    return date.fromisoformat(str(d)) if d else today()


def norm(t):
    return " ".join(t.lower().split())


def amt(k="amount", zero=False):
    n = integer_money(val(k))
    need(n >= 0 if zero else n > 0, "Check the amount.")
    return n


def qty(k="qty", zero=False):
    x = D(val(k))
    need(x.is_finite() and x <= 10000000 and (x >= 0 if zero else x > 0))
    return x


def val(k, default=None):
    v = request.form.get(k, "").strip()
    if not v and default is None:
        abort(400, "Missing " + k)
    return v or default


def choose(k, options):
    v = val(k)
    need(v in options)
    return v


def dt(k):
    return day(val(k)).isoformat()


def stamp(action):
    return dict(at=now(), by=g.user["name"], role=g.user["role"], action=action)


def csv_file(name, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    for row in rows:
        w.writerow(
            [
                ("'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "-", "+", "@")) else x)
                for x in row
            ]
        )
    return send_file(
        io.BytesIO(buf.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=name + ".csv",
    )


def initial():
    return dict(
        bills={},
        maps={},
        lots={},
        issues={},
        rates={},
        recurring={},
        payroll={},
        cash={},
        rules={},
        reviews={},
        credits={},
        log=[],
        days={},
        permissions={},
    )


def raw_lines(groups):
    result = {}
    for r in groups:
        for i, l in enumerate(r["data"].get("lines", [])):
            if D(l.get("quantity") or 0) <= 0:
                continue
            category = r["data"].get("category") or "General"
            result[r["id"] + "-" + str(i)] = dict(
                name=l["name"],
                unit=l.get("unit", ""),
                code=l.get("code") or category,
                group=category,
                qty=str(l["quantity"]),
                price=l.get("price"),
                item=l.get("catalog_id") or l["name"],
            )
    return result


class Panel:
    def __init__(self, db, project, projects, state, tab, partners):
        self.db = db
        self.project = project
        self.pid = project["id"]
        self.projects = projects
        self.s = state
        self.tab = tab
        self.partners = partners
        self.cards = []
        self.role = g.user["role"]
        self.event = None
        self.result = None
        self.rows = entries(db, self.pid, space="build")
        self.base = next(
            (r for r in self.rows if r["kind"] == "proposal" and r["status"] == "Acknowledged"), None
        )

    def card(self, title, sub="", badge=""):
        self.current = dict(title=title, sub=sub, badge=badge, lines=[], forms=[], links=[])
        self.cards.append(self.current)

    def line(self, *args):
        self.current["lines"].append(" · ".join(map(str, args)))

    def link(self, title, **args):
        self.current["links"].append((title, url_for("supply", pid=self.pid, tab=self.tab, **args)))

    def form(self, key, title, fields=(), roles=None):
        if roles is not None and self.role not in roles:
            return False
        self.current["forms"].append((key, title, fields))
        if request.method == "POST" and request.form.get("action") == key:
            need(not self.event, "Duplicate action", 409)
            self.event = stamp(title + " · " + str(self.current["title"]))
            self.event.update(project=self.pid, key=key, reason=val("reason", ""))
            return True
        return False


def install(app, access):
    @app.route("/p/<pid>/supply", methods=["GET", "POST"])
    def supply(pid):
        g.space = "build"
        role = g.user["role"]
        tabs = [k for k, v in TABS.items() if role in v]
        if not tabs:
            abort(403)
        tab = request.args.get("tab", tabs[0])
        if tab not in tabs:
            abort(403)
        write = request.method == "POST"
        with database(write=write) as db:
            project = access(db, pid)
            if write:
                db.run(
                    "INSERT INTO settings(key,value) VALUES('directory.supply.v1','{}') ON CONFLICT(key) DO NOTHING"
                )
                db.run("UPDATE settings SET value=value WHERE key='directory.supply.v1'")
                db.lock(pid)
            state = initial() | dict(source(db, "supply.v1"))
            projects = {
                p["id"]: p["name"]
                for p in db.all("SELECT id,name FROM projects")
                if role in OPS
                or db.one("SELECT uid FROM members WHERE project=? AND uid=?", (p["id"], g.user["id"]))
            }
            partners = {
                r["id"]: r["name"]
                for r in db.all(
                    "SELECT u.id,u.name FROM users u JOIN members m ON u.id=m.uid WHERE m.project=? AND u.disabled=0 AND u.role IN ('vendor','trade')",
                    (pid,),
                )
            }
            p = Panel(db, project, projects, state, tab, partners)
            p.codes, p.items = bill_lines.choices(db, p.rows) if tab == "Bills" and role in ALLOC else ([], {})
            ver = records.version([state, p.rows, role, pid, tab, p.codes, p.items])
            if write:
                need(val("version") == ver, "This view changed. Reload before saving.", 409)
            if tab == "Activity":
                p.card("Change history", "Most recent first")
                for x in reversed(state["log"]):
                    if x["project"] == pid:
                        p.line(x["at"][:16], x["by"], x["action"], x["reason"])
            else:
                try:
                    {
                        "Bills": bills,
                        "Mappings": mappings,
                        "Payments": payments,
                        "Forecast": forecast,
                        "Stock": stock,
                        "Prices": prices,
                        "Bid packages": packages,
                        "Takeoff": takeoff,
                    }[tab](p)
                except (ValueError, InvalidOperation, IndexError, KeyError, OverflowError, ZeroDivisionError):
                    if not write:
                        raise
                    abort(400, "Check the submitted fields and totals.")
            if write:
                if not p.event:
                    abort(403)
                state["log"].append(p.event)
                records.save(db, "supply.v1", state)
                return redirect(url_for("supply", pid=getattr(p, "destination", pid), tab=tab, _anchor=getattr(p,"anchor",None)))
            if p.result:
                return p.result
            return render_template(
                "supply.html", project=project, tabs=tabs, tab=tab, cards=p.cards, ver=ver, panel=p
            )


def mappings(p):
    maps = p.s["maps"]
    p.card(
        "Invoice mapping manager",
        "Use the supplier on the original document. Never map the forwarding administrator.",
    )
    if p.form(
        "map",
        "Map first invoice",
        [
            ("vendor", "Supplier"),
            ("contact", "Original supplier email"),
            (
                "labels",
                "Labels in order: reference, date, subtotal, HST, total",
                "text",
                "Invoice,Date,Subtotal,HST,Total",
            ),
        ],
    ):
        labels = val("labels").split(",")
        need(len(labels) == 5 and all(x.strip() for x in labels))
        need(norm(val("vendor")) not in maps, "Edit the existing mapping.")
        maps[norm(val("vendor"))] = dict(
            vendor=val("vendor"), contact=val("contact"), labels=labels, active=False
        )
    for k, m in list(maps.items()):
        p.card(m["vendor"], m["contact"], "Approved" if m["active"] else "Needs review")
        p.line(*m["labels"])
        if p.form(
            "edit" + k,
            "Edit mapping",
            [
                ("contact", "Supplier contact", "text", m["contact"]),
                ("labels", "Reference, date, subtotal, tax and total labels", "text", ",".join(m["labels"])),
            ],
        ):
            labels = val("labels").split(",")
            need(len(labels) == 5 and all(a.strip() for a in labels))
            m.update(contact=val("contact"), labels=labels, active=False)
        if p.form(
            "approve" + k,
            "Approve mapping",
            [
                ("qb", "QuickBooks vendor"),
                ("terms", "Terms in days", "number", "30"),
                ("repeat", "Recurring", ["No", "Yes"]),
            ],
            FM,
        ):
            m.update(qb=val("qb"), terms=int(val("terms")), repeat=val("repeat"), active=True)
            need(0 <= m["terms"] <= 365)
        if p.form("disable" + k, "Disable", roles=FM):
            m["active"] = False
        if p.form("reset" + k, "Reset mapping", [("reason", "Reason")], FM):
            del maps[k]


def attach():
    f = request.files.get("file")
    if not f or not f.filename:
        return None
    data = f.read(6000001)
    need(
        0 < len(data) <= 6000000 and f.filename.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".eml")),
        "Attach a PDF, photo or email up to 6 MB.",
    )
    return dict(name=f.filename, body=base64.b64encode(data).decode(), digest=hashlib.sha256(data).hexdigest())


def extract(text, m):
    result = {}
    for label, key in zip(
        m.get("labels", ["Invoice", "Date", "Subtotal", "HST", "Total"]),
        ["ref", "date", "subtotal", "tax", "amount"],
    ):
        match = re.search(r"(?im)^\s*" + re.escape(label.strip()) + r"\s*[:#=]?\s*\$?([^\n]+)", text)
        if match:
            result[key] = match[1].strip().replace(",", "")
    return result


def matches(b, rows):
    words = set(re.findall(r"\w{3,}", norm(b["notes"] + " " + b["vendor"])))
    scores = defaultdict(int)
    for row in rows:
        if row["kind"] not in ("estimate", "po", "bill"):
            continue
        d = row["data"]
        code = d.get("category")
        if not code:
            continue
        terms = [row["title"], code, d.get("reference", ""), row["id"]] + [
            l["name"] for l in d.get("lines", [])
        ]
        scores[code] += len(words.intersection(re.findall(r"\w{3,}", norm(" ".join(terms)))))
    return sorted(((v, k) for k, v in scores.items() if v), reverse=True)


def read_csv(columns):
    file = request.files.get("csv")
    need(file and file.filename, "Select a CSV.")
    data = file.read(2000001)
    need(len(data) <= 2000000)
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    need(reader.fieldnames == columns, "Required header: " + ",".join(columns))
    rows = list(reader)
    need(0 < len(rows) <= 1000 and all(None not in r and all(v is not None for v in r.values()) for r in rows))
    return rows


def review_lines(p, k, b):
    rows, detected = bill_lines.split_tax(b.get("drafts") or b["alloc"])
    tax = b.get("qb_tax", 0) + detected
    rows = rows or [dict(line="", amount=b["amount"] - tax)]
    if any(row.get("pid", p.pid) not in p.projects for row in rows):
        return
    rows = bill_lines.suggest([dict(r) for r in rows], p.items)
    p.current["review"] = dict(key=k, rows=rows, total=b["amount"], tax=tax, saved=b.get("reviewed", False))
    if request.method != "POST" or request.form.get("action") != "lines" + k:
        return
    p.form("lines" + k, "Review invoice lines", roles=ALLOC)
    need(len(request.form.getlist("invoice_project")) == 1 and "row_pid" not in request.form,
         "Choose one project for the entire bill.")
    target = choose("invoice_project", p.projects)
    need(len(request.form.getlist("qb_tax")) <= 1)
    if "qb_tax" in request.form:
        tax = amt("qb_tax", True)
    need(0 <= tax < b["amount"], "Check the tax amount against the supplier bill.")
    fields = ("line", "quantity", "rate", "amount", "code", "material", "po")
    data = [request.form.getlist("row_" + f) for f in fields]
    need(0 < len(data[0]) <= 500)
    result = []
    confirm = choose("intent", ["save", "confirm"]) == "confirm"
    for values in zip(*data, strict=True):
        row = dict(zip(fields, [v.strip() for v in values]))
        need(all(len(v) <= 1200 for v in row.values()))
        row["pid"] = target
        need(row["line"] and row["amount"])
        need(not bill_lines.is_tax(row["line"]), "Enter sales tax once in the QuickBooks tax field.")
        row["amount"] = integer_money(row["amount"])
        need(row["amount"] != 0)
        if row["material"]:
            item = p.items.get(row["material"])
            need(item, "Select a matching Material Item or clear the field.")
            row["catalog_id"] = item["id"]
            row["code"] = row["code"] or item["code"]
        if confirm:
            need(row["code"], "Assign each cost code before confirmation.")
        if row["po"]:
            order = entry(p.db, row["po"], row["pid"])
            need(
                order["kind"] == "po"
                and order["status"] in ("Issued", "Acknowledged", "Delivered")
                and order["data"].get("category") == row["code"],
                "Review the order and cost code.",
            )
        result.append(row)
    if confirm:
        need(sum(r["amount"] for r in result) + tax == b["amount"],
             "The pre-tax lines plus QuickBooks tax must match the original invoice.")
    b.setdefault("line_versions", []).append(
        dict(
            **stamp("Confirmed lines" if confirm else "Saved draft"),
            before=b.get("drafts") or b["alloc"],
            after=result,
            previous_tax=b.get("qb_tax",0), qb_tax=tax,
        )
    )
    if target != b["pid"]:
        b["history"].append(stamp("Invoice moved from " + p.projects[b["pid"]] + " to " + p.projects[target]))
        p.event["project"] = target
    p.destination = target
    p.anchor = "bill-" + k
    b.update(
        pid=target,
        qb_tax=tax,
        drafts=[] if confirm else result,
        alloc=result if confirm else [],
        reviewed=True,
        status="Allocated" if confirm else "Line review",
        disputed=0,
    )
    b.pop("reply", None)
    b["history"].append(
        stamp(("Confirmed" if confirm else "Saved for review") + " · " + str(len(result)) + " lines")
    )


def bills(p):
    s = p.s
    partner = p.role in PARTNER
    p.card(
        "Incoming bills",
        "Preview portal@thebetterwaytobuild.com intake with a saved .eml or text PDF. Check each line against the original. Enter scanned bills manually.",
    )
    fields = [("vendor", "Supplier or trade")] if not partner else []
    fields += [
        ("ref", "Invoice number", "optional"),
        ("amount", "Invoice total", "optional"),
        ("due", "Due date", "optional"),
        ("notes", "Invoice text, PO, job reference, delivery address or lines", "area"),
        ("file", "Original document", "file"),
    ]
    if not partner:
        fields.append(("channel", "Source", ["Manual", "Forwarded email", "QuickBooks import"]))
    if p.form("new", "Submit bill", fields):
        vendor = g.user["name"] if partner else val("vendor")
        f = attach()
        text = val("notes", "")
        try:
            content = bill_lines.read_file(f)
        except ValueError:
            abort(400, "Upload one invoice at a time.")
        text = (content + "\n" + text).strip()
        drafts, tax = bill_lines.split_tax(bill_lines.parse(content) or bill_lines.parse(text))
        m = s["maps"].get(norm(vendor), {})
        if not m.get("active"):
            m = {}
        parsed = extract(text, m)
        if not m:
            for line in text.splitlines():
                ref_match = re.fullmatch(r"(?i)\s*invoice(?:\s*(?:no\.?|number|#))?[:#\s]+([\w./-]+)\s*", line)
                if ref_match and ref_match[1].lower() not in ("date", "total", "no", "number"):
                    parsed["ref"] = ref_match[1]
                total_match = re.fullmatch(
                    r"(?i)\s*(?:(?:grand|invoice)\s+total|total(?:\s+due)?|amount due)[:=\s]+(?:CAD\s*)?\$?([\d,]+(?:\.\d{2})?)\s*(?:CAD)?\s*",
                    line,
                )
                if total_match:
                    parsed["amount"] = total_match[1].replace(",", "")

        if not tax and re.fullmatch(r"\d+(?:\.\d{1,2})?",parsed.get("tax","")):
            tax = integer_money(parsed["tax"])
        ref = val("ref", parsed.get("ref", ""))
        amount = integer_money(val("amount", parsed.get("amount", "0")))
        need(ref and amount > 0, "Enter a reference and positive total or attach a readable invoice.")
        due = val("due", "") or str(today() + timedelta(days=m.get("terms", 30)))
        day(due)
        for b in s["bills"].values():
            need(
                not (
                    (norm(b["vendor"]), norm(b["ref"])) == (norm(vendor), norm(ref))
                    or f
                    and any(a["digest"] == f["digest"] for a in b["files"])
                ),
                "Duplicate invoice or original document.",
                409,
            )
        s["bills"][uid()] = dict(
            pid=p.pid,
            author=g.user["id"],
            vendor=vendor,
            ref=ref,
            amount=amount,
            due=due,
            channel="Partner" if partner else val("channel"),
            notes=text,
            files=[f] if f else [],
            parsed=parsed,
            status="Unassigned",
            alloc=[],
            approved=0,
            paid=0,
            credited=0,
            history=[],
            created=now(),
            mapped=bool(m),
            drafts=drafts,
            qb_tax=tax if 0 <= tax < amount else 0,
        )
    if partner:
        for b in s["bills"].values():
            if b["author"] == g.user["id"] and b["pid"] == p.pid:
                p.card(b["ref"], money(b["amount"]), "Received")
        return
    if p.role == "finance" and p.form(
        "import",
        "Import QuickBooks bills (CSV)",
        [("csv", "Supplier,Reference,Total,Due (YYYY-MM-DD)", "file")],
    ):
        rows = read_csv(["Supplier", "Reference", "Total", "Due"])
        for r in rows:
            v, ref = r["Supplier"], r["Reference"]
            need(v and ref and integer_money(r["Total"]) > 0)
            need(
                not any(
                    norm(v) == norm(x["vendor"]) and norm(ref) == norm(x["ref"]) for x in s["bills"].values()
                ),
                "Duplicate bill. Batch rolled back.",
                409,
            )
            s["bills"][uid()] = dict(
                pid=p.pid,
                author=g.user["id"],
                vendor=v,
                ref=ref,
                amount=integer_money(r["Total"]),
                due=str(day(r["Due"])),
                channel="QuickBooks import",
                notes="",
                files=[],
                parsed={},
                status="Unassigned",
                alloc=[],
                approved=0,
                paid=0,
                credited=0,
                history=[],
                created=now(),
                mapped=s["maps"].get(norm(v), {}).get("active", False),
            )
    if p.role == "finance" and p.form(
        "policy",
        "Verification reminders",
        [("days", "Days until reminder", "number", "3"), ("escalate", "Escalate to Operations", ["No", "Yes"])],
    ):
        s.update(reminder=int(val("days")), escalate=val("escalate") == "Yes")
        need(1 <= s["reminder"] <= 90)
    for k, b in list(s["bills"].items()):
        if b["pid"] != p.pid:
            continue
        if any(a.get("pid", p.pid) not in p.projects for a in b["alloc"] + b.get("drafts", [])):
            continue
        status = b["status"]
        title = b["vendor"] + " / " + b["ref"]
        p.card(title, money(b["amount"]) + " · Due " + b["due"] + " · " + b["channel"], status)
        p.current["bill_id"] = k
        if not b["mapped"]:
            p.line("Mapping pending · review supplier in Mappings")
        p.line(b["notes"][:700])
        if b["parsed"]:
            p.line("Extracted", *["%s %s" % i for i in b["parsed"].items()])
        for i, f in enumerate(b["files"]):
            p.link(f["name"], file=k + "-" + str(i))
            if request.args.get("file") == k + "-" + str(i):
                p.result = send_file(
                    io.BytesIO(base64.b64decode(f["body"])),
                    download_name=f["name"],
                    as_attachment=True,
                    mimetype="application/octet-stream",
                )
        if p.role == "admin":
            for line in b.get("drafts", []):
                p.line("Draft", line["line"], money(line["amount"]))
            continue
        if p.role not in ALLOC or status == "Pending verification":
            for line in b.get("drafts", []):
                p.line("Draft", line["line"], money(line["amount"]))
        if b.get("reply") and not b.get("posted"):
            p.line("Finance review requested · " + b["reply"][:10])
        if b["approved"]:
            p.line(
                "Approved",
                money(b["approved"]),
                "Paid",
                money(b["paid"]),
                "Credit",
                money(b["credited"]),
                "Outstanding",
                money(b["amount"] - b["paid"] - b["credited"]),
            )
        if b.get("disputed") and not b.get("posted"):
            p.line(
                "Verified",
                money(b["amount"] - b["disputed"]),
                "Disputed",
                money(b["disputed"]),
                "Follow up " + b["follow"],
            )
            if p.form(
                "follow" + k,
                "Set dispute follow-up",
                [
                    ("when", "Next review", "date"),
                    ("reason", "Investigation notes"),
                    ("file", "Evidence", "file"),
                ],
                FM,
            ):
                b["follow"] = dt("when")
                b["history"].append(stamp(val("reason")))
                f = attach()
                if f:
                    b["files"].append(f)
        if b.get("request") and status == "Pending verification":
            late = (today() - day(b["request"])).days >= s.get("reminder", 3)
            p.line(
                "PM task · " + b["question"],
                "Reminder due" if late else "Requested " + b["request"],
                "Operations review" if late and s.get("escalate") else "",
                "Due soon" if day(b["due"]) <= today() + timedelta(days=3) else "",
            )
        picks = matches(b, p.rows)
        hints = [name for id, name in p.projects.items() if norm(name) in norm(b["notes"])]
        hints += (
            [p.project["name"]]
            if p.project["address"] and norm(p.project["address"]) in norm(b["notes"])
            else []
        )
        for other in s["bills"].values():
            if other["vendor"] == b["vendor"] and other.get("posted"):
                for a in other["alloc"]:
                    if a["pid"] in p.projects:
                        picks.append((1, a["code"]))
        if picks or hints:
            p.line("Suggestions · confirm before posting", *dict.fromkeys(hints + [x[1] for x in picks[:5]]))
        if len(set(hints)) > 1 or any(x != p.project["name"] for x in hints):
            p.current["conflict"] = True
            p.line("Check the project reference. If this bill covers multiple jobs, ask the supplier for separate invoices.")
        editable = (p.role in ALLOC and not b.get("posted") and not b["paid"] and not b["approved"]
                    and status not in ("Pending verification", "Approved"))
        for j, a in enumerate([] if editable else b["alloc"]):
            p.line(j + 1, a["code"], a["line"], money(a["amount"]))
            if a.get("material"):
                p.line("Material Item", a["material"])
        for h in b["history"]:
            p.line(h["at"][:10], h["by"], h["action"])
        remaining = b["amount"] - b.get("qb_tax", 0) - sum(a["amount"] for a in b["alloc"])
        if not editable and b.get("qb_tax"):
            p.line("Pre-tax " + money(b["amount"] - b["qb_tax"]), "QuickBooks tax " + money(b["qb_tax"]))
        if not b.get("posted") and (b.get("qb_tax",0) >= b["amount"] or any(
                bill_lines.is_tax(a["line"]) for a in b["alloc"])):
            remaining = b["amount"]
            p.line("Reconfirm the pre-tax lines before posting.")
        if (
            not b.get("posted")
            and not b["paid"]
            and not b["approved"]
            and status not in ("Pending verification", "Approved")
        ):
            if p.role in ALLOC:
                review_lines(p, k, b)
            if p.form(
                "correct" + k,
                "Correct bill and reset allocations",
                [
                    ("ref", "Reference", "text", b["ref"]),
                    ("amount", "Total", "number", b["amount"] / 100),
                    ("due", "Due", "date", b["due"]),
                    ("reason", "Reason"),
                ],
                ALLOC,
            ):
                ref = val("ref")
                need(
                    not any(
                        i != k and norm(t["vendor"]) == norm(b["vendor"]) and norm(t["ref"]) == norm(ref)
                        for i, t in s["bills"].items()
                    )
                )
                b.update(
                    ref=ref,
                    amount=amt(),
                    due=dt("due"),
                    status="Unassigned",
                    drafts=b.get("drafts") or b["alloc"],
                    alloc=[],
                    approved=0,
                    disputed=0,
                )
                b["history"].append(stamp("Correction · " + val("reason")))
        if not b.get("posted") and any(a["pid"] != b["pid"] for a in b["alloc"]):
            p.line("Project mismatch. Return this invoice for correction before approval.")
            continue
        if not remaining and not b.get("posted") and not b["paid"] and status != "Pending verification":
            if p.form("verify" + k, "Request PM verification", [("reason", "Task or question")], FM):
                b.update(
                    status="Pending verification", question=val("reason"), request=str(today()), approved=0
                )
                b["history"].append(stamp(val("reason")))
        if status == "Pending verification" and p.form(
            "reply" + k,
            "Respond to Finance",
            [
                ("response", "Finding", RESPONSES),
                ("disputed", "Disputed amount", "number", 0),
                ("reason", "Line numbers and comments"),
                ("file", "Evidence", "file"),
            ],
            {"pm"},
        ):
            response = choose("response", RESPONSES)
            dispute = amt("disputed", True)
            need(dispute <= b["amount"] and (not dispute if response == "Verified" else dispute > 0))
            b.update(
                status=response,
                disputed=dispute,
                reply=now(),
                follow=str(today() + timedelta(days=s.get("reminder", 3))),
            )
            b["history"].append(stamp(response + " · " + money(dispute) + " · " + val("reason")))
            f = attach()
            if f:
                b["files"].append(f)
        if (
            not remaining
            and not b.get("posted")
            and b["paid"] < b["amount"]
            and p.form(
                "approve" + k,
                "Finance decision",
                [
                    (
                        "choice",
                        "Resolution",
                        [
                            "Approve verified portion",
                            "Hold",
                            "Request correction",
                            "Request credit",
                            "Investigate",
                            "Full override",
                        ],
                    ),
                    ("reason", "Reason for exception", "optional"),
                ],
                FM,
            )
        ):
            decision = val("choice")
            reason = val("reason", "")
            if decision == "Full override":
                need(reason, "Document the override.")
                amount = b["amount"]
            elif decision == "Approve verified portion":
                need(
                    status in ("Allocated", "Verified", "Partially verified")
                    or b.get("disputed", 0) > 0
                    and status in RESPONSES
                )
                amount = b["amount"] - b.get("disputed", 0)
                need(amount > 0)
            else:
                need(decision in ("Hold", "Request correction", "Request credit", "Investigate") and reason)
                amount = b["paid"] + b["credited"]
            need(amount >= b["paid"] + b["credited"])
            b.update(
                approved=amount,
                status=(
                    ("Approved" if amount == b["amount"] else "Partly approved")
                    if amount > b["paid"] + b["credited"]
                    else decision
                ),
            )
            b["history"].append(stamp(decision + " " + reason))
        if (
            b["approved"] == b["amount"]
            and not remaining
            and not b.get("posted")
            and p.form("post" + k, "Confirm QuickBooks posting", [("qb", "Posted QuickBooks reference")], FM)
        ):
            for a in b["alloc"]:
                a["record"] = insert(
                    p.db,
                    a["pid"],
                    "bill",
                    title + " · " + a["line"],
                    g.user["id"],
                    status="Posted",
                    data=dict(
                        category=a["code"],
                        amount=a["amount"],
                        reference=b["ref"],
                        due=b["due"],
                        po_id=a["po"],
                        ap=k,
                        catalog_id=a.get("catalog_id", ""),
                        material=a.get("material", ""),
                        quantity=a.get("quantity", ""),
                        unit_price=a.get("rate", ""),
                        qb=val("qb"),
                    ),
                )
            b["posted"] = val("qb")
            b["history"].append(stamp("QuickBooks " + b["posted"]))


def payments(p):
    s = p.s
    p.card(
        "Payment planner",
        "Finance only · Payments are made outside the portal. Use verified QuickBooks references.",
    )
    output = [["Supplier", "Bill", "Due", "Scheduled", "Batch", "Open CAD", "Disputed CAD", "Terms"]]
    for k, b in list(s["bills"].items()):
        if b["pid"] != p.pid or any(a["pid"] not in p.projects for a in b["alloc"]):
            continue
        balance = b["amount"] - b["paid"] - b["credited"]
        ready = b["approved"] - b["paid"] - b["credited"]
        disputed = max(0, min(balance, b.get("disputed", 0))) if b["approved"] != b["amount"] else 0
        batch = b.get("batch", "")
        terms = b.get("terms", "")
        output.append(
            [
                b["vendor"],
                b["ref"],
                b["due"],
                b.get("scheduled", ""),
                batch,
                balance / 100,
                disputed / 100,
                terms,
            ]
        )
        if not balance:
            continue
        p.card(
            b["vendor"] + " / " + b["ref"],
            money(balance) + " outstanding · " + b["due"],
            "Overdue" if day(b["due"]) < today() else b["status"],
        )
        p.line(
            "Available for payment",
            money(ready),
            "Disputed",
            money(disputed),
            batch,
            b.get("scheduled", ""),
            terms,
        )
        if b.get("discount"):
            p.line("Early payment", b["discount"])
        if ready > 0:
            if p.form(
                "schedule" + k,
                "Schedule payment",
                [
                    ("when", "Payment date", "date", b["due"]),
                    ("batch", "Batch", ["Weekly", "Biweekly", "Monthly", "Custom"]),
                    ("terms", "Terms", "optional"),
                    ("discount", "Early discount and deadline", "optional"),
                ],
            ):
                b.update(
                    scheduled=dt("when"),
                    batch=val("batch"),
                    terms=val("terms", ""),
                    discount=val("discount", ""),
                )
            if p.form(
                "paid" + k,
                "Reconcile external payment",
                [("amount", "Paid", "number", ready / 100), ("qb", "QuickBooks payment ID")],
            ):
                amount = amt()
                ref = norm(val("qb"))
                need(
                    amount <= ready and ref not in s.setdefault("paidrefs", {}),
                    "Duplicate reference or amount exceeds approved balance.",
                )
                s["paidrefs"][ref] = k
                b["paid"] += amount
                b["history"].append(stamp("Reconciled " + money(amount) + " · " + ref))
                if b["paid"] + b["credited"] == b["amount"]:
                    for a in b["alloc"]:
                        if a.get("record"):
                            r = entry(p.db, a["record"], a["pid"])
                            r["data"].update(paid_at=now(), paid_by=g.user["name"])
                            update(p.db, r)
        if b.get("posted") and p.form(
            "credit" + k,
            "Import reconciled credit",
            [
                ("qb", "Reconciled QuickBooks credit ID"),
                ("amount", "Credit"),
                ("code", "QuickBooks cost code"),
                ("pid", "QuickBooks project", p.projects),
            ],
        ):
            ref = norm(val("qb"))
            need(ref not in s["credits"] and amt() <= balance)
            s["credits"][ref] = dict(
                bill=k, code=val("code"), pid=choose("pid", p.projects), amount=amt(), history=[], done=False
            )
    for ref, c in s["credits"].items():
        b = s["bills"][c["bill"]]
        if b["pid"] != p.pid or c["pid"] not in p.projects:
            continue
        p.card(
            "Credit · " + ref,
            money(c["amount"]) + " / " + p.projects[c["pid"]] + " / " + c["code"],
            "Applied" if c["done"] else "Finance review",
        )
        for h in c["history"]:
            p.line(h)
        if c["done"]:
            continue
        options = {
            str(i): a["code"] + " / " + a["line"] for i, a in enumerate(b["alloc"]) if a["pid"] in p.projects
        }
        if p.form("apply" + ref, "Review and apply", [("index", "Intended allocation", options)]):
            a = b["alloc"][int(choose("index", options))]
            if (a["pid"], a["code"]) != (c["pid"], c["code"]):
                c["hold"] = True
                c["history"].append("On hold · correct QuickBooks to " + a["pid"] + " / " + a["code"])
                c["target"] = [a["pid"], a["code"]]
            else:
                need(
                    not c.get("hold")
                    and c["amount"]
                    <= min(a["amount"] - a.get("credits", 0), b["amount"] - b["paid"] - b["credited"])
                )
                a["credits"] = a.get("credits", 0) + c["amount"]
                b["credited"] += c["amount"]
                c["done"] = True
                insert(
                    p.db,
                    a["pid"],
                    "bill",
                    "Credit " + ref,
                    g.user["id"],
                    status="Posted",
                    data=dict(
                        category=a["code"],
                        amount=-c["amount"],
                        ap=c["bill"],
                        reference=ref,
                        paid_at=now(),
                        paid_by=g.user["name"],
                    ),
                )
        if c.get("hold") and p.form(
            "resync" + ref,
            "Verify corrected QuickBooks import",
            [
                ("pid", "Reimported project", p.projects),
                ("code", "Reimported cost code"),
                ("reason", "Verification reference"),
            ],
        ):
            new = [choose("pid", p.projects), val("code")]
            c["history"].append("Was " + c["pid"] + " / " + c["code"] + " · verified " + val("reason"))
            c.update(pid=new[0], code=new[1], hold=new != c["target"])
    if request.args.get("export"):
        p.result = csv_file("payables", output)
    batches = defaultdict(int)
    for b in s["bills"].values():
        if b["pid"] == p.pid and b.get("scheduled"):
            batches[(b["scheduled"], b.get("batch", ""))] += max(0, b["approved"] - b["paid"] - b["credited"])
    for (when, batch), amount in sorted(batches.items()):
        if amount:
            p.card(batch + " · " + when, money(amount), "Scheduled")
    p.card("Payment register", "Filter above by supplier, reference, batch or status.")
    p.link("Export register", export="yes")


def advance(d, frequency, start):
    if frequency == "Weekly":
        return d + timedelta(days=7)
    months = {"Monthly": 1, "Quarterly": 3, "Annual": 12}[frequency]
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, min(start.day, monthrange(y, m + 1)[1]))


def holidays(year):
    # Canadian bank closures observed in Ontario. Finance can add dates.
    from dateutil.easter import easter

    result = {easter(year) - timedelta(days=2)}
    for m, d in [(1, 1), (7, 1), (9, 30), (11, 11), (12, 25), (12, 26)]:
        x = date(year, m, d)
        while x.weekday() > 4 or x in result:
            x += timedelta(days=1)
        result.add(x)
    for m, n in [(2, 3), (8, 1), (9, 1), (10, 2)]:
        x = date(year, m, 1)
        result.add(x + timedelta(days=(-x.weekday()) % 7 + 7 * (n - 1)))
    x = date(year, 5, 24)
    result.add(x - timedelta(days=x.weekday()))
    return result


def payday(d, s):
    if str(d) in s["days"]:
        return day(s["days"][str(d)])
    closed = holidays(d.year) | set(map(day, s.get("closed", [])))
    while d.weekday() > 4 or d in closed:
        d -= timedelta(days=1)
    return d


def payroll(s):
    rows = sorted((k, v) for k, v in s["payroll"].items() if day(k) <= today())
    return rounded(D(sum(v for _, v in rows[-3:])) / 3) if len(rows) >= 3 else None


def variance(actual, expected, threshold, percent):
    delta = abs(actual - expected)
    return delta > threshold and (not expected or delta * 10000 > expected * percent)


def recurring_amount(r, d):
    history = sorted((day(k), v) for k, v in r["history"].items() if day(k) < d)
    if r["method"] == "Fixed" or not history:
        return r["amount"]
    if r["method"] == "Seasonal":
        prior = [v for k, v in history if k.year == d.year - 1 and k.month == d.month]
        if prior:
            return prior[-1]
    return rounded(D(sum(v for _, v in history[-3:])) / min(3, len(history)))


def forecast(p):
    s = p.s
    company = request.args.get("scope") == "company"
    start = day(request.args.get("start"))
    end = (
        day(request.args.get("end"))
        if request.args.get("end")
        else start + timedelta(days=int(request.args.get("days", 30)) - 1)
    )
    need(0 <= (end - start).days <= 730)
    ids = list(p.projects) if company else [p.pid]
    p.card(
        "Net cash flow",
        str(start) + " through " + str(end),
        "Company · accessible projects" if company else p.project["name"],
    )
    for n in (7, 14, 30, 60, 90):
        p.link(str(n) + " days", days=n, scope="company" if company else "project")
    p.link("Project" if company else "Company", scope="project" if company else "company")
    events = []

    def add(d, kind, name, value):
        if value and start <= max(today(), day(d)) <= end:
            events.append((str(d), kind, name, value))

    if company:
        if p.form(
            "paycsv",
            "Import QuickBooks weekly totals",
            [("csv", "Period,Gross,Employer (YYYY-MM-DD, CAD, CAD)", "file")],
            FM,
        ):
            for r in read_csv(["Period", "Gross", "Employer"]):
                need(
                    r["Period"]
                    and day(r["Period"]) <= today()
                    and integer_money(r["Gross"]) > 0
                    and integer_money(r["Employer"]) >= 0
                )
                s["payroll"][r["Period"]] = integer_money(r["Gross"]) + integer_money(r["Employer"])
        rate = payroll(s)
        if rate is not None:
            dates = {today() + timedelta(days=i) for i in range((end - today()).days + 10)}
            for d in sorted(dates):
                if d.weekday() == 4 and payday(d, s) >= today():
                    add(payday(d, s), "Anticipated", "Weekly payroll", -rate)
        else:
            p.line("Payroll needs three completed weekly periods.")
        if p.form(
            "payroll",
            "Record completed QuickBooks payroll",
            [
                ("when", "Period ending", "date"),
                ("gross", "Gross wages"),
                ("extra", "Employer contributions", "number", 0),
            ],
            FM,
        ):
            need(day(dt("when")) <= today())
            s["payroll"][dt("when")] = amt("gross") + amt("extra", True)
        if p.form(
            "holiday",
            "Override one Friday",
            [("when", "Regular Friday", "date"), ("date", "Forecast date", "date")],
            FM,
        ):
            need(day(dt("when")).weekday() == 4)
            s["days"][dt("when")] = dt("date")
    if p.form(
        "forecastPolicy",
        "Forecast settings",
        [
            ("delay", "Receipt delay in days", "number", s.get("delay", 0)),
            ("grace", "Missing bill grace period", "number", s.get("grace", 7)),
        ],
        FM,
    ):
        for key in ("delay", "grace"):
            s[key] = int(val(key))
            need(0 <= s[key] <= 365)
    for k, b in s["bills"].items():
        if b["pid"] not in ids:
            continue
        name = b["vendor"] + " " + b["ref"]
        due = b.get("scheduled") or b["due"]
        open_amt = b["amount"] - b["paid"] - b["credited"]
        ready = max(0, b["approved"] - b["paid"] - b["credited"])
        disputed = min(open_amt - ready, b.get("disputed", 0))
        add(due, "Confirmed", name, -ready)
        add(b["due"], "Disputed", name, -disputed)
        add(b["due"], "Pending", name, -(open_amt - ready - disputed))
    for pid in ids:
        rows = entries(p.db, pid, space="all")
        invoiced = set()
        used = defaultdict(int)
        for b in s["bills"].values():
            for a in b["alloc"]:
                if a["pid"] == pid:
                    used[a["po"]] += a["amount"]
        for r in rows:
            d = r["data"]
            key = r["id"]
            label = p.projects[pid] + " / " + r["title"]
            if r["kind"] == "bill" and not d.get("ap") and r["status"] in ("Draft", "Posted"):
                used[d.get("po_id")] += d["amount"]
                if not d.get("paid_at"):
                    add(
                        d.get("due") or today(),
                        "Confirmed" if r["status"] == "Posted" else "Pending",
                        label,
                        -d["amount"],
                    )
            if r["kind"] == "invoice" and r["status"] != "Voided":
                invoiced.update(d.get("adjustments", []))
                if d.get("kind") == "Draw":
                    invoiced.add("draw" + str(d.get("period")))
                if d.get("site_proposal"):
                    invoiced.add(d["site_proposal"])
        baseline, view = finance_view(p.db, pid, "build")
        for r in rows:
            d = r["data"]
            key = r["id"]
            label = p.projects[pid] + " / " + r["title"]
            due = d.get("due") or d.get("finish") or d.get("end") or d.get("start") or today()
            if r["kind"] == "po" and r["status"] in ("Issued", "Acknowledged", "Delivered"):
                add(due, "Committed", label, -max(0, d["amount"] - used[key]))
            incoming = 0
            if r["kind"] == "invoice" and r["status"] != "Voided":
                incoming = d.get("posted_total", d["total"]) - sum(
                    d.get(x, 0) for x in ("payments", "qb_credit", "tm_credit")
                )
            if r["kind"] == "change" and r["status"] == "Accepted" and key not in invoiced:
                incoming = d.get("total", 0)
                due = today().replace(day=monthrange(today().year, today().month)[1])
            if (
                baseline
                and r["kind"] == "schedule"
                and str(d.get("milestone", "")).isdigit()
                and "draw" + str(d["milestone"]) not in invoiced
                and (d.get("due") or d.get("finish") or d.get("end") or d.get("start"))
            ):
                from .domain import milestone_amounts

                incoming = milestone_amounts(view["ofc"], baseline["data"]["snapshot"]["closeout"])[
                    int(d["milestone"])
                ]
            if incoming > 0:
                expected = s.setdefault("receiptDates", {}).get(key) or str(
                    day(due) + timedelta(days=s.get("delay", 0))
                )
                add(
                    expected,
                    "Published receipt" if r["status"] == "Reconciled" else "Expected receipt",
                    label,
                    incoming,
                )
                if pid == p.pid and p.form(
                    "date" + key,
                    "Adjust receipt · " + r["title"],
                    [("date", "Expected receipt", "date", expected)],
                    FM,
                ):
                    s["receiptDates"][key] = dt("date")
    if p.form(
        "rec_import", "Import recurring expense history", [("csv", "Supplier,Category,Date,Amount", "file")], FM
    ):
        for row in read_csv(["Supplier", "Category", "Date", "Amount"]):
            key = records.version([company or p.pid, row["Supplier"], row["Category"]])
            r = s.setdefault("candidates", {}).setdefault(
                key,
                dict(pid="" if company else p.pid, name=row["Supplier"], category=row["Category"], history={}),
            )
            need(row["Date"] and day(row["Date"]) <= today() and integer_money(row["Amount"]) > 0)
            r["history"][row["Date"]] = integer_money(row["Amount"])
    for key, r in list(s.get("candidates", {}).items()):
        if r["pid"] != ("" if company else p.pid):
            continue
        p.card(r["name"], r["category"] + " · " + str(len(r["history"])) + " records", "Suggested recurrence")
        if p.form(
            "candidate" + key,
            "Review history",
            [
                ("freq", "Decision", ["Dismiss", "Weekly", "Monthly", "Quarterly", "Annual"]),
                ("when", "Next date", "date", str(today())),
                ("method", "Estimate", ["Last three", "Fixed", "Seasonal"]),
            ],
            FM,
        ):
            freq = choose("freq", ["Dismiss", "Weekly", "Monthly", "Quarterly", "Annual"])
            if freq != "Dismiss":
                s["recurring"][key] = dict(
                    **r,
                    start=dt("when"),
                    freq=freq,
                    method=val("method"),
                    skip=[],
                    threshold=10000,
                    percent=1500,
                    amount=r["history"][max(r["history"])],
                )
            del s["candidates"][key]
    if p.form(
        "expense",
        "Add forecast item",
        [
            ("name", "Expense or contract"),
            ("category", "Category"),
            ("amount", "Forecast amount"),
            ("when", "First date", "date"),
            ("freq", "Frequency", ["Once", "Weekly", "Monthly", "Quarterly", "Annual"]),
            ("method", "Estimate", ["Last three", "Fixed", "Seasonal"]),
            ("threshold", "Alert above CAD", "number", 100),
            ("percent", "And above %", "number", 15),
        ],
        FM,
    ):
        s["recurring"][uid()] = dict(
            pid="" if company else p.pid,
            name=val("name"),
            category=val("category"),
            amount=amt(zero=True),
            start=dt("when"),
            freq=choose("freq", ["Once", "Weekly", "Monthly", "Quarterly", "Annual"]),
            method=val("method"),
            history={},
            skip=[],
            threshold=amt("threshold", True),
            percent=amt("percent", True),
        )
    for k, r in s["recurring"].items():
        if not (r["pid"] in ids or company and not r["pid"]):
            continue
        p.card(r["name"], r["category"], r["freq"])
        if p.form(
            "rec_edit" + k,
            "Adjust recurring forecast",
            [
                ("amount", "Forecast", "number", r["amount"] / 100),
                ("method", "Method", ["Fixed", "Last three", "Seasonal"]),
                ("threshold", "Alert CAD", "number", r["threshold"] / 100),
                ("percent", "Alert %", "number", r["percent"] / 100),
            ],
            FM,
        ):
            r.update(
                amount=amt(zero=True),
                method=val("method"),
                threshold=amt("threshold", True),
                percent=amt("percent", True),
            )
        first = d = day(r["start"])
        while d <= end:
            token = k + str(d)
            amount = recurring_amount(r, d)
            if str(d) not in r["history"] and str(d) not in r["skip"]:
                eligible = {
                    i: b["vendor"] + " / " + b["ref"]
                    for i, b in s["bills"].items()
                    if b["pid"] in ids
                    and (not r["pid"] or b["pid"] == r["pid"])
                    and not b.get("matched")
                    and norm(b["vendor"]) in norm(r["name"])
                }
                match = [
                    i for i in eligible if s["bills"][i]["amount"] == amount and s["bills"][i]["due"] == str(d)
                ]
                if (
                    len(match) != 1
                    or sum(
                        1
                        for candidate in s["recurring"].values()
                        if candidate["pid"] == r["pid"] and norm(candidate["name"]) == norm(r["name"])
                    )
                    > 1
                ):
                    add(d, "Anticipated", r["name"], -amount)
                label = "Awaiting invoice" if d < today() else "Expected"
                p.line(
                    d,
                    label,
                    money(amount),
                    "Finance reminder" if (today() - d).days >= s.get("grace", 7) else "",
                )
                if p.form(
                    "adjust" + token,
                    "Review " + str(d),
                    [
                        (
                            "bill",
                            "Match, dismiss or reschedule",
                            {"skip": "Dismiss", "move": "Reschedule", **eligible},
                        ),
                        ("date", "New date", "optional"),
                    ],
                    FM,
                ):
                    selection = val("bill")
                    if selection in eligible:
                        b = s["bills"][selection]
                        b["matched"] = token
                        r["history"][str(d)] = b["amount"]
                        if variance(b["amount"], amount, r["threshold"], r["percent"]):
                            b["alert"] = amount
                    else:
                        need(selection in ("skip", "move"))
                        r["skip"].append(str(d))
                        if selection == "move":
                            s["cash"][token] = dict(
                                pid=r["pid"], name=r["name"], date=dt("date"), amount=amount
                            )
            if r["freq"] == "Once":
                break
            d = advance(d, r["freq"], first)
    for k, m in list(s["cash"].items()):
        if m["pid"] in ids or company and not m["pid"]:
            add(m["date"], "Anticipated", m["name"], -m["amount"])
            if p.form("remove" + k, "Clear " + m["name"] + " " + m["date"], roles=FM):
                del s["cash"][k]
    for k, b in s["bills"].items():
        if b["pid"] not in ids or b.get("dismissed"):
            continue
        if "alert" in b or not b.get("matched") and b["amount"] > 10000:
            old = b.get("alert", 0)
            p.card(
                b["vendor"] + " / " + b["ref"],
                "Expected "
                + money(old)
                + " · actual "
                + money(b["amount"])
                + " · difference "
                + money(b["amount"] - old),
                "Check variance" if old else "Check unforecasted bill",
            )
            if p.form("investigate" + k, "Investigate difference", [("reason", "Review notes")], FM):
                b["investigation"] = val("reason")
            if b.get("investigation"):
                p.line("Under review", b["investigation"])
            if p.form("ack" + k, "Acknowledge or dismiss one-time bill", roles=FM):
                b["dismissed"] = True
    total = sum(a for _, _, _, a in events)
    p.card(
        "Net cash flow · " + money(total),
        "Receipts less payments · opening balances excluded",
        str(len(events)) + " events",
    )
    for category in sorted(set(e[1] for e in events)):
        p.line(category, money(sum(a for _, c, _, a in events if c == category)))
    for d, kind, name, value in sorted(events):
        p.line(d, kind, name, money(value))
    p.cards.insert(0, p.cards.pop())


INTERVALS = {
    "Lumber": 30,
    "Structural wood": 30,
    "Concrete": 60,
    "Reinforcing steel": 60,
    "Fasteners": 180,
    "Hardware": 180,
    **dict.fromkeys(
        [
            "Insulation",
            "Drywall",
            "Windows",
            "Doors",
            "Roofing",
            "Siding",
            "Electrical",
            "Plumbing",
            "Specialty",
            "Other",
        ],
        90,
    ),
}


def rate_for(s, lot):
    item = lot["item"]
    r = s["rates"].get(item, {})
    if not r:
        return None, "Replacement Price Required"
    days = s.setdefault("intervals", {})
    limit = next(
        (days[x] for x in [item, r["vendor"], lot["category"]] if x in days), INTERVALS.get(lot["category"], 90)
    )
    return r["price"], "Review overdue" if (today() - day(r["date"])).days >= limit else "Current"


def prices(p):
    s = p.s
    p.card(
        "Price Checker · shop queue",
        "Review overdue rates without holding up work. Missing rates require Finance sign-off.",
    )
    if p.form(
        "interval",
        "Override review interval",
        [("name", "Exact item, vendor or category"), ("days", "Days", "number", 90)],
    ):
        n = int(val("days"))
        need(0 < n <= 3650)
        s.setdefault("intervals", {})[val("name")] = n
    for item, l in {x["item"]: x for x in s["lots"].values()}.items():
        price, status = rate_for(s, l)
        r = s["rates"].get(item, {})
        p.card(item, money(price) if price is not None else "Provisional", status)
        p.line(l["category"], r.get("vendor", ""), r.get("date", ""))
        for rate in price_checker.state(p.db)["rates"].values():
            if norm(rate["name"]) == norm(item):
                p.line("Price Checker", rate["vendor"], money(rate["price"]))
        if p.form(
            "rate" + item,
            "Confirm replacement rate",
            [
                ("amount", "Unit price"),
                ("vendor", "Supplier"),
                ("date", "Confirmed", "date", str(today())),
                ("reason", "Invoice or rate source"),
            ],
        ):
            need(day(dt("date")) <= today())
            s["rates"][item] = dict(
                price=amt(),
                vendor=val("vendor"),
                date=dt("date"),
                history=r.get("history", []) + [{k: v for k, v in r.items() if k != "history"}],
            )


def allocate_fifo(lots, item, quantity, preferred=""):
    moves = []
    for key, l in sorted(lots.items(), key=lambda t: (t[0] != preferred, t[1]["date"])):
        if l["item"] != item:
            continue
        used = min(quantity, D(l["left"]))
        if used > 0:
            moves.append(dict(lot=key, qty=str(used), returned="0"))
            quantity -= used
        if quantity <= 0:
            break
    need(quantity == 0, "Not enough available stock.")
    return moves


def stock(p):
    s = p.s
    lots = s["lots"]
    p.card(
        "Shop receiving",
        "Record general inventory or project deliveries. Use a separate receipt for each destination.",
    )
    if p.form(
        "receive",
        "Receive a batch",
        [
            ("item", "Material"),
            ("unit", "Unit"),
            ("qty", "Quantity"),
            ("amount", "Purchase price per unit"),
            ("category", "Group", list(INTERVALS)),
            ("ref", "Supplier invoice and line"),
            ("location", "Storage location"),
            ("condition", "Condition"),
            (
                "target",
                "Destination",
                {"general": "General inventory", p.pid: p.project["name"] + " · cost already allocated"},
            ),
        ],
    ):
        need(not any(l["ref"] == val("ref") for l in lots.values()), "Use a unique batch reference.")
        target = choose("target", {"general", p.pid})
        item = val("item")
        need(
            all(l["item"] != item or l["unit"] == val("unit") for l in lots.values()),
            "Convert to the stocked unit first.",
        )
        lots[uid()] = dict(
            item=item,
            unit=val("unit"),
            left=str(qty()),
            received=str(qty()),
            date=now(),
            price=amt(),
            category=choose("category", INTERVALS),
            ref=val("ref"),
            location=val("location"),
            condition=val("condition"),
            target=target,
        )
    groups = defaultdict(dict)
    for key, l in lots.items():
        if l["target"] not in ("general", p.pid):
            continue
        groups[l["item"]][key] = l
    for item, pool in groups.items():
        p.card(item, "Available for issue after reservations")
        for key, l in pool.items():
            p.line(
                l["ref"],
                l["left"],
                l["unit"],
                l["location"],
                l["condition"],
                rate_for(s, l)[1],
                "Project stock" if l["target"] != "general" else "General",
            )
        if p.form(
            "issue" + item,
            "Reserve or issue",
            [
                ("qty", "Quantity"),
                ("batch", "Batch", {"fifo": "Oldest first", **{k: l["ref"] for k, l in pool.items()}}),
                ("code", "Intended cost code"),
                ("stage", "Stage", ["Reserved", "Preparation", "Issued", "Delivered"]),
            ],
        ):
            batch = choose("batch", {"fifo", *pool})
            moves = allocate_fifo(pool, item, qty(), batch)
            for m in moves:
                l = pool[m["lot"]]
                l["left"] = str(D(l["left"]) - D(m["qty"]))
            s["issues"][uid()] = dict(
                provisional=any(
                    lots[m["lot"]]["target"] == "general" and rate_for(s, lots[m["lot"]])[0] is None
                    for m in moves
                ),
                item=item,
                pid=p.pid,
                moves=moves,
                code=val("code"),
                stage=val("stage"),
                history=[stamp(val("stage"))],
            )
    for k, x in s["issues"].items():
        if x["pid"] != p.pid:
            continue
        p.card(x["item"] + " / " + x["code"], x["stage"], "Confirmed" if x.get("confirmed") else "Shop record")
        if x["stage"] != "Delivered" and p.form(
            "stage" + k,
            "Move stock",
            [("stage", "Next stage", ["Preparation", "Issued", "Delivered", "Cancel reservation"])],
        ):
            stage = choose("stage", ["Preparation", "Issued", "Delivered", "Cancel reservation"])
            if stage == "Cancel reservation":
                need(x["stage"] == "Reserved")
                for m in x["moves"]:
                    l = lots[m["lot"]]
                    l["left"] = str(D(l["left"]) + D(m["qty"]))
                del s["issues"][k]
                return
            need(
                ["Reserved", "Preparation", "Issued", "Delivered"].index(stage)
                > ["Reserved", "Preparation", "Issued", "Delivered"].index(x["stage"])
            )
            x["stage"] = stage
            x["history"].append(stamp(stage))
        if x["stage"] in ["Reserved", "Preparation"]:
            continue
        missing = False
        total = 0
        for i, m in enumerate(x["moves"]):
            l = lots[m["lot"]]
            price, state = rate_for(s, l)
            if l["target"] == "general" and price is None:
                missing = True
            cost = m.get("cost", max(price or 0, l["price"]) if l["target"] == "general" else 0)
            total += rounded(D(m["qty"]) * cost)
            p.line(
                l["ref"],
                m["qty"],
                l["unit"],
                "returned " + m["returned"],
                state,
                money(cost) + " per unit" if cost else "Previously allocated",
            )
            if (
                x.get("confirmed")
                and D(m["returned"]) < D(m["qty"])
                and p.form(
                    "return" + k + str(i),
                    "Confirm return · " + l["ref"],
                    [("qty", "Unused quantity"), ("reason", "Return note")],
                    ALLOC,
                )
            ):
                q = qty()
                before = D(m["returned"])
                need(before + q <= D(m["qty"]))
                x["history"].append(stamp("Return " + str(q) + " " + l["ref"]))
                m["returned"] = str(before + q)
                l["left"] = str(D(l["left"]) + q)
                reversal = rounded((before + q) * cost) - rounded(before * cost)
                if reversal:
                    stock_entry(p, x, -reversal)
        p.line("Original issue value", money(total))
        if missing and not x.get("confirmed"):
            x.setdefault("provisional", True)
            p.line("Provisional only · update the missing price in Prices before allocation.")
        elif not x.get("confirmed") and p.form(
            "confirm" + k,
            "Confirm issue · " + money(total),
            [("code", "Final cost code", "text", x["code"])],
            FM if x.get("provisional") else ALLOC,
        ):
            x.update(code=val("code"), confirmed=now())
            for m in x["moves"]:
                l = lots[m["lot"]]
                m["cost"] = max(rate_for(s, l)[0] or 0, l["price"]) if l["target"] == "general" else 0
            if total:
                stock_entry(p, x, total)


def stock_entry(p, x, amount):
    insert(
        p.db,
        p.pid,
        "inventory",
        "Stock allocation · " + x["item"],
        g.user["id"],
        status="Complete",
        data=dict(stock_cost=amount, category=x["code"], quantity="", location="Shop"),
    )


def bid_delta(lines, quantities, rates):
    original = volume = price = 0
    for l, q, r in zip(lines, quantities, rates, strict=True):
        old = rounded(D(l["qty"]) * l["price"])
        original += old
        revised = rounded(D(q) * l["price"])
        volume += revised - old
        price += rounded(D(q) * r) - revised
    return original, volume, price


def packages(p):
    s = p.s.setdefault("packages", {})
    groups = defaultdict(dict)
    estimates = [r for r in p.rows if r["kind"] == "estimate"]
    live = raw_lines(estimates)
    lines = p.base["data"]["snapshot"].get("procurement", {}) if p.base else live
    p.card(
        "Bid packages",
        "Drafts from Plan Takeoff · export includes scope and quantities only. Issue requests manually after signing.",
    )
    if not p.base and live:
        p.line("Sign the construction proposal before recording bids or preparing purchase orders.")
    if p.base and not lines:
        p.line(
            "No detailed cost snapshot on this earlier proposal. Review the original records before comparing."
        )
    for id, l in lines.items():
        groups[l["group"]][id] = l
    for category, items in groups.items():
        key = records.version([p.pid, category, lines])[:24]
        p.card(category, str(len(items)) + " lines", "Signed baseline" if p.base else "Draft")
        for i, l in items.items():
            p.line(l["name"], l["qty"], l["unit"], l["code"])
        fields = [
            ("title", "Package name", "text", category),
            ("scope", "Inclusions, exclusions and delivery requirements", "area"),
            ("reason", "Reason for revisions", "optional"),
        ]
        fields += [
            ("q" + i, l["name"] + " · " + l["unit"] + " (0 excludes)", "number", l["qty"])
            for i, l in items.items()
        ]
        if p.form("pack" + key, "Prepare editable scope", fields):
            selected = {i: str(qty("q" + i, True)) for i in items if qty("q" + i, True)}
            need(selected, "Select scope.")
            if any(D(selected[i]) != D(items[i]["qty"]) for i in selected):
                val("reason")
            s[uid()] = dict(
                pid=p.pid,
                base=p.base["id"] if p.base else "",
                category=category,
                selected=selected,
                scope=val("scope", ""),
                reason=val("reason", ""),
                title=val("title"),
                quotes={},
                lines=items,
            )
    for k, x in list(s.items()):
        if x["pid"] != p.pid:
            continue
        ids = list(x["selected"])
        if p.base and not x["base"] and all(i in lines and lines[i] == x["lines"][i] for i in ids):
            active = True
        else:
            active = bool(p.base and x["base"] == p.base["id"])
        p.card(
            x["title"],
            x["scope"],
            "Ready for PO" if x.get("winner") else "Compare" if active else "Draft · verify signed scope",
        )
        public = [["Material", "Quantity", "Unit", "Supplier unit price", "Supplier total"]]
        for i in ids:
            l = x["lines"][i]
            public.append([l["name"], x["selected"][i], l["unit"], "", ""])
            p.line(*public[-1][:3])
        p.link("Download unpriced request", pack=k)
        if x.get("reason"):
            p.line("Internal revision note", x["reason"])
        if not x.get("quotes") and p.form(
            "editpack" + k,
            "Edit package",
            [("scope", "Scope and exclusions", "text", x["scope"]), ("reason", "Reason")]
            + [("q" + i, x["lines"][i]["name"], "number", x["selected"][i]) for i in ids],
        ):
            x.update(scope=val("scope"), reason=val("reason"), selected={i: str(qty("q" + i)) for i in ids})
        if request.args.get("pack") == k:
            p.result = csv_file("bid-package", [[x["title"]], [x["scope"]], *public])
        if not active:
            continue
        covered = {
            i for y in s.values() if y["pid"] == p.pid and y.get("winner") and y != x for i in y["selected"]
        }
        if covered.intersection(ids):
            p.line("Overlapping approved scope · split the package before approval.")
            continue
        if not p.partners:
            p.line("Assign a supplier or subtrade in the project directory to record bids.")
        if not x.get("winner") and p.partners:
            fields = [
                ("partner", "Bidder", p.partners),
                ("notes", "Inclusions, exclusions and revisions", "area"),
                ("file", "Original quote", "file"),
            ]
            for mode in ("Unit", "Lump"):
                opts = (
                    [("r" + i, x["lines"][i]["name"] + " unit cost", "number") for i in ids]
                    if mode == "Unit"
                    else [
                        ("amount", "Combined amount"),
                        ("method", "Allocation", ["Combined", "Proportional", "Manual"]),
                        ("split", "Manual amounts in line order, comma separated", "optional"),
                    ]
                )
                if p.form(mode + k, "Record " + mode.lower() + " bid", fields + opts):
                    ls = [lines[i] for i in ids]
                    weights = [rounded(D(l["qty"]) * l["price"]) for l in ls]
                    original = sum(weights)
                    q = dict(
                        partner=choose("partner", p.partners),
                        notes=val("notes", ""),
                        file=attach(),
                        original=original,
                        mode=mode,
                        at=now(),
                    )
                    if mode == "Unit":
                        rates = [amt("r" + i, True) for i in ids]
                        _, v, d = bid_delta(ls, list(x["selected"].values()), rates)
                        q.update(rates=rates, volume=v, price=d, amount=original + v + d)
                    else:
                        amount = amt()
                        method = choose("method", ["Proportional", "Manual", "Combined"])
                        split = []
                        if method == "Manual":
                            split = [integer_money(a) for a in val("split").split(",")]
                            need(len(split) == len(ids) and min(split) >= 0 and sum(split) == amount)
                        if method == "Proportional":
                            need(original > 0)
                            split = [
                                rounded(D(amount) * sum(weights[: j + 1]) / original)
                                - rounded(D(amount) * sum(weights[:j]) / original)
                                for j in range(len(ids))
                            ]
                        q.update(amount=amount, split=split, method=method)
                    need(q["amount"] > 0)
                    x["quotes"][uid()] = q
        for qid, q in x["quotes"].items():
            p.line(
                p.partners.get(q["partner"], "Former bidder"),
                q["mode"],
                money(q["amount"]),
                "Original " + money(q["original"]),
                "Difference " + money(q["amount"] - q["original"]),
                q["notes"],
            )
            if q.get("file"):
                p.link("Original quote", quote=qid)
                if request.args.get("quote") == qid:
                    p.result = send_file(
                        io.BytesIO(base64.b64decode(q["file"]["body"])),
                        as_attachment=True,
                        download_name=q["file"]["name"],
                        mimetype="application/octet-stream",
                    )
            if q["original"]:
                p.line("Total change", f"{(q['amount']/q['original']-1)*100:+.2f}%")
            if q["mode"] == "Unit":
                p.line("Quantity change", money(q["volume"]), "Rate change", money(q["price"]))
            elif q["split"]:
                p.line("Internal allocation only", *map(money, q["split"]))
            if not x.get("winner") and p.form(
                "win" + qid, "Approve " + money(q["amount"]) + " for PO", roles=OPS | {"pm"}
            ):
                need(q["partner"] in p.partners)
                x.update(winner=qid, approved=now())
        if (
            x.get("winner")
            and not x.get("po")
            and p.form("po" + k, "Create one draft purchase order", roles=OPS | {"pm"})
        ):
            q = x["quotes"][x["winner"]]
            need(q["partner"] in p.partners)
            x["po"] = insert(
                p.db,
                p.pid,
                "po",
                x["title"],
                g.user["id"],
                audience="assigned",
                partner=q["partner"],
                body=x["scope"] + "\n" + "\n".join(" · ".join(z[:3]) for z in public[1:]),
                data=dict(amount=q["amount"], category=x["category"], due="", package=k),
            )
        if x.get("po"):
            p.current["links"].append(("Open purchase order", url_for("detail", pid=p.pid, identifier=x["po"])))


def trend(samples):
    valid = [x for x in samples if not x["excluded"] and abs(x["used"] - x["plan"]) * 100 >= 5 * x["plan"]]
    if len(valid) < 3:
        return None
    changes = [D(x["used"] - x["plan"]) * 100 / x["plan"] for x in valid]
    if min(changes) < 0 < max(changes):
        return {"mixed": True}
    return dict(
        mixed=False,
        mean=sum(changes) / len(changes),
        median=median(changes),
        weighted=D(100) * sum(x["used"] - x["plan"] for x in valid) / sum(x["plan"] for x in valid),
    )


def itemkey(l):
    return l.get("catalog_id") or norm(l["name"]) + " / " + l.get("unit", "")


def apply_rule(l, rule):
    if l.get("quantity", "") in ("", None):
        return
    if "basis" not in l:
        l["basis"] = {k: l.get(k) for k in ("price", "quantity")}
    base = l["basis"]
    if not l.get("qty_lock"):
        l["quantity"] = str(
            (D(base["quantity"]) * (10000 + rule.get("factor", 0)) / 10000).quantize(D("0.0001")).normalize()
        )
    if not l.get("price_lock"):
        l["price"] = rule.get("price", base["price"])
    l["total"] = rounded(D(l["quantity"]) * (l.get("price") or 0))
    l["review_update"] = bool(l.get("price_lock") or l.get("qty_lock"))


def propagate(p, item, rule):
    from .app import sync_scope

    for project in p.db.all("SELECT id FROM projects ORDER BY id"):
        pid = project["id"]
        p.db.lock(pid)
        if any(
            r["status"] in ("Issued", "Acknowledged") and r["data"].get("type") == "Opinion of Forecasted Costs"
            for r in entries(p.db, pid, "proposal")
        ):
            continue
        changed = []
        for r in entries(p.db, pid, "estimate", space="build"):
            if r["status"] != "Draft":
                continue
            touched = False
            for l in r["data"].get("lines", []):
                if itemkey(l) == item:
                    apply_rule(l, rule)
                    touched = True
            if touched:
                estimating.calculate(r["data"])
                update(p.db, r)
                changed.append(r)
        if changed:
            sync_scope(p.db, pid, changed)


def takeoff(p):
    s = p.s
    p.card(
        "Estimate review",
        "Compare verified consumption across completed builds. Enter the same unit and construction method for comparable jobs.",
    )
    p.line("Three jobs · at least 5% per job · management approval required")
    if p.form(
        "observe", "Submit a field observation", [("reason", "Material, observation and evidence reference")]
    ):
        s.setdefault("observations", []).append(dict(pid=p.pid, **stamp(val("reason"))))
    for o in s.get("observations", []):
        if o["pid"] == p.pid:
            p.line(o["by"], o["action"])
    if p.role not in MAN | {"architecture", "interior"}:
        return
    if p.role in OPS:
        users = {
            r["id"]: r["name"]
            for r in p.db.all(
                "SELECT id,name FROM users WHERE disabled=0 AND role IN ('architecture','interior','pm','finance')"
            )
        }
        if users and p.form(
            "permissions",
            "Individual review permissions",
            [("user", "Team member", users), ("access", "Access", ["Recommend", "View only"])],
        ):
            s["permissions"][choose("user", users)] = val("access")
    editable = s["permissions"].get(g.user["id"]) != "View only"
    if p.base and editable:
        options = {
            k: v["name"] + " / " + v["unit"]
            for k, v in p.base["data"]["snapshot"].get("procurement", {}).items()
        }
        if options and p.form(
            "sample",
            "Record verified completed job",
            [
                ("id", "Original line", options),
                ("method", "Comparable construction method"),
                ("used", "Verified consumption", "number"),
                ("actual", "Confirmed purchase unit cost"),
                ("reason", "Completion and evidence reference"),
            ],
        ):
            l = p.base["data"]["snapshot"]["procurement"][choose("id", options)]
            item = l["item"] if l["item"] != l["name"] else norm(l["name"]) + " / " + l["unit"]
            key = records.version([item, norm(val("method"))])
            group = s["reviews"].setdefault(
                key, dict(name=l["name"], method=val("method"), item=item, samples={})
            )
            group.pop("proposal", None)
            group["samples"][p.pid] = dict(
                plan=rounded(D(l["qty"]) * 10000),
                used=rounded(qty("used") * 10000),
                expected=l["price"],
                actual=amt("actual"),
                excluded=False,
                note=val("reason"),
            )
    for k, group in s["reviews"].items():
        samples = group["samples"]
        item = group["item"]
        if not set(samples) <= set(p.projects):
            continue
        p.card(group["name"], group["method"], str(len(samples)) + " jobs")
        for pid, a in samples.items():
            delta = 100 * (a["used"] - a["plan"]) / a["plan"]
            p.line(
                p.projects[pid],
                f"{delta:+.2f}%",
                money(a["expected"]) + " → " + money(a["actual"]),
                a["note"],
                "Excluded" if a["excluded"] else "",
            )
            if p.form(
                "exclude" + k + pid, "Include or exclude " + p.projects[pid], [("reason", "Reason")], OPS
            ):
                a["excluded"] = not a["excluded"]
                group.pop("proposal", None)
        stats = trend(samples.values())
        if not stats:
            continue
        if stats["mixed"]:
            p.line("Investigate missing parameters or site variables. No automatic correction.")
            continue
        p.line(*[f"{key} {stats[key]:+.2f}%" for key in ("mean", "median", "weighted")])
        for a in samples.values():
            if (
                not a["excluded"]
                and abs(100 * (a["used"] - a["plan"]) / a["plan"] - float(stats["median"])) >= 5
            ):
                p.line("Review potential outlier", a["note"])
        if editable and p.form(
            "recommend" + k,
            "Preview change",
            [
                (
                    "cause",
                    "Cause",
                    [
                        "Waste",
                        "Formula",
                        "Missing parameter",
                        "Assembly",
                        "Packaging",
                        "Measurement",
                        "Pricing",
                        "Site exception",
                        "Unknown",
                    ],
                ),
                ("factor", "Quantity adjustment %", "number", round(float(stats["median"]), 2)),
                ("price", "New unit price if applicable", "optional"),
                ("linked", "Approval", ["Linked", "Independent"]),
                ("reason", "Justification"),
            ],
        ):
            factor = integer_money(val("factor"))
            need(-10000 < factor <= 100000)
            cause = val("cause")
            need(
                cause not in ("Site exception", "Unknown"),
                "Investigate or correct the individual project first.",
            )
            changes = {}
            if cause != "Pricing":
                changes["factor"] = factor
            if val("price", ""):
                changes["price"] = amt("price")
            need(changes)
            group["proposal"] = dict(
                changes=changes,
                cause=cause,
                reason=val("reason"),
                linked=val("linked") == "Linked",
                approved=[],
                state="Review",
            )
        proposal = group.get("proposal")
        if not proposal:
            continue
        changes = proposal["changes"]
        p.line(
            proposal["cause"],
            proposal["state"],
            proposal["reason"],
            "Approved: " + ", ".join(proposal["approved"]),
        )
        for a in samples.values():
            if not a["excluded"]:
                before = rounded(D(a["expected"]) * a["plan"] / 10000)
                after = rounded(
                    D(changes.get("price", a["expected"]))
                    * a["plan"]
                    * (10000 + changes.get("factor", 0))
                    / 100000000
                )
                p.line("Sample raw cost", money(before), "→", money(after))
        if proposal["state"] in ("Rejected", "Applied"):
            continue
        if p.form(
            "defer" + k,
            "Defer or reject",
            [("state", "Decision", ["Deferred", "Rejected"]), ("reason", "Reason")],
            OPS,
        ):
            proposal["state"] = choose("state", {"Deferred", "Rejected"})
        for part in changes:
            if part in proposal["approved"]:
                continue
            if p.form(
                "accept" + k + part,
                "Approve " + part,
                [("reason", "Decision or override reason")],
                OPS | (FM if part == "price" else set()),
            ):
                proposal["approved"].append(part)
                done = set(proposal["approved"]) == set(changes)
                if done or not proposal["linked"]:
                    versions = s["rules"].setdefault(item, [])
                    prev = versions[-1]["rule"] if versions else {}
                    rule = prev | (changes if proposal["linked"] else {part: changes[part]})
                    versions.append(dict(rule=rule, **stamp(val("reason"))))
                    propagate(p, item, rule)
                if done:
                    proposal["state"] = "Applied"
    for item, versions in s["rules"].items():
        if not versions:
            continue
        p.card(item, "Revision history")
        for v in versions:
            p.line(v["at"][:10], v["by"], v["action"], v["rule"])
        if p.form(
            "rollback" + item,
            "Restore earlier defaults",
            [
                (
                    "version",
                    "Revision",
                    {"0": "Original", **{str(i + 1): str(i + 1) for i in range(len(versions) - 1)}},
                ),
                ("reason", "Reason"),
            ],
            OPS,
        ):
            n = int(val("version"))
            need(0 <= n < len(versions))
            rule = versions[n - 1]["rule"] if n else {}
            versions.append(dict(rule=rule, **stamp("Rollback · " + val("reason"))))
            propagate(p, item, rule)
    if p.role not in MAN:
        return
    for r in p.rows:
        if r["kind"] != "estimate" or r["status"] != "Draft":
            continue
        lines = r["data"].get("lines", [])
        p.card(
            r["title"],
            "Draft locks · " + str(sum(bool(l.get("price_lock") or l.get("qty_lock")) for l in lines)),
        )
        for i, l in enumerate(lines):
            p.line(
                l["name"],
                l.get("quantity"),
                money(l.get("price") or 0),
                "Price locked" if l.get("price_lock") else "",
                "Quantity locked" if l.get("qty_lock") else "",
                "Updated defaults available" if l.get("review_update") else "",
            )
        if lines and p.form(
            "lock" + r["id"],
            "Manage locks",
            [
                ("line", "Line", {"all": "All lines", **{str(i): l["name"] for i, l in enumerate(lines)}}),
                ("mode", "Lock", ["Price", "Quantity", "Both", "Unlock"]),
                ("reason", "Reason"),
            ],
        ):
            for i, l in enumerate(lines):
                if val("line") not in ("all", str(i)):
                    continue
                mode = val("mode")
                l.update(
                    price_lock=mode in ("Price", "Both"),
                    qty_lock=mode in ("Quantity", "Both"),
                    lock_note=stamp(val("reason")),
                )
                versions = s["rules"].get(itemkey(l))
                if versions and mode == "Unlock":
                    apply_rule(l, versions[-1]["rule"])
            estimating.calculate(r["data"])
            update(p.db, r)


def invoice_summary(d):
    if d.get("kind") not in ("Monthly", "Draw"):
        return d["lines"]
    title = "Monthly project adjustments" if d["kind"] == "Monthly" else "Construction progress draw"
    return [dict(title=title, **{key: sum(l[key] for l in d["lines"]) for key in ("amount", "tax", "total")})]
