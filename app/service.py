"""Takes one invoice through every stage, keeps the history, and handles review by a person."""
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from app import db, reader
from app.models import BilledLine, Books, Invoice, PastInvoice, load_books
from app.rules import STAGES, Finding, Run, Stage, check_invoice, qty, rs, run_stages

DATA = Path(__file__).resolve().parent.parent / "data"
STAGE_NAMES = ["Receive", "Read with AI", *(name for name, _ in STAGES), "Decide", "Save"]
# The checks take a few milliseconds. This short wait between stages lets people follow them on screen.
# It is not counted in the times shown.
PAUSE = float(os.getenv("STAGE_PAUSE", "0.4"))
LABELS = {"vendor_name": "vendor name", "vendor_gstin": "GSTIN", "invoice_number": "invoice number",
          "invoice_date": "invoice date", "po_number": "PO number", "before_tax": "amount before tax",
          "tax": "tax", "total": "total", "bank_account": "bank account"}

live: dict[str, dict] = {}         # runs in progress, by id
workers = ThreadPoolExecutor(3)
books_lock = threading.Lock()      # one invoice at a time is checked and saved, so two copies cannot both pass


class NotAllowed(Exception):
    """The person asked for something the process does not allow. The message is written for them."""


# ---------- the company's records, including past runs ----------

def current_books(without: str | None = None) -> Books:
    books = load_books(DATA)
    for row in db.all_runs():
        if row["status"] == "done" and row["id"] != without:
            books.past.append(past_from_json(row["data"]["past"], row["decision"]))
    return books


def past_to_json(p: PastInvoice) -> dict:
    return dict(vendor_id=p.vendor_id, invoice_number=p.invoice_number, po_number=p.po_number,
                invoice_date=p.invoice_date and p.invoice_date.isoformat(),
                before_tax=text(p.before_tax),
                lines=[[b.order_line, str(b.quantity), str(b.amount)] for b in p.lines])


def past_from_json(d: dict, decision: str) -> PastInvoice:
    return PastInvoice(d["vendor_id"], d["invoice_number"],
                       date.fromisoformat(d["invoice_date"]) if d["invoice_date"] else None, d["po_number"],
                       Decimal(d["before_tax"]) if d["before_tax"] else None, decision,
                       [BilledLine(n, Decimal(q), Decimal(a)) for n, q, a in d["lines"]])


def text(value) -> str | None:
    return None if value is None else str(value)


def invoice_to_json(inv: Invoice) -> dict:
    d = {name: text(getattr(inv, name)) for name in LABELS}
    d["lines"] = [{k: text(v) for k, v in asdict(x).items()} for x in inv.lines]
    return d


# ---------- running an invoice ----------

def start(pdf: bytes, file_name: str) -> str:
    run_id = uuid.uuid4().hex[:12]
    data = {"stages": [dict(name=n, status="waiting", findings=[], ms=None) for n in STAGE_NAMES]}
    db.add(run_id, file_name, data, pdf)
    live[run_id] = data
    workers.submit(process, run_id, pdf)
    return run_id


class Progress:
    """Writes each stage into the live data as it starts and finishes."""

    def __init__(self, data: dict):
        self.data, self.at, self.began = data, -1, time.perf_counter()

    def begin(self):
        self.at += 1
        self.data["stages"][self.at]["status"] = "running"
        self.clock = time.perf_counter()

    def end(self, status: str, findings: list[Finding]):
        self.data["stages"][self.at].update(
            status=status, ms=round((time.perf_counter() - self.clock) * 1000), findings=[asdict(f) for f in findings])
        time.sleep(PAUSE)


def process(run_id: str, pdf: bytes):
    data = live[run_id]
    progress = Progress(data)
    status, decision = "failed", None
    try:
        reading = receive_and_read(progress, data, pdf)
        with books_lock:
            run = Run(reading.invoice, current_books())
            stages = run_stages(run)
            for _ in STAGES:
                progress.begin()
                stage = next(stages)
                progress.end(stage.status, stage.findings)
            decide(progress, data, run)
            progress.begin()
            decision, status = run.decision, "done"
            data["past"] = past_to_json(run.to_past_invoice())
            saved = Finding("pass", saved_message(run))
            db.update(run_id, data, "running")     # the slow part, so its time is measured
            progress.end("pass", [saved])
            db.update(run_id, data, status, decision)
    except reader.ReadProblem as problem:
        progress.end("failed", [Finding("failed", str(problem))])
        data["headline"] = str(problem)
        data["bad_file"] = progress.at == 0     # running the same file again would not help
        db.update(run_id, data, status)
    except Exception:
        logging.exception("Run %s failed", run_id)
        data["headline"] = "Something went wrong inside the app. Please run the invoice again."
        status, decision = "failed", None
        progress.end("failed", [Finding("failed", data["headline"])])
        db.update(run_id, data, status)
    finally:
        live.pop(run_id, None)


def receive_and_read(progress: Progress, data: dict, pdf: bytes) -> reader.Reading:
    progress.begin()
    scan = reader.is_scan(reader.check_pdf(pdf))
    size = f"{max(1, round(len(pdf) / 1024))} KB"
    progress.end("pass", [Finding("pass", f"The file is a readable PDF ({size}). " + (
        "It is a scan, so it is only a picture." if scan else "It contains text."))])

    progress.begin()
    reading = reader.read_invoice(pdf)
    inv = reading.invoice
    data["invoice"], data["model"], data["removed"] = invoice_to_json(inv), reading.model, reading.removed
    count = len(inv.lines)
    found = [Finding("pass", f"Read by {reading.model}: {count} item{'' if count == 1 else 's'}, "
                             f"total {rs(inv.total) if inv.total is not None else 'not found'}.")]
    if reading.model != reader.MODELS[0]:
        found.append(Finding("pass", "The first AI model did not answer, so the backup was used."))
    if reading.removed:
        found.append(Finding("pass", f"Removed the {', '.join(LABELS[n] for n in reading.removed)}: "
                                     "the AI gave a value that is not printed on the invoice."))
    missing = [LABELS[n] for n in LABELS if getattr(inv, n) is None and n not in reading.removed]
    if missing:
        found.append(Finding("pass", f"Not printed on the invoice: {', '.join(missing)}."))
    progress.end("pass", found)
    return reading


def decide(progress: Progress, data: dict, run: Run):
    progress.begin()
    data["vendor"] = run.vendor and dict(id=run.vendor.vendor_id, name=run.vendor.name)
    data["order"] = run.order and dict(po_number=run.order.po_number, confirmed=run.order_confirmed)
    data["suggestions"] = [asdict(s) for s in run.suggestions]
    data["before_tax"] = text(run.before_tax)
    data["decision"] = run.decision       # what the rules decided; a person may change the final one
    data["reasons"] = [asdict(f) for f in run.reasons]
    if run.decision == "approve":
        data["headline"] = f"Everything matches {run.order.po_number}. Ready to pay {rs(run.invoice.total)}."
    else:
        data["headline"] = run.reasons[0].message
        if run.suggestions:
            data["headline"] += f" The most likely order is {run.suggestions[0].po_number}."
    words = {"approve": "Approve. Every check passed.",
             "needs_review": f"Needs review. {len(run.reasons)} finding{'s' if len(run.reasons) > 1 else ''} for a person to look at.",
             "reject": "Reject. This must not be paid."}
    status = {"approve": "pass", "needs_review": "review", "reject": "reject"}[run.decision]
    progress.end(status, [Finding(status, words[run.decision])])


def saved_message(run: Run) -> str:
    if run.decision != "approve":
        return "Saved to the history. Nothing was added to the order."
    left = run.order.total - run.books.billed(run.order) - run.before_tax
    return f"Saved to the history. {run.order.po_number} now has {rs(max(left, Decimal(0)))} left to bill."


# ---------- review by a person ----------

def review(run_id: str, decision: str, po_number: str | None, note: str, confirm: bool) -> dict:
    """Approve or reject a held invoice.

    Approving checks the invoice again with today's records, because the order may have been used since.
    The problems that are still there are returned first, and nothing changes until the person confirms.
    """
    with books_lock:
        row = db.get(run_id)
        if row is None or row["status"] != "done" or row["decision"] != "needs_review":
            raise NotAllowed("Only an invoice that is waiting for review can be approved or rejected.")
        data, problems = row["data"], []
        if decision == "approve":
            invoice = Invoice.from_dict(data["invoice"])
            order_was_missing = not (data["order"] and data["order"]["confirmed"])
            if po_number:
                invoice.po_number = po_number
            run = check_invoice(invoice, current_books(without=run_id))
            if run.decision == "reject":
                raise NotAllowed(run.reasons[0].message)
            if run.vendor is None:
                raise NotAllowed("This vendor is not on the vendor list, so the invoice cannot be approved here.")
            if run.before_tax is None:
                raise NotAllowed("The amount before tax is not known, so the invoice cannot be approved.")
            if run.order is None or not run.order_confirmed:
                raise NotAllowed("Choose which order this invoice is for first.")
            problems = [f.message for f in run.findings if f.status == "review"]
            if not confirm:
                return {"done": False, "po_number": run.order.po_number, "problems": problems}
            data["past"] = past_to_json(run.to_past_invoice())
            if order_was_missing:
                data["order"] = dict(po_number=run.order.po_number, confirmed=True)
        data["review"] = dict(decision=decision, note=note.strip()[:500], at=db.now(), problems=problems)
        db.update(run_id, data, "done", decision)
        return {"done": True}


# ---------- lists for the screens ----------

def summary(row: dict) -> dict:
    data = live.get(row["id"]) or row["data"]
    inv = data.get("invoice") or {}
    return dict(id=row["id"], created_at=row["created_at"], file_name=row["file_name"], status=row["status"],
                decision=row["decision"], headline=data.get("headline"), reviewed="review" in data,
                invoice_number=inv.get("invoice_number"), total=inv.get("total"),
                vendor=(data.get("vendor") or {}).get("name") or inv.get("vendor_name"),
                order=data.get("order"), seconds=round(sum(s["ms"] or 0 for s in data["stages"]) / 1000, 1))


def detail(run_id: str) -> dict | None:
    data = live.get(run_id)        # look here first: a run leaves this list only after it is saved
    row = db.get(run_id)
    if row is None:
        return None
    data = data if data and row["status"] == "running" else row["data"]
    open_orders = []
    if row["decision"] == "needs_review" and data.get("vendor"):
        open_orders = [dict(po_number=o.po_number, description=o.description) for o in load_books(DATA).orders
                       if o.is_open and o.vendor_id == data["vendor"]["id"]]
    return {**summary(row), **{k: v for k, v in data.items() if k not in ("past", "vendor")},
            "decision": row["decision"], "rules_decision": data.get("decision"), "open_orders": open_orders}


def orders() -> list[dict]:
    books = current_books()
    names = {v.vendor_id: v.name for v in books.vendors}
    result = []
    for o in books.orders:
        past = books.approved_for(o)
        billed = books.billed(o)
        lines = [dict(description=x.description, ordered=qty(x.quantity), unit_price=str(x.unit_price),
                      billed=qty(sum((b.quantity for p in past for b in p.lines if b.order_line == x.line), Decimal(0))))
                 for x in o.lines]
        result.append(dict(po_number=o.po_number, vendor=names[o.vendor_id], description=o.description,
                           is_open=o.is_open, total=str(o.total), billed=str(billed), lines=lines,
                           invoices=[p.invoice_number for p in past],
                           no_quantities=[p.invoice_number for p in past if not p.lines],
                           waiting=sum(p.decision == "needs_review" and p.po_number == o.po_number for p in books.past)))
    return result


def reset():
    if live:
        raise NotAllowed("An invoice is still being checked. Wait for it to finish.")
    db.clear()


def close_interrupted_runs():
    """If the server stopped in the middle of a run, say so instead of showing it as running for ever."""
    for row in db.all_runs():
        if row["status"] == "running":
            row["data"]["headline"] = "The app restarted during this run. Please run the invoice again."
            db.update(row["id"], row["data"], "failed")
