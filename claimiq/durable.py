"""Deterministic ClaimIQ workflow and local application client."""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import RetryPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import ActivityError, ApplicationError, WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

TASK_QUEUE = "claimiq-claims"
DECISIONS = frozenset({"approve", "reject", "request_information"})
RPC_TIMEOUT = timedelta(seconds=4)
VALIDATION_TIMEOUT = timedelta(seconds=10)
WRITE_TIMEOUT = timedelta(seconds=10)
ANALYSIS_TIMEOUT = timedelta(minutes=5)
RETRY = RetryPolicy(initial_interval=timedelta(seconds=1), maximum_attempts=3)


@dataclass(frozen=True)
class Identity:
    id: str
    role: str


DEMO_REVIEWER = Identity("demo-adjuster", "adjuster")
DEMO_VIEWER = Identity("demo-observer", "viewer")


def review_authorized(reviewer: str, role: str) -> bool:
    return reviewer == DEMO_REVIEWER.id and role == DEMO_REVIEWER.role


def review_valid(decision: str, comments: str) -> bool:
    return (
        isinstance(decision, str)
        and decision in DECISIONS
        and isinstance(comments, str)
        and len(comments) <= 1000
        and (decision == "approve" or bool(comments.strip()))
    )


@workflow.defn
class ClaimWorkflow:
    def __init__(self) -> None:
        self.stage = "submitted"
        self.claim_id = ""
        self.mode = ""
        self.version = ""
        self.review: dict | None = None
        self.failure = ""
        self.failure_type = ""
        self.failure_message = ""

    @workflow.run
    async def run(self, request: dict) -> dict:
        self.claim_id = request["claim_id"]
        self.mode = request["mode"]
        self.stage = "validating"
        try:
            await workflow.execute_activity(
                "validate_claim", request,
                start_to_close_timeout=VALIDATION_TIMEOUT, retry_policy=RETRY,
            )
            self.stage = "analyzing"
            self.version = await workflow.execute_activity(
                "analyze_claim", request, result_type=str,
                start_to_close_timeout=ANALYSIS_TIMEOUT, retry_policy=RETRY,
            )
            self.stage = "awaiting_review"
            await workflow.wait_condition(lambda: self.review is not None)
            self.stage = "persisting_review"
            result = await workflow.execute_activity(
                "persist_review", {"claim_id": self.claim_id, "review": self.review},
                start_to_close_timeout=WRITE_TIMEOUT, retry_policy=RETRY,
            )
        except ActivityError as exc:
            # Preserve Temporal's failure cause while exposing a bounded status to the UI.
            cause = exc.cause
            self.failure_type = cause.type if isinstance(cause, ApplicationError) else "ActivityFailure"
            if self.failure_type in {"AnalysisUnavailable", "InvalidSubmission", "InvalidReview"}:
                self.failure_message = cause.message
            self.failure = self.stage
            self.stage = "failed"
            raise
        self.stage = "completed"
        return result

    @workflow.query
    def progress(self) -> dict:
        return {
            "claim_id": self.claim_id,
            "mode": self.mode,
            "stage": self.stage,
            "failed_stage": self.failure,
            "failure_type": self.failure_type,
            "failure_message": self.failure_message,
            "recommendation_version": self.version,
        }

    @workflow.update
    def record_review(self, request: dict) -> dict:
        self.validate_review(request)
        self.review = {
            "claim_id": self.claim_id,
            "reviewer": request["reviewer"],
            "decision": request["decision"],
            "comments": request["comments"].strip(),
            "recommendation_version": self.version,
            "timestamp": workflow.now().isoformat(),
        }
        return {"accepted": True, "decision": self.review["decision"]}

    @record_review.validator
    def validate_review(self, request: dict) -> None:
        if not review_authorized(request.get("reviewer", ""), request.get("role", "")):
            raise ApplicationError("Adjuster role required", type="Unauthorized", non_retryable=True)
        if not review_valid(request.get("decision", ""), request.get("comments", "")):
            raise ApplicationError("Invalid review decision or comments", type="InvalidReview")
        if self.stage != "awaiting_review" or self.review is not None:
            raise ApplicationError("Claim has no pending review", type="ReviewUnavailable")


def workflow_id(claim_id: str) -> str:
    if not isinstance(claim_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", claim_id):
        raise ValueError("Invalid claim identifier")
    return f"claimiq-{claim_id}"


async def client() -> Client:
    target = os.environ.get("CLAIMIQ_TEMPORAL", "127.0.0.1:7233")
    return await asyncio.wait_for(Client.connect(target), timeout=5)


async def start(claim_id: str, mode: str) -> dict:
    identifier = workflow_id(claim_id)
    if mode not in {"live", "offline"}:
        raise ValueError("Mode must be offline or live")
    temporal = await client()
    try:
        await temporal.start_workflow(
            ClaimWorkflow.run, {"claim_id": claim_id, "mode": mode}, id=identifier,
            task_queue=TASK_QUEUE, id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            rpc_timeout=RPC_TIMEOUT,
        )
    except WorkflowAlreadyStartedError:
        return {"workflow_id": identifier, "duplicate": True}
    return {"workflow_id": identifier, "duplicate": False}


async def status(claim_id: str) -> dict:
    identifier = workflow_id(claim_id)
    handle = (await client()).get_workflow_handle(identifier)
    try:
        description = await handle.describe(rpc_timeout=RPC_TIMEOUT)
    except RPCError as exc:
        if exc.status != RPCStatusCode.NOT_FOUND:
            raise
        return {"workflow_id": identifier, "execution_status": "NOT_STARTED", "stage": "submitted"}
    execution_status = description.status
    result = {
        "workflow_id": identifier,
        "run_id": description.run_id,
        "execution_status": execution_status.name if execution_status else "UNKNOWN",
        "stage": execution_status.name.lower() if execution_status else "unknown",
        "history_length": description.history_length,
    }
    try:
        result.update(await handle.query(ClaimWorkflow.progress, rpc_timeout=RPC_TIMEOUT))
    except RPCError as exc:
        if exc.status not in {
            RPCStatusCode.CANCELLED, RPCStatusCode.DEADLINE_EXCEEDED,
            RPCStatusCode.UNAVAILABLE, RPCStatusCode.FAILED_PRECONDITION,
        }:
            raise
        result["query_unavailable"] = True
        if execution_status == WorkflowExecutionStatus.RUNNING:
            result["stage"] = "workflow query unavailable"
    return result


async def submit_review(
    claim_id: str, decision: str, comments: str, identity: Identity = DEMO_REVIEWER,
) -> dict:
    identifier = workflow_id(claim_id)
    if not isinstance(identity, Identity) or not review_authorized(identity.id, identity.role):
        raise PermissionError("Adjuster role required")
    if not review_valid(decision, comments):
        raise ValueError("Choose a valid decision and enter up to 1000 characters. Comments are required for rejection or follow-up.")
    handle = (await client()).get_workflow_handle(identifier)
    return await handle.execute_update(
        ClaimWorkflow.record_review,
        {"reviewer": identity.id, "role": identity.role, "decision": decision, "comments": comments},
        rpc_timeout=RPC_TIMEOUT,
    )
