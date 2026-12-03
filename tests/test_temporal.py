"""Run with CLAIMIQ_TEST_TEMPORAL=1 and the Temporal CLI on PATH."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError, WorkflowUpdateFailedError
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Replayer, Worker

from claimiq.domain import Store
from claimiq.durable import (
    DEMO_VIEWER,
    TASK_QUEUE,
    ClaimWorkflow,
    client,
    start,
    status,
    submit_review,
    workflow_id,
)
from claimiq.seed import seed
from claimiq.worker import analyze_claim, persist_review, validate_claim

pytestmark = pytest.mark.skipif(
    os.environ.get("CLAIMIQ_TEST_TEMPORAL") != "1",
    reason="set CLAIMIQ_TEST_TEMPORAL=1 to launch the real local Temporal integration",
)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    root = tmp_path / "data"
    seed(root)
    monkeypatch.setenv("CLAIMIQ_DATA", str(root))
    # Reserve a loopback port until immediately before the CLI opens its listener.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    monkeypatch.setenv("CLAIMIQ_TEMPORAL", f"127.0.0.1:{port}")
    with (tmp_path / "temporal.log").open("w") as log:
        process = subprocess.Popen(
            ["temporal", "server", "start-dev", "--headless", "--ip", "127.0.0.1", "--port", port],
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            yield root, process
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


async def wait_for_client(process):
    for _ in range(5):
        assert process.poll() is None, "Temporal development server stopped before startup"
        try:
            return await client()
        except (RuntimeError, TimeoutError):
            await asyncio.sleep(0.2)
    pytest.fail("Temporal development server did not accept a client")


async def wait_for_stage(temporal, claim_id: str, stage: str) -> None:
    handle = temporal.get_workflow_handle(workflow_id(claim_id))
    async with asyncio.timeout(25):
        while True:
            try:
                current = await handle.query(ClaimWorkflow.progress, rpc_timeout=timedelta(seconds=3))
            except RPCError as exc:
                # The stopped worker's sticky queue must expire before another can answer.
                if exc.status not in {RPCStatusCode.CANCELLED, RPCStatusCode.DEADLINE_EXCEEDED}:
                    raise
                continue
            if current["stage"] == stage:
                return
            assert current["stage"] != "failed", current
            await asyncio.sleep(0.15)


def test_worker_kill_recovery_and_all_review_outcomes(runtime, tmp_path):
    root, server = runtime

    def launch(log):
        return subprocess.Popen(
            [sys.executable, "-m", "claimiq.worker"],
            cwd=Path(__file__).resolve().parents[1],
            stdout=log, stderr=subprocess.STDOUT,
        )

    async def exercise():
        temporal = await wait_for_client(server)
        repository = Store(root)
        with (tmp_path / "worker.log").open("w") as log:
            worker = launch(log)
            try:
                assert (await status("C001"))["execution_status"] == "NOT_STARTED"
                assert not (await start("C001", "offline"))["duplicate"]
                await wait_for_stage(temporal, "C001", "awaiting_review")
                original = repository.analysis("C001")
                assert original is not None
                worker.kill()
                worker.wait(timeout=5)
                assert worker.returncode == -signal.SIGKILL
                assert await temporal.get_workflow_handle(workflow_id("C001")).describe()
                assert repository.review("C001") is None
                worker = launch(log)
                await wait_for_stage(temporal, "C001", "awaiting_review")
                assert repository.analysis("C001") == original
                assert (await start("C001", "offline"))["duplicate"]
                with pytest.raises(PermissionError):
                    await submit_review("C001", "approve", "Unauthorized", DEMO_VIEWER)
                handle = temporal.get_workflow_handle(workflow_id("C001"))
                with pytest.raises(WorkflowUpdateFailedError):
                    await handle.execute_update(ClaimWorkflow.record_review, {
                        "reviewer": "demo-observer", "role": "viewer",
                        "decision": "approve", "comments": "Bypass application client",
                    })
                for claim_id, decision, expected_status in (
                    ("C001", "approve", "approved"),
                    ("C002", "request_information", "information_requested"),
                    ("C015", "reject", "rejected"),
                    ("C012", "request_information", "information_requested"),
                ):
                    if claim_id != "C001":
                        await start(claim_id, "offline")
                        await wait_for_stage(temporal, claim_id, "awaiting_review")
                    if claim_id == "C012":
                        analysis = repository.analysis(claim_id)
                        assert analysis["human_review_required"]
                        assert repository.review(claim_id) is None
                        assert {call["name"] for call in analysis["tool_calls"]} == {
                            "get_claim", "get_policy", "get_claim_documents", "calculate_estimate",
                        }
                    assert (await submit_review(claim_id, decision, "Reviewed evidence"))["accepted"]
                    handle = temporal.get_workflow_handle(workflow_id(claim_id))
                    result = await asyncio.wait_for(handle.result(), 20)
                    assert result == repository.review(claim_id)
                    assert result["decision"] == decision
                    assert repository.claim(claim_id)["status"] == expected_status
                    assert (await start(claim_id, "offline"))["duplicate"]
                with pytest.raises((RPCError, WorkflowUpdateFailedError), match="(?i)workflow|review"):
                    await submit_review("C001", "reject", "Conflicting terminal decision")
                assert repository.review("C001")["decision"] == "approve"
                initial = temporal.get_workflow_handle(workflow_id("C001"))
                await Replayer(workflows=[ClaimWorkflow]).replay_workflow(await initial.fetch_history())
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    worker.wait(timeout=12)

    asyncio.run(exercise())


def test_commit_then_activity_retry_and_invalid_inputs(runtime):
    root, server = runtime

    @activity.defn(name="persist_review")
    async def lose_first_completion(request: dict) -> dict:
        stored = await persist_review(request)
        if activity.info().attempt == 1:
            raise ApplicationError("Test lost completion after SQLite commit", type="TransientTestFault")
        return stored

    async def exercise():
        temporal = await wait_for_client(server)
        async with Worker(
            temporal, task_queue=TASK_QUEUE, workflows=[ClaimWorkflow],
            activities=[validate_claim, analyze_claim, lose_first_completion],
        ):
            await start("C003", "offline")
            await wait_for_stage(temporal, "C003", "awaiting_review")
            await submit_review("C003", "reject", "Loss occurred outside policy term")
            handle = temporal.get_workflow_handle(workflow_id("C003"))
            review = await asyncio.wait_for(handle.result(), 20)
            assert review == Store(root).review("C003")
            history = await handle.fetch_history()
            attempts = [
                event.activity_task_started_event_attributes.attempt
                for event in history.events
                if event.HasField("activity_task_started_event_attributes")
            ]
            assert max(attempts) == 2
            events = Store(root).history("C003")
            assert sum(event["event"] == "review_persisted" for event in events) == 1

            await start("C-NOT-FOUND", "offline")
            unknown = temporal.get_workflow_handle(workflow_id("C-NOT-FOUND"))
            with pytest.raises(WorkflowFailureError) as failure:
                await asyncio.wait_for(unknown.result(), 10)
            activity_error = failure.value.cause
            assert isinstance(activity_error, ActivityError)
            assert isinstance(activity_error.cause, ApplicationError)
            assert activity_error.cause.type == "InvalidSubmission"
            assert activity_error.cause.non_retryable
            failure_history = await unknown.fetch_history()
            assert [
                event.activity_task_started_event_attributes.attempt
                for event in failure_history.events
                if event.HasField("activity_task_started_event_attributes")
            ] == [1]

    asyncio.run(exercise())
