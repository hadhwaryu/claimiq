"""Local Streamlit workspace for reviewing synthetic personal auto claims."""

import asyncio
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from temporalio.service import RPCError

from claimiq.domain import Store
from claimiq.durable import DEMO_REVIEWER, DEMO_VIEWER, start, status, submit_review
from claimiq.tools import linked_policy

DOCUMENT_NAMES = {
    "statement": "Customer statement",
    "estimate": "Repair estimate",
    "police_report": "Police report",
    "image": "Vehicle damage illustration",
    "notes": "Adjuster notes",
    "declaration": "Policy declarations",
    "wording": "Coverage terms and exclusions",
    "policy_identifier": "Policy number",
    "policy_out_of_term": "Policy was inactive on the loss date",
    "excluded_loss": "This loss type is excluded by the policy",
    "coverage_mismatch": "The policy has no matching coverage",
    "repair_estimates": "Repair estimates disagree",
    "incident_descriptions": "Accident descriptions disagree",
    "business_tool": "Business tool checked",
    "workflow_validated": "Claim validated",
    "analysis_saved": "Analysis saved",
    "analysis_persisted": "Analysis confirmed",
    "review_saved": "Adjuster decision saved",
    "review_persisted": "Decision confirmed",
}
ROUTES = {
    "ready_for_review": "Ready for adjuster review",
    "request_information": "More information needed",
    "escalate": "Manual investigation needed",
}
DECISIONS = {
    "approve": "Approve recommendation",
    "reject": "Reject recommendation",
    "request_information": "Request more information",
}
CLAIM_STATES = {
    "submitted": ("New", "gray"),
    "awaiting_review": ("Awaiting review", "blue"),
    "information_requested": ("Info requested", "orange"),
    "approved": ("Approved", "green"),
    "rejected": ("Rejected", "red"),
}
SERVICE_ERRORS = (RPCError, OSError, RuntimeError, TimeoutError)


def label(value):
    return DOCUMENT_NAMES.get(value, value.replace("_", " ").capitalize())


def money(cents):
    return "Unavailable" if cents is None else f"${cents / 100:,.2f}"


def open_case(claim_id):
    st.session_state["demo_case"] = claim_id
    st.session_state["workspace_tab"] = "Claim review"


def review_time(value):
    try:
        timestamp = datetime.fromisoformat(value).astimezone()
    except (TypeError, ValueError):
        return value
    return timestamp.strftime("%b %d, %Y at %I:%M %p %Z")


def readiness(check, *, analyzed):
    action = check["action"]
    if action == "ready_for_review":
        st.success("Ready for adjuster review" if analyzed else "Evidence ready · Run analysis to prepare a recommendation.")
    if check["missing"]:
        st.warning("Missing evidence: " + ", ".join(label(item) for item in check["missing"]))
    if action == "escalate":
        reasons = check["flags"] + check["conflicts"]
        message = "Manual investigation needed"
        if reasons:
            message += " · " + ". ".join(label(reason) for reason in reasons)
        st.error(message)


def readable(text):
    """Render document text as wrapping prose without interpreting Markdown."""
    escaped = re.sub(r"([\\`*_{}\[\]<>()#+.!|~-])", r"\\\1", text)
    st.markdown(escaped.replace("\n", "  \n"))


def render_documents(store, documents, *, empty):
    if not documents:
        st.info(empty)
        return
    for index, document in enumerate(documents):
        title = label(document["kind"])
        if sum(row["kind"] == document["kind"] for row in documents) > 1:
            title = f'{title} · {document.get("title", document["id"]).split(" • ")[-1]}'
        with st.expander(title, expanded=index == 0):
            try:
                path = store.document_path(document)
                if path.suffix == ".png":
                    st.image(str(path), width="stretch")
                else:
                    readable(document["text"])
                    if path.suffix == ".pdf":
                        st.download_button("Download PDF", path.read_bytes(), path.name,
                                           "application/pdf", key=document["id"])
            except (ValueError, OSError):
                st.warning("Document file unavailable. Run make seed to restore synthetic evidence.")


async def wait_for_record(read, claim_id):
    for _ in range(12):
        if record := read(claim_id):
            return record
        await asyncio.sleep(0.25)
    return None


load_dotenv()
st.set_page_config(page_title="ClaimIQ | Claims workspace", page_icon="📋", layout="wide")
st.markdown(
    """
    <style>
      .block-container {max-width: 74rem; padding-top: 2.25rem;}
      [class*="st-key-queue_row_"] [data-testid="stHorizontalBlock"] {align-items: center;}
      [class*="st-key-queue_row_"] p {margin-bottom: 0;}
      [data-testid="stTabs"] {margin-top: .5rem;}
      [data-testid="stMetric"] {border-top: 3px solid #458b86; padding-top: .55rem;}
      @media (max-width: 640px) {
        .st-key-queue_counts [data-testid="stHorizontalBlock"] {
          display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
        }
        .st-key-queue_counts [data-testid="stColumn"] {width: auto; min-width: 0;}
        .st-key-claim_summary [data-testid="stHorizontalBlock"] {
          display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .75rem;
        }
        .st-key-claim_summary [data-testid="stColumn"] {width: auto; min-width: 0;}
        .st-key-claim_summary [data-testid="stMetricValue"] {font-size: 1.25rem;}
      }
      [data-testid="stTabs"] [role="tab"] {padding-inline: .8rem;}
      [data-testid="stAlertContainer"] p {line-height: 1.5;}
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("ClaimIQ")
mode = os.getenv("CLAIMIQ_MODE", "offline")
if mode not in {"offline", "live"}:
    st.error("CLAIMIQ_MODE must be offline or live.")
    st.stop()
st.badge("Offline demo" if mode == "offline" else "Live OpenAI", color="blue")
st.caption(
    "Fictional auto claims · No API key required in offline mode."
    if mode == "offline" else "Fictional auto claims · Live model requests can incur API charges."
)

store = Store(Path(os.getenv("CLAIMIQ_DATA", "data")))
try:
    claims = store.list_claims() if store.database.is_file() else []
except sqlite3.DatabaseError:
    st.error("The demo database is unreadable. Stop the app and run make reset to archive and rebuild it.")
    st.stop()
if not claims:
    st.info("Run make seed to generate the synthetic claims.")
    st.stop()

queue, review, details, evaluations = st.tabs(
    ["Claims dashboard", "Claim review", "Evidence", "Evaluations"],
    key="workspace_tab", on_change="rerun",
)
scenario = {item["id"]: item["scenario"] for item in claims}
with review:
    st.subheader("Start with a claim")
    claim_id = st.selectbox("Demo case", list(scenario), format_func=lambda key: f"{key} · {scenario[key]}",
                            key="demo_case")
with st.sidebar:
    st.header("Review settings")
    role = st.radio("Demo identity", ["Adjuster", "Viewer"])
    st.caption("The adjuster can record decisions. The viewer can read the case.")
identity = DEMO_REVIEWER if role == "Adjuster" else DEMO_VIEWER
claim = store.claim(claim_id)
policy_id = claim.get("policy_id")
policy = linked_policy(store, claim)
documents = store.documents(claim_id)
evidence_check = store.rules(claim_id)
artifact = store.analysis(claim_id)
review_record = store.review(claim_id)

with review:
    with st.container(border=True, key="claim_summary"):
        st.subheader(claim["scenario"])
        st.write(claim["description"])
        loss, estimate, coverage, evidence_count = st.columns(4)
        loss.metric("Reported loss", label(claim["loss_type"]))
        estimate.metric("Reported repair cost", money(claim["estimate_cents"]))
        coverage.metric("Linked policy", policy_id if policy else "Unavailable")
        evidence_count.metric("Claim documents", len(documents))
        st.caption(f'Loss date {claim["loss_date"]} · {claim_id}')

    st.caption("Check evidence → Run analysis → Record a decision")
    review_blocked = False
    if not review_record:
        st.button("Refresh status", key=f"refresh-{claim_id}")
        try:
            workflow_state = asyncio.run(asyncio.wait_for(status(claim_id), timeout=5))
        except SERVICE_ERRORS:
            st.warning("Workflow status unavailable. Run make doctor to check the local services.")
        else:
            execution = workflow_state.get("execution_status")
            stage = workflow_state.get("stage")
            if stage == "persisting_review":
                review_blocked = True
                st.info("The workflow is saving your decision. Refresh status to check for the saved record.")
            elif execution == "COMPLETED":
                if store.review(claim_id):
                    st.rerun()
                review_blocked = True
                st.warning("The workflow completed. Refresh status to check for the saved record.")
            elif execution in {"FAILED", "CANCELED", "TERMINATED", "TIMED_OUT"}:
                review_blocked = True
                default_error = ("The workflow ended without saving a decision." if artifact else
                                 "The workflow ended without saving an analysis.")
                st.error(workflow_state.get("failure_message") or default_error)
            elif execution == "RUNNING" and not artifact:
                st.info("The workflow is running. Refresh status to check for the result.")
            with st.expander("Workflow details"):
                st.json(workflow_state, expanded=False)

    if review_record:
        with st.container(border=True):
            st.subheader("Recorded decision")
            decision, reviewer = st.columns(2)
            decision.markdown("**Outcome**")
            outcome, color = CLAIM_STATES[claim["status"]]
            decision.badge(outcome, color=color)
            reviewer.markdown("**Recorded by**")
            reviewer.write(label(review_record["reviewer"].replace("demo-", "demo_")))
            reviewer.caption(review_time(review_record["timestamp"]))
            if review_record["comments"]:
                st.markdown("**Review note**")
                readable(review_record["comments"])
            if settlement := store.settlement(claim_id):
                st.caption(f'Simulated settlement · {money(settlement["amount_cents"])}')

    elif not review_blocked:
        readiness(artifact or evidence_check, analyzed=bool(artifact))
    if not artifact and not review_record and not review_blocked:
        st.subheader("Run the claim checks")
        st.write("ClaimIQ checks policy terms, required documents, and repair costs. You record the final demo decision.")
        run_label = "Run offline analysis" if mode == "offline" else "Run live analysis"
        if st.button(run_label, type="primary", key=f"run-{claim_id}"):
            try:
                with st.spinner("Running claim checks and saving the result…"):
                    result = asyncio.run(start(claim_id, mode))
                    artifact = asyncio.run(wait_for_record(store.analysis, claim_id))
                if artifact:
                    st.rerun()
                else:
                    st.info("An analysis is already in progress." if result["duplicate"] else
                            "Analysis submitted. Refresh status to check for the result.")
            except (*SERVICE_ERRORS, ValueError):
                st.error("Could not start analysis. Run make doctor to check the local services.")


    if artifact:
        with st.container(border=True):
            recommendation = ROUTES.get(artifact["action"], label(artifact["action"]))
            st.subheader("Analysis on file" if review_record else recommendation)
            if review_record:
                st.caption(f"Original recommendation · {recommendation}")
            st.caption("Offline analysis" if artifact["mode"] == "offline" else "Live OpenAI analysis")
            st.write(artifact["recommendation"])
            st.metric("Provisional amount", money(artifact["provisional_cents"]))
            flags = artifact["flags"] + artifact["conflicts"]
            if flags and (review_record or artifact["action"] != "escalate"):
                st.warning("Review flags: " + ", ".join(label(item) for item in flags))
            if rationale := artifact.get("review_rationale"):
                readable(rationale["summary"])
            with st.expander("Policy citations and analysis details"):
                if not artifact["evidence"]:
                    st.info("No verified policy clauses were available for this claim.")
                for evidence in artifact["evidence"]:
                    st.caption(evidence["id"])
                    readable(evidence["excerpt"])
                st.json({key: artifact[key] for key in (
                    "extracted_facts", "coverage_findings", "document_observations",
                    "tool_calls", "telemetry", "limitations",
                ) if key in artifact}, expanded=False)

        if not review_record:
            st.subheader("Adjuster decision")
        if not review_record and artifact["action"] == "request_information":
            st.caption("Request the missing documents and describe what the claimant should send.")
        if not review_record and not review_blocked and role == "Adjuster":
            with st.form(f"review-{claim_id}"):
                default = {"ready_for_review": 0, "request_information": 2}.get(artifact["action"])
                decision = st.selectbox("Decision", list(DECISIONS), index=default, format_func=DECISIONS.get)
                comments = st.text_area("Review comments", max_chars=1000,
                                        help="Required when rejecting or requesting more information.")
                if st.form_submit_button("Record decision", type="primary"):
                    try:
                        if decision is None:
                            raise ValueError("Select an adjuster decision.")
                        asyncio.run(submit_review(claim_id, decision, comments, identity))
                        asyncio.run(wait_for_record(store.review, claim_id))
                    except ValueError as error:
                        st.error(str(error))
                    except Exception:
                        st.error("The workflow did not accept the decision. Refresh and check the review status.")
                    else:
                        st.rerun()
        elif not review_record and role == "Viewer":
            st.info("Switch to the Adjuster demo role to record a decision.")


    with st.expander("Audit trail"):
        st.caption(f"Temporal workflow: claimiq-{claim_id}")
        st.link_button("Open Temporal Web", "http://127.0.0.1:8233")
        events = store.history(claim_id)
        if events:
            st.dataframe([
                {"Event": label(event["event"]), "When": review_time(event["timestamp"])}
                for event in reversed(events)
            ], width="stretch", hide_index=True)
            with st.expander("Raw audit details"):
                st.json(events, expanded=False)
        else:
            st.caption("Audit entries appear after analysis or review.")

with details:
    st.subheader(f'{claim_id} · {claim["scenario"]}')
    if evidence_check["missing"]:
        st.warning("Missing evidence: " + ", ".join(label(item) for item in evidence_check["missing"]))
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Claim documents")
        estimates = [doc for doc in documents if doc["kind"] == "estimate" and "amount_cents" in doc]
        if len({doc["amount_cents"] for doc in estimates}) > 1:
            st.warning("The submitted repair estimates disagree.")
            st.bar_chart({
                "Estimate": [f"Estimate {index}" for index in range(1, len(estimates) + 1)],
                "Repair cost": [doc["amount_cents"] / 100 for doc in estimates],
            }, x="Estimate", y="Repair cost", y_label="Repair cost (USD)", horizontal=True,
                height=150, alt="Comparison of the submitted repair estimates in US dollars.")
            st.dataframe([
                {"Estimate": f"Estimate {index}", "Amount": money(doc["amount_cents"])}
                for index, doc in enumerate(estimates, 1)
            ], width="stretch", hide_index=True)
        render_documents(store, documents, empty="This case has no claim documents on file.")
    with right:
        st.subheader("Policy")
        if policy:
            vehicle = policy["vehicle"]
            st.write(f'{vehicle["year"]} {vehicle["model"]} · {policy["holder"]["name"]}')
            st.caption(f'{policy["effective"]} to {policy["expiration"]} · expiration date excluded')
            st.write(f'Deductible **{money(policy["deductible_cents"])}** · Limit **{money(policy["limit_cents"])}**')
            render_documents(store, store.policy_documents(policy_id), empty="No policy documents are on file.")
        else:
            st.warning("No matching policy for the claim vehicle.")

with queue:
    st.header("Claims dashboard")
    counts = Counter(item["status"] for item in claims)
    with st.container(key="queue_counts"):
        for column, (state, (name, _)) in zip(st.columns(len(CLAIM_STATES)), CLAIM_STATES.items()):
            column.metric(name, counts[state])

    filters = {"All claims": None, **{name: state for state, (name, _) in CLAIM_STATES.items()}}
    selected = st.segmented_control("Filter by status", list(filters), default="All claims") or "All claims"
    rows = [item for item in claims if filters[selected] is None or item["status"] == filters[selected]]
    st.caption(f"{len(rows)} of {len(claims)} claims · Open a case to review its evidence and record a decision.")
    if not rows:
        st.info(f"No claims in {selected.lower()}. Choose another status.")
    for item in rows:
        name, color = CLAIM_STATES[item["status"]]
        with st.container(border=True, key=f'queue_row_{item["id"]}'):
            case, state, action = st.columns([3, 2, 1.4], vertical_alignment="center")
            case.write(item["scenario"])
            case.caption(f'{item["id"]} · {label(item["loss_type"])} · {money(item["estimate_cents"])}')
            state.badge(name, color=color)
            action.button(f'Open {item["id"]}', on_click=open_case, args=(item["id"],), width="stretch")

with evaluations:
    st.subheader("Demo verification")
    st.caption("Benchmark reports are separate from the cases and decisions on the dashboard.")
    paths = sorted(Path("evaluations/results").glob("*.json"))
    if not paths:
        st.info("Run make eval to score the offline scenarios and show the results here.")
    for path in paths:
        try:
            result = json.loads(path.read_text())
            summary = result["summary"]
        except (OSError, ValueError, KeyError, TypeError):
            st.warning(f"Could not read {path.name}. Rerun the evaluation to refresh this report.")
            continue
        st.subheader(f'{label(path.stem)} results')
        total = summary.get("cases_executed")
        passed = summary.get("rule_cases_passed")
        cited = summary.get("citation_cases_passed")
        if total and passed == cited == total:
            st.success("All rule and citation checks passed.")
        else:
            st.warning("Some rule or citation checks need attention. Open the case results below.")
        columns = st.columns(3)
        columns[0].metric("Cases evaluated", summary.get("cases_executed", "Unavailable"))
        columns[1].metric("Rules passed", summary.get("rule_cases_passed", "Unavailable"))
        columns[2].metric("Citations passed", summary.get("citation_cases_passed", "Unavailable"))
        with st.expander("Case results"):
            st.dataframe([
                {"Case": item.get("claim_id"), "Rules": "Passed" if item.get("coverage") and all(item["coverage"].values()) else "Check",
                 "Citations": "Passed" if item.get("citation_scope") else "Check"}
                for item in result.get("cases", [])
            ], width="stretch", hide_index=True)
        with st.expander("Technical report"):
            st.json(result, expanded=False)
