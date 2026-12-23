"""Project operations. Keep aftercare costs independent of the construction ledger."""

from flask import g, request, abort, render_template, url_for, redirect, flash
from decimal import InvalidOperation
from .db import database
from .domain import entries, insert, update, visible, money, uid
from .source_data import source
from . import records
from .supply import (
    Panel,
    OPS,
    STAFF,
    PARTNER,
    MAN,
    FM,
    need,
    val,
    choose,
    amt,
    dt,
    stamp,
    today,
)

PM = OPS | {"pm"}
CLIENT = {"client"}
FIELD = STAFF - FM
TABS = {
    "Field": FIELD,
    "Crew": FIELD,
    "Orders": MAN | PARTNER | {"admin"},
    "Updates": MAN | CLIENT | {"admin"},
    "Home": MAN | CLIENT | {"admin"},
    "Service": MAN | CLIENT | {"admin"},
    "Access": PM,
    "History": MAN,
}
NOTE = ("note", "Details", "area")
WHEN = ("day", "Date", "date", "")
MEDIA = ("media", "Photo or video", "file")
COST = ("amount", "Amount ($)", "number")


def state(db, pid):
    return dict(source(db, "operations." + pid))


def link(p, label, rid):
    p.current["links"].append((label, url_for("detail", pid=p.pid, identifier=rid)))


def attach(p, audience):
    f = request.files.get("media")
    if f and f.filename:
        rid = insert(
            p.db,
            p.pid,
            "photo",
            f.filename[:160],
            g.user["id"],
            status="Published",
            audience=audience,
            data={"media": f.mimetype or ""},
        )
        p.store(p.db, rid, f, "photo")
        return rid


def field(p):
    s = p.s
    issues = s.setdefault("issues", {})
    types = [
        "Delivery problem",
        "Deficiency",
        "Drawing clarification",
        "Client request",
        "Unexpected condition",
        "Other",
    ]
    p.card(
        "Report an issue",
        "Include the location, drawing reference or supplier. Reports go to the project team.",
        str(sum(x["status"] != "Resolved" for x in issues.values())) + " open",
    )
    if p.form(
        "report",
        "Report an issue",
        [("type", "Issue", types), ("title", "Location or reference"), NOTE, MEDIA],
    ):
        k = uid()
        record = insert(
            p.db,
            p.pid,
            "log",
            "Issue · " + val("title"),
            g.user["id"],
            body=val("note"),
            status="Published",
            audience="internal",
            data={"flag": choose("type", types), "issue": k},
        )
        issues[k] = dict(
            record=record,
            title=val("title"),
            kind=choose("type", types),
            status="Open",
            photo=attach(p, "internal"),
            notes=[stamp(val("note"))],
        )
        return
    day = str(today())
    logs = s.setdefault("daily", {})
    lead = s.get("lead")
    p.card(
        "Daily job log",
        p.staff.get(lead, "Project Manager") + " · site lead",
        "Today recorded" if day in logs else "Today needs a log",
    )
    if p.role in PM or lead == g.user["id"]:
        if p.form(
            "daily", "Save daily log", [WHEN, ("weather", "Weather", "optional"), NOTE]
        ):
            date = dt("day")
            need(date <= day)
            body = val("weather", "") + " · " + val("note")
            existing = next((r for r in p.rows if r["id"] == logs.get(date)), None)
            if existing:
                existing["data"].setdefault("previous", []).append(existing["body"])
                update(p.db, existing, body=body)
            else:
                logs[date] = insert(
                    p.db,
                    p.pid,
                    "log",
                    "Daily · " + date,
                    g.user["id"],
                    body=body,
                    status="Published",
                    audience="internal",
                    data={"day": date},
                )
    if p.form("note", "Add a site note", [NOTE, MEDIA]):
        s.setdefault("notes", []).append(
            dict(**stamp(val("note")), photo=attach(p, "internal"))
        )
    for n in reversed(s.get("notes", [])):
        p.line(n["at"][:10], n["by"], n["action"])
        if n["photo"]:
            link(p, "Site media", n["photo"])
    for r in p.rows:
        if (
            r["kind"] == "time"
            and r["data"].get("day") == day
            and p.role in PM
            and r["status"] != "Returned"
        ):
            p.line(
                r["data"].get("person"), r["data"]["hours"] / 100, "hours", r["title"]
            )
        if r["kind"] == "log" and visible(r, g.user):
            link(p, r["title"], r["id"])
    for k, x in reversed(list(issues.items())):
        p.card(x["title"], x["kind"], x["status"])
        if x["photo"]:
            link(p, "View attachment", x["photo"])
        for n in x["notes"]:
            p.line(n["at"][:16], n["by"], n["action"])
        if x.get("change") and p.role in PM:
            link(p, "Open Client Request draft", x["change"])
        if x["status"] == "Resolved":
            continue
        if p.form("reply" + k, "Add clarification", [NOTE]):
            x["notes"].append(stamp(val("note")))
        choices = [
            "In review",
            "Design review",
            "Supplier follow-up",
            "Unconfirmed allowance review",
            "Resolved",
        ]
        if p.form(
            "route" + k, "Update issue", [("stage", "Route to", choices), NOTE], PM
        ):
            x["status"] = choose("stage", choices)
            x["notes"].append(stamp(x["status"] + " · " + val("note")))
        if (
            not x.get("change")
            and x["kind"] in types[3:5]
            and p.form(
                "change" + k,
                "Draft Client Request",
                [("category", "Cost code"), NOTE],
                PM,
            )
        ):
            x["change"] = insert(
                p.db,
                p.pid,
                "change",
                x["title"],
                g.user["id"],
                audience="client",
                body=val("note"),
                data=dict(
                    source="Client Requests",
                    issue=k,
                    internal_delta=0,
                    spec_id="",
                    lines=[],
                    estimate_amount=0,
                    total=0,
                    tax=0,
                    category=val("category"),
                ),
            )
            x["status"] = "Pricing required"


def crew(p):
    p.card(
        "Crew planning",
        "A date and work description are enough. Assignments can stay tentative.",
    )
    if p.form(
        "crew",
        "Plan work",
        [
            WHEN,
            ("title", "Activity"),
            ("team", "Crew or headcount", "optional"),
            ("status", "Plan", ["Tentative", "Confirmed"]),
        ],
        PM,
    ):
        p.s.setdefault("crew", {})[uid()] = dict(
            day=dt("day"),
            title=val("title"),
            team=val("team", "Unassigned"),
            status=choose("status", ["Tentative", "Confirmed"]),
        )
        return
    if p.staff and p.form(
        "lead", "Set daily log lead", [("lead", "Lead", p.staff)], PM
    ):
        p.s["lead"] = choose("lead", p.staff)
    for k, x in sorted(p.s.get("crew", {}).items(), key=lambda pair: pair[1]["day"]):
        p.card(x["title"], x["day"] + " · " + x["team"], x["status"])
        if p.form(
            "crew" + k,
            "Adjust plan",
            [
                ("day", "Date", "date", x["day"]),
                ("team", "Crew", "optional", x["team"]),
                ("status", "Plan", ["Tentative", "Confirmed", "Cancelled"]),
            ],
            PM,
        ):
            x.update(
                day=dt("day"),
                team=val("team", "Unassigned"),
                status=choose("status", ["Tentative", "Confirmed", "Cancelled"]),
            )


def orders(p):
    schedules = {
        r["id"]: r["title"]
        for r in p.rows
        if r["kind"] == "schedule" and r["status"] == "Published"
    }
    if p.role not in PARTNER:
        p.card(
            "Order review",
            "Issue orders manually. Log routine pickups and emergencies as exceptions. Report delivery problems in Field.",
        )
        if p.form(
            "exception",
            "Document a purchase without a PO",
            [
                ("type", "Reason", ["Routine pickup", "Emergency"]),
                ("title", "Supplier and receipt"),
                NOTE,
            ],
        ):
            p.s.setdefault("exceptions", []).append(
                stamp(
                    choose("type", ["Routine pickup", "Emergency"])
                    + " · "
                    + val("title")
                    + " · "
                    + val("note")
                )
            )
        for e in p.s.get("exceptions", []):
            p.line(e["at"][:10], e["by"], e["action"])
    for r in p.rows:
        if (
            r["kind"] != "po"
            or not visible(r, g.user)
            or (p.role in PARTNER and r["partner"] != g.user["id"])
        ):
            continue
        k = r["id"]
        d = r["data"]
        st = r["status"]
        p.card(r["title"], money(d["amount"]) + " · " + d.get("terms", "Fixed"), st)
        link(p, "Open order", k)
        if d.get("rate"):
            p.line(d["rate"])
        if d.get("limit"):
            p.line("Ceiling", money(d["limit"]))
        if d.get("confirmation"):
            p.line(d["confirmation"]["action"])
        if st in ["Issued", "Acknowledged", "Delivered"]:
            modes = (
                ["Confirmed", "Discrepancy"]
                if p.role in PARTNER
                else ["Verbal", "Email", "Discrepancy"]
            )
            if p.form(
                "confirm" + k, "Record response", [("mode", "Response", modes), NOTE]
            ):
                mode = choose("mode", modes)
                d["confirmation"] = stamp(mode + " · " + val("note"))
                d.setdefault("responses", []).append(d["confirmation"])
                d["disputed"] = mode == "Discrepancy"
                update(
                    p.db,
                    r,
                    status=(
                        "Acknowledged" if st == "Issued" and not d["disputed"] else st
                    ),
                )
        if p.role in PARTNER:
            continue
        for i, rev_item in enumerate(d.get("revisions", []), 1):
            if isinstance(rev_item, dict) and "revision" in rev_item:
                p.line(
                    "Revision " + str(i),
                    money(rev_item["revision"]["amount"]),
                    rev_item["revision"]["reason"],
                    rev_item["approved"]["by"],
                )
        bills = [
            b for b in p.rows if b["kind"] == "bill" and b["data"].get("po_id") == k
        ]
        total = sum(b["data"]["amount"] for b in bills if b["status"] == "Posted")
        p.line(
            "Posted",
            money(total),
            "Open",
            money(
                max(0, d["amount"] - total)
                if st in ["Issued", "Acknowledged", "Delivered"]
                else 0
            ),
        )
        if total > (d.get("limit") or d["amount"]):
            p.line("Over order limit · review required")
        if d.get("schedule") in schedules:
            link(p, schedules[d["schedule"]], d["schedule"])
        if (
            schedules
            and st != "Closed"
            and p.form(
                "schedule" + k,
                "Link schedule manually",
                [("schedule", "Activity", schedules)],
                PM,
            )
        ):
            d["schedule"] = choose("schedule", schedules)
            update(p.db, r)
        if st == "Draft":
            terms = ["Fixed", "Time & materials", "Unit rates", "Allowance"]
            if p.form(
                "terms" + k,
                "Set terms",
                [
                    ("terms", "Type", terms),
                    ("rate", "Rates or scope", "optional"),
                    ("limit", "Optional ceiling ($)", "optional"),
                ],
                MAN,
            ):
                d.update(
                    terms=choose("terms", terms),
                    rate=val("rate", ""),
                    limit=amt("limit") if val("limit", "") else 0,
                )
                d.pop("authorization", None)
                update(p.db, r)
        if st in ["Issued", "Acknowledged", "Delivered"]:
            if p.form(
                "revise" + k,
                "Submit revision for Operations approval",
                [COST, ("reason", "Scope and reason")],
                MAN,
            ):
                d["pending"] = dict(
                    amount=amt(), reason=val("reason"), author=g.user["id"]
                )
                update(p.db, r)
            rev = d.get("pending")
            if rev:
                p.line("Proposed", money(rev["amount"]), rev["reason"])
                if rev["author"] != g.user["id"] and p.form(
                    "approve" + k, "Approve revised commitment", [], OPS
                ):
                    need(
                        rev["amount"] >= total
                        and (not d.get("limit") or rev["amount"] <= d["limit"])
                    )
                    d.setdefault("revisions", []).append(
                        dict(
                            previous=d["amount"],
                            confirmation=d.pop("confirmation", None),
                            revision=d.pop("pending"),
                            approved=stamp("Approved"),
                        )
                    )
                    d.update(amount=rev["amount"], received=False, disputed=False)
                    d.pop("authorization", None)
                    update(p.db, r, status="Issued")
            if p.form("receive" + k, "Confirm scope complete", [], PM):
                d["received"] = stamp("Complete")
                update(p.db, r)
            if (
                d.get("received")
                and not rev
                and not d.get("disputed")
                and p.form(
                    "close" + k,
                    "Confirm all bills and credits accounted for and close",
                    [NOTE],
                    FM,
                )
            ):
                need(
                    all(b["status"] == "Posted" for b in bills),
                    "Review outstanding bills first.",
                )
                d["closed_from"] = st
                d["closure"] = stamp(val("note"))
                update(p.db, r, status="Closed")
        if (
            st == "Closed"
            and d.get("closed_from")
            and p.form("reopen" + k, "Reopen order", [("reason", "Reason")], FM)
        ):
            d["received"] = False
            update(p.db, r, status=d["closed_from"])


def updates(p):
    client = p.role == "client"
    if client:
        p.card("Your Action Required", "Open each item to review the details.")
        from .design_program import selection
        amount=selection(p.db,p.pid)
        if amount:
            p.current["links"].append(("Your first selection · Preliminary design · "+amount,url_for("design_steps",pid=p.pid,_anchor="first-selection")))
        for r in entries(p.db, p.pid, space="all"):
            if not visible(r, g.user):
                continue
            d = r["data"]
            st = r["status"]
            me = g.user["id"]
            kind = r["kind"]
            if (
                (
                    kind == "change"
                    and st == "Issued"
                    and me not in d.get("approvals", {})
                )
                or (
                    kind == "proposal"
                    and st == "Issued"
                    and not any(x["id"] == me for x in d.get("signed", []))
                )
                or (kind == "spec" and st == "Published" and d.get("options"))
                or (kind == "todo" and st == "Open" and r["partner"] == me)
                or (
                    kind == "invoice"
                    and st == "Reconciled"
                    and not d.get("paid_at")
                    and not d.get("paid")
                    and d.get("posted_total", d.get("total", 0))
                    > d.get("payments", 0)
                    + d.get("qb_credit", 0)
                    + d.get("tm_credit", 0)
                )
            ):
                link(p, r["title"] + " · " + (d.get("due") or st), r["id"])
        for x in p.s.get("work", {}).values():
            if x["stage"] in ["Approval needed", "Invoice published"]:
                p.current["links"].append(
                    (x["title"] + " · " + x["stage"], "?tab=Service")
                )
        if not p.current["links"]:
            p.line("You’re caught up.")
    else:
        p.card(
            "Weekly progress",
            "Start with recent activity. Remove internal notes before publishing.",
        )
        summary = "\n".join(
            r["title"]
            for r in p.rows
            if r["kind"] in ["schedule", "log", "todo"]
            and r["status"] in ["Published", "Complete", "Open"]
        )
        photos = {
            r["id"]: r["title"]
            for r in p.rows
            if r["kind"] == "photo"
            and r["status"] == "Published"
            and not r["parent"]
            and r["audience"] in ["shared", "client"]
        }
        if p.form(
            "draft",
            "Prepare update",
            [
                ("title", "Week of", "date", str(today())),
                (
                    "note",
                    "Client summary",
                    "area",
                    "\n".join(summary.splitlines()[:10]),
                ),
                ("photo", "Shared photo", {"none": "No photo", **photos}),
            ],
        ):
            p.s.setdefault("updates", {})[uid()] = dict(
                day=dt("title"),
                body=val("note"),
                photo=choose("photo", {"none", *photos}),
                published=False,
            )
            return
    for k, x in reversed(list(p.s.get("updates", {}).items())):
        if client and not x["published"]:
            continue
        p.card(
            "Week of " + x["day"],
            x["body"],
            "Published" if x["published"] else "Internal draft",
        )
        if x["photo"] != "none" and any(
            r["id"] == x["photo"] and visible(r, g.user) for r in p.rows
        ):
            link(p, "Project photo", x["photo"])
        if not x["published"]:
            if p.form(
                "edit" + k,
                "Edit draft",
                [("note", "Client summary", "area", x["body"])],
                MAN,
            ):
                x["body"] = val("note")
            if p.form("publish" + k, "Approve and publish", [], PM):
                x["published"] = stamp("Published")


def home(p):
    p.card(
        (
            "Homeowner Portal"
            if p.project["phase"] in ["Handover", "Warranty", "Complete"]
            else "Home records"
        ),
        "Keep manuals, warranties and maintenance dates with the home.",
    )
    p.current["links"].append(("Request service", "?tab=Service"))
    for kind in ["plan", "spec", "file", "photo", "invoice"]:
        for r in p.rows:
            if (
                r["kind"] == kind
                and not r["parent"]
                and visible(r, g.user)
                and r["status"] not in ["Draft", "Superseded"]
            ):
                link(p, r["title"], r["id"])
    if p.form(
        "asset",
        "Add equipment or warranty",
        [
            ("title", "Product and location"),
            ("installed", "Installed", "date"),
            ("expires", "Warranty expires", "date"),
            ("due", "Next maintenance", "date"),
            NOTE,
        ],
        MAN,
    ):
        need(dt("expires") >= dt("installed"))
        p.s.setdefault("assets", {})[uid()] = dict(
            title=val("title"),
            installed=dt("installed"),
            expires=dt("expires"),
            due=dt("due"),
            body=val("note"),
        )
        return
    for k, x in p.s.get("assets", {}).items():
        p.card(
            x["title"],
            x["body"],
            (
                "Maintenance due"
                if x["due"] <= str(today())
                else "Next service · " + x["due"]
            ),
        )
        p.line("Installed", x["installed"], "Warranty through", x["expires"])
        if p.form(
            "maint" + k,
            "Update maintenance date",
            [("due", "Next service", "date")],
            MAN,
        ):
            x["due"] = dt("due")


def service(p):
    client = p.role == "client"
    work = p.s.setdefault("work", {})
    assets = {
        "none": "Other location or product",
        **{k: v["title"] for k, v in p.s.get("assets", {}).items()},
    }
    p.card(
        "Request service",
        "Describe the problem and where to find it. Paid work requires homeowner approval.",
    )
    if p.form(
        "request",
        "Request service",
        [("title", "Room or area"), ("asset", "Equipment", assets), NOTE, MEDIA],
    ):
        asset = choose("asset", assets)
        work[uid()] = dict(
            title=val("title"),
            asset=asset,
            description=val("note"),
            media=attach(p, "client"),
            stage="New",
            kind="Investigation",
            costs=[],
            history=[stamp("Requested")],
        )
        return
    kinds = [
        "Cedar Winds warranty",
        "Manufacturer warranty",
        "Subtrade warranty",
        "Homeowner maintenance",
        "Billable service",
        "Investigation",
    ]
    if not client:
        for name in kinds:
            group = [x for x in work.values() if x["kind"] == name]
            if not group:
                continue
            costs = sum(c["amount"] for x in group for c in x["costs"])
            billed = sum(
                x.get("invoice", 0)
                for x in group
                if x["stage"] in ["Invoice published", "Resolved"]
            )
            p.line(
                name,
                len(group),
                "Net cost",
                money(costs),
                "Billed",
                money(billed),
                "Balance",
                money(billed - costs),
            )
    for k, x in reversed(list(work.items())):
        st = x["stage"]

        def advance(stage):
            x["stage"] = stage
            x["history"].append(stamp(stage))

        p.card(
            x["title"],
            x["description"],
            "WO "
            + k[:8]
            + " · "
            + ("In progress" if client and st == "Invoice draft" else st),
        )
        p.line(x["kind"])
        if x.get("media"):
            link(p, "View media", x["media"])
        if x["asset"] != "none":
            a = p.s["assets"][x["asset"]]
            p.line(
                a["title"],
                "Installed",
                a["installed"],
                "Warranty through",
                a["expires"],
            )
        for e in x["history"]:
            if not client or e["action"] != "Invoice draft":
                p.line(e["at"][:16], e["action"], e["by"])
        if st in ["New", "Declined", "Review"]:
            if p.form(
                "classify" + k,
                "Review request",
                [("kind", "Responsibility", kinds)],
                MAN,
            ):
                x.update(kind=choose("kind", kinds))
                x.pop("estimate", None)
                advance("Review")
        if st == "Review":
            if x["kind"] == "Billable service":
                if p.form("estimate" + k, "Offer service estimate", [COST, NOTE], MAN):
                    x.update(estimate=amt(), scope=val("note"))
                    advance("Approval needed")
            elif p.form("start" + k, "Start non-billable work", [], MAN):
                advance("In progress")
        if x.get("estimate"):
            p.line("Service estimate", money(x["estimate"]), x["scope"])
        if st == "Approval needed":
            if p.form("accept" + k, "Accept service estimate", [], CLIENT):
                x["approver"] = g.user["id"]
                advance("Approved")
            if p.form("decline" + k, "Decline estimate", [], CLIENT):
                advance("Declined")
        if st == "Approved" and p.form("start" + k, "Start approved work", [], MAN):
            advance("In progress")
        if not client:
            for c in x["costs"]:
                p.line(c["kind"], money(c["amount"]), c["note"])
            p.line("Net service cost", money(sum(c["amount"] for c in x["costs"])))
        if st in ["In progress", "Invoice draft", "Invoice published", "Resolved"]:
            types = [
                "Labour",
                "Materials",
                "Subtrade",
                "Expense",
                "Supplier recovery",
                "Subtrade recovery",
            ]
            if p.form(
                "cost" + k,
                "Record cost or recovery",
                [("kind", "Type", types), COST, NOTE],
                MAN,
            ):
                kind = choose("kind", types)
                x["costs"].append(
                    dict(
                        kind=kind,
                        amount=-amt() if kind.endswith("recovery") else amt(),
                        note=val("note"),
                        by=g.user["id"],
                    )
                )
        if (
            st == "In progress"
            and x["kind"] == "Billable service"
            and p.form("invoice" + k, "Draft service invoice", [COST, NOTE], MAN)
        ):
            need(amt() <= x["estimate"], "The invoice exceeds the accepted estimate.")
            x.update(invoice=amt(), summary=val("note"))
            advance("Invoice draft")
        if x.get("invoice") and (not client or st in ["Invoice published", "Resolved"]):
            p.line("Service invoice · " + k[:8], money(x["invoice"]), x["summary"])
        if st == "Invoice draft":
            if p.form("return" + k, "Return for correction", [], FM):
                x.pop("invoice")
                advance("In progress")
            if p.form("publish" + k, "Approve and publish service invoice", [], FM):
                advance("Invoice published")
        if (
            st == "Invoice published"
            or st == "In progress"
            and x["kind"] != "Billable service"
        ) and p.form("finish" + k, "Resolve request", [NOTE], MAN):
            x["resolution"] = val("note")
            advance("Resolved")
        if x.get("resolution"):
            p.line(x["resolution"])


def permissions(p):
    p.card(
        "Field staff",
        "Construction jobs are visible to field staff by default. Restricted jobs require project membership.",
        p.s.get("field_access", "Active construction"),
    )
    modes = ["Active construction", "Members only", "No field access"]
    if p.form("field_access", "Set field visibility", [("mode", "Visibility", modes)]):
        p.s["field_access"] = choose("mode", modes)
    clients = {r["id"]: r["name"] for r in p.members if r["role"] == "client"}
    roles = p.s.setdefault("authority", {})
    p.card(
        "Decision authority",
        "Manage separate client accounts in Project settings. Guests see all client information including financial records.",
        "Change approvals · " + str(p.s.get("required", 1)),
    )
    for k, name in clients.items():
        p.line(name, roles.get(k, "Decision maker"))
    candidates = {
        r["id"]: r["name"] + " · " + r["email"]
        for r in p.db.all(
            "SELECT id,name,email FROM users WHERE role='client' AND disabled=0 ORDER BY name"
        )
        if r["id"] not in clients
    }
    if (
        candidates
        and p.role in OPS
        and p.form(
            "grant",
            "Add existing client as view-only guest",
            [("guest", "Account", candidates)],
        )
    ):
        guest = choose("guest", candidates)
        roles[guest] = "Guest"
        p.db.run("INSERT INTO members VALUES(?,?)", (p.pid, guest))
    if clients:
        choices = ["Primary", "Secondary", "Guest", "Remove access"]
        if p.form(
            "authority",
            "Set client access",
            [("user", "Client", clients), ("role", "Access", choices)],
        ):
            k = choose("user", clients)
            role = choose("role", choices)
            if role == "Remove access":
                p.db.run("DELETE FROM members WHERE project=? AND uid=?", (p.pid, k))
                roles.pop(k, None)
            else:
                roles[k] = role
        if p.form(
            "required",
            "Set required approvals",
            [("number", "Financial Client Requests", "number", p.s.get("required", 1))],
        ):
            n = int(val("number"))
            need(1 <= n <= sum(roles.get(k) != "Guest" for k in clients))
            p.s["required"] = n


def history(p):
    for e in reversed(p.s.get("audit", [])):
        p.card(e["action"], e["reason"], e["by"] + " · " + e["at"][:16])


def install(app, access, store):
    @app.route("/p/<pid>/operations", methods=["GET", "POST"])
    def operations_hub(pid):
        g.space = "build"
        role = g.user["role"]
        tabs = [t for t, allowed in TABS.items() if role in allowed]
        need(tabs, code=403)
        tab = request.args.get("tab", tabs[0])
        need(tab in tabs, code=403)
        write = request.method == "POST"
        with database(write=write) as db:
            if write:
                db.lock(pid)
            project = access(db, pid)
            s = state(db, pid)
            p = Panel(db, project, {}, s, tab, {})
            p.store = store
            p.members = db.all(
                "SELECT u.id,u.name,u.role FROM users u JOIN members m ON m.uid=u.id WHERE m.project=? AND u.disabled=0 ORDER BY u.id",
                (pid,),
            )
            p.staff = {u["id"]: u["name"] for u in p.members if u["role"] in FIELD}
            ver = records.version([s, p.rows, p.members, pid, tab, role])
            if write:
                need(val("version") == ver, "Reload this page before saving.", 409)
            try:
                dict(
                    zip(
                        TABS,
                        [
                            field,
                            crew,
                            orders,
                            updates,
                            home,
                            service,
                            permissions,
                            history,
                        ],
                    )
                )[tab](p)
            except (InvalidOperation, ValueError, OverflowError):
                if not write:
                    raise
                abort(400, "Review the submitted fields.")
            if write:
                need(p.event, code=403)
                s.setdefault("audit", []).append(p.event)
                records.save(db, "operations." + pid, s)
                flash("Saved to " + project["name"], "success")
                return redirect(url_for("operations_hub", pid=pid, tab=tab))
            return render_template(
                "supply.html",
                hub=True,
                panel=p,
                project=project,
                tab=tab,
                tabs=tabs,
                cards=p.cards,
                ver=ver,
            )
