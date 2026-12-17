import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import core, explain
from .search import search

load_dotenv()
app = FastAPI(
    title="Veriq",
    description="Evidence-Grounded Financial Reconciliation & Policy Investigation",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8501", "http://127.0.0.1:8501"],
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type"],
)


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def storage():
    with closing(sqlite3.connect(os.getenv("DATABASE", "veriq.db"), timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS batches(batch_id TEXT PRIMARY KEY, created_at TEXT, state TEXT, policy_hash TEXT, packet TEXT, total_records INTEGER, flagged_records INTEGER);
    CREATE TABLE IF NOT EXISTS cases(case_id TEXT PRIMARY KEY, batch_id TEXT REFERENCES batches, source_row INTEGER, status TEXT, report TEXT, UNIQUE(batch_id,source_row));
    """)
        with db:
            yield db


def find(db, key, table="batches"):
    column = "batch_id" if table == "batches" else "case_id"
    row = db.execute(f"SELECT * FROM {table} WHERE {column}=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown ID")
    return dict(row)


def summary(row):
    data = json.loads(row.pop("packet"))
    row["validation_warnings"] = data["warnings"]
    row["clean_records"] = (
        row["total_records"] - row["flagged_records"]
        if row["state"] == "analyzed"
        else None
    )
    return row


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/batches")
def upload(
    transactions_file: UploadFile,
    approvals_file: UploadFile,
    documents_zip: UploadFile,
    policy_pdf: UploadFile,
):
    files = []
    for field, name, limit in zip(
        [transactions_file, approvals_file, documents_zip, policy_pdf],
        core.FILES,
        core.LIMITS,
    ):
        if field.filename != name:
            raise HTTPException(400, "Expected " + name)
        files.append(field.file.read(limit + 1))
    try:
        data = core.parse(files)
    except core.TooLarge as exc:
        raise HTTPException(413, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    key = str(uuid4())
    with storage() as db:
        db.execute(
            "INSERT INTO batches VALUES(?,?,?,?,?,?,?)",
            (
                key,
                now(),
                "validated",
                hashlib.sha256(files[-1]).hexdigest(),
                json.dumps(data),
                len(data["transactions"]),
                0,
            ),
        )
        return summary(find(db, key)) | dict(received_files=core.FILES)


@app.get("/api/batches")
def history():
    with storage() as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT batch_id,created_at,state,total_records FROM batches ORDER BY created_at DESC LIMIT 100"
            )
        ]


@app.get("/api/batches/{batch_id}")
def batch(batch_id: str):
    with storage() as db:
        return summary(find(db, batch_id))


@app.post("/api/batches/{batch_id}/analyze")
def analyze(batch_id: str):
    with storage() as db:
        db.execute("BEGIN IMMEDIATE")
        row = find(db, batch_id)
        if row["state"] == "validated":
            results = core.analyze(json.loads(row["packet"]), search)
            for r in results:
                r.update(case_id=str(uuid4()), batch_id=batch_id)
                db.execute(
                    "INSERT INTO cases VALUES(?,?,?,?,?)",
                    (
                        r["case_id"],
                        batch_id,
                        r["transaction"]["source_row"],
                        r["status"],
                        json.dumps(r),
                    ),
                )
            db.execute(
                "UPDATE batches SET state='analyzed',flagged_records=? WHERE batch_id=?",
                (sum(r["status"] == "open" for r in results), batch_id),
            )
        return summary(find(db, batch_id))


@app.get("/api/batches/{batch_id}/cases")
def cases(batch_id: str, status: str | None = None):
    with storage() as db:
        find(db, batch_id)
        return [
            json.loads(r["report"])
            for r in db.execute(
                "SELECT report FROM cases WHERE batch_id=? AND (? IS NULL OR status=?) ORDER BY source_row",
                (batch_id, status, status),
            )
        ]


@app.get("/api/cases/{case_id}")
def detail(case_id: str):
    with storage() as db:
        return json.loads(find(db, case_id, "cases")["report"])


def update(case_id, **fields):
    with storage() as db:
        db.execute("BEGIN IMMEDIATE")
        c = json.loads(find(db, case_id, "cases")["report"])
        if c["severity"] == "clean" and "status" in fields:
            raise HTTPException(409, "Clean cases have no exception to resolve.")
        c.update(**fields)
        db.execute(
            "UPDATE cases SET status=?,report=? WHERE case_id=?",
            (c["status"], json.dumps(c), case_id),
        )
        return c


class Review(BaseModel):
    status: Literal["reviewed", "resolved"]
    reviewer_note: str = Field(max_length=1000)


@app.patch("/api/cases/{case_id}/review")
def review(case_id: str, body: Review):
    return update(case_id, **body.model_dump(), reviewed_at=now())


@app.post("/api/cases/{case_id}/explain")
def explain_case(case_id: str):
    result = explain.generate(detail(case_id))
    if result["explanation_mode"] != "llm_grounded":
        raise HTTPException(
            503,
            "Model unavailable or output failed validation. Existing report retained.",
        )
    return update(case_id, explanation=result)


@app.get("/api/batches/{batch_id}/report.{fmt}")
def download(batch_id: str, fmt: Literal["csv", "json"]):
    values = cases(batch_id)
    content = core.report_csv(values) if fmt == "csv" else json.dumps(values, indent=2)
    return Response(
        content,
        media_type="text/csv" if fmt == "csv" else "application/json",
        headers={
            "Content-Disposition": f'attachment; filename="veriq-{batch_id}.{fmt}"'
        },
    )
