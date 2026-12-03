# Temporal workflow and recovery

The ClaimIQ worker polls the `claimiq-claims` queue. A workflow ID such as `claimiq-C001` identifies one execution for a synthetic claim. Temporal rejects reuse after closure, and the application opens the original execution after a duplicate submission. The server's SQLite development database retains history across local service restarts.

```mermaid
stateDiagram-v2
    [*] --> Validating
    Validating --> Analyzing: valid claim
    Analyzing --> AwaitingReview: recommendation committed
    AwaitingReview --> PersistingReview: authorized update accepted
    PersistingReview --> Completed: review committed
    Validating --> Failed: permanent validation failure
    Analyzing --> Failed: permanent error or exhausted retry
    PersistingReview --> Failed: permanent error or exhausted retry
```

Workflow code schedules activities and waits for an authorized update. The workflow query reports its current stage. The server stores the activity outcomes and accepted update in event history. During replay, a fresh worker reconstructs the wait and uses recorded activity results. SQLite writes, synthetic document reads, MCP requests, and OpenAI calls happen inside activities. The timestamp for a review comes from Temporal's replay-safe workflow clock.

The update validates the local demo identity, the decision, and the workflow stage. Once the first update is accepted, another decision cannot replace it. The application acknowledges acceptance after the update completes. The separate review activity then commits the decision and its audit event in one SQLite transaction. Repeated writes return the same stored result for an identical payload. An app-native identity is sufficient for this loopback demo. A production worker would require authenticated identity propagation and restricted Temporal clients.

## Failure behavior

- Validation and review persistence have 10-second start-to-close timeouts. Analysis has a five-minute start-to-close timeout and its own API and MCP deadlines. Each activity has at most three attempts. The initial retry delay is one second with Temporal's default exponential backoff.
- Missing claims and review conflicts use non-retryable activity failures. A live integration error is classified before it reaches Temporal. The selected operating mode is preserved.
- If the worker fails after committing a review, an activity retry finds the committed review by claim ID and returns it. The same strategy protects analysis persistence. If OpenAI finishes before an analysis can be committed, a later attempt can issue another inference request and incur additional cost.
- A missing worker can delay a queued activity. The workflow remains open through the intended human wait. A production deployment would add alerts for queue age, failure rate and overdue review work.

## Reproduce recovery

Run the automated checks from the project directory with the development CLI available.

```bash
CLAIMIQ_TEST_TEMPORAL=1 .venv/bin/python -m pytest -q tests/test_temporal.py
```

The first test starts a real worker subprocess, submits C001, waits for the review query, sends SIGKILL and checks that no decision was written. A fresh worker recovers the original recommendation, receives review and completes the workflow. The test also exercises approval, rejection and requests for information, rejects a viewer at both application and workflow entrypoints, processes the prompt-injection fixture C012 offline, verifies duplicate submission protection and runs the saved history through the SDK replayer.

The second test wraps the real review activity and throws a transient failure after its first SQLite commit. The completed activity history shows two attempts and there is one committed review and one persistence audit event. A missing claim using a separate workflow fails on attempt one.

For a visible local walkthrough, submit C001 in Streamlit and refresh until it shows `awaiting_review`. Find the execution using `claimiq-C001` in Temporal Web UI. Stop ClaimIQ with `make stop`, then relaunch with `make start`. The UI resumes from the same history and an adjuster can record the decision. For a worker-only interruption with the server left running, use the recovery test above.
