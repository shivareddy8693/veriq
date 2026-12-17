"""Portable rules and validation shared by FastAPI and the in-browser worker."""

import csv
import io
import json
import re
import zipfile
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("policy_rules.json").read_text())
POLICY = {
    "POL-001": "Documentation: A receipt is required for every transaction.",
    "POL-002": f"Invoices: An invoice is required when the transaction amount is greater than ${RULES['invoice']}.",
    "POL-003": f"Manager approval: A manager approval is required when a transaction is greater than ${RULES['manager']}.",
    "POL-004": f"Finance approval: A finance approval is also required when a transaction is greater than ${RULES['finance']}.",
    "POL-005": f"Reconciliation: The charged amount, receipt amount and required invoice amount should agree, with tolerance no greater than ${RULES['tolerance']}.",
}
FILES = ["transactions.csv", "approvals.csv", "documents.zip", "expense_policy.pdf"]
LIMITS = [256000, 256000, 8000000, 1000000]
FIELDS = [
    "transaction_id date merchant amount currency",
    "transaction_id approval_role approved approved_at",
]
REQUIRED = {
    "MISSING_RECEIPT": "POL-001",
    "MISSING_INVOICE": "POL-002",
    "AMOUNT_MISMATCH_RECEIPT": "POL-005",
    "AMOUNT_MISMATCH_INVOICE": "POL-005",
}
for role, num in [("MANAGER", 3), ("FINANCE", 4)]:
    for state in ["MISSING", "REJECTED"]:
        REQUIRED[f"{state}_{role}_APPROVAL"] = f"POL-00{num}"


class TooLarge(ValueError):
    pass


def check(condition, error):
    if not condition:
        raise ValueError(error)


def validate(field, value, where):
    msg = f"{where}: invalid {field}"
    if field == "amount":
        check(
            re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", value, re.ASCII),
            msg + " (expected nonnegative USD with at most two decimals)",
        )
        return str(Decimal(value).quantize(Decimal(".01")))
    if field == "date":
        try:
            check(date.fromisoformat(value).isoformat() == value, msg)
        except ValueError:
            raise ValueError(msg + " (expected YYYY-MM-DD)") from None
    if field == "approved_at" and value:
        try:
            check("T" in value, msg)
            datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(msg + " (expected ISO timestamp or blank)") from None
    if field == "merchant":
        check(
            0 < len(value) <= 100 and value.isprintable() and value[0] not in "=+-@",
            msg,
        )
    if field in ("document_id", "transaction_id"):
        check(re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,49}", value), msg)
    for key, choices in {
        "currency": ["USD"],
        "approved": ["true", "false"],
        "approval_role": ["manager", "finance"],
        "document_type": ["INVOICE", "RECEIPT"],
    }.items():
        if field == key:
            check(value in choices, msg)
    return value


def rows(raw, n):
    name = FILES[n]
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        headers = next(reader, [])
        check(
            sorted(headers) == sorted(FIELDS[n].split()),
            f"{name}: required columns {FIELDS[n]}",
        )
        result = []
        for i, row in enumerate(reader, 2):
            if i > 501:
                raise TooLarge(f"{name}: maximum 500 rows")
            where = f"{name} row {i}"
            check(len(row) == len(headers), where + ": wrong column count")
            result.append(
                dict(
                    source_row=i,
                    **{k: validate(k, v.strip(), where) for k, v in zip(headers, row)},
                )
            )
        check(n or result, "transactions.csv is empty")
        return result
    except (csv.Error, UnicodeError):
        raise ValueError(name + ": use valid UTF-8 CSV") from None


def pages(raw, name):
    check(
        raw.startswith(b"%PDF-")
        and not re.search(
            rb"/(?:JavaScript|JS|OpenAction|AA|Launch|EmbeddedFile|RichMedia|AcroForm)\b",
            raw,
        ),
        name + ": expected passive text PDF",
    )
    try:
        if __import__("sys").platform == "emscripten":
            from pypdf import PdfReader

            doc = PdfReader(io.BytesIO(raw))
            check(
                not doc.is_encrypted and len(doc.pages) <= 10 and not doc.attachments,
                "invalid",
            )
            result = [p.extract_text() for p in doc.pages]
        else:
            import pymupdf

            with pymupdf.open(stream=raw, filetype="pdf") as doc:
                check(
                    not doc.needs_pass
                    and len(doc) <= 10
                    and doc.xref_length() < 2000
                    and not doc.embfile_count(),
                    "invalid",
                )
                for x in range(1, doc.xref_length()):
                    check(
                        not re.search(
                            r"/(?:JavaScript|JS|OpenAction|AA|Launch|EmbeddedFile|RichMedia|AcroForm|URI)\b",
                            doc.xref_object(x),
                        ),
                        "active content",
                    )
                result = [p.get_text() for p in doc]
    except Exception:
        raise ValueError(
            f"{name}: unreadable, active, encrypted or oversized PDF"
        ) from None
    check(
        result and all(0 < len(p.strip()) <= 20000 for p in result),
        name + ": expected text, scans are unsupported",
    )
    return result


def policy(raw):
    sections = {}
    for i, p in enumerate(pages(raw, FILES[3]), 1):
        text = " ".join(p.split())
        for m in re.finditer(r"(POL-\d{3})\s*[-–—:]?\s*(.*?)(?=POL-\d{3}|$)", text):
            sid, body = m[1], m[2].strip()
            check(
                sid not in sections and POLICY.get(sid) == body,
                f"{sid}: section differs from policy_rules.json. Use the supplied synthetic policy.",
            )
            sections[sid] = dict(
                source_id=sid, title=body.split(":")[0], page=i, text=body
            )
    check(
        sections.keys() == POLICY.keys(),
        "Expected policy sections POL-001 through POL-005",
    )
    return sections


def documents(raw):
    result = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            if len(entries) > 200 or sum(x.file_size for x in entries) > 16000000:
                raise TooLarge("ZIP exceeds 200 entries or 16 MB expanded")
            for entry in entries:
                name = entry.filename
                if name in ("invoices/", "receipts/"):
                    continue
                check(
                    re.fullmatch(r"(?:invoices|receipts)/[A-Za-z0-9_-]+\.pdf", name)
                    and not entry.flag_bits & 1,
                    "Unsafe ZIP path or type. Use invoices/ or receipts/ with PDF files.",
                )
                if entry.file_size > 1000000:
                    raise TooLarge("Maximum 1 MB per document")
                texts = pages(z.read(entry), name)
                check(len(texts) == 1, name + ": expected a single page")
                doc = dict(source_filename=name, page=1, text=texts[0].strip())
                fields = [
                    "document_type",
                    "document_id",
                    "transaction_id",
                    "date",
                    "merchant",
                    "amount",
                ]
                for k in fields:
                    label = k.upper().replace("_", " ")
                    matches = re.findall(
                        "^" + label + r":[ \t]*(.+)$", doc["text"], re.M
                    )
                    check(len(matches) == 1, f"{name}: expected exactly one {label}")
                    v = matches[0].strip()
                    if k == "amount":
                        check(v.startswith("USD "), name + ": expected USD")
                        v = v[4:]
                    doc[k] = validate(k, v, name)
                kind = doc["document_type"].lower()
                tid = doc["transaction_id"]
                prefix = "INV-" if kind == "invoice" else "REC-"
                check(
                    doc["document_id"] == prefix + tid
                    and name == kind + "s/" + doc["document_id"] + ".pdf",
                    name + ": ID or type mismatch",
                )
                bundle = result.setdefault(tid, {})
                check(kind not in bundle, f"{tid}: multiple {kind} documents")
                bundle[kind] = doc
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError):
        raise ValueError("Invalid or unsupported ZIP") from None
    return result


def parse(files):
    for name, f, limit in zip(FILES, files, LIMITS, strict=True):
        if len(f) > limit:
            raise TooLarge(name + " exceeds upload limit")
    tx = rows(files[0], 0)
    approvals = {}
    for a in rows(files[1], 1):
        roles = approvals.setdefault(a["transaction_id"], {})
        check(
            a["approval_role"] not in roles,
            "Provide one decision per transaction and role",
        )
        roles[a["approval_role"]] = a
    docs = documents(files[2])
    ids = Counter(t["transaction_id"] for t in tx)
    check(
        (docs.keys() | approvals.keys()) <= ids.keys(),
        "Found an approval or document without a transaction",
    )
    return dict(
        transactions=tx,
        documents=docs,
        approvals=approvals,
        sections=policy(files[3]),
        warnings=[
            f"{k} occurs {v} times. Check supporting documents manually."
            for k, v in ids.items()
            if v > 1
        ],
    )


def reconcile(tx, docs, approvals, duplicate):
    codes = []
    differences = {}
    amount = Decimal(tx["amount"])
    for kind in ["receipt", "invoice"]:
        if kind not in docs:
            if kind == "receipt" or amount > Decimal(RULES["invoice"]):
                codes.append("MISSING_" + kind.upper())
        else:
            diff = abs(amount - Decimal(docs[kind]["amount"]))
            if diff > Decimal(RULES["tolerance"]):
                codes.append("AMOUNT_MISMATCH_" + kind.upper())
                differences[kind] = str(diff)
    for role in ["manager", "finance"]:
        if (
            amount > Decimal(RULES[role])
            and approvals.get(role, {}).get("approved") != "true"
        ):
            codes.append(
                ("REJECTED_" if role in approvals else "MISSING_")
                + role.upper()
                + "_APPROVAL"
            )
    if duplicate:
        codes.append("DUPLICATE_TRANSACTION_ID")
    severity = (
        "clean"
        if not codes
        else (
            "medium" if set(codes) <= {"MISSING_RECEIPT", "MISSING_INVOICE"} else "high"
        )
    )
    return dict(
        transaction_id=tx["transaction_id"],
        transaction=tx,
        documents=docs,
        approvals=approvals,
        exception_codes=codes,
        differences_usd=differences,
        severity=severity,
        status="open" if codes else "clean",
        reviewer_note="",
        reviewed_at=None,
    )


def analyze(data, search):
    counts = Counter(tx["transaction_id"] for tx in data["transactions"])
    result = []
    for tx in data["transactions"]:
        tid = tx["transaction_id"]
        c = reconcile(
            tx,
            data["documents"].get(tid, {}),
            data["approvals"].get(tid, {}),
            counts[tid] > 1,
        )
        codes = c["exception_codes"]
        required = sorted({REQUIRED[k] for k in codes if k in REQUIRED})
        c["required_ids"] = required
        c["policy"] = [
            data["sections"][sid] for sid in dict.fromkeys(required + search(codes))
        ]
        c["explanation"] = template(c)
        result.append(c)
    return result


def sources(c):
    t = c["transaction"]
    return {
        f"ROW-{t['source_row']}": json.dumps(t),
        **{d["document_id"]: d["text"] for d in c["documents"].values()},
        **{s["source_id"]: s["text"] for s in c["policy"]},
    }


def template(c):
    codes = c["exception_codes"]
    tx = c["transaction"]
    details = [f"Row {tx['source_row']} records ${tx['amount']}."]
    checks = []
    for code in codes:
        if code.startswith("AMOUNT_"):
            k = code.split("_")[-1].lower()
            details.append(
                f"The {k} shows ${c['documents'][k]['amount']}, a ${c['differences_usd'][k]} difference."
            )
            checks.append("Verify the " + k + " total against the card charge.")
        elif code.startswith("DUPLICATE"):
            details.append("Multiple rows use this transaction ID.")
            checks.append("Check each source row before relying on shared documents.")
        else:
            item = code.split("_", 1)[1].replace("_", " ").lower()
            details.append(
                f"The {item} is {'missing' if code.startswith('MISSING') else 'marked as rejected'}."
            )
            checks.append("Request or verify the " + item + ".")
    if not codes:
        details.append("All configured checks passed.")
    evidence = [
        dict(source_id=k, quoted_excerpt=v)
        for k, v in sources(c).items()
        if not k.startswith("POL-") or k in c["required_ids"]
    ]
    return dict(
        headline="Review requested" if codes else "Checks passed",
        summary=" ".join(details),
        evidence=evidence,
        recommended_human_checks=checks,
        explanation_mode="rule_template_fallback",
    )


def report_csv(cases):
    out = io.StringIO()
    columns = "transaction_id source_row merchant amount exception_codes severity status reviewer_note reviewed_at".split()
    writer = csv.DictWriter(out, fieldnames=columns)
    writer.writeheader()
    for c in cases:
        row = {
            **c["transaction"],
            **c,
            "exception_codes": " | ".join(c["exception_codes"]),
        }

        def safe(v):
            return (
                "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                else v
            )

        writer.writerow({k: safe(row[k]) for k in columns})
    return out.getvalue()
