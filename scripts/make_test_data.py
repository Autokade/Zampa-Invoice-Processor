"""Make the test data: vendors, purchase orders and invoice PDFs.

Everything here is made up. The PAN part of each GSTIN ends in 0000, a number
that is never issued, so no GSTIN can belong to a real company.

Run from the project folder:  python scripts/make_test_data.py
"""
import csv
import io
import json
import random
from decimal import Decimal as D
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
INVOICES = DATA / "invoices"
PAGE_W, PAGE_H = A4
LEFT, RIGHT = 18 * mm, PAGE_W - 18 * mm


def gstin(state: str, pan: str) -> str:
    """Build a GSTIN with a correct check character."""
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    body = f"{state}{pan}1Z"
    total = 0
    for i, ch in enumerate(body):
        value = chars.index(ch) * (1 + i % 2)
        total += value // 36 + value % 36
    return body + chars[(36 - total % 36) % 36]


def inr(value) -> str:
    """Indian number format: 236000 -> 2,36,000.00"""
    whole, paise = f"{D(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(groups + [tail]) + "." + paise


BUYER = {
    "name": "Meridian Workspaces Private Limited",
    "address": ["4th Floor, Example Towers, Residency Road", "Bengaluru, Karnataka 560025"],
    "gstin": gstin("29", "AAMCM0000A"),
}

VENDORS = [
    dict(vendor_id="V001", name="Sharma Office Furniture Private Limited", gstin=gstin("29", "AASCS0000B"),
         address="Plot 12, Sample Industrial Area, Peenya, Bengaluru 560058", phone="+91 00000 00101",
         bank_name="Demo Bank", bank_account="001100220033", ifsc="DEMO0000101", status="approved"),
    dict(vendor_id="V002", name="Urban Nest Interiors LLP", gstin=gstin("27", "AAUFU0000C"),
         address="Unit 7, Sample Estate, Andheri East, Mumbai 400093", phone="+91 00000 00102",
         bank_name="Demo Bank", bank_account="004400550066", ifsc="DEMO0000102", status="approved"),
    dict(vendor_id="V003", name="Kaveri IT Supplies Private Limited", gstin=gstin("29", "AAKCK0000D"),
         address="22, Sample Plaza, Jayanagar, Bengaluru 560041", phone="+91 00000 00103",
         bank_name="Demo Bank", bank_account="007700880099", ifsc="DEMO0000103", status="approved"),
    dict(vendor_id="V004", name="Northline Logistics", gstin=gstin("29", "AANFN0000E"),
         address="9, Sample Yard, Whitefield, Bengaluru 560066", phone="+91 00000 00104",
         bank_name="Demo Bank", bank_account="002200330044", ifsc="DEMO0000104", status="not_approved"),
]
VENDOR = {v["vendor_id"]: v for v in VENDORS}

# Prices are before tax. Each line: description, quantity, unit price.
ORDERS = [
    dict(po_number="PO-1031", vendor_id="V002", po_date="2026-07-06", status="closed",
         description="Training room furniture",
         lines=[("Training table", 8, 12000), ("Stacking chair", 24, 2500)]),
    dict(po_number="PO-1042", vendor_id="V001", po_date="2026-10-26", status="open",
         description="Office chairs, 3rd floor",
         lines=[("Ergonomic office chair, mesh back", 100, 2000)]),
    dict(po_number="PO-1043", vendor_id="V001", po_date="2026-10-28", status="open",
         description="Visitor chairs, all floors",
         lines=[("Visitor chair, cushioned", 100, 2000)]),
    dict(po_number="PO-1051", vendor_id="V002", po_date="2026-11-09", status="open",
         description="Meeting room furniture",
         lines=[("Meeting table, 8 seater", 4, 18000), ("Meeting room chair", 24, 3500)]),
    dict(po_number="PO-1052", vendor_id="V002", po_date="2026-11-12", status="open",
         description="Reception seating",
         lines=[("Reception sofa, 3 seater", 2, 42000)]),
    dict(po_number="PO-1053", vendor_id="V002", po_date="2026-11-16", status="open",
         description="Workstations",
         lines=[("Workstation desk with storage", 10, 15500)]),
    dict(po_number="PO-1061", vendor_id="V003", po_date="2026-11-18", status="open",
         description="Laptop docking stations",
         lines=[("USB-C laptop docking station", 40, 8500)]),
]

CHAIR = "Ergonomic office chair, mesh back"
VISITOR = "Visitor chair, cushioned"
DOCK = "USB-C laptop docking station"

# 'expected' is the answer the finished app should give when the files are run
# in this order, starting with no past invoices.
INVOICE_LIST = [
    dict(file="01_normal.pdf", vendor="V001", number="SOF/26-27/0118", date="2026-11-10", po="PO-1042",
         lines=[(CHAIR, "9401", 100, 2000)], layout="classic", expected="approve",
         case="Normal case: everything matches"),
    dict(file="02_split_a.pdf", vendor="V001", number="SOF/26-27/0121", date="2026-11-16", po="PO-1043",
         lines=[(VISITOR, "9401", 60, 2000)], layout="classic", expected="approve",
         case="Split order, part 1: 60 of 100 chairs"),
    dict(file="03_split_b.pdf", vendor="V001", number="SOF/26-27/0133", date="2026-11-30", po="PO-1043",
         lines=[(VISITOR, "9401", 30, 2000)], layout="classic", expected="approve",
         case="Split order, part 2: 90 of 100 chairs"),
    dict(file="04_split_c_over.pdf", vendor="V001", number="SOF/26-27/0147", date="2026-12-14", po="PO-1043",
         lines=[(VISITOR, "9401", 20, 2000)], layout="classic", expected="needs_review",
         case="Split order, part 3: 110 of 100 chairs, so 10 too many"),
    dict(file="05_no_po_bundled.pdf", vendor="V002", number="UNI-2026-311", date="2026-12-08", po=None,
         lines=[("Office furniture as agreed", None, None, 156000)], layout="bundled", expected="needs_review",
         suggested_po="PO-1051", case="No PO number, one bundled line, tax inside the total"),
    dict(file="06_original.pdf", vendor="V003", number="INV-0042", date="2026-12-02", po="PO-1061",
         lines=[(DOCK, "8471", 20, 8500)], layout="modern", expected="approve",
         case="Original bill, run before 07"),
    dict(file="07_duplicate_scan.pdf", vendor="V003", number="INV 42", date="2026-12-02", po="PO-1061",
         lines=[(DOCK, "8471", 20, 8500)], layout="modern", scan=True, expected="reject",
         duplicate_of="INV-0042", case="Same bill again, as a scan with its number written differently"),
    # Everything fits what is left on PO-1061. Only the bank details and the phone number are not the vendor's.
    dict(file="08_changed_bank.pdf", vendor="V003", number="INV-0057", date="2026-12-18", po="PO-1061",
         lines=[(DOCK, "8471", 20, 8500)], layout="modern", expected="needs_review",
         printed=dict(bank_name="Sample Bank", bank_account="009911223344", ifsc="SMPL0000999", phone="+91 00000 00999"),
         case="Everything matches, but the bank account is not the one on file"),
]


def totals(inv):
    """Tax is 18%: split CGST + SGST inside Karnataka, IGST from other states."""
    before_tax = sum(D(q or 1) * D(p) for _, _, q, p in inv["lines"])
    tax = before_tax * D("0.18")
    if VENDOR[inv["vendor"]]["gstin"][:2] == BUYER["gstin"][:2]:
        parts = [("CGST 9%", tax / 2), ("SGST 9%", tax / 2)]
    else:
        parts = [("IGST 18%", tax)]
    return before_tax, tax, parts, before_tax + tax


def show_date(iso, style):
    y, m, d = iso.split("-")
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{d}/{m}/{y}" if style == "slash" else f"{int(d)} {months[int(m) - 1]} {y}"


def text(c, x, y, value, size=9, bold=False, align="left", color=colors.black):
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    c.setFillColor(color)
    {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](x, y, value)


def table(c, rows, widths, top, style):
    t = Table(rows, colWidths=[w * mm for w in widths])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 9),
                           ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)] + style))
    _, height = t.wrapOn(c, PAGE_W, PAGE_H)
    t.drawOn(c, LEFT, top - height)
    return top - height


def bill_to(c, y, heading):
    text(c, LEFT, y, heading, 8, True)
    for i, line in enumerate([BUYER["name"], *BUYER["address"], "GSTIN: " + BUYER["gstin"]]):
        text(c, LEFT, y - 13 - i * 12, line)


def bank_details(c, v, y):
    text(c, LEFT, y, "Bank details", 9, True)
    for i, line in enumerate(["Account name: " + v["name"], f"Bank: {v['bank_name']}",
                              "Account no: " + v["bank_account"], "IFSC: " + v["ifsc"]]):
        text(c, LEFT, y - 13 - i * 12, line)


def total_rows(c, y, before_tax, parts, total):
    for label, value in [("Taxable value", before_tax), *parts]:
        text(c, RIGHT - 38 * mm, y, label, align="right")
        text(c, RIGHT - 3, y, inr(value), align="right")
        y -= 14
    c.line(RIGHT - 75 * mm, y + 8, RIGHT, y + 8)
    text(c, RIGHT - 38 * mm, y - 4, "Total (Rs.)", 10, True, "right")
    text(c, RIGHT - 3, y - 4, inr(total), 10, True, "right")
    return y - 30


def draw_classic(c, inv, v):
    before_tax, _, parts, total = totals(inv)
    text(c, PAGE_W / 2, 280 * mm, "TAX INVOICE", 13, True, "center")
    text(c, LEFT, 268 * mm, v["name"], 12, True)
    text(c, LEFT, 263 * mm, v["address"])
    text(c, LEFT, 258.5 * mm, f"GSTIN: {v['gstin']}    Phone: {v['phone']}")
    c.line(LEFT, 254 * mm, RIGHT, 254 * mm)
    bill_to(c, 247 * mm, "BILL TO")
    for i, (label, value) in enumerate([("Invoice No.", inv["number"]), ("Invoice Date", show_date(inv["date"], "slash")),
                                        ("PO No.", inv["po"]), ("Place of Supply", "Karnataka (29)")]):
        text(c, 125 * mm, 247 * mm - i * 14, label, bold=True)
        text(c, 155 * mm, 247 * mm - i * 14, value)
    rows = [["Sl", "Description of goods", "HSN", "Qty", "Rate", "Amount (Rs.)"]]
    for i, (name, hsn, qty, price) in enumerate(inv["lines"], 1):
        rows.append([str(i), name, hsn, str(qty), inr(price), inr(qty * price)])
    y = table(c, rows, [10, 72, 16, 16, 26, 34], 222 * mm,
              [("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")),
               ("ALIGN", (3, 0), (-1, -1), "RIGHT")])
    y = total_rows(c, y - 18, before_tax, parts, total)
    bank_details(c, v, y - 10)
    text(c, RIGHT, y - 60, "For " + v["name"], align="right")
    text(c, RIGHT, y - 100, "Authorised Signatory", align="right")


def draw_modern(c, inv, v):
    before_tax, _, parts, total = totals(inv)
    teal = colors.HexColor("#0f5c63")
    c.setFillColor(teal)
    c.rect(0, 262 * mm, PAGE_W, 35 * mm, stroke=0, fill=1)
    text(c, LEFT, 280 * mm, "Kaveri IT Supplies", 18, True, color=colors.white)
    text(c, LEFT, 272 * mm, v["address"], 8, color=colors.white)
    text(c, RIGHT, 280 * mm, "Invoice", 18, align="right", color=colors.white)
    text(c, RIGHT, 272 * mm, "# " + inv["number"], 10, True, "right", colors.white)
    text(c, LEFT, 254 * mm, f"{v['name']}  |  GSTIN {v['gstin']}  |  {v['phone']}", 8)
    bill_to(c, 243 * mm, "Billed to")
    for i, (label, value) in enumerate([("Issued", show_date(inv["date"], "long")), ("Your order ref", inv["po"]),
                                        ("Payment terms", "30 days")]):
        text(c, 130 * mm, 243 * mm - i * 14, label, color=colors.HexColor("#555555"))
        text(c, RIGHT, 243 * mm - i * 14, value, bold=True, align="right")
    rows = [["Item", "HSN", "Units", "Unit price", "Net"]]
    for name, hsn, qty, price in inv["lines"]:
        rows.append([name, hsn, str(qty), inr(price), inr(qty * price)])
    y = table(c, rows, [82, 18, 18, 26, 30], 214 * mm,
              [("LINEBELOW", (0, 0), (-1, 0), 1.2, teal), ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.grey),
               ("ALIGN", (2, 0), (-1, -1), "RIGHT")])
    y = total_rows(c, y - 18, before_tax, parts, total)
    bank_details(c, v, y - 10)


def draw_bundled(c, inv, v):
    """No PO number, one line, and the tax is already inside the amount."""
    _, tax, parts, total = totals(inv)
    text(c, RIGHT, 279 * mm, v["name"], 14, True, "right")
    text(c, RIGHT, 273 * mm, v["address"], 8, align="right")
    text(c, RIGHT, 269 * mm, "GSTIN " + v["gstin"], 8, align="right")
    text(c, LEFT, 256 * mm, "Tax Invoice", 16)
    text(c, LEFT, 249 * mm, f"No. {inv['number']}   dated {show_date(inv['date'], 'long')}")
    bill_to(c, 238 * mm, "To")
    rows = [["Particulars", "Amount (Rs.)"], [inv["lines"][0][0], inr(total)]]
    y = table(c, rows, [134, 40], 210 * mm,
              [("BOX", (0, 0), (-1, -1), 0.8, colors.black), ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
               ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("BOTTOMPADDING", (0, 1), (-1, 1), 60)])
    text(c, RIGHT - 3, y - 18, f"Amount payable: Rs. {inr(total)}", 11, True, "right")
    text(c, RIGHT - 3, y - 32, f"Inclusive of {parts[0][0].replace(' ', ' @ ')}: Rs. {inr(tax)}", 8, align="right")
    bank_details(c, v, y - 60)


LAYOUTS = {"classic": draw_classic, "modern": draw_modern, "bundled": draw_bundled}


def printed_vendor(inv):
    """The vendor's details as they appear on this invoice, which may not be the ones on file."""
    return VENDOR[inv["vendor"]] | inv.get("printed", {})


def make_pdf(inv) -> bytes:
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    c.setTitle("Invoice " + inv["number"])
    LAYOUTS[inv["layout"]](c, inv, printed_vendor(inv))
    c.save()
    return buffer.getvalue()


def make_scan(pdf: bytes) -> bytes:
    """Turn a clean PDF into a grey, slightly crooked picture with no text in it."""
    page = pymupdf.open(stream=pdf, filetype="pdf")[0].get_pixmap(dpi=130)
    image = Image.frombytes("RGB", (page.width, page.height), page.samples).convert("L")
    image = image.rotate(1.1, resample=Image.Resampling.BICUBIC, fillcolor=250)
    image = image.filter(ImageFilter.GaussianBlur(0.5))
    rng = random.Random(42)
    noise = Image.frombytes("L", image.size, bytes(rng.randrange(28) for _ in range(image.width * image.height)))
    image = ImageChops.subtract(image, noise)
    jpeg = io.BytesIO()
    image.save(jpeg, "JPEG", quality=62)
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    c.drawImage(ImageReader(jpeg), 0, 0, PAGE_W, PAGE_H)
    c.save()
    return buffer.getvalue()


def write_csv(name, rows):
    with open(DATA / name, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    INVOICES.mkdir(parents=True, exist_ok=True)
    write_csv("vendors.csv", VENDORS)
    write_csv("purchase_orders.csv", [
        {k: o[k] for k in ("po_number", "vendor_id", "po_date", "status", "description")}
        | {"total_before_tax": sum(q * p for _, q, p in o["lines"])} for o in ORDERS])
    write_csv("po_lines.csv", [
        dict(po_number=o["po_number"], line=i, description=name, quantity=q, unit_price=p)
        for o in ORDERS for i, (name, q, p) in enumerate(o["lines"], 1)])

    answers = []
    for inv in INVOICE_LIST:
        pdf = make_pdf(inv)
        (INVOICES / inv["file"]).write_bytes(make_scan(pdf) if inv.get("scan") else pdf)
        before_tax, tax, _, total = totals(inv)
        v = printed_vendor(inv)
        # The bundled invoice prints only the total and the tax, so the rest stays blank.
        bundled = inv["layout"] == "bundled"
        lines = [dict(description=name, quantity=q, unit_price=None if bundled else p,
                      amount=f"{total if bundled else D(q * p):.2f}") for name, _, q, p in inv["lines"]]
        answers.append({
            "file": inv["file"], "case": inv["case"], "expected_decision": inv["expected"],
            "suggested_po": inv.get("suggested_po"), "duplicate_of": inv.get("duplicate_of"),
            "should_read": {
                "vendor_name": v["name"], "vendor_gstin": v["gstin"], "invoice_number": inv["number"],
                "invoice_date": inv["date"], "po_number": inv["po"], "lines": lines,
                "before_tax": None if bundled else f"{before_tax:.2f}",
                "tax": f"{tax:.2f}", "total": f"{total:.2f}", "bank_account": v["bank_account"]}})
    (DATA / "expected_results.json").write_text(json.dumps(answers, indent=2) + "\n", encoding="utf-8")
    print(f"Made {len(VENDORS)} vendors, {len(ORDERS)} orders and {len(INVOICE_LIST)} invoices in {DATA}")


if __name__ == "__main__":
    main()
