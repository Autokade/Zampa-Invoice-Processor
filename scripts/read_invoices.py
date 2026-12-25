"""Read the test PDFs with the AI, compare with the right answers, then run the rules.

Uses one AI request per invoice. Run from the project folder:
    python -m scripts.read_invoices            all eight
    python -m scripts.read_invoices 07         only files starting with 07
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.models import Invoice, load_books
from app.reader import MODELS, ReadProblem, read_invoice
from app.rules import check_invoice

DATA = Path(__file__).resolve().parent.parent / "data"


def read(case):
    start, model = time.perf_counter(), "no model"
    try:
        reading = read_invoice((DATA / "invoices" / case["file"]).read_bytes())
        result, model = reading.invoice, reading.model
    except ReadProblem as problem:
        cause = problem.__cause__
        result = f"{problem} [{type(cause).__name__}: {str(cause)[:300]}]" if cause else str(problem)
    return result, f"{time.perf_counter() - start:.1f}s, {model}"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cases = json.loads((DATA / "expected_results.json").read_text(encoding="utf-8"))
    chosen = [c for c in cases if not sys.argv[1:] or c["file"].startswith(tuple(sys.argv[1:]))]
    print(f"Reading {len(chosen)} invoices with {MODELS[0]}")
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(read, chosen))

    books = load_books(DATA)
    fields_right = decisions_right = 0
    for case, (got, info) in zip(chosen, results):
        print(f"\n{case['file']}  ({info})")
        if isinstance(got, str):
            print("  NOT READ:", got)
            continue
        want = Invoice.from_dict(case["should_read"])
        wrong = [f"{k}: read {getattr(got, k)!r}, should be {v!r}" for k, v in vars(want).items() if getattr(got, k) != v]
        run = check_invoice(got, books)
        books.past.append(run.to_past_invoice())
        good = run.decision == case["expected_decision"]
        fields_right += not wrong
        decisions_right += good
        print("  read:     " + ("all fields right" if not wrong else "\n            ".join(wrong)))
        print(f"  decision: {run.decision}" + ("" if good else f"  WRONG, expected {case['expected_decision']}"))
    print(f"\nRead perfectly: {fields_right} of {len(chosen)}. Right decision: {decisions_right} of {len(chosen)}.")


if __name__ == "__main__":
    main()
