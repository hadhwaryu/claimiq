"""Local Streamlit interface for a single synthetic insurance workspace."""

import asyncio
import json
import os
import sqlite3
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from temporalio.service import RPCError

from claimiq.domain import Store
from claimiq.durable import DEMO_REVIEWER, DEMO_VIEWER, start, status, submit_review
from claimiq.tools import linked_policy

load_dotenv()
st.set_page_config(page_title="ClaimIQ", layout="wide")
st.title("ClaimIQ")
st.caption("Enterprise AI & Durable Claims Intelligence · Synthetic engineering demonstration")
mode = os.getenv("CLAIMIQ_MODE", "offline")
st.badge("Offline fixtures" if mode == "offline" else "Live OpenAI", color="blue")
if mode not in {"offline", "live"}:
    st.error("CLAIMIQ_MODE must be offline or live.")
    st.stop()

store = Store(Path(os.getenv("CLAIMIQ_DATA", "data")))
try:
    claims = store.list_claims() if store.database.is_file() else []
except sqlite3.DatabaseError:
    st.error("The demo database is unreadable. Stop the app and run make reset to archive and rebuild it.")
    st.stop()
if not claims:
    st.info("Run make seed to generate the synthetic claims.")
    st.stop()


def render_documents(documents):
    for document in documents:
        with st.expander(f'{document["id"]} · {document["kind"]}'):
            try:
                path = store.document_path(document)
            except ValueError:
                st.warning("Document file unavailable. Run make seed to restore synthetic evidence.")
                continue
            if path.suffix == ".png":
                st.image(str(path))
            elif path.suffix == ".pdf":
                st.download_button("Open or download PDF", path.read_bytes(), path.name,
                                   "application/pdf", key=document["id"])
                st.text(document["text"])
            else:
                st.text(document["text"])


def money(cents):
    return "Pending" if cents is None else f"${cents / 100:,.2f}"


dashboard, details, analysis_tab, review_tab, evaluations = st.tabs(
    ["Claims", "Evidence", "Analysis", "Review", "Evaluations"]
)
with st.sidebar:
    scenario = {item["id"]: item["scenario"] for item in claims}
    claim_id = st.selectbox("Synthetic claim", list(scenario), format_func=lambda key: f"{key} · {scenario[key]}")
    role = st.radio("Demo identity", ["Adjuster", "Viewer"])
    identity = DEMO_REVIEWER if role == "Adjuster" else DEMO_VIEWER

claim = store.claim(claim_id)
policy_id = claim.get("policy_id")
policy = linked_policy(store, claim)
artifact = store.analysis(claim_id)
review_record = store.review(claim_id)

with dashboard:
    rows = []
    for item in claims:
        item_id = item["id"]
        item_review = store.review(item_id)
        item_analysis = store.analysis(item_id)
        rows.append({"Claim": item_id, "Scenario": item["scenario"], "Loss": item["loss_type"],
                     "Estimated damage": money(item["estimate_cents"]), "Policy": item["policy_id"],
                     "Claim status": item["status"],
                     "Workflow milestone": "Review recorded" if item_review else
                     "Analysis saved" if item_analysis else "No analysis saved",
                     "Review": item_review["decision"] if item_review else "Pending"})
    st.dataframe(rows, width="stretch", hide_index=True)

with details:
    st.subheader(claim_id)
    st.write(claim["description"])
    st.json(claim, expanded=False)
    if policy:
        st.subheader("Policy")
        st.json(policy, expanded=False)
        render_documents(store.policy_documents(policy_id))
    else:
        st.warning("No matching policy for the claim vehicle.")
    st.subheader("Claim documents")
    render_documents(store.documents(claim_id))

with analysis_tab:
    first, second = st.columns(2)
    if first.button("Start analysis", type="primary"):
        try:
            result = asyncio.run(start(claim_id, mode))
            st.success("Existing workflow opened." if result["duplicate"] else "Analysis submitted.")
        except (RPCError, ValueError, RuntimeError) as error:
            st.error(f"Could not start analysis ({type(error).__name__}). Check make doctor.")
    if second.button("Refresh workflow status"):
        st.rerun()
    try:
        workflow_state = asyncio.run(asyncio.wait_for(status(claim_id), timeout=5))
        st.json(workflow_state, expanded=False)
    except (RPCError, OSError, RuntimeError, TimeoutError):
        st.warning("Temporal status unavailable. Run make doctor to inspect the local service.")
    if artifact:
        st.subheader("Recommendation")
        st.caption(f'Saved analysis mode · {artifact["mode"]}')
        st.write(artifact["recommendation"])
        if rationale := artifact.get("review_rationale"):
            st.text(f'Model rationale · {rationale["evidence_id"]}\n{rationale["summary"]}')
        st.metric("Fictional provisional estimate", money(artifact["provisional_cents"]))
        st.json({key: artifact[key] for key in (
            "extracted_facts", "coverage_findings", "document_observations", "flags", "missing", "conflicts", "action", "limitations",
        ) if key in artifact})
        st.subheader("Policy evidence")
        for evidence in artifact["evidence"]:
            st.markdown(f'**{evidence["document_id"]}** · {evidence["method"]}')
            st.text(evidence["excerpt"])
        st.subheader("Tools and telemetry")
        st.json({"tools": artifact["tool_calls"], "telemetry": artifact["telemetry"]})
    with st.expander("Business audit history"):
        st.json(store.history(claim_id))

with review_tab:
    st.subheader("Human review")
    if review_record:
        st.json(review_record)
        settlement = store.settlement(claim_id)
        if settlement:
            st.caption("Simulated settlement record")
            st.json(settlement)
    elif artifact:
        with st.form("review"):
            decision = st.selectbox("Decision", ["approve", "reject", "request_information"])
            comments = st.text_area("Review comments", max_chars=1000)
            if st.form_submit_button("Record decision"):
                try:
                    asyncio.run(submit_review(claim_id, decision, comments, identity))
                except Exception as error:
                    st.error(f"Review was not accepted ({type(error).__name__}). Check role and workflow status.")
                else:
                    st.success("Review accepted. Refresh to see the persisted decision.")
    else:
        st.info("A saved recommendation is required before review.")

with evaluations:
    results = sorted(Path("evaluations/results").glob("*.json"))
    if not results:
        st.info("No evaluation results yet. Run make eval.")
    for report in results:
        with st.expander(report.stem, expanded=True):
            st.json(json.loads(report.read_text()), expanded=1)
