"""The offer describes both stages. Only accepted stages enter the design ledger."""

from io import BytesIO
from pathlib import Path
import re
from flask import (
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from PIL import Image, ImageOps
from . import records, rooms
from .db import database
from .domain import insert, integer_money, money, visible, entry
from .source_data import source

MASTER = "design.program.v1"
OWNERS = {"operations", "owner"}
DEFAULTS = {
    "rights": "",
    "cancellation": "",
    "validity": "",
    "cover": "cedar",
    "included": 3,
    "hourly": 25000,
    "tax": 1300,
    "signatures": 1,
    "title": "Design Services Proposal",
    "welcome": "Every home begins with a conversation.",
    "body": "Before we draw a floor plan, we want to understand how you’ll live here. Where will everyone gather after a day on the lake? Which view do you want to wake up to? What will make the place feel like home in every season?",
    "vision": "At Cedar Winds, the people designing your home and the people planning its construction work together from the start. We’ll talk through what matters to you, how the property shapes your options and where you want to invest. That way, you can weigh the cost of a choice while it’s still a line on a drawing.",
    "discovery": "Walk the property together and discuss your priorities, budget and ideas for the home.\nConsider access, slopes, views, orientation and possible building locations.\nReview available surveys and property records, applicable municipal bylaws, zoning and setbacks.\nReview our findings with you, including constraints, opportunities and any further investigation we recommend.",
    "sections": "Develop a preliminary design around your priorities and the findings from our visit.\nPrepare a preliminary construction budget, including allowances for items still to be confirmed.\nMeet with you to review the plans, compare alternatives and discuss the cost of changes.\nRefine the design with your feedback and present it for your final sign-off.\nPrepare and review the construction proposal and Opinion of Forecasted Costs (OFC) with you.",
    "homework": "If you have a survey, property records or inspiration photos, please share them through the portal before our visit.",
    "portal": "Review drawings and revisions, share documents and talk with our team.\nMake selections, review invoices and follow your budget as decisions are made.\nDuring construction, follow the schedule, milestones and progress photos.\nAfter handover, find your home records and request service.",
    "conditions": "The property review is preliminary. Municipal approvals and development permissions are not guaranteed. We’ll identify any further studies or applications that may be needed.\nA construction budget or OFC is an estimate. Selections, site conditions and actual costs for unconfirmed allowances can change the amount. This proposal authorizes design services only. Construction requires a separate agreement.\nBefore committing to surveys, engineering, environmental studies, planning applications, permit fees or permit-ready drawings, we’ll confirm the scope, responsibility and any additional cost with you.",
    "closing": "Thank you for inviting us to explore your property with you. We look forward to hearing what you have in mind.",
}
from . import design_terms
from .domain import now

OLD_COPY = DEFAULTS.copy()
DEFAULTS.update(design_terms.COPY)
POLICIES = {
    "rights": "Drawing ownership and permitted use",
    "cancellation": "Cancellation and payment terms",
    "validity": "Validity and other project conditions",
}
EXTRA = {
    **POLICIES,
    "welcome": "Welcome heading",
    "discovery": "Property assessment and discovery",
    "portal": "Client portal",
    "closing": "Closing message",
}
COPY = {
    "title": "Proposal title",
    "body": "Personal introduction",
    "vision": "Our approach",
    "sections": "Preliminary design and budget development",
    "homework": "Before the visit",
    "conditions": "Considerations and project terms",
    **EXTRA,
}


def master(db):
    saved = dict(source(db, MASTER))
    return DEFAULTS | {k: v for k, v in saved.items() if v != OLD_COPY.get(k)}


def covers(db):
    return {
        "cedar": "Cedar Winds · evening exterior",
        **{
            r["id"]: r["title"]
            for r in db.all(
                "SELECT id,title FROM entries WHERE project IS NULL AND kind='design_cover' ORDER BY created DESC"
            )
        },
    }


def photo(db, key):
    if key == "cedar":
        return (Path(__file__).parent / "static" / "cedar.webp").read_bytes()
    asset = db.one(
        "SELECT a.content FROM assets a JOIN entries e ON e.id=a.id WHERE e.project IS NULL AND e.kind='design_cover' AND a.id=?",
        (key,),
    )
    if not asset:
        abort(404)
    return bytes(asset["content"])


def parse(db, company=False):
    f = request.form
    values = {k: f.get(k, "").strip()[:12000] for k in (COPY if company else EXTRA)}
    if (
        any(not values[k] for k in EXTRA if k not in POLICIES)
        or company
        and not all(values[k] for k in ("sections", "title", "conditions"))
    ):
        raise ValueError("Complete the proposal wording.")
    values["cover"] = f.get("cover", "cedar")
    if values["cover"] not in covers(db):
        abort(400)
    for k in ["included", "hourly"] + (["signatures", "tax"] if company else []):
        v = f.get(k, "")
        if not v:
            raise ValueError("Enter the revision and approval settings.")
        values[k] = int(v) if k in ("included", "signatures") else integer_money(v)
    if not (
        0 <= values["included"] <= 100
        and values["hourly"] >= 0
        and 1 <= values.get("signatures", 1) <= 100
        and 0 <= values.get("tax", 0) <= 10000
    ):
        raise ValueError("Check the rate, revisions, signatures and tax.")
    if not company:
        days = int(f.get("selection_days") or 90)
        if not 1 <= days <= 3650:
            raise ValueError("Check the selection period.")
        values.update(selection_days=days, guide=design_terms.pages(days))
    return values


def merge(definition, project, recipient, preview):
    def resolve(v):
        for k, value in [
            ("ProjectName", project["name"]),
            ("ProjectAddress", project["address"]),
            ("ClientNames", recipient),
        ]:
            v = v.replace("{{" + k + "}}", value)
        if not preview and re.search(r"\{\{[^{}]+\}\}", v):
            raise ValueError("Replace the remaining placeholders before issuing.")
        return v

    return {k: resolve(v) if k in EXTRA else v for k, v in definition.items()}


def revisions(program):
    n = program["included"]
    desc = (
        (
            "Includes up to "
            + ("three" if n == 3 else str(n))
            + " revision"
            + ("s" if n != 1 else "")
            + "."
        )
        if n
        else "No revisions are included."
    )
    return (
        desc
        + " Additional revisions require your prior approval"
        + (
            " at " + money(program["hourly"]) + " per hour before tax."
            if program["hourly"]
            else "."
        )
    )


def selection(db, pid):
    if g.user["role"] != "client" or getattr(g, "guest", False):
        return None
    flow = rooms.get(db, pid).get("design_flow", {})
    if flow.get("status") != "Pending":
        return None
    authority = (source(db, "operations." + pid) or {}).get("authority", {})
    clients = [
        x["id"]
        for x in db.all(
            "SELECT u.id FROM users u JOIN members m ON m.uid=u.id WHERE m.project=? AND u.role='client' AND u.disabled=0",
            (pid,),
        )
        if authority.get(x["id"]) != "Guest"
    ]
    primary = flow.get("primary") or (clients[0] if len(clients) == 1 else None)
    from .design_control import expired

    if (
        not expired(flow)
        and g.user["id"] in clients
        and g.user["id"] in flow.get("roles", {}).get("financial", [primary])
        and g.user["id"] not in flow.get("votes", {})
    ):
        return money(flow["fee"])


def install(app, access):
    app.jinja_env.globals.update(revision_text=revisions, design_policies=POLICIES)

    @app.route("/company/design-program", methods=["GET", "POST"])
    def design_master():
        if g.user["role"] not in OWNERS:
            abort(403)
        with database(write=request.method == "POST") as db:
            d = master(db)
            if request.method == "POST":
                try:
                    if request.form.get("intent") == "upload":
                        f = request.files.get("image")
                        name = request.form.get("name", "").strip()[:90]
                        if not name or not f:
                            abort(400)
                        im = Image.open(f.stream)
                        if (
                            im.format not in ["JPEG", "PNG", "WEBP"]
                            or im.width * im.height > 32000000
                            or min(im.size) < 400
                        ):
                            abort(
                                400,
                                "Use a photo between 400 pixels per side and 32 megapixels.",
                            )
                        im = ImageOps.exif_transpose(im).convert("RGB")
                        im.thumbnail((2400, 2400))
                        out = BytesIO()
                        im.save(out, "JPEG", quality=90)
                        key = insert(db, None, "design_cover", name, g.user["id"])
                        db.run(
                            "INSERT INTO assets VALUES(?,?,?,?)",
                            (key, "cover.jpg", "image/jpeg", out.getvalue()),
                        )
                        flash(
                            "Photo added. Choose it as a default or use it on an individual proposal.",
                            "success",
                        )
                    else:
                        if request.form.get("version") != records.version(d):
                            abort(409, "Defaults changed. Reload first.")
                        new = parse(db, True)
                        records.save(db, MASTER, new)
                        flash(
                            "Saved for new drafts. Existing proposals retain their wording.",
                            "success",
                        )
                except (OSError, ValueError, Image.DecompressionBombError):
                    abort(400, "Check the photo or proposal settings.")
                return redirect(url_for("design_master"))
            return render_template(
                "design_master.html",
                d=d,
                covers=covers(db),
                copy=COPY,
                version=records.version(d),
            )

    @app.get("/design-covers/<key>")
    def design_cover(key):
        if g.user["role"] not in OWNERS:
            pid = request.args.get("pid")
        with database() as db:
            from .catalog import MANAGEMENT

            if g.user["role"] not in OWNERS:
                access(db, pid)
                if g.user["role"] not in MANAGEMENT:
                    r = entry(db, request.args.get("rid"), pid)
                    if (
                        r["kind"] != "proposal"
                        or not visible(r, g.user)
                        or r["data"].get("snapshot", {}).get("program", {}).get("cover")
                        != key
                    ):
                        abort(404)
            return send_file(
                BytesIO(photo(db, key)),
                mimetype="image/webp" if key == "cedar" else "image/jpeg",
            )
