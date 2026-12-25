"""The history of runs, in one table. SQLite on your computer, Postgres online (set DATABASE_URL)."""
import json
import os
from datetime import datetime, timezone

import sqlalchemy as sa
from dotenv import load_dotenv

load_dotenv()

meta = sa.MetaData()
runs = sa.Table(
    "runs", meta,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("created_at", sa.String(40), nullable=False, index=True),
    sa.Column("file_name", sa.String(200), nullable=False),
    sa.Column("status", sa.String(20), nullable=False),   # running, done or failed
    sa.Column("decision", sa.String(20)),                 # the final one, after any review by a person
    sa.Column("data", sa.Text, nullable=False),           # stages, invoice details and so on, as JSON
    sa.Column("pdf", sa.LargeBinary, nullable=False),
)
WITHOUT_PDF = [c for c in runs.c if c.name != "pdf"]
engine: sa.Engine


def connect(url: str | None = None):
    global engine
    url = url or os.getenv("DATABASE_URL") or "sqlite:///local.db"
    for start in ("postgres://", "postgresql://"):     # tell SQLAlchemy which Postgres driver to use
        if url.startswith(start):
            url = "postgresql+psycopg://" + url[len(start):]
    # pool_pre_ping: Neon sleeps when idle and drops connections, so test each one before using it.
    engine = sa.create_engine(url, pool_pre_ping=True)
    meta.create_all(engine)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row(row) -> dict:
    d = dict(row._mapping)
    return {**d, "data": json.loads(d["data"])}


def add(run_id: str, file_name: str, data: dict, pdf: bytes):
    with engine.begin() as c:
        c.execute(runs.insert().values(id=run_id, created_at=now(), file_name=file_name[:200], status="running",
                                       data=json.dumps(data), pdf=pdf))


def update(run_id: str, data: dict, status: str = "done", decision: str | None = None):
    with engine.begin() as c:
        c.execute(runs.update().where(runs.c.id == run_id).values(
            data=json.dumps(data), status=status, decision=decision))


def get(run_id: str) -> dict | None:
    with engine.connect() as c:
        row = c.execute(sa.select(*WITHOUT_PDF).where(runs.c.id == run_id)).first()
    return _row(row) if row else None


def get_pdf(run_id: str) -> bytes | None:
    with engine.connect() as c:
        return c.execute(sa.select(runs.c.pdf).where(runs.c.id == run_id)).scalar()


def all_runs() -> list[dict]:
    """Oldest first."""
    with engine.connect() as c:
        return [_row(r) for r in c.execute(sa.select(*WITHOUT_PDF).order_by(runs.c.created_at))]


def clear():
    with engine.begin() as c:
        c.execute(runs.delete())
