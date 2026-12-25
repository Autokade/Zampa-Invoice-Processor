"""One test for each rule in PROCESS.md, plus the eight test invoices run in order."""
import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.models import Invoice, load_books
from app.rules import check_invoice, name_key, number_key, rs

DATA = Path(__file__).resolve().parent.parent / "data"
CASES = json.loads((DATA / "expected_results.json").read_text(encoding="utf-8"))


@pytest.fixture
def books():
    return load_books(DATA)


def bill(quantity=100, price="2000", **changes):
    """The normal invoice for PO-1042, with changes."""
    before_tax = D(quantity) * D(price)
    fields = dict(CASES[0]["should_read"])
    fields.update(before_tax=before_tax, tax=before_tax * D("0.18"), total=before_tax * D("1.18"),
                  lines=[dict(description="Ergonomic office chair, mesh back", quantity=quantity,
                              unit_price=price, amount=before_tax)])
    fields.update(changes)
    return Invoice.from_dict(fields)


def receive(books, invoice):
    run = check_invoice(invoice, books)
    books.past.append(run.to_past_invoice())
    return run


def said(run):
    return " ".join(f.message for f in run.reasons)


def test_all_invoices_in_order(books):
    for case in CASES:
        run = receive(books, Invoice.from_dict(case["should_read"]))
        assert run.decision == case["expected_decision"], case["file"]
        if case["suggested_po"]:
            assert [s.po_number for s in run.suggestions] == [case["suggested_po"], "PO-1053"]
        if case["duplicate_of"]:
            assert case["duplicate_of"] in said(run)
            assert [s.status for s in run.stages[-2:]] == ["skipped", "skipped"]


# Rule 1: tolerance of 1% or Rs. 1,000, whichever is smaller. PO-1042 is Rs. 2,00,000, so the limit is Rs. 1,000.
@pytest.mark.parametrize("price, decision", [("2000", "approve"), ("2010", "approve"), ("2010.01", "needs_review")])
def test_tolerance_limit(books, price, decision):
    assert check_invoice(bill(price=price), books).decision == decision


def test_one_percent_applies_to_a_small_order(books):
    books.orders[1].lines[0].quantity = D(10)  # now a Rs. 20,000 order, so the limit is Rs. 200
    assert check_invoice(bill(10, "2020"), books).decision == "approve"
    assert check_invoice(bill(10, "2021"), books).decision == "needs_review"


def test_small_extras_cannot_add_up(books):
    # Each invoice is Rs. 600 too expensive. One is fine, two pass the Rs. 1,000 limit.
    assert receive(books, bill(40, "2015", invoice_number="A1")).decision == "approve"
    second = receive(books, bill(40, "2015", invoice_number="A2"))
    assert second.decision == "needs_review" and "₹1,200" in said(second)


def test_high_price_on_a_part_delivery(books):
    # Rs. 1,50,000 is less than the order, but the price per chair is wrong.
    run = check_invoice(bill(60, "2500"), books)
    assert run.decision == "needs_review" and "prices are higher" in said(run)


# Rules 2 and 3: no tolerance on quantity, and a part-delivery is fine.
def test_one_chair_too_many(books):
    run = check_invoice(bill(101, "1980"), books)
    assert run.decision == "needs_review" and "1 too many" in said(run)


def test_part_delivery(books):
    assert check_invoice(bill(60), books).decision == "approve"


def test_only_approved_invoices_use_up_the_order(books):
    assert receive(books, bill(60, invoice_number="A1", bank_account="999")).decision == "needs_review"
    assert receive(books, bill(100, invoice_number="A2")).decision == "approve"


# Rule 4: the sums and the tax.
def test_wrong_sum(books):
    assert "sums are wrong" in said(check_invoice(bill(total="240000"), books))


def test_items_do_not_add_up(books):
    lines = [dict(description="Ergonomic office chair", quantity=100, unit_price=1900, amount=190000)]
    assert "items add up to ₹1,90,000" in said(check_invoice(bill(lines=lines), books))


def test_tax_inside_item_prices(books):
    lines = [dict(description="Ergonomic office chair", quantity=100, unit_price=2360, amount=236000)]
    assert check_invoice(bill(before_tax=None, lines=lines), books).decision == "approve"


def test_unclear_tax(books):
    assert "before tax is not clear" in said(check_invoice(bill(before_tax=None, tax=None), books))


# Rules 5 and 6: duplicates.
def test_exact_duplicate_of_a_held_invoice(books):
    receive(books, bill(bank_account="999"))
    run = receive(books, bill(invoice_number="sof 26 27 118"))
    assert run.decision == "reject" and "waiting for review" in said(run)


def test_possible_duplicate(books):
    receive(books, bill(40))
    run = receive(books, bill(40, invoice_number="SOF/26-27/0999"))
    assert run.decision == "needs_review" and "may be a duplicate" in said(run)


def test_same_amount_on_another_date_is_not_a_duplicate(books):
    receive(books, bill(40))
    assert receive(books, bill(40, invoice_number="SOF/26-27/0999", invoice_date="2026-12-10")).decision == "approve"


def test_same_number_from_another_vendor_is_not_a_duplicate(books):
    receive(books, bill(invoice_number="INV-0042"))
    assert receive(books, Invoice.from_dict(CASES[5]["should_read"])).decision == "approve"


# Rule 7: missing details.
@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "total"])
def test_missing_detail(books, field):
    run = check_invoice(bill(**{field: None}), books)
    assert run.decision == "needs_review" and "missing" in said(run)


def test_blank_invoice(books):
    run = check_invoice(Invoice(), books)
    assert run.decision == "needs_review" and len(run.stages) == 5


# Rule 8: finding the order.
def test_only_one_order_fits_still_needs_a_person(books):
    receive(books, Invoice.from_dict(CASES[5]["should_read"]))
    run = check_invoice(Invoice.from_dict({**CASES[5]["should_read"], "invoice_number": "INV-0050",
                                           "invoice_date": "2026-12-20", "po_number": None}), books)
    assert run.decision == "needs_review" and [s.po_number for s in run.suggestions] == ["PO-1061"]


@pytest.mark.parametrize("po, words", [("PO-9999", "does not exist"), ("PO-1061", "different vendor")])
def test_wrong_order_number(books, po, words):
    run = check_invoice(bill(po_number=po), books)
    assert run.decision == "needs_review" and words in said(run)


def test_closed_order(books):
    books.orders[1].is_open = False
    assert "is closed" in said(check_invoice(bill(), books))


def test_item_that_was_not_ordered(books):
    lines = [dict(description="Coffee machine", quantity=1, unit_price=200000, amount=200000)]
    assert "does not clearly match" in said(check_invoice(bill(lines=lines), books))


# Rule 9 and the vendor list.
def test_changed_bank_invoice_is_held_only_for_the_bank_account(books):
    receive(books, Invoice.from_dict(CASES[5]["should_read"]))
    run = receive(books, Invoice.from_dict(CASES[7]["should_read"]))
    assert run.decision == "needs_review" and len(run.reasons) == 1
    assert "bank account" in said(run) and "00103" in run.reasons[0].next_step  # the number on file


def test_changed_bank_account(books):
    run = check_invoice(bill(bank_account="123456"), books)
    assert run.decision == "needs_review" and "bank account" in said(run)


def test_vendor_not_approved(books):
    books.vendors[0].approved = False
    assert "not an approved vendor" in said(check_invoice(bill(), books))


def test_unknown_vendor(books):
    run = check_invoice(bill(vendor_name="Someone Else", vendor_gstin="X"), books)
    assert run.decision == "needs_review" and "not on the vendor list" in said(run)


def test_right_name_wrong_gstin(books):
    assert "GSTIN on the invoice is different" in said(check_invoice(bill(vendor_gstin="29XXXXX0000X1Z0"), books))


# Helpers.
def test_number_key():
    assert number_key("INV-0042") == number_key("INV 42") == number_key("inv42")
    assert number_key("INV-0042") != number_key("INV-0420")
    assert number_key("INV-4-2") != number_key("INV-42")


def test_name_key():
    assert name_key("Kaveri IT Supplies Pvt. Ltd.") == name_key("Kaveri IT Supplies Private Limited")


def test_rupees():
    assert [rs(D(x)) for x in ("999", "1000", "236000", "12345678.5", "-500")] == \
        ["₹999", "₹1,000", "₹2,36,000", "₹1,23,45,678.50", "-₹500"]
