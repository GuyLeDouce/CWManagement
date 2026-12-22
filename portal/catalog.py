ROLES = {
    "owner": "Portal administrator", "operations": "Operations Manager",
    "architecture": "Architectural Designer", "interior": "Interior Designer",
    "pm": "Project Manager", "finance": "Financial Manager", "admin": "Administration",
    "shop": "Shop Manager / Inventory", "field": "Field Staff", "client": "Client",
    "vendor": "Supplier / Vendor", "trade": "Subtrade",
}
MANAGEMENT = {"owner", "operations", "architecture", "interior", "pm", "finance", "admin"}
FINANCE = {"owner", "operations", "pm", "finance"}
COMPANY = {"owner", "operations", "admin", "finance"}
CREW = {"shop", "field"}
PARTNERS = {"vendor", "trade"}
PHASES = ["Design", "Pre-construction", "Construction", "Handover", "Warranty", "Complete"]
LABELS = {
    "proposal": "Proposals", "estimate": "Estimate", "finance": "Finances", "invoice": "Invoices",
    "spec": "Specs & Selections", "change": "Client Requests", "schedule": "Schedule",
    "message": "Messages", "todo": "To-Dos", "log": "Job Log", "file": "Files", "photo": "Photos",
    "plan": "Planroom", "warranty": "Warranty Requests", "bid": "Bids",
    "po": "Purchase Orders", "bill": "Bills", "budget": "Budget", "inventory": "Inventory",
    "lead": "Leads", "template": "Templates", "people": "People & Partners", "report": "Reports",
    "settings": "Settings",
}
NAV = {
    "Project": ["proposal", "schedule", "spec", "change", "warranty"],
    "Financials": ["estimate", "budget", "finance", "invoice", "bid", "po", "bill"],
    "Jobsite": ["log", "plan", "file", "photo", "inventory"],
    "Communication": ["message", "todo"],
}

MILESTONES = [
    ("OFC sign-off / initiate pre-construction", 1000),
    ("Construction start", 2000), ("Start of framing", 2000),
    ("Mechanical inspection", 1000), ("Drywall completion", 1500),
    ("Cabinet installation completion", 1500), ("Completion of PDI", 1000),
    ("Move-in", 0),
]

def tabs(role):
    if role in MANAGEMENT:
        allowed = set(LABELS) - {"lead", "template", "people", "report", "settings"}
        if role not in FINANCE:
            allowed -= {"estimate", "budget", "bill", "invoice", "finance"}
        return allowed
    if role == "client":
        return {"proposal", "finance", "invoice", "schedule", "spec", "change", "message",
                "todo", "log", "file", "photo", "plan", "warranty"}
    if role in CREW:
        result = {"schedule", "spec", "message", "todo", "log", "file", "photo", "plan"}
        return result | {"inventory"} if role == "shop" else result
    if role == "trade":
        return {"schedule", "spec", "message", "todo", "log", "file", "photo", "plan", "bid", "po"}
    return {"schedule", "message", "file", "bid", "po"}

def may_create(role, kind):
    if role in MANAGEMENT:
        return kind in tabs(role) and kind not in {"finance", "budget", "invoice"}
    if role == "client":
        return kind in {"change", "message", "todo", "photo", "warranty"}
    if role in CREW:
        return kind in {"message", "log", "photo"} or (role == "shop" and kind == "inventory")
    if role == "trade":
        return kind in {"message", "log", "photo"}
    return kind == "message"

AUDIENCES = {
    "internal": "Cedar Winds management and team", "management": "Management only",
    "client": "Cedar Winds and clients", "assigned": "Cedar Winds and assigned partner",
    "shared": "All project members",
}

def field(key, label, kind="text", *options):
    return (key, label, kind, options)

CATEGORY = field("category", "Category / cost code")
START = field("start", "Start date", "date")
DUE = field("due", "Due date", "date")
ROOM = field("room", "Room / location")
AMOUNT = field("amount", "Amount before tax", "money")
COMPANY_FIELDS = {
    "lead": [field("email", "Email", "email"), field("phone", "Phone"), field("address", "Property address"),
             field("consult", "Free consultation", "datetime-local"),field("lake","Lake"),field("township","Township"),
             field("scope","Project scope"),field("property_type","Property type"),field("desired_start","Desired start"),
             field("contacts","Other decision-makers"),field("billing","Billing address"),field("ownership","Ownership and legal description"),
             field("survey","Survey and assessment roll"),field("site","Existing structures, access and conditions","textarea"),
             field("attendees","Consultation attendees"),field("location","Meeting method or location"),
             field("criteria","Building criteria and preferences","textarea"),field("concerns","Internal concerns and recommendation","textarea"),
             field("lost_reason","Reason lost"),field("area","Approximate square footage"),field("revenue","Estimated revenue","money"),
             field("probability","Probability","percent"),field("sale","Estimated close","date"),field("next","Next activity"),field("followup","Follow-up date","date")],
    "template": [field("template_type", "Template type", "select", "Project", "Design proposal", "Construction OFC", "Cost catalog", "Specs & selections", "Schedule"),
                 field("categories", "Categories or sections, one per line", "textarea"),
                 field("tasks", "Milestones or tasks, one per line", "textarea")],
}
FIELDS = {
    "estimate": [CATEGORY, field("lines", "Estimated cost lines", "lines"),
                 field("pricing", "Pricing method", "select", "Markup", "Margin"),
                 field("rate", "Pricing percentage", "percent"),
                 *[field(k,label+" (% of direct cost)", "percent") for k,label in
                   zip(("architectural","interior","administration","operations","site","management"),
                       ("Architectural design","Interior design","Administration","Operating costs","Site services","Management fees"))]],
    "proposal": [field("type", "Proposal type", "select", "Design Services Proposal", "Final Design Sign-off", "Opinion of Forecasted Costs"),
                 field("signatures", "Required client signatures", "integer"),
                 field("due", "Response due date", "date"),
                 field("fee", "Design fee before tax", "money"), field("tax", "Tax percentage", "percent"),
                 field("vision", "Project brief and objectives", "textarea"),
                 field("sections", "Service outline / scope sections", "textarea"),
                 field("homework", "Requested documents and client tasks", "textarea"),
                 field("conditions", "Assumptions, exclusions and special conditions", "textarea"),
                 field("drawing_ids", "Issued drawing references", "plan_multi"),
                 field("estimate_ids", "Budget groups (OFC price or internal design budget)", "estimate_multi"),
                 field("spec_ids", "Scope and allowances", "spec_multi")],
    "spec": [CATEGORY, ROOM, field("type", "Item type", "select", "Specification", "Selection", "Actual cost allowance"),
             DUE, field("client_notes", "Client notes", "textarea"),
             field("trade_notes", "Trade partner notes", "textarea"),
             field("treatment","OFC pricing treatment","select","Automatic","Fixed price","Allowance","Actual cost"),
             field("allowance", "Original allowance / client price", "money"),
             field("lines", "Underlying cost lines", "lines"),
             field("options", "Selection options", "options")],
    "change": [CATEGORY, field("source", "Adjustment source", "select", "Client Requests", "Selections"),
               field("spec_id", "Related spec or selection", "spec"),
               field("lines","Itemized adjustments (override the single amount)", "lines"), field("estimate_amount", "Price adjustment before tax (negative for a credit)", "money"),
               field("tax", "Tax percentage", "percent"), field("internal_delta","Internal cost change before tax (management only)","money"), field("schedule_impact", "Schedule impact")],
    "schedule": [START, field("workdays","Workdays (uses the assigned calendar)","integer"), field("progress","Progress % (0–99)","integer"), field("finish", "Finish date", "date"), field("predecessors", "Predecessors", "schedule_multi"),
                 field("milestone", "Milestone draw", "milestone")],
    "todo": [DUE], "log": [field("weather", "Weather observed"), field("flag", "Site flag"),field("crew","Team on site"),field("trades","Trades on site"),
        field("deliveries","Deliveries and equipment"),field("inspection","Inspections"),field("delays","Delays"),field("next","Work planned")],
    "plan": [field("sheet", "Drawing number"), field("revision", "Revision"), DUE],
    "warranty": [ROOM, DUE],
    "bid": [CATEGORY, DUE,field("target","Internal estimate before tax","money"),field("estimate_ids","Cost groups (internal)","estimate_multi")], "po": [CATEGORY, field("bid_id", "Awarded bid package", "bid"), AMOUNT, DUE],
    "bill": [CATEGORY, field("po_id", "Matched purchase order", "po"), field("reference", "Vendor invoice number"), AMOUNT, DUE],
    "inventory": [field("quantity", "Quantity on hand", "integer"), field("unit", "Unit"), field("location", "Storage location")],
}

DESIGN_OUTLINE = """We start with an in-person visit to your property to discuss your goals, walk the site and gather information for the design.

If you choose to continue after the visit, we’ll prepare a preliminary design and budget estimate. We’ll meet with you to review the design and discuss how changes affect the budget.

The design fee includes up to three revisions. We’ll ask for your approval before doing any additional work. After you sign off on the final design, we’ll prepare and review the construction Opinion of Forecasted Costs with you.

The additional design fee is payable in full after you approve that stage and before design begins."""
