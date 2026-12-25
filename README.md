# Invoice processing: from PDF to decision

A process that will take a supplier invoice (PDF), compare it with the purchase order, and decide: **approve**, **needs review** or **reject**, with clear reasons.

AI reads the invoice. Fixed rules make the decision.

**Status:** it reads invoice PDFs and decides. The web app is next.

## Try it

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest
python -m scripts.try_rules
python -m scripts.read_invoices
```

`app/rules.py` holds every check and the decision. `scripts/try_rules.py` runs the seven test invoices through it, using their correct details instead of reading the PDFs.

`scripts/read_invoices.py` reads the real PDFs with Gemini first. It needs a file named `.env` containing `GEMINI_API_KEY=your-key`. `app/reader.py` is the only file that talks to the AI.

See [PROCESS.md](PROCESS.md) for the stages, rules, edge cases and assumptions.
