# ClaimIQ technical reference

## Executive summary

ClaimIQ gives a fictional auto adjuster a structured starting point for claim review. The reference application brings policy wording, claim facts, tool results and a deterministic provisional amount into one review screen. A human records the final simulated decision. No payment mechanism is present.

The core demonstration pairs a bounded OpenAI Responses API tool loop with a Temporal workflow that can wait durably for an adjuster. The offline mode runs the same local workflow, MCP transport and business services with explicitly labeled local analysis.

The intended audience is enterprise architects evaluating applied AI and durable execution in an established insurance environment. The first pilot would measure evidence quality, adjuster effort and exception handling on a representative sample before integration with a carrier's systems.

## Business problem and adoption

Adjusters manually reconcile first notice of loss records, statements, estimates and policy wording. Dates, exclusions, limits, missing records and inconsistent accounts require different responses. ClaimIQ collects the record, surfaces the source for each policy finding and routes uncertainty to an adjuster.

Discovery should establish claim volume and mix, handling time, manual bottlenecks, existing claim and policy systems, identity model, available loss data and document quality. Ask who may approve each outcome, what evidence is required by jurisdiction and carrier policy, what accuracy and latency matter and where integration or adoption could stall.

Pilot in phases. Start with discovery and a proof of value using synthetic or approved historical data. Run a controlled shadow pilot and evaluate errors and security before production integration. Broaden adoption after adjuster feedback, operational ownership and measured outcomes support it.

Illustrative monthly ROI uses volume V, minutes saved M, loaded hourly cost H, adoption A, realized productivity R, per-analysis AI cost C and monthly integration and operations cost O. Net value = V × A × (M / 60 × H × R − C) − O. With 2,000 claims, 12 minutes, $60/hour, 60% adoption, 70% realization, $0.05 inference and $4,000 overhead, the projected net is $6,020/month. Change these assumptions before presenting a customer scenario. The example is a projection from assumptions.

## System architecture

```mermaid
flowchart LR
  Adjuster --> Streamlit
  Streamlit --> Temporal
  Temporal --> Activities
  Activities --> SQLite
  Activities --> Responses
  Responses --> FileSearch[File Search]
  Activities --> MCP[MCP stdio]
  MCP --> SQLite
  SQLite --> Documents[Local synthetic files]
```

Streamlit starts and inspects a claim workflow. The worker invokes database, model and MCP operations in activities. SQLite is the authority for synthetic claims and policies. Document bytes stay in local storage, with scoped synthetic inputs sent only during explicit live runs.

OpenAI provides structured interpretation of mixed evidence. Temporal provides recorded commands and durable waits. MCP provides discoverable enterprise tool contracts over a local process boundary. A single bounded assistant and one workflow are enough because the application owns the decision path and the tool set is small.

SQLite allows transactional uniqueness without operating another service. PostgreSQL would make sense for independent workloads, multi-tenant concurrency and managed backups. Conventional queues could support simple asynchronous steps, with application code implementing durable review, retries and history.

## Insurance data model

```mermaid
erDiagram
  POLICY ||--o{ CLAIM : covers
  POLICY ||--o{ DOCUMENT : scopes
  CLAIM ||--o{ DOCUMENT : supplies
  CLAIM ||--o| ANALYSIS : receives
  CLAIM ||--o| REVIEW : receives
  CLAIM ||--o{ AUDIT : records
```

The seeded canonical dataset drives SQLite and the PDFs, images and text files. Policies associate holders, insured vehicles, terms, loss types, limits and deductibles. A missing or incorrect policy reference is an intentional exception case. The independent JSONL scenarios are comparison targets for the application.

The rule engine checks a policy term using an inclusive effective date and exclusive expiration date. Coverage checks, evidence requirements, conflicts and exclusions feed the review action. Integer cents preserve exact arithmetic. A settled-looking number in untrusted input has no authority over the deterministic amount.

Document metadata includes a stable identifier, type, source and version. Safe path resolution constrains reads to generated document storage. Synthetic branding and labels identify generated evidence throughout the demo.

## OpenAI inference, tools and evidence

```mermaid
sequenceDiagram
  participant A as Analysis activity
  participant O as OpenAI
  participant M as Local MCP
  A->>O: Scoped evidence and tool schemas
  O-->>A: Typed function request
  A->>M: Validated tool and claim scope
  M-->>A: Structured business result
  A->>O: Tool result and final schema
  O-->>A: Validated recommendation
```

The Responses API processes claim JSON and selected untrusted text, PDFs and images. The versioned prompt distinguishes application instructions from evidence. Pydantic establishes a typed contract and the application checks evidence references and derives the action and amount from rules. Refusals, incomplete output and malformed output are surfaced as analysis failures or limitations.

Function calling is a model request for a named application operation. The runtime controls dispatch and response mapping. MCP is the protocol used to discover and invoke local business tools. The stdio child receives a scoped context and implements the same business service surface used by deterministic callers. The model cannot decide that a different claim or policy is authorized.

Images offer qualitative evidence about the location of illustrated damage. Repair pricing depends on authoritative structured estimates and fictional policy rules.

## Retrieval and embeddings

```mermaid
flowchart TD
  W[Generated policy wording] --> V[Managed vector store]
  V --> R[Verify document identity and indexing]
  R --> F[File Search policy filter]
  F --> C[Validate source IDs and excerpts]
  C --> U[Evidence in review]
```

Managed File Search handles hosted indexing and scoped retrieval for a small policy corpus. The application associates the active policy with generated document identifiers and validates evidence against the authorized source map. It uploads policy wording for indexing. A manifest permits subsequent reuse and explicit cleanup.

Retrieval gives the model current policy text with verifiable provenance. A keyword index would be easier to operate locally and may excel on policy numbers. Dense embeddings can rank semantically related clauses despite vocabulary differences. The standalone example uses cosine similarity and contrasts it with keyword overlap. It has no role in the application retrieval path.

A production index would track document version and publication date, isolate tenant data, promote a validated index atomically and handle obsolete evidence before model or workflow changes.

## Temporal workflow and human review

```mermaid
sequenceDiagram
  participant U as Streamlit
  participant T as Temporal
  participant W as Worker
  participant D as SQLite
  U->>T: Start with stable claim workflow ID
  T->>W: Run activities
  W->>D: Commit immutable analysis
  T->>T: Wait for authorized review
  U->>T: Send review update
  T->>W: Persist decision activity
  W->>D: Commit decision once
  T-->>U: Completed history
```

Workflow code coordinates deterministic commands. Workers consume the task queue and issue activity results. Temporal records history and reconstructs workflow state by replay. Database I/O, API calls, nondeterministic timestamps from external systems and MCP execution belong at activity boundaries.

A reviewer can approve, reject or request additional information. Review carries a demo reviewer ID, timestamp, comments and recommendation version. Requesting information completes a simulated review with a follow-up action. A new evidence-submission workflow is beyond this demo.

The stable workflow ID prevents duplicate start during the local history retention window. SQLite uniqueness protects persisted analysis and review even if an activity is executed again.

## Failure recovery and observability

```mermaid
flowchart LR
  A[Activity scheduled] --> B[Business transaction]
  B --> C[Worker interruption]
  C --> D[Temporal retries]
  D --> E[Existing operation recognized]
  E --> F[One durable business result]
```

Bounded activity timeouts cover work that stalls. Transient activity failures can retry. Permanent application errors fail without wasting additional requests. A paused review can resume when a new worker polls the same task queue. Check Temporal history for starts, activity attempts, update acceptance and completion.

There is a crash window after a database commit and before Temporal receives the activity completion. An immutable keyed write returns the existing result or rejects a conflict. Remote inference may be repeated if the worker dies before saving its result. That possibility matters for billing.

The application exposes business audit events, analysis mode, citations, tool calls and available model telemetry. Temporal Web provides workflow history. For production, connect both to one correlation ID and monitor queue lag, retry rates, p95 latency, model errors, safety events and cost.

Token estimates depend on model, input, cached input, output and tool context. Report inference and hosted retrieval/storage charges separately where applicable. Actual billing can also include retried requests. Consult official pricing before a paid demonstration.

## Security and production readiness

The trusted local operator selects a demonstration identity. The service layer checks the role, MCP enforces scope and the model sees only read-oriented tools. Prompt injection remains possible in generated prose, so policy scope, allowed commands, structured validation and review authority are enforced in code.

Credentials come through environment variables. The application keeps indexes and data local except for configured synthetic API inputs and hosted policy indexes. A production system would add SSO and SCIM, enforce tenant-scoped identity and RBAC, use private routing, encrypt data, define retention and key management, and redact sensitive telemetry.

Before production, validate carrier-specific terms, regulatory requirements and decision authority. Add evidence provenance review, audit export, incident response, failover exercises, load testing, model/prompt version approval and holdout evaluation.

## Evaluation and demonstration

The evaluation runner compares independently specified scenarios with deterministic checks for coverage, missing evidence, extraction and citation scope. Offline results assess fixtures and local integration. Live inference and its quality, model-tool selection and token metrics require an authorized OpenAI project. The report shows observed sample sizes and failures.

Use C001 for the complete collision claim, C002 for missing documentation, C012 for untrusted instructions and C015 for human rejection. Inspect both the business audit and Temporal history. The demo guide gives the minute-by-minute order and a recovery command.

Start from the project directory with make bootstrap, make doctor, make start and make eval. Open ClaimIQ at http://127.0.0.1:8501 and Temporal at http://127.0.0.1:8233. Run make stop when finished.

## Official references

- OpenAI Responses API and structured outputs — https://developers.openai.com/api/docs/guides/structured-outputs
- OpenAI File Search — https://developers.openai.com/api/docs/guides/tools-file-search
- OpenAI multimodal file inputs — https://developers.openai.com/api/docs/guides/file-inputs
- OpenAI model and pricing — https://developers.openai.com/api/docs/models/gpt-5.4-mini
- OpenAI API pricing — https://developers.openai.com/api/docs/pricing
- Temporal Python message passing — https://docs.temporal.io/develop/python/workflows/message-passing
- Temporal Python error handling — https://docs.temporal.io/develop/python/best-practices/error-handling
- MCP Python SDK v1 — https://py.sdk.modelcontextprotocol.io/v1/
- Streamlit setup — https://docs.streamlit.io/get-started/installation/command-line
