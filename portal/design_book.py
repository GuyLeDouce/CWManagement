"""Letter-size proposal. Overflow pages retain the document header and draft mark."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from PIL import Image as PIL
from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.lib.pagesizes import letter
from reportlab.platypus import (
    Flowable,
    SimpleDocTemplate,
    Paragraph,
    PageBreak,
    Spacer,
    Table,
    TableStyle,
)
from .domain import money
from .design_program import revisions, POLICIES

NAVY = HexColor("#103345")
TEAL = HexColor("#076a6d")
WOOD = HexColor("#925e38")
MIST = HexColor("#eaf3f0")


class Elevation(Flowable):
    """Decorative linework, kept separate from any project drawing."""

    def __init__(self):
        super().__init__()
        self.width = 504
        self.height = 144

    def draw(self):
        c = self.canv
        c.setFillColor(MIST)
        c.rect(0, 0, 504, 144, fill=1, stroke=0)
        c.setStrokeColor(TEAL)
        c.setLineWidth(0.6)

        def roof(x, y, w, h):
            for dy in [0, 4]:
                c.line(x - 8, y + dy, x + w / 2, y + h + dy)
                c.line(x + w / 2, y + h + dy, x + w + 8, y + dy)
            c.rect(x, 25, w, y - 25)
            c.line(x + 6, 25, x + 6, y)
            c.line(x + w - 6, 25, x + w - 6, y)
            for a in range(12, w - 8, 12):
                c.line(
                    x + a, y, x + a, y + (h * (1 - abs(a - w / 2) / (w / 2 + 8))) - 2
                )
            for a in range(12, w - 18, 21):
                c.rect(x + a, 31, 18, y - 37)
                c.line(x + a, 48, x + a + 18, 48)
                c.line(x + a + 9, 31, x + a + 9, y - 6)

        roof(87, 69, 126, 31)
        roof(222, 78, 105, 45)
        roof(336, 65, 84, 25)
        c.line(25, 25, 479, 25)
        c.line(65, 21, 437, 21)
        for x, h in [(43, 62), (68, 87), (448, 92), (467, 53)]:
            c.line(x, 25, x, h + 23)
            for a in range(6, h - 5, 5):
                for d in (-1, 1):
                    c.line(x, h + 25 - a, x + d * (3 + a / 5), h + 19 - a - a / 8)
        c.setStrokeColor(WOOD)
        c.setLineWidth(0.3)
        for x in [87, 213, 327, 420]:
            c.line(x, 9, x, 30)
            c.line(x - 2, 11, x + 2, 15)
        c.line(83, 13, 424, 13)


def render(row, photo):
    s = row["data"]["snapshot"]
    p = s["program"]
    out = BytesIO()
    pdf = SimpleDocTemplate(
        out,
        pagesize=letter,
        leftMargin=48,
        rightMargin=48,
        topMargin=78,
        bottomMargin=57,
        title=row["title"],
        author="Cedar Winds Design-Build",
    )
    art = PIL.open(BytesIO(photo)).convert("RGB")
    logo = ImageReader(
        PIL.open(Path(__file__).parent / "static" / "logo.webp").convert("RGBA")
    )
    buffer = BytesIO()
    art.save(buffer, "JPEG", quality=88)
    buffer.seek(0)
    image = ImageReader(buffer)
    elems = []

    def strip(c, x, y, w, h):
        c.saveState()
        r = c.beginPath()
        r.rect(x, y, w, h)
        c.clipPath(r, stroke=0)
        factor = max(w / art.width, h / art.height)
        iw, ih = art.width * factor, art.height * factor
        c.drawImage(image, x + (w - iw) / 2, y + (h - ih) / 2, iw, ih)
        c.restoreState()

    def frame(c, doc):
        c.saveState()
        c.drawImage(logo, 54, 730, 146, 38, mask="auto")
        c.setFillColor(TEAL)
        c.setFont("Helvetica-Bold", 9)
        c.drawRightString(
            558,
            743,
            ("DRAFT   /   REVIEW ONLY" if s["preview"] else "ISSUED")
            + "     ·     "
            + s["issued"][:10],
        )
        c.setStrokeColor(MIST)
        c.line(54, 719, 558, 719)
        c.line(54, 48, 558, 48)
        c.setFont("Helvetica", 8)
        c.setFillColor(NAVY)
        c.drawString(
            54, 32, "CEDAR WINDS DESIGN-BUILD    /    " + s["project_name"][:55]
        )
        c.drawRightString(558, 32, f"{doc.page:02}")
        if doc.page == 1:
            strip(c, 0, 308, 612, 401)
            c.setFillColor(NAVY)
            c.rect(0, 0, 612, 308, stroke=0, fill=1)
            c.setFillColor(white)
            c.setFont("Helvetica-Bold", 10)
            c.drawString(54, 264, "THE BETTER WAY TO BUILD")
            c.setFont("Times-Roman", 39)
            c.drawString(52, 209, "Your Design-Build Journey")
            c.setStrokeColor(HexColor("#47bab2"))
            c.setLineWidth(2)
            c.line(54, 187, 128, 187)
        c.restoreState()

    def para(
        value, size=11, font="Helvetica", colour=NAVY, space=9, leading=None, keep=0
    ):
        if not value:
            return
        style = ParagraphStyle(
            "book",
            fontName=font,
            fontSize=size,
            textColor=colour,
            leading=leading or size * 1.38,
            spaceAfter=space,
            keepWithNext=keep,
        )
        elems.append(Paragraph(escape(str(value)).replace("\n", "<br/>"), style))

    def heading(k, title):
        para(k.upper(), 9, "Helvetica-Bold", TEAL, 7, keep=1)
        para(title, 29, "Times-Roman", NAVY, 16, 32, 1)

    def small(t):
        para(t, 13, "Helvetica-Bold", TEAL, 8, keep=1)

    def lines(value):
        for t in value.splitlines():
            if t.strip():
                para(t, 10.8, space=6)

    def steps(value):
        for i, t in enumerate(filter(str.strip, value.splitlines()), 1):
            style = ParagraphStyle(
                "step",
                fontName="Helvetica",
                textColor=NAVY,
                fontSize=11,
                leading=15,
                leftIndent=30,
                bulletIndent=0,
                bulletFontName="Helvetica-Bold",
                bulletColor=TEAL,
                spaceAfter=11,
            )
            elems.append(Paragraph(escape(t), style, bulletText=f"{i:02}"))

    def ledger(rows):
        grid = Table(rows, colWidths=[355, 149], rowHeights=31)
        grid.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), MIST),
                    ("TEXTCOLOR", (0, 0), (-1, -1), NAVY),
                    ("TEXTCOLOR", (0, -1), (-1, -1), white),
                    ("BACKGROUND", (0, -1), (-1, -1), NAVY),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 12),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                    ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ("LINEBELOW", (0, 0), (-1, -2), 1, white),
                ]
            )
        )
        elems.extend([grid, Spacer(1, 14)])

    site = s["subtotal"]
    extra = s["continuation"]
    hst = s["tax"] + s["continuation_tax"]
    # Keep the full recipient and address visible for unusually long project details.
    long_cover = (
        len(s["recipient"])
        + len(s["address"])
        + len(s["project_name"])
        + len(row["title"])
        > 360
    )
    elems.append(Spacer(1, 536))
    para(row["title"], 15 if len(row["title"]) < 60 else 10, "Helvetica-Bold", white, 5)
    para(
        "Prepared for "
        + (
            "the clients listed inside"
            if long_cover
            else s["recipient"] or "client assignment pending"
        ),
        12 if len(s["recipient"]) < 65 else 9,
        "Helvetica",
        white,
        5,
    )
    para(
        (
            s["project_name"][:90]
            if long_cover
            else s["project_name"] + ("   /   " + s["address"] if s["address"] else "")
        ),
        11 if len(s["project_name"] + s["address"]) < 90 else 8,
        "Helvetica",
        white,
    )
    elems.append(PageBreak())
    if long_cover:
        para("Prepared for " + (s["recipient"] or "client assignment pending"))
        para(s["project_name"] + "  /  " + s["address"])
    heading("01    /    Welcome", p["welcome"])
    elems.extend([Elevation(), Spacer(1, 18)])
    para(s["body"], 14, "Times-Roman", NAVY, 15)
    para(s["vision"])
    elems.append(Spacer(1, 14))
    small("Your first step")
    para(
        "We’ll walk the property together, research the site and review our findings with you. You decide whether to move forward with preliminary design."
    )
    small("Your investment")
    para(
        money(site + extra)
        + " before HST for both phases. Your initial commitment is "
        + money(s["total"])
        + " including HST. Signing does not authorize the second phase."
    )
    elems.append(Spacer(1, 10))
    para("The Cedar Winds Design-Build team", 14, "Times-Italic", TEAL)
    elems.append(PageBreak())
    heading(
        "02    /    The Cedar Winds experience",
        "From the first walk to the final design",
    )
    small("01    Property assessment & project discovery")
    steps(p["discovery"])
    para(s.get("homework"), 10, "Helvetica-Oblique", WOOD, 17)
    small("02    Preliminary design & budget development")
    steps(s["sections"])
    para(revisions(p), 10, "Helvetica-Oblique", WOOD)
    for ref in s["drawings"]:
        para(
            "Drawing · " + ref["sheet"] + " " + ref["title"] + " " + ref["revision"], 10
        )
    for spec in s["specs"]:
        small(spec["title"])
        para(spec["body"])
        para(spec["notes"])
    elems.append(PageBreak())
    heading(
        "03    /    Your investment",
        money(site + extra) + " for both phases before HST",
    )
    ledger(
        [
            [
                "Property assessment & project discovery",
                money(site) if site else "Waived",
            ],
            ["Preliminary design & budget development", money(extra)],
            ["Full design program before HST", money(site + extra)],
            ["HST on both phases", money(hst)],
            ["Both phases including HST", money(site + extra + hst)],
        ]
    )
    small("At signing    /    " + money(s["total"]) + " including HST")
    para(
        (
            "We’ll invoice "
            + money(site)
            + " plus "
            + money(s["tax"])
            + " HST when you sign."
            if site
            else "We’ve waived the assessment fee. No payment is due at signing."
        )
        + " This authorizes the first phase only."
    )
    small(
        "Your first selection    /    "
        + money(extra + s["continuation_tax"])
        + " including HST"
    )
    para(
        "After we review the findings, choose whether to proceed, ask to discuss the design or stop here. Only your approval makes the additional "
        + money(extra)
        + " plus "
        + money(s["continuation_tax"])
        + " HST payable. Full payment is required before design begins."
    )
    small("Your Cedar Winds portal")
    lines(p["portal"])
    elems.append(PageBreak())
    for i, (title, sections) in enumerate(p.get("guide", []), 4):
        heading(f"{i:02}    /    Your design agreement", title)
        for label, copy in sections:
            small(label)
            para(copy, 10.6, space=15)
        elems.append(PageBreak())
    heading(
        ("06" if p.get("guide") else "04") + "    /    Before you sign",
        "Let’s get started",
    )
    if p.get("guide"):
        para(s["conditions"], 10, space=8)
    else:
        steps(s["conditions"])
    for key, label in POLICIES.items():
        if p.get(key):
            small(label)
            para(p[key], 9.8, space=7)
    para(p["closing"], 12, "Times-Italic", TEAL, 9)
    if p.get("guide"):
        para(
            "At signing   "
            + money(s["total"])
            + "     /     Optional design   "
            + money(extra + s["continuation_tax"])
            + "     ·     HST included",
            10,
            "Helvetica-Bold",
            TEAL,
        )
    else:
        ledger(
            [
                ["Authorized at signing, including HST", money(s["total"])],
                [
                    "Only if you proceed, including HST",
                    money(extra + s["continuation_tax"]),
                ],
            ]
        )
    small("Acceptance")
    para(
        "I authorize Cedar Winds Design-Build to complete the property assessment and site visit for "
        + money(s["total"])
        + " including HST. Preliminary design requires my separate approval through the portal. If I stop after the assessment, I owe no additional design fee."
    )
    if s.get("due"):
        para("Please respond by " + s["due"], 10, space=5)
    signed = row["data"].get("signed", [])
    for sig in signed:
        para(sig["name"] + "    /    Signed " + sig["at"][:10])
    para(
        f'{len(signed)} of {s["signatures"]} client signatures recorded',
        10,
        "Helvetica-Bold",
        TEAL,
    )
    if len(signed) < s["signatures"]:
        para("Review and sign in your Cedar Winds portal.", 10)
    pdf.build(elems, onFirstPage=frame, onLaterPages=frame)
    out.seek(0)
    return out
