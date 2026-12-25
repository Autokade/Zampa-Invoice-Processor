# Invoice processing: from PDF to decision

A web app that takes a supplier invoice (PDF), compares it with the purchase order, and decides: **approve**, **needs review** or **reject**, with clear reasons.

AI reads the invoice. Fixed rules make the decision.

**Status:** the app works, both online and on your own computer. The online version needs a password.

## Try it

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m uvicorn app.main:app
```

First make a file named `.env` containing `GEMINI_API_KEY=your-key`. Then open http://localhost:8000 and run the seven test invoices in order.

## Where things are

| File | Job |
|---|---|
| `app/reader.py` | Reads the PDF with Gemini. The only file that talks to the AI |
| `app/rules.py` | Every check, and the decision |
| `app/service.py` | Takes an invoice through all nine stages, and handles review by a person |
| `app/db.py` | Saves the history |
| `app/main.py` | The web server |
| `app/login.py` | The shared password, used online |
| `app/static/` | The screens |
| `render.yaml` | Hosting settings for Render |

## Test it

- `python -m pytest`: all the automatic tests. Free, and needs no key
- `python -m scripts.try_rules`: the seven invoices through the rules only
- `python -m scripts.read_invoices`: the seven real PDFs through Gemini and the rules

See [PROCESS.md](PROCESS.md) for the stages, rules, edge cases and assumptions.

## Put it online

`render.yaml` sets up a free Render web service. Render asks for three values, and the app refuses to start without them:

- `GEMINI_API_KEY`: the Gemini key
- `DATABASE_URL`: the connection string from a Neon Postgres database
- `APP_PASSWORD`: the password people need to open the app

On the free plan the app sleeps after 15 idle minutes and takes about a minute to wake.
