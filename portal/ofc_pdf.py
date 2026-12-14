"""Client-facing OFC. Read only the issued presentation fields."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from PIL import Image as Bitmap
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate,Paragraph,Image,Spacer,Table,TableStyle,PageBreak,CondPageBreak
from reportlab.platypus.tableofcontents import TableOfContents
from .domain import money

navy=colors.HexColor("#10314A")
teal=colors.HexColor("#007C80")
muted=colors.HexColor("#486275")
pale=colors.HexColor("#EDF5F5")

def style(name,size,ink=navy,bold=False,**kwargs):
    return ParagraphStyle(name,fontName="Helvetica-Bold" if bold else "Helvetica",fontSize=size,
        leading=size*1.36,textColor=ink,spaceAfter=6,**kwargs)

class Book(SimpleDocTemplate):
    def afterFlowable(self,obj):
        if getattr(obj,"chapter",False):
            self.canv.bookmarkPage(obj.anchor)
            self.canv.addOutlineEntry(obj.getPlainText(),obj.anchor,level=0)
            self.notify("TOCEntry",(0,escape(obj.getPlainText()),self.page,obj.anchor))

def render(row):
    data=row["data"]
    s=data["snapshot"]
    out=BytesIO()
    flow=[]
    body=style("body",10)
    small=style("small",9,muted)
    tag=style("tag",9,teal,True)
    heading=style("heading",17,navy,True,spaceBefore=9,keepWithNext=True)
    item=style("item",12,navy,True,spaceBefore=8,keepWithNext=True)
    def text(value,fmt=body):
        for part in (value or "").splitlines():
            if part.strip():
                flow.append(Paragraph(escape(part.strip()),fmt))
    def chapter(title):
        flow.append(CondPageBreak(105))
        p=Paragraph(escape(title),heading)
        p.chapter=True
        p.anchor="ch"+str(len(flow))
        flow.append(p)
    def table(pairs):
        if not pairs:
            return
        grid=Table([[Paragraph(escape(str(k)),body),Paragraph(escape(str(v)),style("sum",10,navy,True,alignment=2))]
                    for k,v in pairs],colWidths=[347,145],splitInRow=1,hAlign="LEFT")
        grid.setStyle(TableStyle([("ROWBACKGROUNDS",(0,0),(-1,-1),[pale,colors.white]),
            ("VALIGN",(0,0),(-1,-1),"TOP"),("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),5)]))
        flow.extend([grid,Spacer(1,10)])
    image=BytesIO()
    with Bitmap.open(Path(__file__).parent/"static"/"logo.webp") as picture:
        picture.convert("RGB").save(image,"PNG")
    image.seek(0)
    logo=Image(image,width=225,height=59)
    logo.hAlign="LEFT"
    flow.extend([logo,Spacer(1,48)])
    text("CONSTRUCTION   /   "+s["issued"][:10],tag)
    text("Opinion of Forecasted Costs",style("cover",28,navy,True))
    text(row["title"],heading)
    text(s["address"] or s["project_name"])
    flow.append(Spacer(1,18))
    text("PREPARED FOR",tag)
    text(s["recipient"] or "Project owner",item)
    text("Cedar Winds Design-Build   /   Haliburton, Ontario   /   thebetterwaytobuild.com",small)
    if s.get("due"):
        text("Please respond by "+s["due"],tag)
    flow.append(Spacer(1,18))
    text(s["body"])
    text("This forecast records our current understanding of the scope and anticipated costs. Your acknowledgment establishes the baseline for pre-construction. It is not a construction contract or authorization to begin construction.",small)
    flow.append(CondPageBreak(130))
    flow.append(Spacer(1,18))
    text("FORECAST AT A GLANCE",tag)
    table([("Before tax",money(s["subtotal"])),("HST",money(s["tax"])),("Total including tax",money(s["total"]))])
    flow.append(PageBreak())
    text("Contents",heading)
    toc=TableOfContents()
    toc.levelStyles=[style("contents",10,navy,False,spaceBefore=3)]
    toc.dotsMinLevel=0
    flow.extend([toc,PageBreak()])
    chapter("Forecast by category")
    table([(k,money(v)) for k,v in s["categories"]])
    flow.append(CondPageBreak(130))
    table([("OFC before tax",money(s["subtotal"])),("HST · %g%%"%(s["tax_rate"]/100),money(s["tax"])),("Total including tax",money(s["total"]))])
    for key,label in [("vision","Project overview"),("sections","Service outline"),("conditions","Conditions and exclusions"),("homework","Client actions")]:
        if s.get(key):
            chapter(label)
            text(s[key])
    if s["drawings"]:
        chapter("Drawing references")
        table([(d["sheet"]+" "+d["title"],d["revision"]) for d in s["drawings"]])
    chapter("Milestone payments")
    text("These draws include tax and are based on the original OFC. The move-in amount is reserved from the final portion of the forecast.")
    table([(d["label"],money(d["amount"])) for d in s["draws"]])
    text("Approved extras and allowance overages are invoiced monthly. Allowance credits carry forward to the next milestone draw.")
    grouped={}
    for spec in s["specs"]:
        group=(spec["room"] or "General construction") if s.get("room_order") else (spec["category"] or "General")
        grouped.setdefault(group,[]).append(spec)
    if grouped:
        flow.append(PageBreak())
        text("SCOPE OF WORK",tag)
    for name,items in grouped.items():
        chapter(name)
        for r in items:
            flow.append(CondPageBreak(70))
            text(r["title"],item)
            text("   /   ".join(filter(None,[r["category"] if s.get("room_order") else r["room"],r["type"],r.get("treatment")])),tag)
            text(r["body"])
            text(r["notes"],small)
            if r["allowance"]:
                text("Included allowance   "+money(r["allowance"]),tag)
            for i,opt in enumerate(r["options"],1):
                price=money(opt["price"]) if opt["price"] is not None else "TBD"
                text(f"Option {i}   /   {opt['name']}   ·   {price}",tag)
                text(opt.get("description"),small)
    flow.append(PageBreak())
    chapter("Selection schedule")
    def label(r):
        return " / ".join(filter(None,[r["room"] or r["category"],r["title"]]))
    decisions=[r for r in s["specs"] if r["type"]=="Selection" or r["due"] or r["options"]]
    if decisions:
        table([(label(r),r["due"] or "To be scheduled") for r in sorted(decisions,key=lambda x:x["due"] or "9999")])
    else:
        text("No selections scheduled.")
    chapter("Allowance schedule")
    text("Included in the OFC before tax. These amounts are not added to the total again.")
    amounts=[r for r in s["specs"] if r["allowance"]]
    table([(label(r),money(r["allowance"])) for r in amounts]+[("Total included allowances",money(sum(r["allowance"] for r in amounts)))])
    flow.append(CondPageBreak(170))
    chapter("Acknowledgment")
    text("I acknowledge the scope and forecast presented in this version of the OFC.")
    text("Presented by "+s["presenter"]+" · Cedar Winds Design-Build · "+s["issued"][:10],small)
    signed=data.get("signed",[])
    for person in signed:
        text(person["name"]+" · Signed "+person["at"][:10],item)
    for _ in range(s["signatures"]-len(signed)):
        flow.append(Spacer(1,16))
        text("Client signature  ______________________________________     Date  ______________",small)
    def footer(canvas,doc):
        canvas.setFillColor(teal)
        canvas.rect(54,754,504,2,stroke=0,fill=1)
        canvas.setFont("Helvetica-Bold",8)
        canvas.drawString(55,764,"CEDAR WINDS    /    DESIGN-BUILD")
        canvas.drawRightString(556,764,"DRAFT    /    FOR REVIEW ONLY" if s.get("preview") else "OFC    /    "+s["issued"][:10])
        canvas.setFillColor(muted)
        canvas.drawString(55,30,s["project_name"][:68])
        canvas.drawRightString(556,30,"OFC    /    %02d"%doc.page)
    doc=Book(out,pagesize=letter,leftMargin=54,rightMargin=54,topMargin=53,bottomMargin=53,title=row["title"],author="Cedar Winds Design-Build")
    doc.onFirstPage=doc.onLaterPages=footer
    doc.multiBuild(flow)
    out.seek(0)
    return out
