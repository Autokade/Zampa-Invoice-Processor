"""Tests for the reader. The AI is replaced by a stand-in, so these are free and work offline."""
import io
import json
from decimal import Decimal as D
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

from app import reader
from app.models import Invoice
from app.reader import APIError, Reading, ReadProblem, check_pdf, read_invoice

DATA = Path(__file__).resolve().parent.parent / "data"
CASES = json.loads((DATA / "expected_results.json").read_text(encoding="utf-8"))
FIRST, BACKUP = reader.MODELS


def pdf(case):
    return (DATA / "invoices" / CASES[case]["file"]).read_bytes()


def answer(case, **changes):
    fields = {**CASES[case]["should_read"], **changes}
    fields["lines"] = [{k: None if v is None else str(v) for k, v in x.items()} for x in fields["lines"]]
    return json.dumps(fields)


class Failure(APIError):
    def __init__(self, status_code=None):
        Exception.__init__(self, "failed")
        self.status_code = status_code


@pytest.fixture
def ai(monkeypatch):
    """Set replies[model] to the text or error that model should give."""
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    replies = {}

    def fake(_, model):
        if isinstance(replies[model], Exception):
            raise replies[model]
        return replies[model]
    monkeypatch.setattr(reader, "ask_ai", fake)
    return replies


@pytest.mark.parametrize("case", range(len(CASES)))
def test_right_answers_pass_through_unchanged(ai, case):
    ai[FIRST] = answer(case)
    assert read_invoice(pdf(case)) == Reading(Invoice.from_dict(CASES[case]["should_read"]), FIRST, [])


def test_amount_worked_out_by_the_ai_is_removed(ai):
    ai[FIRST] = answer(4, before_tax="156000.00")
    reading = read_invoice(pdf(4))
    assert reading.invoice.before_tax is None and reading.removed == ["before_tax"]


def test_invented_order_number_is_removed(ai):
    ai[FIRST] = answer(4, po_number="PO-1051")
    assert read_invoice(pdf(4)).invoice.po_number is None


def test_scan_is_not_blanked(ai):
    ai[FIRST] = answer(6)
    assert read_invoice(pdf(6)).invoice.total == D("200600")


@pytest.mark.parametrize("problem", [Failure(), Failure(429), Failure(503), "not json"])
def test_backup_model_takes_over(ai, problem):
    ai.update({FIRST: problem, BACKUP: answer(0)})
    assert read_invoice(pdf(0)).model == BACKUP


@pytest.mark.parametrize("problem, words", [(Failure(), "slow or not reachable"), (Failure(429), "free AI limit"),
                                            (Failure(403), "GEMINI_API_KEY"), ("not json", "could not be used")])
def test_clear_message_when_both_fail(ai, problem, words):
    ai.update({FIRST: problem, BACKUP: problem})
    with pytest.raises(ReadProblem, match=words):
        read_invoice(pdf(0))


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ReadProblem, match="key is missing"):
        read_invoice(pdf(0))


def changed(pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_page(PdfReader(io.BytesIO(pdf(0))).pages[0])
    if password:
        writer.encrypt(password, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.mark.parametrize("make, words", [
    (lambda: b"hello", "not a PDF"), (lambda: b"", "not a PDF"), (lambda: b"%PDF-1.4 broken", "damaged"),
    (lambda: b"%PDF" + b"0" * reader.MAX_BYTES, "larger than 10 MB"),
    (lambda: changed(pages=11), "11 pages"), (lambda: changed(password="x"), "locked")])
def test_bad_files(make, words):
    with pytest.raises(ReadProblem, match=words):
        check_pdf(make())
