"""The checks and the final decision. No AI here: same invoice, same records, same answer.

Each stage is a function that adds findings. A finding is one of:
  pass    this check is fine
  review  a person must look
  reject  must not be paid as it stands
The decision is the strictest finding.
"""
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from app.models import BilledLine, Books, Invoice, Order, OrderLine, PastInvoice, Vendor

# The numbers behind the rules. Change them here and nowhere else.
TOLERANCE_PERCENT = Decimal("0.01")   # an order may be overbilled by 1% ...
TOLERANCE_MAX = Decimal("1000")       # ... or Rs. 1,000, whichever is smaller
ROUNDING = Decimal("1")               # sums on an invoice may be off by Rs. 1
SAME_ITEM = 0.6                       # share of words two item names must have in common


@dataclass
class Finding:
    status: str      # pass, review or reject
    message: str     # what was found, in plain English
    next_step: str = ""


@dataclass
class Stage:
    name: str
    findings: list[Finding] = field(default_factory=list)
    skipped: bool = False

    @property
    def status(self) -> str:
        return "skipped" if self.skipped else strictest(self.findings)

    def ok(self, message):
        self.findings.append(Finding("pass", message))

    def review(self, message, next_step):
        self.findings.append(Finding("review", message, next_step))

    def reject(self, message, next_step):
        self.findings.append(Finding("reject", message, next_step))


@dataclass
class Suggestion:
    po_number: str
    reason: str


@dataclass
class Run:
    """Everything known about one invoice while it is being checked."""
    invoice: Invoice
    books: Books
    stages: list[Stage] = field(default_factory=list)
    before_tax: Decimal | None = None
    tax_inside_lines: bool = False
    vendor: Vendor | None = None
    order: Order | None = None
    order_confirmed: bool = False    # False when we only suggested the order
    suggestions: list[Suggestion] = field(default_factory=list)
    billed_lines: list[BilledLine] = field(default_factory=list)

    @property
    def findings(self) -> list[Finding]:
        return [f for s in self.stages for f in s.findings]

    @property
    def decision(self) -> str:
        return {"pass": "approve", "review": "needs_review", "reject": "reject"}[strictest(self.findings)]

    @property
    def reasons(self) -> list[Finding]:
        """The findings that caused the decision, or all of them if approved."""
        worst = strictest(self.findings)
        return [f for f in self.findings if f.status == worst]

    def to_past_invoice(self) -> PastInvoice:
        inv = self.invoice
        return PastInvoice(self.vendor.vendor_id if self.vendor else None, inv.invoice_number, inv.invoice_date,
                           self.order.po_number if self.order and self.order_confirmed else None,
                           self.before_tax, self.decision, self.billed_lines)


def strictest(findings: list[Finding]) -> str:
    return max((f.status for f in findings), key=["pass", "review", "reject"].index, default="pass")


# ---------- small helpers ----------

def rs(value: Decimal) -> str:
    """236000 -> ₹2,36,000"""
    sign = "-" if value < 0 else ""
    whole, paise = f"{abs(value):.2f}".split(".")
    head, groups = whole[:-3], [whole[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join(groups)}" + ("" if paise == "00" else f".{paise}")


def qty(value: Decimal) -> str:
    return f"{value.normalize():f}"


def number_key(text: str | None) -> str:
    """INV-0042, INV 42 and inv/42 all become INV-42."""
    parts = re.findall(r"[A-Z]+|\d+", (text or "").upper())
    return "-".join(p.lstrip("0") or "0" if p.isdigit() else p for p in parts)


def letters_only(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def name_key(text: str | None) -> str:
    """Company names, with Pvt/Private and Ltd/Limited treated as the same."""
    words = re.findall(r"[A-Z0-9]+", (text or "").upper())
    return " ".join({"PVT": "PRIVATE", "LTD": "LIMITED"}.get(w, w) for w in words)


def tolerance(order: Order) -> Decimal:
    return min(order.total * TOLERANCE_PERCENT, TOLERANCE_MAX)


def likeness(a: str, b: str) -> float:
    """How many words the shorter item name shares with the longer one, 0 to 1."""
    def words(s):
        return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", s.lower())}
    x, y = words(a), words(b)
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


def find_order_line(description: str, order: Order) -> OrderLine | None:
    """The order line with the most similar name. None if nothing is close or two are equally close."""
    ranked = sorted(((likeness(description, x.description), x) for x in order.lines),
                    key=lambda pair: pair[0], reverse=True)
    if not ranked or ranked[0][0] < SAME_ITEM:
        return None
    if len(ranked) > 1 and ranked[1][0] == ranked[0][0]:
        return None
    return ranked[0][1]


# ---------- stage: check the reading ----------

def check_reading(run: Run, stage: Stage):
    inv = run.invoice
    for label, value in [("invoice number", inv.invoice_number), ("invoice date", inv.invoice_date),
                         ("total", inv.total)]:
        if value is None:
            stage.review(f"The {label} is missing or could not be read.",
                         f"Look at the PDF for the {label}, or ask the vendor for a corrected invoice.")

    # Work out one missing amount from the other two. Never guess more than that.
    before_tax, tax, total = inv.before_tax, inv.tax, inv.total
    if before_tax is None and total is not None and tax is not None:
        before_tax = total - tax
    run.before_tax = before_tax
    if total is None:
        return
    if total <= 0:
        stage.review(f"The total is {rs(total)}, so this is not a normal bill.", "Check if it is a credit note.")
    if before_tax is None:
        stage.review("The amount before tax is not clear, so it cannot be compared with an order.",
                     "Ask the vendor how much of the total is tax.")
        return
    if tax is None and abs(before_tax - total) > ROUNDING:
        stage.review(f"The amount before tax is {rs(before_tax)} and the total is {rs(total)}, but no tax is shown.",
                     "Ask the vendor to explain the difference.")
    elif abs(before_tax + (tax or 0) - total) > ROUNDING:
        stage.review(f"The sums are wrong: {rs(before_tax)} + {rs(tax)} tax is not {rs(total)}.",
                     "Ask the vendor for a corrected invoice.")
    else:
        stage.ok(f"The sums are right: {rs(before_tax)} + {rs(tax or Decimal(0))} tax = {rs(total)}.")

    check_line_sums(run, stage, before_tax, total)


def check_line_sums(run: Run, stage: Stage, before_tax: Decimal, total: Decimal):
    lines = run.invoice.lines
    for x in lines:
        if x.amount is None and x.quantity is not None and x.unit_price is not None:
            x.amount = x.quantity * x.unit_price
    if not lines or any(x.amount is None for x in lines):
        stage.review("The items or their amounts could not be read.", "Read the items on the PDF by hand.")
        return
    for x in lines:
        if x.quantity is not None and x.unit_price is not None and abs(x.quantity * x.unit_price - x.amount) > ROUNDING:
            stage.review(f"{x.description}: {qty(x.quantity)} × {rs(x.unit_price)} is not {rs(x.amount)}.",
                         "Ask the vendor for a corrected invoice.")
    added = sum(x.amount for x in lines)
    if abs(added - before_tax) <= ROUNDING:
        return
    if abs(added - total) <= ROUNDING:
        run.tax_inside_lines = True
        stage.ok(f"The item prices already include tax, so {rs(before_tax)} is used for comparing.")
    else:
        stage.review(f"The items add up to {rs(added)}, but the invoice says {rs(before_tax)} before tax.",
                     "Ask the vendor for a corrected invoice.")


# ---------- stage: find the vendor ----------

def find_vendor(run: Run, stage: Stage):
    inv, vendors = run.invoice, run.books.vendors
    by_gstin = next((v for v in vendors if inv.vendor_gstin and letters_only(v.gstin) == letters_only(inv.vendor_gstin)), None)
    by_name = next((v for v in vendors if inv.vendor_name and name_key(v.name) == name_key(inv.vendor_name)), None)
    run.vendor = vendor = by_gstin or by_name
    if vendor is None:
        stage.review(f"{inv.vendor_name or 'This vendor'} is not on the vendor list.",
                     "Do not pay. Ask procurement if this vendor should be added.")
        return
    if by_gstin:
        stage.ok(f"The vendor is {vendor.name}, matched by GSTIN.")
    elif inv.vendor_gstin:
        stage.review(f"The name matches {vendor.name}, but the GSTIN on the invoice is different.",
                     "Check that the invoice really came from this vendor.")
    else:
        stage.review(f"The name matches {vendor.name}, but no GSTIN could be read.",
                     "Check the GSTIN on the PDF.")
    if vendor.approved:
        stage.ok("The vendor is approved.")
    else:
        stage.review(f"{vendor.name} is not an approved vendor.", "Ask procurement to approve the vendor first.")

    if not inv.bank_account:
        stage.ok("No bank account is printed. Payment goes to the account on file.")
    elif letters_only(inv.bank_account) == letters_only(vendor.bank_account):
        stage.ok("The bank account matches the one on file.")
    else:
        stage.review("The bank account is not the one on file. This is a common sign of payment fraud.",
                     f"Call the vendor on {vendor.phone}, the number on file. Do not use a number from the invoice.")


# ---------- stage: check for duplicates ----------

def check_duplicates(run: Run, stage: Stage):
    inv = run.invoice
    if run.vendor is None:
        stage.review("Duplicates could not be checked, because the vendor is not known.", "Find the vendor first.")
        return
    # A rejected invoice is not counted, so a vendor can send a corrected one.
    past = [p for p in run.books.past if p.vendor_id == run.vendor.vendor_id and p.decision != "reject"]
    for p in past:
        if inv.invoice_number and number_key(p.invoice_number) == number_key(inv.invoice_number):
            state = "already approved" if p.decision == "approve" else "already waiting for review"
            written = "" if p.invoice_number == inv.invoice_number else \
                f" The number is written differently ({inv.invoice_number}), but it is the same number."
            amount = "" if p.before_tax == run.before_tax or None in (p.before_tax, run.before_tax) else \
                f" The amounts differ: {rs(p.before_tax)} then, {rs(run.before_tax)} now."
            stage.reject(f"This is a duplicate. Invoice {p.invoice_number} from this vendor is {state}.{written}{amount}",
                         "Do not pay. Tell the vendor that the first invoice was received.")
            return
    for p in past:
        same_order = not inv.po_number or not p.po_number or number_key(p.po_number) == number_key(inv.po_number)
        if (same_order and inv.invoice_date and p.invoice_date == inv.invoice_date
                and run.before_tax is not None and p.before_tax == run.before_tax):
            stage.review(f"This may be a duplicate of {p.invoice_number}: same vendor, date and amount.",
                         "Ask the vendor if these are two separate bills.")
            return
    stage.ok("This invoice has not been received before.")


# ---------- stage: find the order ----------

def find_order(run: Run, stage: Stage):
    inv = run.invoice
    if inv.po_number:
        order = next((o for o in run.books.orders if number_key(o.po_number) == number_key(inv.po_number)), None)
        if order is None:
            stage.review(f"Order {inv.po_number} does not exist.", "Ask the vendor for the right PO number.")
        elif run.vendor and order.vendor_id != run.vendor.vendor_id:
            stage.review(f"Order {order.po_number} belongs to a different vendor.",
                         "Ask the vendor for the right PO number.")
        else:
            run.order, run.order_confirmed = order, True
            if order.is_open:
                stage.ok(f"The order is {order.po_number}: {order.description}, {rs(order.total)}.")
            else:
                stage.review(f"Order {order.po_number} is closed.", "Ask procurement if it should be opened again.")
            return
    else:
        stage.review("There is no PO number on the invoice.", "Confirm which order this invoice is for.")

    suggest_orders(run)
    if run.suggestions:
        run.order = next(o for o in run.books.orders if o.po_number == run.suggestions[0].po_number)
        for i, s in enumerate(run.suggestions):
            stage.review(f"{'Most likely order' if i == 0 else 'Also possible'}: {s.po_number}. {s.reason}",
                         f"Check with the person who placed {s.po_number}." if i == 0 else "")
    elif run.vendor:
        stage.review(f"No open order from {run.vendor.name} fits this invoice.",
                     "Ask the vendor for the PO number.")


def suggest_orders(run: Run):
    """Rank this vendor's open orders. Matching items come first, then the closest amount."""
    if run.vendor is None or run.before_tax is None:
        return
    ranked = []
    for order in run.books.orders:
        if order.vendor_id != run.vendor.vendor_id or not order.is_open:
            continue
        left = order.total - run.books.billed(order)
        if left <= 0 or run.before_tax > left + tolerance(order):
            continue
        items = sum(find_order_line(x.description, order) is not None for x in run.invoice.lines)
        gap = run.before_tax - left
        if gap == 0:
            reason = f"The amount is exactly what is left to bill, {rs(left)}."
        elif gap > 0:
            reason = f"The amount is {rs(gap)} more than the {rs(left)} left to bill, which is within tolerance."
        else:
            reason = f"The amount fits inside the {rs(left)} left to bill."
        if items:
            reason += f" {items} of {len(run.invoice.lines)} items match."
        ranked.append((-items, abs(gap), Suggestion(order.po_number, f"{order.description}. {reason}")))
    ranked.sort(key=lambda r: r[:2])
    run.suggestions = [r[2] for r in ranked[:3]]


# ---------- stage: compare with the order ----------

def compare_with_order(run: Run, stage: Stage):
    order = run.order
    if order is None or run.before_tax is None:
        stage.review("The invoice could not be compared with an order.", "Compare it by hand once the order is known.")
        return
    if not run.order_confirmed:
        stage.ok(f"Compared with {order.po_number}, the most likely order.")
    check_items(run, stage, order)
    check_running_total(run, stage, order)


def check_items(run: Run, stage: Stage, order: Order):
    inv = run.invoice
    if not inv.lines or any(x.amount is None for x in inv.lines):
        return  # already reported in "Check the reading"
    share = Decimal(1)
    if run.tax_inside_lines:
        share = run.before_tax / sum(x.amount for x in inv.lines)

    for x in inv.lines:
        if x.quantity is None or x.quantity <= 0:
            stage.review(f"“{x.description}” has no quantity, so the items cannot be checked.",
                         "Ask the vendor for a list of items and quantities.")
            continue
        match = find_order_line(x.description, order)
        if match is None:
            stage.review(f"“{x.description}” does not clearly match an item on {order.po_number}.",
                         "Check if this item was ordered.")
            continue
        run.billed_lines.append(BilledLine(match.line, x.quantity, x.amount * share))

    past = [b for p in run.books.approved_for(order) for b in p.lines]
    for item in order.lines:
        now = sum((b.quantity for b in run.billed_lines if b.order_line == item.line), Decimal(0))
        if not now:
            continue
        before = sum((b.quantity for b in past if b.order_line == item.line), Decimal(0))
        so_far = f"{qty(before + now)} of {qty(item.quantity)} billed"
        if before + now > item.quantity:
            stage.review(f"{item.description}: {qty(before + now - item.quantity)} too many. "
                         f"{qty(before)} were billed before and this invoice adds {qty(now)}, but only "
                         f"{qty(item.quantity)} were ordered.",
                         "Ask the vendor why more was billed than ordered.")
        else:
            stage.ok(f"{item.description}: quantity is fine, {so_far}.")

    # Price extras add up over every invoice for the order, so small ones cannot slip through.
    prices = {item.line: item.unit_price for item in order.lines}
    extra_now = sum((max(b.amount - b.quantity * prices[b.order_line], Decimal(0)) for b in run.billed_lines), Decimal(0))
    extra = extra_now + sum((max(b.amount - b.quantity * prices[b.order_line], Decimal(0)) for b in past), Decimal(0))
    if extra_now > ROUNDING and extra > tolerance(order):
        stage.review(f"The prices are higher than ordered. The extra on this order is now {rs(extra)}, "
                     f"and the limit is {rs(tolerance(order))}.",
                     "Ask the vendor to bill at the agreed price.")
    elif extra_now > ROUNDING:
        stage.ok(f"The prices are {rs(extra_now)} higher than ordered, which is within the {rs(tolerance(order))} limit.")
    elif run.billed_lines:
        stage.ok("The prices are not higher than ordered.")


def check_running_total(run: Run, stage: Stage, order: Order):
    billed = run.books.billed(order)
    after = billed + run.before_tax
    over = after - order.total
    if over > tolerance(order):
        stage.review(f"This takes {order.po_number} to {rs(after)}, which is {rs(over)} over the {rs(order.total)} ordered. "
                     f"The limit is {rs(tolerance(order))}.",
                     "Do not pay the extra until procurement agrees to it.")
    elif over > 0:
        stage.ok(f"This takes {order.po_number} {rs(over)} over, which is within the {rs(tolerance(order))} limit.")
    else:
        stage.ok(f"This takes {order.po_number} to {rs(after)} of {rs(order.total)}. {rs(-over)} is left.")


# ---------- running all the stages ----------

STAGES = [
    ("Check the reading", check_reading),
    ("Find the vendor", find_vendor),
    ("Check for duplicates", check_duplicates),
    ("Find the order", find_order),
    ("Compare with the order", compare_with_order),
]


def run_stages(run: Run) -> Iterator[Stage]:
    """Do the stages one by one, handing back each as it finishes so a screen can show it live."""
    for name, check in STAGES:
        stage = Stage(name)
        if run.decision == "reject":
            stage.skipped = True     # nothing more to learn about a duplicate
        else:
            check(run, stage)
        run.stages.append(stage)
        yield stage


def check_invoice(invoice: Invoice, books: Books) -> Run:
    run = Run(invoice, books)
    for _ in run_stages(run):
        pass
    return run
