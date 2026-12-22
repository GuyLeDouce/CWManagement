from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .domain import money

def proposal_pdf(row, project):
    snapshot = row["data"]["snapshot"]
    if "categories" in snapshot:
        from .ofc_pdf import render
        return render(row)
    output = BytesIO()
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#102b43")
    styles["Title"].textColor = navy
    styles["Heading2"].textColor = navy
    logo = Path(__file__).parent / "static" / "logo.webp"
    from PIL import Image as PILImage
    asset = BytesIO()
    with PILImage.open(logo) as picture:
        picture.convert("RGB").save(asset, format="PNG")
    asset.seek(0)
    brand = Image(asset, width=215, height=56)
    brand.hAlign = "LEFT"
    flow = [brand, Spacer(1, 18)]

    def paragraph(value, style="BodyText"):
        if value:
            flow.append(Paragraph(escape(str(value)).replace("\n", "<br/>"), styles[style]))

    def table(rows):
        wrapped = [[Paragraph(escape(str(left)), styles["BodyText"]), right] for left, right in rows]
        grid = Table(wrapped, colWidths=[365, 125], hAlign="LEFT")
        grid.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbdce3")),
                                  ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                  ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
        flow.append(grid)

    design="continuation" in snapshot and "recipient" in snapshot
    if design:
        from reportlab.lib.styles import ParagraphStyle
        teal=colors.HexColor("#11645f")
        styles.add(ParagraphStyle("Kicker",fontName="Helvetica-Bold",fontSize=9,leading=13,textColor=teal,spaceAfter=6))
        styles.add(ParagraphStyle("OfferTitle",fontName="Helvetica-Bold",fontSize=23,leading=27,textColor=navy,spaceAfter=8))
        styles["BodyText"].textColor=navy
        styles["BodyText"].leading=14
        styles["Heading2"].fontSize=13
        styles["Heading2"].spaceBefore=13
        paragraph(("DRAFT   /   FOR REVIEW ONLY" if snapshot.get("preview") else "ISSUED")+"     ·     "+snapshot["issued"][:10]+("     ·     Respond by "+snapshot["due"] if snapshot.get("due") else ""),"Kicker")
        paragraph(row["title"],"OfferTitle")
        if row["title"]!=snapshot["type"]:paragraph(snapshot["type"],"Kicker")
        if snapshot["recipient"]:paragraph("Prepared for "+snapshot["recipient"])
        paragraph("   ·   ".join(filter(None,[snapshot["project_name"],snapshot["address"]])))
        flow.append(Spacer(1,16))
        extra=snapshot["continuation"]
        columns=[("01    IN-PERSON SITE VISIT",snapshot["subtotal"],snapshot["total"]),
                 ("02    OPTIONAL DESIGN",extra,extra+snapshot["continuation_tax"])]
        def block(label,amount,total):
            return [Paragraph(label,styles["Kicker"]),Paragraph(money(amount) if amount else "Waived",styles["OfferTitle"]),
                    Paragraph("HST "+money(total-amount)+"    ·    Total "+money(total),styles["BodyText"])]
        pricing=Table([[block(*c) for c in columns]],colWidths=[244,244],hAlign="LEFT")
        pricing.setStyle(TableStyle([("BACKGROUND",(0,0),(0,0),colors.HexColor("#e2f1eb")),
                                      ("BACKGROUND",(1,0),(1,0),colors.HexColor("#f1f5f5")),
                                      ("VALIGN",(0,0),(-1,-1),"TOP"),
                                      ("LEFTPADDING",(0,0),(-1,-1),14),
                                      ("TOPPADDING",(0,0),(-1,-1),14),
                                      ("BOTTOMPADDING",(0,0),(-1,-1),14)]))
        flow.extend([pricing,Spacer(1,6)])
        paragraph("Your signature authorizes the site visit only. After the visit, you can approve the additional design services, ask to discuss them or stop here.")
    else:
        if snapshot.get("preview"):
            paragraph("DRAFT · For review only","Heading2")
        paragraph(snapshot["type"], "Title")
        paragraph(snapshot["project_name"], "Heading2")
        paragraph(snapshot["address"])
        paragraph(("Prepared " if snapshot.get("preview") else "Issued ") + snapshot["issued"][:10])
        paragraph(row["title"], "Heading2")
    paragraph(snapshot.get("body"))
    for key, label in [("vision", "Project brief"), ("sections", "Scope and service outline"),
                       ("homework", "Documents and client actions"), ("conditions", "Conditions and exclusions")]:
        if snapshot.get(key):
            paragraph(label, "Heading2")
            paragraph(snapshot[key])
    if snapshot.get("drawings"):
        paragraph("Drawing references", "Heading2")
        table([(f'{item["sheet"]} {item["title"]}', item["revision"]) for item in snapshot["drawings"]])
    if snapshot["type"]!="Opinion of Forecasted Costs" and snapshot["specs"]:
        paragraph("Design scope","Heading2")
        for item in snapshot["specs"]:
            paragraph(item["title"],"Heading3")
            paragraph(item["body"])
            paragraph(item["notes"])
    if snapshot["type"] == "Opinion of Forecasted Costs":
        paragraph("OFC acknowledgment", "Heading2")
        paragraph("Acknowledgment establishes the current scope and forecast and begins pre-construction. "
                  "Cedar Winds authorizes construction separately.")
        for item in snapshot["specs"]:
            paragraph(item["title"], "Heading2")
            paragraph(" · ".join(filter(None, [item["category"], item["room"], item["type"]])))
            paragraph(item["body"])
            paragraph(item["notes"])
            for option in item["options"]:
                price = money(option["price"]) if option.get("price") is not None else "TBD"
                paragraph(f'{option["name"]} — {price}. {option.get("description", "")}')
        paragraph("Allowance schedule (included in the OFC)", "Heading2")
        allowances=[(item["title"],money(item["allowance"])) for item in snapshot["specs"] if item["allowance"]]
        if allowances:
            table(allowances)
        else:
            paragraph("No separate allowances.")
        decisions = [(item["title"], item["due"]) for item in snapshot["specs"] if item["due"]]
        if decisions:
            paragraph("Selection deadlines", "Heading2")
            table(decisions)
        paragraph("Milestone payment schedule", "Heading2")
        table([(item["label"], money(item["amount"])) for item in snapshot["draws"]])
        paragraph("Cedar Winds may release confirmed selections once any related Client Request is accepted. "
                  "Approved extras are billed at month-end. Under-allowance credits are applied to the next milestone draw.")
    if design:
        paragraph("Both stages if accepted · "+money(snapshot["subtotal"]+extra)+" before tax.")
    elif "continuation" in snapshot:
        extra=snapshot["continuation"]
        paragraph("Two-stage design proposal", "Heading2")
        paragraph("Signing authorizes only the in-person site visit. After the visit, you can approve design, request discussion or decline without further obligation.")
        table([("1. In-person visit before tax",money(snapshot["subtotal"]) if snapshot["subtotal"] else "Waived"),
               ("2. Optional additional design before tax",money(extra)),
               ("Additional design including tax",money(extra+snapshot["continuation_tax"])),
               ("Both stages if accepted, before tax",money(snapshot["subtotal"]+extra))])
        paragraph("Site visit commitment only", "Heading2")
    else:
        paragraph("Financial summary", "Heading2")
    if not design:
        table([("Subtotal", money(snapshot["subtotal"])), ("HST", money(snapshot["tax"])),
           ("Total including tax", money(snapshot["total"]))])
    paragraph("Signatures", "Heading2")
    for signed in row["data"].get("signed", []):
        paragraph(f'{signed["name"]} · {signed["at"][:10]}')
    paragraph(f'{len(row["data"].get("signed", []))} of {snapshot["signatures"]} client signatures recorded')
    def footer(canvas, doc):
        canvas.setFillColor(navy)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(55, 33, "Cedar Winds Design-Build")
        canvas.drawRightString(555, 33, str(doc.page))
    SimpleDocTemplate(output, leftMargin=55, rightMargin=55, topMargin=50, bottomMargin=52).build(
        flow, onFirstPage=footer, onLaterPages=footer)
    output.seek(0)
    return output
