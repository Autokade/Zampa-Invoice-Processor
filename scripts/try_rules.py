"""Run the eight test invoices through the rules and print what happens.

This skips reading the PDFs: it uses the correct answers from expected_results.json.

Run from the project folder:  python -m scripts.try_rules
"""
import json
import sys
from pathlib import Path

from app.models import Invoice, load_books
from app.rules import check_invoice

DATA = Path(__file__).resolve().parent.parent / "data"
MARK = {"pass": "ok    ", "review": "REVIEW", "reject": "REJECT"}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    books = load_books(DATA)
    right = 0
    cases = json.loads((DATA / "expected_results.json").read_text(encoding="utf-8"))
    for case in cases:
        run = check_invoice(Invoice.from_dict(case["should_read"]), books)
        books.past.append(run.to_past_invoice())
        right += run.decision == case["expected_decision"]
        print(f"\n=== {case['file']}: {case['case']}")
        for stage in run.stages:
            print(f"  {stage.name}" + (" (skipped)" if stage.skipped else ""))
            for f in stage.findings:
                print(f"    {MARK[f.status]} {f.message}" + (f"\n           Next: {f.next_step}" if f.next_step else ""))
        print(f"  DECISION: {run.decision} (expected {case['expected_decision']})")
    print(f"\n{right} of {len(cases)} decisions are right.")


if __name__ == "__main__":
    main()
