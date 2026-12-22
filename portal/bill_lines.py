"""Draft invoice extraction. No classification or posting without staff review."""

import base64
import csv
import io
import re
import threading
from email import message_from_bytes, policy
from html.parser import HTMLParser
from .domain import integer_money
from .source_data import source, catalog_line
from . import price_checker, layouts

_pdf_lock = threading.Lock()


class Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(" ".join(data.split()))

    def handle_endtag(self, tag):
        if tag in ("tr", "div", "p", "br"):
            self.parts.append("\n")
        if tag in ("th", "td"):
            self.parts.append("\t")

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")


def document(data):
    import pypdfium2 as pdf

    try:
        with _pdf_lock, pdf.PdfDocument(data) as doc:
            chunks = []
            for n in range(min(len(doc), 25)):
                page = doc[n]
                txt = page.get_textpage()
                try:
                    chunks.append(txt.get_text_range()[:16000])
                finally:
                    txt.close()
                    page.close()
            return "\n".join(chunks)
    except Exception:
        return ""


def read_file(f):
    if not f:
        return ""
    data = base64.b64decode(f["body"])
    ext = f["name"].lower()
    if ext.endswith(".pdf"):
        return document(data)
    if not ext.endswith(".eml"):
        return ""
    msg = message_from_bytes(data, policy=policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body:
        try:
            text = body.get_content()[:120000]
            if body.get_content_type() == "text/html":
                parser = Body()
                parser.feed(text)
                text = "".join(parser.parts)
        except (LookupError, ValueError):
            text = ""
    attachments = []
    for part in msg.walk():
        name = (part.get_filename() or "").lower()
        if name.endswith((".pdf", ".csv")) or part.get_content_type() in ("application/pdf", "text/csv"):
            raw = part.get_payload(decode=True) or b""
            attachments.append(
                raw.decode("utf-8-sig", "replace")
                if name.endswith(".csv") or part.get_content_type() == "text/csv"
                else document(raw)
            )
            if len(attachments) >= 8:
                break
    # Prefer one authoritative invoice over a duplicated email summary.
    readable = [a for a in attachments if a.strip()]
    if len(readable) > 1:
        raise ValueError("Submit each invoice separately.")
    if readable:
        return (
            readable[0][:200000]
            + "\n"
            + "\n".join(l for l in text.splitlines() if re.match(r"(?i)^\s*(invoice|total|hst|subtotal)\b", l))
        )
    return text


def choices(db, rows):
    items = price_checker.estimate_options(db)
    for i, row in enumerate(source(db, "catalog")):
        items[str(i)] = catalog_line(i, row)
    codes = set(layouts.BUILD)
    for r in rows:
        d = r["data"]
        if r["kind"] in ("estimate", "po", "bill", "spec"):
            codes.add(d.get("category"))
            for line in d.get("lines", []):
                if isinstance(line, dict):
                    codes.add(line.get("code"))
    options = {}
    for key, item in items.items():
        code = item.get("code") or ""
        codes.add(code)
        label = " · ".join(filter(None, [item["name"], item.get("unit"), code, item.get("vendor")]))
        if label in options:
            label += " · " + key
        options[label] = dict(id=key, code=code, name=item["name"])
    return sorted(filter(None, codes)), options


def normalized(v):
    return " ".join(re.findall(r"\w+", v.lower().replace("×", "x")))


def parse(text):
    rows = []
    header = {}
    for raw in text.splitlines():
        raw = raw.strip()[:1200]
        if not raw or re.match(
            r"(?i)^(?:grand total|sub[ -]?total|total(?!\s+(?:tax|hst|gst|pst|qst|sales tax))|balance|amount due|invoice|date|payment|page)\b", raw
        ):
            continue
        sep = next((x for x in ("\t", "|", ",") if raw.count(x) >= 2), None)
        cells = [v.strip() for v in next(csv.reader([raw], delimiter=sep))] if sep else []
        names = [normalized(v) for v in cells]
        if any(n in ("description", "item", "product") for n in names) and any(
            n in ("amount", "total", "extended", "line total") for n in names
        ):
            header = {k: i for i, k in enumerate(names)}
            continue

        def column(*keys):
            return next((cells[header[k]] for k in keys if k in header and header[k] < len(cells)), "")

        quantity = rate = ""
        if header and cells:
            desc = column("description", "item", "product")
            amount = column("amount", "total", "extended", "line total")
            quantity = column("quantity", "qty")
            rate = column("unit price", "price", "rate", "unit cost")
        else:
            match = re.fullmatch(r"(.+?)[\s|:=]+(\(?-?\$?[\d,]+\.\d\d\)?)", raw)
            if not match:
                continue
            desc, amount = match.groups()
            parts = re.fullmatch(
                r"(.+?)\s+(\d+(?:\.\d+)?)\s+(?:(?:ea|lf|pcs|sf|ft|x|@)\s+)?(\$?[\d,]+\.\d{2,4})", desc, re.I
            )
            if parts:
                desc, quantity, rate = parts.groups()
            else:
                parts = re.fullmatch(r"(\d+(?:\.\d+)?)\s+(.+?)\s+(\$?[\d,]+\.\d{2,4})", desc)
                if parts:
                    quantity, desc, rate = parts.groups()
        if not desc.strip() or not amount or not re.search(r"[a-zA-Z]", desc):
            continue
        try:
            value = integer_money(amount.replace(",", "").replace("$", "").replace("(", "-").replace(")", ""))
        except ValueError:
            continue
        if value:
            rows.append(
                dict(
                    line=desc.strip(),
                    quantity=quantity,
                    rate=rate.replace("$", "").replace(",", ""),
                    amount=value,
                )
            )
    return rows[:500]


def suggest(rows, options):
    lookup = {}
    for label, opt in options.items():
        lookup.setdefault(normalized(opt["name"]), []).append(label)
    for row in rows:
        hits = lookup.get(normalized(row["line"]), [])
        if len(hits) == 1 and "material" not in row:
            row.update(material=hits[0], code=options[hits[0]]["code"])
    return rows


def is_tax(description):
    """Treat only standalone sales-tax labels as invoice-level amounts."""
    name = description.strip(" :\t")
    return bool(re.fullmatch(
        r"(?:total\s+)?(?:[hgpq]\.?s\.?t\.?|gst\s*/\s*hst|sales tax|tax|harmonized sales tax)"
        r"(?:\s*\(?\s*@?\s*\d{1,2}(?:\.\d+)?\s*%\s*\)?)?",
        name, re.I))


def split_tax(rows):
    costs, tax = [], 0
    for row in rows:
        if is_tax(row["line"]):
            tax += row["amount"]
        else:
            costs.append(row)
    return costs, tax
