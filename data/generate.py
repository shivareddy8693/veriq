"""Run with python -m data.generate from the repository root."""

import csv
import json
import zipfile
from pathlib import Path

import pymupdf

from backend.core import FIELDS, POLICY

# Explicit ground truth, independent of reconcile(). '-' means absent, 'ok' matches.
samples = """1001 248 218 ok - - R M
1002 95 ok - - -
1003 100 ok - - -
1004 100.01 ok - - - I
1005 200 ok ok - -
1006 200.01 ok ok - - M
1007 500 ok ok y -
1008 500.01 ok ok y - F
1009 501 ok ok n n J K
1010 201 ok ok n - J
1011 0 ok - - -
1012 40 - - - - D
1013 300 - - - - D I M
1014 820 ok ok y y
1015 700 ok ok - - M F
1016 120 120.01 119.99 - -
1017 190 190.02 ok - - R
1018 127 ok 124 - - V
1019 50 ok 52 - - V
1020 999 - ok y n D K
1021 45 ok - - - X
1021 45 ok - - - X
1023 90 ok ok - -
1024 155 ok ok - -
1025 6.75 6.71 - - - R
1026 255 190 160 y - R V
1027 250 ok - y - I
1028 480 ok ok y -
1029 505 507 - n - R I J F
1030 900 - 888 y y D V"""
labels = dict(
    R="AMOUNT_MISMATCH_RECEIPT",
    V="AMOUNT_MISMATCH_INVOICE",
    M="MISSING_MANAGER_APPROVAL",
    F="MISSING_FINANCE_APPROVAL",
    J="REJECTED_MANAGER_APPROVAL",
    K="REJECTED_FINANCE_APPROVAL",
    X="DUPLICATE_TRANSACTION_ID",
    I="MISSING_INVOICE",
    D="MISSING_RECEIPT",
)


def pdf(lines):
    with pymupdf.open() as p:
        page = p.new_page()
        assert (
            page.insert_textbox(
                (55, 65, 530, 770), "\n".join(lines), fontsize=12, lineheight=1.6
            )
            > 0
        )
        return p.tobytes(no_new_id=True, deflate=True)


def generate():
    root = Path("data/demo")
    root.mkdir(exist_ok=True)
    (root / "expense_policy.pdf").write_bytes(
        pdf(
            ["Synthetic expense policy", ""]
            + [f"{k} - {v}\n" for k, v in POLICY.items()]
        )
    )
    transactions = []
    approvals = []
    expected = []
    docs = {}
    with zipfile.ZipFile(root / "documents.zip", "w") as z:
        for i, line in enumerate(samples.splitlines(), 2):
            num, amount, rec, inv, m, f, *flags = line.split()
            tid = "TXN-" + num
            merchant = [
                "Sample Office Supply",
                "Example Catering",
                "Northstar Travel",
                "Birch Stationery",
                "Brightline Print",
                "Mesa Hardware",
            ][(int(num) - 1001) % 6]
            day = "2026-12-%02d" % ((int(num) - 1001) % 7 + 10)
            from decimal import Decimal

            amount = f"{Decimal(amount):.2f}"
            transactions.append([tid, day, merchant, amount, "USD"])
            expected.append([i, tid, "|".join(labels[k] for k in flags)])
            for role, v in [("manager", m), ("finance", f)]:
                if v != "-":
                    approvals.append(
                        [tid, role, "true" if v == "y" else "false", day + "T15:45:00Z"]
                    )
            for kind, v in [("RECEIPT", rec), ("INVOICE", inv)]:
                did = kind[:3] + "-" + tid
                if v == "-" or did in docs:
                    continue
                value = amount if v == "ok" else f"{Decimal(v):.2f}"
                docs[did] = dict(
                    transaction_id=tid, merchant=merchant, date=day, amount=value
                )
                name = kind.lower() + "s/" + did + ".pdf"
                z.writestr(
                    zipfile.ZipInfo(name),
                    pdf(
                        [
                            "DOCUMENT TYPE: " + kind,
                            "DOCUMENT ID: " + did,
                            "TRANSACTION ID: " + tid,
                            "DATE: " + day,
                            "MERCHANT: " + merchant,
                            "AMOUNT: USD " + value,
                        ]
                    ),
                )
    for name, header, rows in [
        (root / "transactions.csv", FIELDS[0], transactions),
        (root / "approvals.csv", FIELDS[1], approvals),
        ("evals/labels.csv", "source_row transaction_id codes", expected),
    ]:
        with open(name, "w", newline="") as out:
            csv.writer(out, lineterminator="\n").writerows([header.split(), *rows])
    Path("evals/documents.json").write_text(json.dumps(docs, indent=2))


if __name__ == "__main__":
    generate()
