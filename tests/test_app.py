import csv
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend import core, explain
from backend.main import app
from evals.evaluate import files


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE", str(tmp_path / "test.db"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    return TestClient(app)


def batch(api):
    data = api.post("/api/batches", files=files()).json()
    url = "/api/batches/" + data["batch_id"]
    api.post(url + "/analyze").raise_for_status()
    return url


def test_review(api):
    url = batch(api)
    result = api.get(url + "/cases").json()
    assert len(result) == 30
    case = result[0]
    assert case["required_ids"] == ["POL-003", "POL-005"]
    assert case["differences_usd"] == {"receipt": "30.00"}
    key = "/api/cases/" + case["case_id"]
    assert api.post(key + "/explain").status_code == 503
    assert api.patch(
        key + "/review", json=dict(status="reviewed", reviewer_note="=SUM(A1)")
    ).is_success
    api.post(url + "/analyze")
    assert api.get(url + "/report.json").json()[0]["status"] == "reviewed"
    assert "'=SUM" in api.get(url + "/report.csv").text
    assert api.get("/api/cases/no").status_code == 404
    assert len(api.get(url + "/cases?status=reviewed").json()) == 1


def test_labels(api):
    cases = api.get(batch(api) + "/cases").json()
    for c, label in zip(cases, csv.DictReader(open("evals/labels.csv")), strict=True):
        assert set(c["exception_codes"]) == set(label["codes"].split("|")) - {""}


@pytest.mark.parametrize(
    "key,bad,status",
    [
        ("policy_pdf", b"", 400),
        ("transactions_file", b"x" * 256001, 413),
        ("documents_zip", b"gibberish", 400),
        ("policy_pdf", b"%PDF-/JS ", 400),
        ("transactions_file", None, 422),
        ("approvals_file", b"a,b", 400),
    ],
)
def test_invalid(api, key, bad, status):
    f = files()
    name, _ = f.pop(key)
    if bad is not None:
        f[key] = (name, bad)
    assert api.post("/api/batches", files=f).status_code == status


@pytest.mark.parametrize(
    "key,value",
    [
        ("amount", "NaN"),
        ("amount", "-1"),
        ("amount", "1.111"),
        ("date", "2025-02-29"),
        ("approved", "maybe"),
        ("merchant", "=cmd"),
    ],
)
def test_invalid_value(key, value):
    with pytest.raises(ValueError, match="row 2"):
        core.validate(key, value, "row 2")


def test_archives():
    f = files()["documents_zip"][1]
    with pytest.raises(ValueError, match="Unsafe"):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("../bad.pdf", b"hi")
        core.documents(b.getvalue())
    with pytest.raises(ValueError, match="multiple"):
        b = io.BytesIO(f)
        with zipfile.ZipFile(b, "a") as z:
            name = z.namelist()[0]
            with pytest.warns(UserWarning):
                z.writestr(name, z.read(name))
        core.documents(b.getvalue())


def test_citations(api):
    case = api.get(batch(api) + "/cases").json()[0]
    obj = case["explanation"]
    obj.pop("explanation_mode")
    assert explain.validate(obj, case)["explanation_mode"] == "llm_grounded"
    obj["evidence"][0]["source_id"] = "POL-999"
    with pytest.raises(ValueError):
        explain.validate(obj, case)
    obj["evidence"] = obj["evidence"][-2:]
    obj["evidence"][0]["quoted_excerpt"] = "invented text"
    with pytest.raises(ValueError):
        explain.validate(obj, case)


def test_ambiguous_rejection_and_invented_amount(api):
    import json
    from pathlib import Path

    results = api.get(batch(api) + "/cases").json()
    original = json.loads(Path("evals/initial_notes.json").read_text())
    bad = original[-1]["output"]
    bad.pop("explanation_mode")
    with pytest.raises(ValueError, match="recorded rejection"):
        explain.validate(bad, results[8])
    bad = original[0]["output"]
    bad.pop("explanation_mode")
    bad["summary"] += " The price was $24."
    with pytest.raises(ValueError, match="amount"):
        explain.validate(bad, results[0])
