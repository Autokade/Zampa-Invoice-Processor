"""The things the rules work with: invoices, vendors, orders and past invoices."""
import csv
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


def money(value) -> Decimal | None:
    """Turn 200000, "2,00,000.00" or None into an exact amount. Blank stays blank."""
    if value is None or str(value).strip() == "":
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def iso_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


@dataclass
class Line:
    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class Invoice:
    """What was read from the PDF. Anything not printed on it is None."""
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    po_number: str | None = None
    lines: list[Line] = field(default_factory=list)
    before_tax: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    bank_account: str | None = None

    @classmethod
    def from_dict(cls, d: dict) -> "Invoice":
        def words(key):
            return str(d.get(key) or "").strip() or None

        return cls(
            vendor_name=words("vendor_name"), vendor_gstin=words("vendor_gstin"),
            invoice_number=words("invoice_number"), invoice_date=iso_date(d.get("invoice_date")),
            po_number=words("po_number"), bank_account=words("bank_account"),
            before_tax=money(d.get("before_tax")), tax=money(d.get("tax")), total=money(d.get("total")),
            lines=[Line(str(x.get("description") or ""), money(x.get("quantity")),
                        money(x.get("unit_price")), money(x.get("amount"))) for x in d.get("lines") or []])


@dataclass
class Vendor:
    vendor_id: str
    name: str
    gstin: str
    phone: str
    bank_account: str
    approved: bool


@dataclass
class OrderLine:
    line: int
    description: str
    quantity: Decimal
    unit_price: Decimal


@dataclass
class Order:
    po_number: str
    vendor_id: str
    is_open: bool
    description: str
    lines: list[OrderLine]

    @property
    def total(self) -> Decimal:
        return sum((x.quantity * x.unit_price for x in self.lines), Decimal(0))


@dataclass
class BilledLine:
    """Part of an invoice that was matched to one line of an order. Before tax."""
    order_line: int
    quantity: Decimal
    amount: Decimal


@dataclass
class PastInvoice:
    vendor_id: str | None
    invoice_number: str | None
    invoice_date: date | None
    po_number: str | None
    before_tax: Decimal | None
    decision: str  # approve, needs_review or reject
    lines: list[BilledLine] = field(default_factory=list)


@dataclass
class Books:
    """The company's own records, which each invoice is checked against."""
    vendors: list[Vendor]
    orders: list[Order]
    past: list[PastInvoice] = field(default_factory=list)

    def approved_for(self, order: Order) -> list[PastInvoice]:
        """Only approved invoices use up an order."""
        return [p for p in self.past if p.po_number == order.po_number and p.decision == "approve"]

    def billed(self, order: Order) -> Decimal:
        return sum((p.before_tax or Decimal(0) for p in self.approved_for(order)), Decimal(0))


def load_books(folder: Path) -> Books:
    def rows(name):
        with open(folder / name, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    vendors = [Vendor(r["vendor_id"], r["name"], r["gstin"], r["phone"], r["bank_account"],
                      r["status"] == "approved") for r in rows("vendors.csv")]
    lines: dict[str, list[OrderLine]] = {}
    for r in rows("po_lines.csv"):
        lines.setdefault(r["po_number"], []).append(
            OrderLine(int(r["line"]), r["description"], Decimal(r["quantity"]), Decimal(r["unit_price"])))
    orders = [Order(r["po_number"], r["vendor_id"], r["status"] == "open", r["description"],
                    lines[r["po_number"]]) for r in rows("purchase_orders.csv")]
    return Books(vendors, orders)
