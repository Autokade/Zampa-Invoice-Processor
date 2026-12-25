# Invoice processing: from PDF to decision

A process that will take a supplier invoice (PDF), compare it with the purchase order, and decide: **approve**, **needs review** or **reject**, with clear reasons.

AI reads the invoice. Fixed rules make the decision.

**Status:** the rules and test data are ready. Reading PDFs and the web app are next.

## Try the rules

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest
python -m scripts.try_rules
```

`app/rules.py` holds every check and the decision. `scripts/try_rules.py` runs the seven test invoices through it, using their correct details instead of reading the PDFs.

See [PROCESS.md](PROCESS.md) for the stages, rules, edge cases and assumptions.
