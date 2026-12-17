import os
from pathlib import Path

import httpx
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
st.set_page_config(page_title="Veriq", page_icon="🧾", layout="wide")
st.markdown(
    """<style>.block-container{max-width:1250px;padding-top:3.5rem} h1,h2,h3{letter-spacing:-.035em}
[data-testid=stMetric]{background:#f0f6f3;border-radius:12px;padding:14px 22px}
[data-testid=stSidebar]{background:#eff4f2} </style>""",
    unsafe_allow_html=True,
)


def api(path, method="GET", **kwargs):
    try:
        r = httpx.request(
            method,
            os.getenv("API", "http://127.0.0.1:8000") + "/api/" + path,
            timeout=75,
            **kwargs,
        )
        if not r.is_success:
            st.error(r.json()["detail"])
            st.stop()
        return r.content if "report." in path else r.json()
    except httpx.HTTPError:
        st.error("Cannot reach the API. Check the server and retry.")
        st.stop()


names = ["transactions.csv", "approvals.csv", "documents.zip", "expense_policy.pdf"]
fields = ["transactions_file", "approvals_file", "documents_zip", "policy_pdf"]


def start(data):
    batch = api("batches", "POST", files=dict(zip(fields, data)))
    st.session_state.current = batch["batch_id"]
    st.rerun()


with st.sidebar:
    st.title("Veriq")
    st.caption("Evidence-Grounded Financial Reconciliation & Policy Investigation")
    st.caption("Synthetic data only")
    if st.button("New batch", width="stretch", type="primary"):
        st.session_state.current = None
    if st.button("Load sample batch", width="stretch"):
        start(
            [
                (
                    name,
                    (
                        Path(__file__).resolve().parents[1] / "data/demo" / name
                    ).read_bytes(),
                )
                for name in names
            ]
        )
    st.divider()
    st.subheader("Recent batches")
    for b in api("batches")[:10]:
        if st.button(
            f"{b['batch_id'][:8]} · {b['total_records']} records",
            key=b["batch_id"],
            width="stretch",
        ):
            st.session_state.current = b["batch_id"]
    st.caption("Review support only. No payments or approvals are issued.")
key = st.session_state.get("current")
if not key:
    st.title("Reconcile a batch")
    st.write(
        "Use synthetic records only. Load the sample from the sidebar or upload these four files."
    )
    with st.form("upload"):
        files = [st.file_uploader(n, type=n.split(".")[-1], key=n) for n in names]
        if st.form_submit_button("Validate files", type="primary"):
            if all(files):
                start([(f.name, f.getvalue()) for f in files])
            else:
                st.warning("All four files are required.")
    st.stop()

url = "batches/" + key
b = api(url)
st.caption("BATCH  /  " + key[:8].upper())
if b["state"] == "validated":
    st.title("Files validated")
    st.write(
        f"{b['total_records']} transactions · 4 source files · synthetic USD policy"
    )
    for warning in b["validation_warnings"]:
        st.warning(warning)
    if st.button("Analyze batch", type="primary"):
        api(url + "/analyze", "POST")
        st.rerun()
    st.stop()

st.title("Reconciliation overview")
cases = api(url + "/cases")
for col, label, num in zip(
    st.columns(4),
    ["Transactions", "Flagged", "Clean", "Open"],
    [
        len(cases),
        b["flagged_records"],
        b["clean_records"],
        sum(c["status"] == "open" for c in cases),
    ],
):
    col.metric(label, num)
a, btab = st.tabs(["Investigation", "Reports"])
with btab:
    st.write(
        "CSV contains the review queue. JSON includes documents, explanations and policy evidence."
    )
    for ext in ["csv", "json"]:
        st.download_button(
            "Download " + ext.upper(), api(url + "/report." + ext), "report." + ext
        )
with a:
    with st.expander("Exception counts"):
        st.dataframe(
            pd.Series([code for c in cases for code in c["exception_codes"]])
            .value_counts()
            .rename("Cases")
        )
    left, right = st.columns([0.9, 1.2], gap="large")
    with left:
        status = st.selectbox(
            "Status", ["All", "open", "reviewed", "resolved", "clean"]
        )
        filtered = [c for c in cases if status in ["All", c["status"]]]
        if not filtered:
            st.info("No cases match this filter.")
            st.stop()
        # Streamlit retains widget values. Keep the ID and resolve the latest report on every rerun.
        by_id = {item["case_id"]: item for item in filtered}
        selected = st.selectbox(
            "Investigate a row",
            list(by_id),
            format_func=lambda key: (
                f"{by_id[key]['transaction_id']} · Row {by_id[key]['transaction']['source_row']} · {by_id[key]['transaction']['merchant']}"
            ),
            key="choose" + key + status,
        )
        st.dataframe(
            pd.DataFrame(
                [
                    dict(
                        ID=c["transaction_id"],
                        USD=c["transaction"]["amount"],
                        Severity=c["severity"],
                        Status=c["status"],
                    )
                    for c in filtered
                ]
            ),
            hide_index=True,
        )
    with right:
        c = by_id[selected]
        path = "cases/" + c["case_id"]
        st.subheader(c["transaction_id"] + " · " + c["transaction"]["merchant"])
        st.caption(c["transaction"]["date"] + "   /   " + c["status"].upper())
        st.table(
            [
                {
                    "Source": k.title(),
                    "Amount": "$" + d["amount"],
                    "Difference": c["differences_usd"].get(k, "–"),
                }
                for k, d in {"charge": c["transaction"], **c["documents"]}.items()
            ]
        )
        for code in c["exception_codes"]:
            st.code(code, language=None)
        ex = c["explanation"]
        st.caption(
            "Validated model citations · verify all statements"
            if ex["explanation_mode"] == "llm_grounded"
            else "Rule template"
        )
        if ex["explanation_mode"] == "llm_grounded":
            st.text(ex["headline"])
        st.text(ex["summary"])
        for item in ex["recommended_human_checks"]:
            st.text("• " + item)
        if c["severity"] != "clean":
            if st.button(
                "Generate model note",
                help="Sends synthetic evidence to the configured model. Requires server configuration.",
            ):
                api(path + "/explain", "POST")
                st.rerun()
        for p in c["policy"]:
            with st.expander(
                f"{p['source_id']} · {p['title']} · p. {p['page']}"
                + (" (context)" if p["source_id"] not in c["required_ids"] else "")
            ):
                st.text(p["text"])
        with st.expander("Source documents and citations"):
            st.json(
                dict(
                    documents=c["documents"],
                    approvals=c["approvals"],
                    citations=ex["evidence"],
                )
            )
        if c["severity"] != "clean":
            with st.form(c["case_id"]):
                choice = st.radio(
                    "Set review status",
                    ["reviewed", "resolved"],
                    index=int(c["status"] == "resolved"),
                    horizontal=True,
                )
                note = st.text_area("Reviewer note", c["reviewer_note"], max_chars=1000)
                if st.form_submit_button("Save review", type="primary"):
                    api(
                        path + "/review",
                        "PATCH",
                        json=dict(status=choice, reviewer_note=note),
                    )
                    st.rerun()
