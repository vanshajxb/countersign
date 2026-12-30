"""Draws invoice PDFs from a spec: three vendor layouts, plus a convincing bad scan. Also used by “Try to break it”."""
import io, os, random
from datetime import date
from PIL import Image, ImageFilter
import pymupdf
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from .data import BUYER, VENDORS
from .money import paise, plain

W, H = A4

def amounts(spec):
    v = VENDORS[spec["vendor"]]
    lines = [dict(l, unit_p=paise(l["unit"]), amt=paise(l["qty"]) * paise(l["unit"]) // 100) for l in spec["lines"]]
    sub = sum(l["amt"] for l in lines)
    tax = round(sub * spec["rate"] / 100)
    same = v["state"] == BUYER["state"]
    taxes = [("CGST", spec["rate"] / 2, tax // 2), ("SGST", spec["rate"] / 2, tax - tax // 2)] if same else [("IGST", spec["rate"], tax)]
    return lines, sub, taxes, sub + tax

def _d(iso): return date.fromisoformat(iso).strftime("%d %b %Y")

def _classic(c, s, v, lines, sub, taxes, total):
    ink = HexColor("#1d1d1f"); c.setFillColor(HexColor("#1f4e5f")); c.rect(0, H - 92, W, 92, fill=1, stroke=0)
    c.setFillColor(HexColor("#ffffff")); c.setFont("Helvetica-Bold", 19); c.drawString(42, H - 45, v["name"])
    c.setFont("Helvetica", 9); c.drawString(42, H - 62, v["address"]); c.drawString(42, H - 76, "GSTIN: " + v["gstin"])
    c.setFillColor(ink); c.setFont("Helvetica-Bold", 15); c.drawString(42, H - 125, "Tax Invoice")
    y = H - 150; c.setFont("Helvetica", 10)
    for a, b in ([("Invoice No:", s["number"])] if s["number"] else []) + ([("Invoice Date:", _d(s["date"]))] if s["date"] else []) + ([("PO Number:", s["po"])] if s["po"] else []) + ([("Service Period:", s["period"])] if s["period"] else []):
        c.setFont("Helvetica", 10); c.drawString(42, y, a); c.setFont("Helvetica-Bold", 10); c.drawString(130, y, b); y -= 16
    y -= 8; c.setFont("Helvetica", 9); c.drawString(42, y, "Billed to"); c.setFont("Helvetica-Bold", 10); c.drawString(42, y - 14, BUYER["name"])
    c.setFont("Helvetica", 9); c.drawString(42, y - 27, BUYER["address"]); c.drawString(42, y - 40, "Buyer GSTIN: " + BUYER["gstin"]); y -= 72
    c.setFillColor(HexColor("#e6eef0")); c.rect(42, y - 6, W - 84, 20, fill=1, stroke=0); c.setFillColor(ink); c.setFont("Helvetica-Bold", 9)
    c.drawString(48, y, "Description"); c.drawRightString(360, y, "Qty"); c.drawRightString(445, y, "Rate (INR)"); c.drawRightString(W - 48, y, "Amount (INR)")
    c.setFont("Helvetica", 10); y -= 24
    for l in lines:
        c.drawString(48, y, l["desc"]); c.drawRightString(360, y, f"{l['qty']:,}"); c.drawRightString(445, y, plain(l["unit_p"])); c.drawRightString(W - 48, y, plain(l["amt"])); y -= 20
    c.setStrokeColor(HexColor("#b9c6c9")); c.line(42, y + 6, W - 42, y + 6); y -= 14
    for a, b in [("Subtotal", sub)] + [(f"{n} @ {r:g}%", t) for n, r, t in taxes]:
        c.drawRightString(445, y, a); c.drawRightString(W - 48, y, plain(b)); y -= 17
    if not s.get("no_total"):
        c.setFont("Helvetica-Bold", 12); c.drawRightString(445, y - 4, "Total Payable"); c.drawRightString(W - 48, y - 4, plain(total))
    y -= 60
    c.setFont("Helvetica-Bold", 9); c.drawString(42, y, "Payment details"); c.setFont("Helvetica", 9)
    c.drawString(42, y - 14, "Account No: " + s["account"]); c.drawString(42, y - 28, "IFSC: " + v["ifsc"]); c.drawString(42, y - 42, "Terms: 30 days from invoice date")
    c.setFont("Helvetica", 8); c.drawString(42, 40, f"Queries: {v['email']}")

def _sidebar(c, s, v, lines, sub, taxes, total):
    x = 210; c.setFillColor(HexColor("#f0eef6")); c.rect(0, 0, 185, H, fill=1, stroke=0); ink = HexColor("#26223a"); c.setFillColor(ink)
    c.setFont("Times-Bold", 15)
    words, line, y = v["name"].split(), "", H - 60
    for w in words + [None]:
        if w is None or len(line + " " + w) > 18:
            c.drawString(24, y, line); y -= 18; line = w or ""
        else: line = (line + " " + w).strip()
    y -= 14
    def side(a, b):
        nonlocal y
        c.setFont("Times-Roman", 9); c.drawString(24, y, a); c.setFont("Times-Bold", 11); c.drawString(24, y - 14, b); y -= 38
    if s["number"]: side("Bill number", s["number"])
    if s["date"]: side("Dated", _d(s["date"]))
    if s["po"]: side("Your order ref", s["po"])
    if s["period"]: side("Period covered", s["period"])
    side("Our GSTIN", v["gstin"]); side("Pay to A/c no.", s["account"]); side("IFSC", v["ifsc"])
    c.setFont("Times-Roman", 24); c.drawString(x, H - 66, "Tax invoice"); c.setFont("Times-Roman", 10)
    c.drawString(x, H - 92, "To: " + BUYER["name"]); c.drawString(x, H - 106, BUYER["address"]); c.drawString(x, H - 120, "Buyer GSTIN " + BUYER["gstin"])
    y2 = H - 165; c.setFont("Times-Bold", 10); c.drawString(x, y2, "Item"); c.drawRightString(395, y2, "Units"); c.drawRightString(470, y2, "Price (INR)"); c.drawRightString(W - 30, y2, "Value (INR)")
    c.line(x, y2 - 6, W - 30, y2 - 6); y2 -= 24; c.setFont("Times-Roman", 11)
    for l in lines:
        c.drawString(x, y2, l["desc"]); y2 -= 0; c.drawRightString(395, y2, f"{l['qty']:,}"); c.drawRightString(470, y2, plain(l["unit_p"])); c.drawRightString(W - 30, y2, plain(l["amt"])); y2 -= 22
    c.line(x, y2 + 8, W - 30, y2 + 8); y2 -= 12
    for a, b in [("Taxable value", sub)] + [(f"{n} {r:g}%", t) for n, r, t in taxes]:
        c.drawRightString(455, y2, a); c.drawRightString(W - 30, y2, plain(b)); y2 -= 18
    if not s.get("no_total"): c.setFont("Times-Bold", 14); c.drawRightString(455, y2 - 6, "Amount due"); c.drawRightString(W - 30, y2 - 6, plain(total))
    c.setFont("Times-Italic", 10); c.drawString(x, y2 - 60, "Payment due within 30 days. Thank you.")

def _letter(c, s, v, lines, sub, taxes, total):
    c.setFillColor(HexColor("#222222")); c.setFont("Courier-Bold", 17); c.drawCentredString(W / 2, H - 70, v["name"])
    c.setFont("Courier", 10); c.drawCentredString(W / 2, H - 88, v["address"]); c.drawCentredString(W / 2, H - 103, "GSTIN " + v["gstin"]); c.line(50, H - 116, W - 50, H - 116)
    c.setFont("Courier", 11); y = H - 146
    rows = (["Bill No. " + s["number"]] if s["number"] else []) + (["Date: " + _d(s["date"])] if s["date"] else []) + (["Order ref: " + s["po"]] if s["po"] else []) + (["Period: " + s["period"]] if s["period"] else []) + ["", "To: " + BUYER["name"], BUYER["address"], "", "Being charges for work completed as per your order:", ""]
    for r in rows: c.drawString(50, y, r); y -= 17
    for l in lines: c.drawString(66, y, "- " + l["desc"]); y -= 17
    y -= 16; c.setFont("Courier-Bold", 13); c.drawString(50, y, "Total payable as agreed" if s.get("no_total") else "Total payable INR " + plain(total)); y -= 18
    c.setFont("Courier", 11); c.drawString(50, y, f"(inclusive of {' and '.join(f'{n} @ {r:g}%' for n, r, _ in taxes)})"); y -= 50
    for r in ["Pay by NEFT to", "A/c No. " + s["account"], "IFSC " + v["ifsc"]]: c.drawString(50, y, r); y -= 16
    c.drawString(50, y - 60, "For " + v["name"]); c.setFont("Times-Italic", 20); c.drawString(60, y - 95, "S. Raman"); c.setFont("Courier", 10); c.drawString(50, y - 112, "Authorised signatory")

def _scan(pdf):
    pix = pymupdf.open(stream=pdf, filetype="pdf")[0].get_pixmap(dpi=200)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
    im = im.rotate(0.7, resample=Image.BICUBIC, fillcolor=238, expand=False).filter(ImageFilter.GaussianBlur(0.7))
    rnd = random.Random(7)
    noise = Image.frombytes("L", (im.width // 2, im.height // 2), rnd.randbytes((im.width // 2) * (im.height // 2))).resize(im.size)
    im = Image.blend(im, noise, 0.07).point(lambda p: min(246, int(p * 0.98 + 6)))
    b = io.BytesIO(); im.save(b, "JPEG", quality=72)
    doc = pymupdf.open(); pg = doc.new_page(width=W, height=H); pg.insert_image(pg.rect, stream=b.getvalue())
    return doc.tobytes(deflate=True)

def make(spec):
    v = VENDORS[spec["vendor"]]; b = io.BytesIO(); c = canvas.Canvas(b, pagesize=A4, invariant=1)
    c.setTitle("Invoice " + spec["number"])
    lines, sub, taxes, total = amounts(spec)
    {"classic": _classic, "sidebar": _sidebar, "letter": _letter}["letter" if spec.get("total_only") else spec["layout"]](c, spec, v, lines, sub, taxes, total)
    c.save(); pdf = b.getvalue()
    return _scan(pdf) if spec.get("scan") else pdf

SAMPLES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "samples")
def sample(sid, spec):
    """The sample invoices ship as real PDFs in /samples. They are redrawn only if missing."""
    f = os.path.join(SAMPLES_DIR, sid + ".pdf")
    if os.path.exists(f): return open(f, "rb").read()
    pdf = make(spec)
    try: os.makedirs(SAMPLES_DIR, exist_ok=True); open(f, "wb").write(pdf)
    except OSError: pass
    return pdf
