"""Evaluate the complete sample through the same HTTP routes used by Streamlit."""

import csv
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend import core, search
from backend.main import app


def files():
    return {
        field: (name, (Path("data/demo") / name).read_bytes())
        for field, name in zip(
            ["transactions_file", "approvals_file", "documents_zip", "policy_pdf"],
            core.FILES,
        )
    }


def run():
    with tempfile.TemporaryDirectory() as temp:
        os.environ["DATABASE"] = temp + "/benchmark.db"
        api = TestClient(app)
        times = []
        for i in range(21):
            t = time.perf_counter()
            upload = api.post("/api/batches", files=files())
            upload.raise_for_status()
            url = "/api/batches/" + upload.json()["batch_id"]
            api.post(url + "/analyze").raise_for_status()
            if i:
                times.append((time.perf_counter() - t) * 1000)
        cases = api.get(url + "/cases").json()
        truth = list(csv.DictReader(open("evals/labels.csv")))
        assert len(cases) == len(truth) == 30
        pairs = []
        for c, label in zip(cases, truth):
            assert c["transaction_id"] == label["transaction_id"] and c["transaction"][
                "source_row"
            ] == int(label["source_row"])
            pairs.append(
                (set(c["exception_codes"]), set(label["codes"].split("|")) - {""})
            )
        report = {
            "exact": sum(a == b for a, b in pairs),
            "flagged": sum(bool(a) for a, b in pairs),
            "codes": {},
        }
        for code in sorted(set.union(*(a | b for a, b in pairs))):
            tp = sum(code in a & b for a, b in pairs)
            report["codes"][code] = dict(
                tp=tp,
                precision=tp / max(1, sum(code in a for a, b in pairs)),
                recall=tp / max(1, sum(code in b for a, b in pairs)),
            )
        docs = {
            doc["document_id"]: doc for c in cases for doc in c["documents"].values()
        }
        expected = json.loads(Path("evals/documents.json").read_text())
        assert set(expected) == set(docs)
        report["documents"] = len(docs)
        report["field_matches"] = {
            key: sum(docs[k][key] == v[key] for k, v in expected.items())
            for key in next(iter(expected.values()))
        }
        queries = json.loads(Path("evals/queries.json").read_text())
        vectors = search.Encoder().encode(list(queries))
        report["retrieval_misses"] = [
            q for q, v in zip(queries, vectors) if queries[q] not in search.top3(v)
        ]
        report["queries"] = len(queries)
        refs = [
            e["source_id"] in core.sources(c)
            and e["quoted_excerpt"] in core.sources(c)[e["source_id"]]
            for c in cases
            for e in c["explanation"]["evidence"]
        ]
        report["template_citations"] = [sum(refs), len(refs)]
        report["warm_ms"] = {
            "n": len(times),
            "p50": round(statistics.median(times), 1),
            "p95": round(sorted(times)[18], 1),
        }
        if "--llm" in sys.argv:
            llm = []
            for idx in [0, 3, 5, 7, 8]:
                t = time.perf_counter()
                response = api.post("/api/cases/" + cases[idx]["case_id"] + "/explain")
                record = dict(
                    transaction_id=cases[idx]["transaction_id"],
                    status=response.status_code,
                    ms=round((time.perf_counter() - t) * 1000),
                    output=response.json().get("explanation"),
                )
                llm.append(record)
                print(record, flush=True)
            Path("evals/model_run.json").write_text(json.dumps(llm, indent=2))
        print(json.dumps(report, indent=2))
        Path("evals/results.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    run()
