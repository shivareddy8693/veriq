# Veriq

**Evidence-Grounded Financial Reconciliation & Policy Investigation**

GenAI · RAG · Applied AI · Backend

[Open the browser demo](https://shivareddy8693.github.io/veriq/) · [Watch a walkthrough](https://shivareddy8693.github.io/veriq/demo.mp4) · [Download the synthetic batch](https://shivareddy8693.github.io/veriq/sample.zip)

A finance reviewer has a $248 card charge, a matching invoice, a $218 receipt and no manager approval. Veriq flags the $30 difference, finds the relevant policy passages and keeps the evidence alongside the reviewer's decision.

![Review queue with transaction, comparison and evidence](docs/queue.png)

## Try the case

1. Open the demo. Select **TXN-1001**. Inspect the two findings, the saved model note and **POL-003** and **POL-005**.
2. Enter a note, choose **Reviewed**, and save. Export CSV for a queue or JSON for the source evidence. Refreshing clears browser edits.
3. Choose **New batch**. Unzip the sample once, then select the four files together. Leave the inner documents ZIP intact.

The public site runs the Python rules in a Pyodide worker with pypdf and cached MiniLM vectors. Uploads stay in the browser. The initial sample includes four previously generated Qwen notes. New uploads use labeled templates. The local app adds a Streamlit workspace, SQLite storage, FAISS search and optional live model calls.

## Run the full app

Use Python 3.12 and a POSIX shell.

```bash
git clone https://github.com/shivareddy8693/veriq.git
cd veriq
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./run.sh
```

Open [Streamlit](http://127.0.0.1:8501) and choose **Load sample batch → Analyze batch**. The [API explorer](http://127.0.0.1:8000/docs) runs alongside it. Use **Ctrl+C** to stop both. The default database is `veriq.db`. [Streamlit screenshot](docs/streamlit.png).

For model notes, copy `.env.example` to `.env`. Supply an OpenAI-compatible chat completions base URL ending in `/v1`, model name and API key. The server sends a structured draft and selected evidence only when you click **Generate model note**. A hosted provider may charge for requests. Keep secrets out of the browser and Git.

The tested Apple Silicon option uses a second environment and a local [Qwen2.5 1.5B Instruct 4-bit model](https://huggingface.co/mlx-community/Qwen2.5-1.5B-Instruct-4bit).

```bash
python3.12 -m venv .model-env
.model-env/bin/python -m pip install mlx-lm==0.32.2
.model-env/bin/mlx_lm.server --host 127.0.0.1 --port 8080 --model mlx-community/Qwen2.5-1.5B-Instruct-4bit
```

Set `LLM_MODEL=default_model`, `LLM_API_KEY=local` and `LLM_BASE_URL=http://127.0.0.1:8080/v1` in the app's .env and restart. The local server accepts this placeholder. Use an actual provider key only with its intended endpoint.

## Architecture

```mermaid
flowchart LR
 U[Streamlit] --> A[FastAPI]
 A --> V[Validate CSV and extract labeled PDFs]
 V --> R[Decimal rules and row provenance]
 R --> B[(SQLite)]
 R --> S[MiniLM and FAISS top 3]
 S --> C[Add mandatory policy IDs]
 C --> T[Evidence template]
 T --> M[Optional chat model]
 M --> G[Check schema, sources and quotes]
 G -->|accepted| B
 T -->|default or rejected output| B
 B --> U
 U --> E[Human review and export]
```

- The rules in [core.py](backend/core.py) compare USD cents with Decimal. A receipt is always required. Invoice, manager and finance requirements start strictly above $100, $200 and $500. A difference of one cent is tolerated. Duplicate IDs flag every affected row. Severity is a display rule.
- [Policy settings](backend/policy_rules.json) drive PDF generation and rule thresholds. Uploaded policy text must match the five configured sections. Policy IDs, page numbers and exact quotes travel with each case. The small, fixed corpus allows precomputing normalized 384-dimensional vectors for each section and exception. At query time the mean exception vector retrieves the nearest three sections by inner product. Mandatory IDs are added separately.
- The SQLite schema stores validated batch snapshots and one report per source row. This keeps analysis idempotent and preserves duplicate transactions. It duplicates some JSON and favors small batches over large analytical joins.
- Optional generation cannot edit amounts, rule codes or review status. Invalid quotes, unknown IDs, missing mandatory sources, unsupported dollar amounts or an omitted rejection cause the endpoint to return 503 and retain the existing report. Human inspection remains necessary.

## Inputs and endpoints

Use only fictional records matching [data/demo](data/demo). The CSV headers are `transaction_id,date,merchant,amount,currency` and `transaction_id,approval_role,approved,approved_at`. Dates use YYYY-MM-DD. Approvals use manager or finance, true or false and an ISO timestamp or blank. The ZIP accepts single-page labeled PDFs at `invoices/INV-TXN-1001.pdf` and `receipts/REC-TXN-1001.pdf` with matching IDs. See [generator](data/generate.py) for the exact labels. Scans and arbitrary layouts are unsupported.

| Route | Purpose |
| --- | --- |
| GET /health | Service health |
| POST /api/batches | Multipart transactions_file, approvals_file, documents_zip and policy_pdf |
| GET /api/batches · GET /api/batches/{id} | Recent batches and counts |
| POST /api/batches/{id}/analyze | Compute once and retain reviews |
| GET /api/batches/{id}/cases | Optional status filter |
| GET /api/cases/{id} | Full evidence and explanation |
| POST /api/cases/{id}/explain | Request a validated model note |
| PATCH /api/cases/{id}/review | Set status to reviewed or resolved with reviewer_note |
| GET /api/batches/{id}/report.csv or report.json | Download a report |

## Reproduce the checks

```bash
python -m pytest -q
python -m data.generate
python -m backend.search
python -m evals.evaluate
# With the model server configured
python -m evals.evaluate --llm
```

The vector builder fetches the pinned [Xenova MiniLM ONNX conversion](https://huggingface.co/Xenova/all-MiniLM-L6-v2) and checks SHA-256. A cached index is committed so normal startup requires no inference download. The evaluation writes results under [evals](evals/).

| Measurement | Observed on Apple M4 Pro |
| --- | --- |
| Exact exception set per labeled transaction | 30/30, including 20 flagged and 10 clean |
| Per-code precision and recall | 1.00 each on all nine represented codes, [counts](evals/results.json) |
| PDF field equality | 44/44 for each of ID, merchant, date and amount |
| Raw retrieval Recall@3 before forced evidence | 10/10 [queries](evals/queries.json), one target per query |
| Template references with valid source and excerpt | 103/103 |
| Warm upload + analysis, FastAPI TestClient, 20 runs | p50 48.8 ms, p95 51.1 ms |
| Local Qwen requests, five examples | 4 accepted, 1 fallback, p50 645 ms and nearest-rank p95 1,185 ms including validation |

**Failure analysis.** An [early output](evals/initial_notes.json) for TXN-1009 quoted two valid sections but the summary failed to state that both approvals had been rejected. A regression test and explicit rejection check now block that note. The [final run](evals/model_run.json) records the fallback. Four accepted notes agree with the fixture amounts and findings on inspection. This small, template-specific test cannot establish reliability for other documents or guarantee all generated prose is supported.

## Deployment and boundaries

GitHub Actions runs tests and builds the browser app before publishing Pages. To preview locally, use Node 22, run `npm ci --prefix web`, `python -m web.build`, then `python -m http.server 8090 --bind 127.0.0.1 --directory web/dist`. The workflow adds the video to the published folder.

Limits include 500 rows per CSV, 200 ZIP entries, 16 MB total expanded size, 1 MB per PDF and an 8 MB archive. Path, active-content and schema checks are defense in depth. Use trusted synthetic files only. The local API is a single-user prototype with no authentication. Never expose it as a multi-user financial service. No payment or autonomous approval is available. Future work includes isolated PDF processing, authenticated review history and a larger independently labeled corpus.

**Interview prompts** — Why add mandatory sections after vector search? Why keep duplicate source rows? What can a valid quote fail to establish?

**Attribution and licensing** — Uses FastAPI, Streamlit, pandas, PyMuPDF, pypdf, FAISS, ONNX Runtime, Pyodide, MiniLM and optional Qwen. Third-party components retain their respective terms. No separate reuse license is granted for the project code.
