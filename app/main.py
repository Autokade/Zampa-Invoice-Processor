"""The web server. Start it from the project folder:  python -m uvicorn app.main:app --reload"""
import json
import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db, reader, service
from app.login import add_login
from app.paths import STATIC

CASES = json.loads((service.DATA / "expected_results.json").read_text(encoding="utf-8"))


@asynccontextmanager
async def lifespan(_):
    if os.getenv("RENDER"):      # online: refuse to start half set up
        missing = [n for n in ("APP_PASSWORD", "DATABASE_URL", "GEMINI_API_KEY") if not os.getenv(n)]
        if missing:
            raise RuntimeError(f"Set these in Render first: {', '.join(missing)}")
    db.connect()
    service.close_interrupted_runs()
    yield


app = FastAPI(title="Invoice desk", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
add_login(app)


@app.exception_handler(service.NotAllowed)
def not_allowed(_: Request, problem: service.NotAllowed):
    return JSONResponse({"detail": str(problem)}, status_code=409)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/samples")
def samples():
    return [dict(file=c["file"], case=c["case"]) for c in CASES]


@app.post("/api/runs", status_code=201)
def upload(file: UploadFile = File()):
    pdf = file.file.read(reader.MAX_BYTES + 1)
    if len(pdf) > reader.MAX_BYTES:
        raise HTTPException(413, "The file is larger than 10 MB. Please upload a smaller PDF.")
    return {"id": service.start(pdf, file.filename or "invoice.pdf")}


@app.post("/api/samples/{name}/run", status_code=201)
def run_sample(name: str):
    if name not in {c["file"] for c in CASES}:
        raise HTTPException(404, "There is no test invoice with that name.")
    return {"id": service.start((service.DATA / "invoices" / name).read_bytes(), name)}


@app.get("/api/runs")
def list_runs():
    return [service.summary(r) for r in reversed(db.all_runs())]


@app.get("/api/runs/{run_id}")
def one_run(run_id: str):
    run = service.detail(run_id)
    if run is None:
        raise HTTPException(404, "This run does not exist. The history may have been cleared.")
    return run


def pdf_or_404(run_id: str) -> bytes:
    pdf = db.get_pdf(run_id)
    if pdf is None:
        raise HTTPException(404, "This run does not exist.")
    return pdf


@app.get("/api/runs/{run_id}/pdf")
def run_pdf(run_id: str):
    return Response(pdf_or_404(run_id), media_type="application/pdf",
                    headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})


@app.post("/api/runs/{run_id}/retry", status_code=201)
def retry(run_id: str):
    pdf, run = pdf_or_404(run_id), db.get(run_id)
    if run["status"] != "failed":
        raise service.NotAllowed("Only a run that failed can be run again.")
    return {"id": service.start(pdf, run["file_name"])}


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    po_number: str | None = None
    note: str = ""
    confirm: bool = False


@app.post("/api/runs/{run_id}/review")
def review(run_id: str, body: Review):
    return service.review(run_id, body.decision, body.po_number, body.note, body.confirm)


@app.get("/api/orders")
def orders():
    return service.orders()


@app.post("/api/reset")
def reset():
    service.reset()
    return {"done": True}


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
