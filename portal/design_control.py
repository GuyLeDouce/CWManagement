"""Project-specific authority, dates and design handoffs. All edits run under the project lock."""

from datetime import date
from flask import abort, g, request
from .domain import now, entries, insert, entry, update, money, integer_money, prorate
from . import rooms
from .design_terms import after


def require(ok, message="Check the current design step.", code=400):
    if not ok:
        abort(code, message)


def today():
    return now()[:10]


def field(name, required=True):
    v = request.form.get(name, "").strip()[:4000]
    require(v or not required, "Complete the requested fields.")
    return v


def amount(name, required=True):
    try:
        v = integer_money(field(name, required))
    except ValueError:
        abort(400, "Check the amount.")
    require(v >= 0, "Use a positive amount.")
    return v


def stamp():
    return dict(at=now(), by=g.user["name"], uid=g.user["id"])


def flow_for(db, pid):
    return rooms.get(db, pid).get("design_flow", {})


def ids(clients):
    return {c["id"] for c in clients}


def eligible(flow, clients, kind, primary):
    default = [primary] if kind == "financial" else list(ids(clients))
    return ids(clients).intersection(flow.get("roles", {}).get(kind, default))


def expired(flow):
    return flow.get("status") == "Pending" and bool(
        flow.get("until") and flow["until"] < today()
    )


def can_vote(flow, clients, primary):
    return (
        g.user["id"] in eligible(flow, clients, "financial", primary)
        and g.user["id"] not in flow.get("votes", {})
        and not expired(flow)
    )


def authorize(flow, clients, primary):
    roles = {
        k: sorted(set(request.form.getlist(k)))
        for k in ("signers", "routine", "financial")
    }
    for group in roles.values():
        require(
            group and set(group) <= ids(clients),
            "Select at least one active client in each column.",
        )
    require(primary in ids(clients), "Choose a primary client first.")
    roles["all"] = field("unanimous", False) == "yes"
    flow["roles"] = roles


def notice(db, pid, title, body):
    insert(
        db,
        pid,
        "message",
        title,
        g.user["id"],
        status="Published",
        audience="client",
        body=body,
    )


def vote(db, pid, flow, clients, primary):
    require(can_vote(flow, clients, primary), code=403)
    votes = flow.setdefault("votes", {})
    votes[g.user["id"]] = stamp()
    roles = flow.get("roles", {})
    if roles.get("all") and not set(roles["financial"]) <= set(votes).intersection(
        ids(clients)
    ):
        return False
    notice(
        db,
        pid,
        "Design services authorized",
        "All required approvals are recorded. See Design steps for payment and scheduling.",
    )
    return True


def extended(flow):
    until = field("until")
    try:
        date.fromisoformat(until)
    except ValueError:
        abort(400)
    require(until > max(today(), flow.get("until", "")), "Choose a later date.")
    flow.setdefault("extensions", []).append(
        dict(**stamp(), previous=flow.get("until"), until=until)
    )
    flow["until"] = until


def reset_votes(flow):
    if flow.get("votes"):
        flow.setdefault("prior_votes", []).append(
            dict(votes=flow.pop("votes"), at=now())
        )


def alerts(flow, invoice, paid, staff, decision, proposal=None):
    notes = []
    if proposal and proposal["status"] == "Issued":
        due = proposal["data"]["snapshot"].get("due")
        if due and today() >= after(-7, due):
            notes.append(
                "Proposal expired on " + due
                if due < today()
                else "Please review the design proposal by " + due + "."
            )
    if (
        flow.get("signing")
        and g.user["id"] in flow["signing"]["required"]
        and g.user["id"] not in flow["signing"]["votes"]
    ):
        notes.append("Your preliminary design is ready for sign-off.")
    if flow.get("hold"):
        notes.append("Design on hold. Contact Cedar Winds to discuss a return date.")
    if expired(flow):
        notes.append(
            "The selection expired. Contact Cedar Winds to review availability and pricing."
        )
    elif flow.get("status") == "Pending" and flow.get("until") and (staff or decision):
        when = flow["published_at"]
        for n in (83, 60, 30):
            if today() >= after(n, when):
                notes.append(
                    f"Day {n} reminder · Your design decision is due by "
                    + flow["until"]
                    + "."
                )
                break
    if flow.get("decision_at") and invoice and not paid:
        start = flow["decision_at"]
        if staff and today() >= after(14, start):
            notes.append(
                "Review payment and priority. Check for billing delays before changing priority."
            )
        if invoice["status"] == "Reconciled":
            for n in (12, 7):
                if today() >= after(n, start):
                    notes.append(
                        f"Day {n} reminder · Please review your outstanding design invoice."
                    )
                    break
    if flow.get("status") == "Proceed" and not flow.get("presentations"):
        notes.append(
            "Design services authorized · " + flow.get("decision_at", "")[:10]
        )
    if flow.get("revision"):
        notes.append("Revision · " + flow["revision"]["state"])
    if flow.get("signed_design") and not flow.get("revision") and staff:
        notes.append("Preliminary design signed · Prepare the OFC in Build.")
    return notes


def priority(flow, invoice, paid):
    if flow.get("priority"):
        return flow["priority"]
    if not flow.get("completed"):
        return "Established at the site visit"
    base = flow["completed"][:10]
    if expired(flow):
        return "Review pricing and availability on return"
    if flow.get("status") == "Decline":
        return "Closed"
    if flow.get("returned") and not paid:
        return "Set on receipt of payment"
    if paid and invoice:
        d = invoice["data"]
        receipt = (d.get("design_received") or invoice["updated"])[:10]
        if flow.get("returned") or (
            receipt > after(14, flow["decision_at"]) and not flow.get("billing_delay")
        ):
            return receipt
    return base


def check_ofc(flow, issue=False):
    if (flow.get("revision") and flow.get("signed_design")) or flow.get("hold"):
        abort(409, "Estimating is paused. Resolve the design review in Design steps.")
    if issue and flow.get("managed") and not flow.get("signed_design"):
        abort(409, "Complete preliminary design sign-off before issuing the OFC.")


def draft_price(db, pid):
    return sum(
        e["data"].get("sell", 0)
        for e in entries(db, pid, "estimate", space="build")
        if e["status"] not in ("Voided", "Superseded")
    )


def limits():
    low = amount("low")
    high = amount("high")
    require(0 < low <= high, "Check the low and high construction estimates.")
    return dict(low=low, high=high)


def display(r):
    return money(r["low"]) + " – " + money(r["high"]) + " + HST"


def target(flow, tax):
    t = flow.get("target")
    if not t:
        return ""

    def pre(v):
        return (v * 10000 + (10000 + tax) // 2) // (10000 + tax) if t["incl"] else v

    lo, hi = pre(t["low"]), pre(t["high"])
    return f"{money(lo)} – {money(hi)} before HST · {money(lo+prorate(lo,tax))} – {money(hi+prorate(hi,tax))} including HST"


def files(db, pid):
    return [
        r
        for r in entries(db, pid, "plan")
        if r["status"] == "Published"
        and r["audience"] in ("shared", "client")
        and db.one("SELECT id FROM assets WHERE id=?", (r["id"],))
    ]


def new_task(db, pid, title):
    return insert(
        db,
        pid,
        "todo",
        title,
        g.user["id"],
        status="Open",
        audience="management",
        data={"space": "design", "due": ""},
    )


def closed(db, pid, row):
    if row:
        update(db, entry(db, row, pid), status="Complete")


def process(db, pid, f, clients, primary, staff, ready, quote, invoices, invoice_fn):
    a = field("action")
    manager = g.user["role"] in ("owner", "operations", "pm", "finance")
    user = g.user["id"]
    routine = user in eligible(f, clients, "routine", primary)
    finance = user in eligible(f, clients, "financial", primary)
    signer = user in eligible(f, clients, "signers", primary)
    rev = f.get("revision")
    history = f.setdefault("presentations", [])
    last = history[-1] if history else {}
    signed = f.get("signed_design")
    tax = quote.get("tax_rate", 1300)
    if a == "roles" and manager:
        require(
            not f.get("votes") and not f.get("signing"),
            "Complete or reset the pending approval first.",
        )
        authorize(f, clients, primary)
    elif a == "extend" and manager and f.get("status") == "Pending":
        extended(f)
    elif a == "reopen" and manager and f.get("status") == "Pending":
        if expired(f):
            f["returned"] = True
        reset_votes(f)
        f["status"] = "Discussion"
    elif a == "priority" and manager:
        v = field("priority")
        try:
            date.fromisoformat(v)
        except ValueError:
            abort(400)
        f.update(priority=v, priority_reason=field("reason"))
    elif a == "research" and staff and quote and not f.get("research"):
        f["research"] = stamp()
    elif a == "hold" and manager and ready:
        f["hold"] = not f.get("hold")
    elif a == "target" and staff:
        f["target"] = dict(**limits(), incl=bool(field("incl", False)))
    elif a.startswith("extra_") and quote:
        extras(db, pid, f, staff, manager, finance, invoice_fn, tax, invoices)
    elif not ready or f.get("hold"):
        abort(403)
    elif a == "suggest" and staff:
        # A zero base is never silently converted to a quote.
        base = amount("base")
        require(base > 0, "Enter a takeoff or comparable project value.")
        lower = base + sum(amount(x + "Low", False) for x in ("site", "scope", "allow"))
        upper = base + sum(
            amount(x + "High", False) for x in ("site", "scope", "allow")
        )
        step = amount("increment")
        require(step > 0 and lower <= upper, "Check the estimate inputs.")
        f["suggestion"] = dict(
            low=lower // step * step,
            high=((upper + step - 1) // step) * step,
            base=base,
            notes=field("basis", False),
            **stamp(),
        )
    elif a in ("present", "reprice") and staff:
        require(not f.get("signing"), "Resolve the pending signatures first.")
        if a == "present":
            require(
                not history or rev and rev["state"] == "Drawing",
                "Obtain approval of the expected range first.",
            )
            chosen = set(request.form.getlist("drawings"))
            refs = [
                dict(
                    id=r["id"], title=r["title"], revision=r["data"].get("revision", "")
                )
                for r in files(db, pid)
                if r["id"] in chosen
            ]
            require(
                len(refs) == len(chosen) and refs,
                "Select published preliminary drawings.",
            )
            if rev:
                if not rev.get("correction"):
                    f["rounds"] = f.get("rounds", 0) + 1
                closed(db, pid, rev.get("task"))
                f.setdefault("archive", []).append(dict(rev, outcome="Presented"))
                f.pop("revision")
        else:
            require(last and not rev and not signed)
            refs = last["drawings"]
        history.append(
            dict(
                **limits(),
                **stamp(),
                drawings=refs,
                note=field("note", False),
                kind=a,
                round=f.get("rounds", 0),
            )
        )
        f.update(managed=True, signed_design=None)
        notice(
            db,
            pid,
            "Design review available",
            "Review your preliminary drawings and construction range in Design steps.",
        )
    elif a == "feedback" and (routine or staff) and last and not f.get("signing"):
        if not rev:
            require(
                not any(
                    r["status"] in ["Issued", "Acknowledged"]
                    and r["data"].get("type") == "Opinion of Forecasted Costs"
                    for r in entries(db, pid, "proposal", space="build")
                ),
                "Resolve the existing OFC first.",
            )
            rev = f["revision"] = dict(state="Review", messages=[])
        require(rev["state"] in ("Review", "Clarify"))
        rev["messages"].append(dict(**stamp(), text=field("feedback")))
    elif a == "clarify" and staff and rev and rev["state"] == "Review":
        rev.update(state="Clarify", question=field("question"))
    elif a == "resolve" and user == primary and rev and rev["state"] == "Clarify":
        rev["messages"].append(dict(**stamp(), text=field("feedback")))
        rev.update(state="Review", confirmed=stamp())
    elif a == "range" and staff and rev and rev["state"] == "Review":
        correction = bool(field("correction", False))
        charge = amount("fee_limit", False)
        extra = signed or f.get("rounds", 0) >= f["included"]
        require(not correction or not charge, "Corrections are complimentary.")
        require(
            not extra or correction or charge or manager and field("waive", False),
            "Request a fee or have Management waive it.",
        )
        rev.update(
            **limits(),
            scope=field("scope"),
            charge=charge,
            correction=correction,
            fixed=bool(field("fixed", False)),
            state="Awaiting approval",
        )
    elif (
        a == "range_approve" and routine and rev and rev["state"] == "Awaiting approval"
    ):
        require(
            not rev["charge"] or finance or rev.get("fee_ok"),
            "Financial approval is required.",
            403,
        )
        if rev["charge"] and not rev.get("fee_ok"):
            rev["fee_ok"] = stamp()
        rev.update(approved=stamp(), state="Drawing")
        if rev["fixed"] and rev["charge"]:
            rev.update(
                state="Awaiting payment",
                invoice=invoice_fn(
                    db,
                    pid,
                    "Fixed design revision",
                    rev["charge"],
                    prorate(rev["charge"], tax),
                    design_extra=True,
                ),
            )
        else:
            rev["task"] = new_task(db, pid, "Design revision · " + rev["scope"][:80])
    elif (
        a == "fee_approve"
        and finance
        and rev
        and rev["state"] == "Awaiting approval"
        and rev["charge"]
    ):
        rev["fee_ok"] = stamp()
    elif a == "start" and staff and rev and rev["state"] == "Awaiting payment":
        require(
            any(r["id"] == rev["invoice"] and settled(r) for r in invoices),
            "Confirm full payment first.",
        )
        rev.update(
            state="Drawing",
            task=new_task(db, pid, "Design revision · " + rev["scope"][:80]),
        )
    elif a == "modified" and staff and rev and rev["state"] == "Drawing":
        rev["modified"] = stamp()
    elif (
        a == "hours"
        and staff
        and rev
        and rev.get("approved")
        and not rev["fixed"]
        and rev["charge"]
    ):
        hours = amount("hours")
        cost = prorate(f["hourly"], hours * 100)
        require(
            0 < cost <= rev["charge"] - rev.get("billed", 0),
            "Check actual hours against the approved limit.",
        )
        rev.setdefault("billing", []).append(
            dict(
                hours=hours,
                invoice=invoice_fn(
                    db,
                    pid,
                    "Additional design hours",
                    cost,
                    prorate(cost, tax),
                    design_extra=True,
                ),
            )
        )
        rev["billed"] = rev.get("billed", 0) + cost
    elif a == "withdraw" and rev and (routine or staff):
        if rev.get("modified"):
            require(
                routine and field("confirm", False) == "yes",
                "A client must confirm withdrawal after drawings change.",
            )
        closed(db, pid, rev.get("task"))
        f.setdefault("archive", []).append(
            dict(rev, outcome="Withdrawn", withdrawn=stamp())
        )
        f.pop("revision")
    elif (
        a == "sign_request"
        and staff
        and last
        and not signed
        and not rev
        and not f.get("signing")
    ):
        required = f.get("roles", {}).get("signers") or [primary]
        require(
            required and set(required) <= ids(clients), "Check the signing parties."
        )
        f["signing"] = dict(
            required=required, votes={}, presentation=len(history), **stamp()
        )
    elif a == "recall" and staff and f.get("signing"):
        f.setdefault("sign_history", []).append(
            dict(f.pop("signing"), recalled=stamp())
        )
    elif a == "sign_design" and signer and f.get("signing"):
        sign = f["signing"]
        require(
            user in sign["required"]
            and user not in sign["votes"]
            and field("confirm", False) == "yes",
            code=403,
        )
        require(set(sign["required"]) <= ids(clients), "Check the signing parties.")
        require(
            {r["id"] for r in last["drawings"]} <= {r["id"] for r in files(db, pid)},
            "A drawing changed. Ask Cedar Winds to review.",
        )
        sign["votes"][user] = stamp()
        if set(sign["required"]) == set(sign["votes"]):
            f.setdefault("sign_history", []).append(f.pop("signing"))
            f["signed_design"] = len(history)
            if not f.get("ofc_task"):
                f["ofc_task"] = new_task(
                    db, pid, "Prepare OFC · signed preliminary design"
                )
            notice(
                db,
                pid,
                "Preliminary design signed",
                "Cedar Winds can now prepare your detailed construction proposal.",
            )
    elif a == "release" and staff and signed and not rev:
        require(
            all(settled(i) or i["status"] == "Voided" for i in invoices),
            "Settle all design invoices first.",
        )
        f["release"] = dict(**stamp(), version=signed)
    else:
        abort(403)


def settled(i):
    return bool(
        i
        and i["status"] == "Reconciled"
        and i["data"]["posted_total"] == i["data"]["total"]
        and i["data"].get("payments", 0) + i["data"].get("qb_credit", 0)
        >= i["data"]["total"]
    )


def extras(db, pid, f, staff, manager, finance, invoice_fn, tax, invoices):
    items = f.setdefault("extras", [])
    a = field("action")
    if a in ("extra_new", "extra_edit") and staff:
        cost = amount("cost")
        markup = amount("markup", False)
        mgmt = amount("management", False)
        labour = amount("labour", False)
        total = amount("price", False) or cost + prorate(cost, markup) + mgmt + labour
        require(total > 0)
        draft = dict(
            **stamp(),
            cost=cost,
            markup=markup,
            management=mgmt,
            labour=labour,
            price=total,
            scope=field("description"),
            milestone=field("milestone"),
            allowance=bool(field("allowance", False)),
            state="Draft",
        )
        if a == "extra_edit":
            require(field("index").isdigit() and int(field("index")) < len(items))
            i = int(field("index"))
            require(items[i]["state"] == "Draft")
            items[i] = draft
        else:
            items.append(draft)
        return
    x = next((i for n, i in enumerate(items) if str(n) == field("index")), None)
    require(x)
    if a == "extra_publish" and staff and x["state"] == "Draft":
        x.update(state="Requested", published=stamp())
    elif a == "extra_remove" and staff and x["state"] == "Draft":
        x["state"] = "Discarded"
    elif (
        a in ("extra_accept", "extra_decline") and finance and x["state"] == "Requested"
    ):
        x.update(
            state="Approved" if a == "extra_accept" else "Declined", decision=stamp()
        )
    elif a == "extra_cost" and staff and x["state"] == "Approved" and x["allowance"]:
        x["actual"] = amount("actual")
    elif (
        a == "extra_note"
        and manager
        and x.get("actual", 0) > x["price"]
        and x["state"] == "Approved"
    ):
        x["notice"] = field("notice")
        notice(db, pid, "Design allowance update", x["notice"])
    elif (
        a == "extra_consent"
        and finance
        and x["state"] == "Approved"
        and x.get("actual", 0) > x["price"]
    ):
        x.update(consent=stamp(), authorized=x["actual"])
    elif a == "extra_complete" and manager and x["state"] == "Approved":
        total = x.get("actual") if x["allowance"] else x["price"]
        require(total is not None, "Record the final client amount first.")
        require(
            total * 10 <= x["price"] * 11 or x.get("authorized") == total,
            "Obtain client agreement before billing more than 10% over this estimate.",
        )
        x.update(state="Completed", completed=stamp(), total=total)
        if total:
            x["invoice"] = invoice_fn(
                db, pid, x["scope"][:100], total, prorate(total, tax), design_extra=True
            )
    else:
        abort(403)
