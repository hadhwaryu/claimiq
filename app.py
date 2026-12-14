"""Local Streamlit workspace for reviewing synthetic personal auto claims."""

import asyncio
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime
from html import escape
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
    show_workspace_tab("Claim review")


def show_workspace_tab(tab_name):
    st.session_state["workspace_tab"] = tab_name


def review_time(value):
    try:
        timestamp = datetime.fromisoformat(value).astimezone()
    except (TypeError, ValueError):
        return value
    return timestamp.strftime("%b %d, %Y at %I:%M %p %Z")


def readiness(check, *, analyzed):
    action = check["action"]
    if action == "ready_for_review":
        st.success("Ready for adjuster review" if analyzed else "Evidence ready. Run analysis to see the recommendation.")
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
st.set_page_config(page_title="ClaimIQ | Claims workspace", layout="wide", initial_sidebar_state="collapsed")
st.html("""
<style>
  :root {
    --claim-dark: #102b2b;
    --claim-light: #edf5f0;
    --claim-rule: color-mix(in srgb, currentColor 15%, transparent);
    --claim-hover: color-mix(in srgb, #458b86 9%, transparent);
  }
  .block-container {max-width: 71rem; padding: 4.25rem 2rem 3rem;}
  h1, h2, h3 {letter-spacing: -.025em;}
  :focus-visible {outline: 2px solid #338974; outline-offset: 3px;}
  ::selection {background: #c5efde; color: #102b2b;}
  [data-testid="stMetricValue"] {font-variant-numeric: tabular-nums;}
  .claim-masthead {
    display: flex; align-items: end; justify-content: space-between; gap: 1rem;
    padding: 1.15rem 1.35rem; border-radius: 12px;
    background: var(--claim-dark); color: var(--claim-light);
  }
  .claim-masthead h1 {
    margin: 0; padding: 0; color: inherit; font-size: 1.65rem; line-height: 1.1;
  }
  .claim-masthead p {margin: .35rem 0 0; color: #c0d8d1; font-size: .875rem;}
  .claim-mode {
    align-self: center; flex-shrink: 0; background: #284644; color: #f0f8f3;
    border-radius: 999px; padding: .35rem .7rem; font-size: .76rem; font-weight: 650;
  }
  [data-testid="stTabs"] [role="tablist"] {gap: .45rem;}
  [data-testid="stTabs"] [role="tab"] {min-height: 44px; padding: 0 .7rem;}
  [data-testid="stTabs"] [role="tabpanel"] {padding-top: 1rem;}
  [data-testid="stAlertContainer"] p {line-height: 1.45;}
  .st-key-queue_counts [data-testid="stHorizontalBlock"] {gap: .75rem;}
  .st-key-queue_counts [data-testid="stMetric"] {padding: .5rem 0;}
  .st-key-queue_counts [data-testid="stMetricValue"] {font-size: 1.7rem;}
  .claim-distribution {
    display: flex; gap: 2px; height: 7px; overflow: hidden;
    border-radius: 999px; margin: -.3rem 0 .2rem;
  }
  [class*="st-key-queue_row_"] {
    border-bottom: 1px solid var(--claim-rule); padding: .55rem .35rem .65rem;
  }
  [class*="st-key-queue_row_"]:hover {background: var(--claim-hover);}
  [class*="st-key-queue_row_"] [data-testid="stHorizontalBlock"] {align-items: center;}
  [class*="st-key-queue_row_"] p {margin: 0;}
  [class*="st-key-queue_row_"] button {min-height: 42px;}
  .st-key-queue_table[data-testid="stVerticalBlock"] {gap: .25rem;}
  [class*="st-key-queue_row_"]:has(.claim-current) {
    background: var(--claim-hover); outline: 1px solid var(--claim-rule);
    outline-offset: -1px; border-radius: 8px;
  }
  .claim-current {font-size: .78rem; font-weight: 650; margin-top: .3rem;}
  .claim-row-title {font-weight: 650; line-height: 1.35;}
  .claim-row-meta {font-size: .85rem; line-height: 1.45; margin-top: .2rem; opacity: .78;}
  [data-testid="stTabs"] [role="tab"][aria-selected="true"] {color: #287f6d;}
  [data-testid="stBaseButton-primary"] {background: #176254; border-color: #176254;}
  [data-testid="stBaseButton-primary"]:hover {background: #124d42; border-color: #124d42;}
  .st-key-claim_summary [data-testid="stMetricLabel"] {font-size: .84rem;}
  .st-key-claim_summary [data-testid="stMetricValue"] {font-size: 1.35rem;}
  .st-key-saved_decision, .st-key-review_analysis {margin-block: .3rem;}
  @media (max-width: 680px) {
    .block-container {padding-inline: 1rem;}
    .claim-masthead {padding: .9rem 1rem;}
    .claim-masthead h1 {font-size: 1.45rem;}
    .claim-masthead p {font-size: .78rem;}
    .st-key-queue_counts [data-testid="stHorizontalBlock"],
    .st-key-claim_summary [data-testid="stHorizontalBlock"] {
      display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
    }
    .st-key-queue_counts [data-testid="stColumn"],
    .st-key-claim_summary [data-testid="stColumn"],
    [class*="st-key-queue_row_"] [data-testid="stColumn"] {width: auto; min-width: 0;}
    [class*="st-key-queue_row_"] [data-testid="stHorizontalBlock"] {
      display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: .2rem .6rem;
    }
    [class*="st-key-queue_row_"] [data-testid="stColumn"]:first-child {grid-column: 1 / -1;}
    [data-testid="stTabs"] [role="tablist"] {gap: .25rem;}
    [data-testid="stTabs"] [role="tab"] {padding-inline: .25rem; font-size: .84rem;}
    .st-key-queue_counts [data-testid="stHorizontalBlock"],
    [class*="st-key-evaluation_counts_"] [data-testid="stHorizontalBlock"] {
      display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem;
    }
    [class*="st-key-evaluation_counts_"] [data-testid="stColumn"] {width: auto; min-width: 0;}
    [class*="st-key-evaluation_counts_"] [data-testid="stMetricValue"] {font-size: 1.45rem;}
  }
</style>
""")
mode = os.getenv("CLAIMIQ_MODE", "offline")
if mode not in {"offline", "live"}:
    st.error("CLAIMIQ_MODE must be offline or live.")
    st.stop()
mode_title = "Offline demo" if mode == "offline" else "Live OpenAI"
st.html(f"""
<header class="claim-masthead">
  <div><h1>ClaimIQ</h1><p>Synthetic auto claims workspace</p></div>
  <span class="claim-mode">{mode_title}</span>
</header>
""")
if mode == "live":
    st.caption("Live model requests send synthetic evidence to OpenAI and can incur API charges.")

store = Store(Path(os.getenv("CLAIMIQ_DATA", "data")))
try:
    claims = store.list_claims() if store.database.is_file() else []
except sqlite3.DatabaseError:
    st.error("The demo database is unreadable. Stop the app and run make reset to archive and rebuild it.")
    st.stop()
if not claims:
    st.info("Run make seed to generate the synthetic claims.")
    st.stop()

scenario = {item["id"]: item["scenario"] for item in claims}
claim_id = st.selectbox(
    "Current claim", list(scenario), format_func=lambda key: f"{key} · {scenario[key]}",
    key="demo_case", help="This selection is shared by Claim review and Evidence.",
)
queue, review, details, evaluations = st.tabs(
    ["Dashboard", "Claim review", "Evidence", "Evaluations"],
    key="workspace_tab", on_change="rerun",
)
with st.sidebar:
    st.header("Workspace settings")
    role = st.radio("Demo identity", ["Adjuster", "Viewer"], help="Choose who you are testing as.")
    st.caption("Adjusters can save decisions. Viewers can inspect claims and evidence.")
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

    st.button("View claim evidence", on_click=show_workspace_tab, args=("Evidence",))
    review_blocked = False
    analysis_running = False
    if not review_record and st.session_state.get("workspace_tab") == "Claim review":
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
                st.info("Your decision was received. Refresh status to check whether it was saved.")
            elif execution == "COMPLETED":
                if store.review(claim_id):
                    st.rerun()
                review_blocked = True
                st.warning("Analysis finished, but the decision is still unavailable. Try Refresh status.")
            elif execution in {"FAILED", "CANCELED", "TERMINATED", "TIMED_OUT"}:
                review_blocked = True
                default_error = ("The decision could not be saved. Open Workflow details for the failure." if artifact else
                                 "The analysis could not finish. Open Workflow details for the failure.")
                st.error(workflow_state.get("failure_message") or default_error)
            elif execution == "RUNNING" and not artifact:
                analysis_running = True
                st.info("Analysis is underway. Select Refresh status to check for the result.")
            with st.expander("Workflow details"):
                st.json(workflow_state, expanded=False)

    if review_record:
        with st.container(border=True, key="saved_decision"):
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
    if not artifact and not review_record and not review_blocked and not analysis_running:
        st.subheader("Analyze the claim")
        st.write("Compare policy terms and repair costs, then decide how to handle the claim.")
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
                            "Analysis started. Select Refresh status to check for the result.")
            except (*SERVICE_ERRORS, ValueError):
                st.error("Could not start analysis. Run make doctor to check the local services.")


    if artifact:
        with st.container(border=True, key="review_analysis"):
            recommendation = ROUTES.get(artifact["action"], label(artifact["action"]))
            st.subheader("Saved analysis" if review_record else recommendation)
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
            with st.expander("Policy sources and analysis details"):
                if not artifact["evidence"]:
                    st.info("No policy clauses could be verified. Consult the policy before relying on this result.")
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
            st.caption("Name the missing documents in your review note. This demo saves the note locally.")
        if not review_record and not review_blocked and role == "Adjuster":
            with st.form(f"review-{claim_id}"):
                default = {"ready_for_review": 0, "request_information": 2}.get(artifact["action"])
                decision = st.selectbox("Decision", list(DECISIONS), index=default, format_func=DECISIONS.get)
                comments = st.text_area("Review comments", max_chars=1000,
                                        help="Add a reason when rejecting or requesting information. Notes stay in this demo.")
                if st.form_submit_button("Record decision", type="primary"):
                    try:
                        if decision is None:
                            raise ValueError("Select an adjuster decision.")
                        asyncio.run(submit_review(claim_id, decision, comments, identity))
                        asyncio.run(wait_for_record(store.review, claim_id))
                    except ValueError as error:
                        st.error(str(error))
                    except Exception:
                        st.error("Could not save the decision. Select Refresh status to check whether the workflow accepted it.")
                    else:
                        st.rerun()
        elif not review_record and role == "Viewer":
            st.info("To save a decision, choose Adjuster in Workspace settings.")


    with st.expander("Claim activity"):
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
            st.caption("No activity recorded. Run analysis to add the first entry.")

with details:
    st.button("Back to claim review", on_click=show_workspace_tab, args=("Claim review",))
    st.header(f'{claim_id} · {claim["scenario"]}')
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
            st.warning("No matching policy for the claim vehicle. Check the policy number and vehicle before continuing.")

with queue:
    st.header("Claims dashboard")
    st.caption("Open a claim to review its evidence, run analysis, and record a decision.")
    counts = Counter(item["status"] for item in claims)
    with st.container(key="queue_counts"):
        for column, (state, (name, _)) in zip(st.columns(len(CLAIM_STATES)), CLAIM_STATES.items()):
            column.metric(name, counts[state])
    palette = ("#a2aeaa", "#5279ad", "#b86f29", "#25876d", "#b74c56")
    segments = "".join(
        f'<span style="flex:{counts[state]};background:{color}"></span>'
        for state, color in zip(CLAIM_STATES, palette) if counts[state]
    )
    st.html(f'<div class="claim-distribution" aria-hidden="true">{segments}</div>')

    filters = {"All claims": None, **{name: state for state, (name, _) in CLAIM_STATES.items()}}
    search = st.text_input("Search claims", placeholder="Claim ID or scenario", key="claim_search")
    selected = st.segmented_control(
        "Filter by status", list(filters), default="All claims", key="claim_status_filter",
    ) or "All claims"
    query = search.strip().casefold()
    rows = [
        item for item in claims
        if (filters[selected] is None or item["status"] == filters[selected])
        and query in f'{item["id"]} {item["scenario"]}'.casefold()
    ]
    st.caption(f"{len(rows)} of {len(claims)} claims")
    if not rows:
        st.info("No claims match. Clear the search or select All claims to widen the results.")
    with st.container(key="queue_table"):
        for item in rows:
            name, color = CLAIM_STATES[item["status"]]
            with st.container(key=f'queue_row_{item["id"]}'):
                case, state, action = st.columns([4, 2, 1.4], vertical_alignment="center")
                readable_case = f'{item["id"]} · {label(item["loss_type"])} · {money(item["estimate_cents"])}'
                current = '<div class="claim-current">Current claim</div>' if item["id"] == claim_id else ""
                case.html(
                    f'<div class="claim-row-title">{escape(item["scenario"])}</div>'
                    f'<div class="claim-row-meta">{escape(readable_case)}</div>{current}'
                )
                state.badge(name, color=color)
                action.button(f'Open {item["id"]}', on_click=open_case, args=(item["id"],), width="stretch")

with evaluations:
    st.header("Evaluation results")
    st.caption("These reports score benchmark scenarios. Your own claim decisions appear on the dashboard.")
    paths = sorted(Path("evaluations/results").glob("*.json"), key=lambda path: (path.stem != mode, path.name))
    if not paths:
        st.info("Run make eval to score the offline scenarios and show the results here.")
    for path in paths:
        try:
            result = json.loads(path.read_text())
            summary = result["summary"]
            case_results = result.get("cases", [])
            if not isinstance(summary, dict) or not isinstance(case_results, list):
                raise ValueError("Invalid evaluation report")
            if any(not isinstance(item, dict) or
                   not isinstance(item.get("coverage", {}), dict) for item in case_results):
                raise ValueError("Invalid case results")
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
            st.warning("Some rule or citation checks failed. Open Case results to see which ones.")
        with st.container(key=f"evaluation_counts_{path.stem}"):
            columns = st.columns(3)
            columns[0].metric("Cases evaluated", summary.get("cases_executed", "Unavailable"))
            columns[1].metric("Rules passed", summary.get("rule_cases_passed", "Unavailable"))
            columns[2].metric("Citations passed", summary.get("citation_cases_passed", "Unavailable"))
        with st.expander("Case results"):
            st.dataframe([
                {"Case": item.get("claim_id"),
                 "Analysis": "Failed" if item.get("error") else "Returned",
                 "Rules": "Passed" if item.get("coverage") and all(item["coverage"].values()) else "Review",
                 "Citations": "Passed" if item.get("citation_scope") else "Review"}
                for item in case_results
            ], width="stretch", hide_index=True)
        with st.expander("Technical report"):
            st.json(result, expanded=False)
