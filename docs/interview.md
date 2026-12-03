# Interview preparation and code-reading sequence

Use these questions to practice explaining ClaimIQ's implementation. They are preparation prompts.

| Read and run | Explain | Make one change |
| --- | --- | --- |
| `claimiq/seed.py`, `claimiq/domain.py`; run `make seed` | How do policy terms, estimate records and supporting files stay consistent? Why do rules use cents? How does an immutable write behave on replay? | Change one demo policy deductible and revise the independent expected amount only after calculating it by hand. |
| `claimiq/ai.py`; run `make eval` | Why use Responses API for a custom app with an existing source of truth? What do Structured Outputs guarantee? Where are refusal and incomplete output handled? | Add a synthetic evidence observation and trace the validation and UI display path. |
| `claimiq/retrieval.py`, `claimiq/embeddings.py`; run the embedding example with credentials | What do embeddings rank? Why scope File Search by version and policy? How would you swap in a new index without stale citations? | Compare keyword and cosine rankings with a new paraphrased query. |
| `claimiq/tools.py`, `claimiq/mcp_server.py`; run `.venv/bin/python -m claimiq.tools C001` | Who decides to request a tool, who authorizes it, and what does MCP standardize? How does the server enforce claim scope? | Add a cross-claim negative test for an existing read. |
| `claimiq/durable.py`, `claimiq/worker.py`; run the recovery tests | What runs in a workflow versus an activity? What is persisted in history? How do updates, queries and task queues interact? | Change the retry policy and check history and attempt counts. |
| `app.py`, `evaluations/run.py`; run `make start` and `make eval` | What can an adjuster verify, what does the local identity model assume, and which metrics come from independent oracles? | Add a scenario and capture one false positive and its source before changing rules. |

## Applied AI discussion

- **When would you use ChatGPT Enterprise?** Use a managed conversational workspace for broad employee adoption where the product meets governance and workflow needs. Use an API application when a carrier needs its own workflow identity, integration logic, failure states, evidence UI and evaluation controls.
- **How do you pick a model?** Begin with a model that supports the required inputs and output modes. Compare the same claims against extraction, grounding, tool parameters, latency and estimated cost. Use a stronger model selectively when the measured benefit justifies it.
- **How do tokens, latency and cost interact?** Limit document payloads and tool rounds, monitor cached inputs and output tokens, and inspect p95 latency by retrieval and inference phase. Compare charges against task success and avoid unbounded retries.
- **How do you handle prompt injection?** Treat retrieved and attached content as untrusted. Validate scope and tool arguments, avoid accepting model-driven review actions, use a private network and add adversarial tests for every allowed tool.
- **How do you evaluate multimodal extraction?** Use known visual details and independent expected facts. Test image visibility and PDF section recall separately. Preserve uncertainty when damage location or document fields are unclear.
- **How would you evaluate a model upgrade?** Freeze prompts and inputs for one comparison, test critical security cases, have adjusters blind-review ambiguous evidence, compare regressions by scenario, and canary the upgrade with rollback criteria.
- **How would you sell and govern a pilot?** Establish volume, baseline adjuster effort, decision rights and document quality in discovery. Choose a narrow claim segment and show measured minutes saved, review reversals and quality before estimating ROI.

## Durable execution discussion

- **Why workflows and activities?** Workflows own coordination and deterministic state. Activities own external effects and can be retried. History replays workflow decisions and recorded activity results.
- **Signal, update or query?** Signals deliver asynchronous messages. Updates can validate a review and report acceptance or completion. Queries read state without mutating it. The app uses an update for review and a query for progress.
- **What happens after a crash just after a write?** A replacement worker can run the activity again. Stable operation IDs and SQLite uniqueness return one persisted result. Remote inference may still run again if the saved analysis does not exist yet.
- **How would you scale to 100,000 claims a month?** Model peak arrival and activity duration before adding workers, measure queue lag, limit concurrency against external quotas and move data to a managed transactional store. Segment task queues if workload isolation requires it.
- **Temporal Cloud or local?** The local server provides an inexpensive demonstration of replay, timeouts and review. For production, weigh managed service operations against residency, connectivity, encryption, HA and support needs.
- **Temporal versus Kafka?** Kafka is useful for event distribution, retaining streams and replaying events across consumers. Temporal owns one process's durable state and progress. A production ingestion boundary could use claim-submission events plus stable workflow IDs and idempotent consumers.
- **How do you investigate high p95?** Trace by claim and workflow ID. Separate queue scheduling latency, business IO, API duration and retries. Test worker saturation and rate limits before raising concurrency.
- **How do you isolate multiple carriers?** Derive tenant scope from authenticated server-side identity. Partition authoritative records and indexes, version policy sets and set quotas by tenant. Maintain per-tenant audit and recovery controls.
