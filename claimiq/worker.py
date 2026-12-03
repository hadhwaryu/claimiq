"""Worker process and all I/O activities for the claim workflow."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from .ai import AnalysisUnavailable, analyze
from .domain import Store
from .durable import TASK_QUEUE, ClaimWorkflow, client

logger = logging.getLogger(__name__)


def store() -> Store:
    return Store(Path(os.environ.get("CLAIMIQ_DATA", "data")).resolve())


def record(event: str, claim_id: str, details: dict) -> None:
    info = activity.info()
    store().audit(
        claim_id, event, {"attempt": info.attempt, **details},
        operation_id=f"{info.workflow_id}:{event}",
    )
    logger.info(
        "%s claim=%s workflow=%s attempt=%s", event, claim_id, info.workflow_id, info.attempt,
    )


@activity.defn
async def validate_claim(request: dict) -> None:
    claim_id = request["claim_id"]
    if request["mode"] not in {"offline", "live"} or store().claim(claim_id) is None:
        raise ApplicationError("Unknown claim or invalid mode", type="InvalidSubmission", non_retryable=True)
    record("workflow_validated", claim_id, {"mode": request["mode"]})


@activity.defn
async def analyze_claim(request: dict) -> str:
    claim_id = request["claim_id"]
    repository = store()
    result = repository.analysis(claim_id)
    if result is None:
        try:
            result = await analyze(repository, claim_id, request["mode"])
        except AnalysisUnavailable as exc:
            info = activity.info()
            logger.warning(
                "analysis_unavailable claim=%s workflow=%s attempt=%s retryable=%s",
                claim_id, info.workflow_id, info.attempt, exc.retryable,
            )
            raise ApplicationError(
                str(exc), type="AnalysisUnavailable", non_retryable=not exc.retryable,
            ) from None
        result = {**result, "recommendation_version": "1"}
        result = repository.save_analysis(claim_id, result)
    record("analysis_persisted", claim_id, {"recommendation_version": result["recommendation_version"]})
    return result["recommendation_version"]


@activity.defn
async def persist_review(request: dict) -> dict:
    claim_id = request["claim_id"]
    try:
        stored = store().save_review(claim_id, request["review"])
    except (ValueError, PermissionError):
        raise ApplicationError("Review conflicts with claim state", type="InvalidReview", non_retryable=True) from None
    record("review_persisted", claim_id, {"decision": stored["decision"]})
    return stored


async def run_worker() -> None:
    temporal = await client()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    async with Worker(
        temporal, task_queue=TASK_QUEUE, workflows=[ClaimWorkflow],
        activities=[validate_claim, analyze_claim, persist_review],
    ):
        logger.info("Polling Temporal task queue %s", TASK_QUEUE)
        await stop.wait()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run_worker())
