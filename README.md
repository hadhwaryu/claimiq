# ClaimIQ — Enterprise AI & Durable Claims Intelligence

ClaimIQ is a local reference application for fictional personal auto claims. It brings together FNOL, supporting documents, policy evidence and deterministic coverage checks so an adjuster can review a provisional recommendation and record the next action.

```mermaid
flowchart LR
    UI[Streamlit] --> T[Temporal workflow]
    T --> A[Python activities]
    A --> DB[(SQLite)]
    A --> AI[OpenAI Responses API]
    AI --> FS[Policy File Search]
    A --> MCP[MCP stdio subprocess]
    MCP --> DB
    H[Demo adjuster] --> UI
```

## Run locally

Use Python 3.12, make, and the [Temporal CLI](https://docs.temporal.io/cli). The developer commands assume macOS or Linux.

```sh
make bootstrap
make doctor
make start
make eval
make test
```

Open [ClaimIQ](http://127.0.0.1:8501) and the [Temporal UI](http://127.0.0.1:8233). `make stop` shuts down the managed stack. `make reset` archives and regenerates the default local demo state after shutdown. Generated data and credentials are ignored by Git.

Offline is the default. It exercises real local business rules, SQLite, MCP and Temporal. Analysis content is explicitly marked as offline. The two modes share local claims, so use a fresh demo state when comparing persisted workflows for the same claim IDs.

## Live mode

Set `OPENAI_API_KEY` in the local `.env` or shell. Set `CLAIMIQ_MODE=live` for the app, and optionally configure `CLAIMIQ_MODEL` or reasoning effort. After seeding, run:

```sh
.venv/bin/python -m claimiq.retrieval init
.venv/bin/python -m claimiq.retrieval verify
make stop
make start
make eval-live
```

Live calls send scoped synthetic evidence to OpenAI. Retrieval resources persist until explicit cleanup. Embeddings are demonstrated separately with `.venv/bin/python -m claimiq.embeddings`. The live evaluation command limits the initial paid sample. Existing saved analyses retain their original mode.

## Read and demonstrate

- [Five-minute demo](docs/demo.md)
- [Technical architecture and operating notes](docs/technical.md)
- [Technical PDF](docs/claimiq-technical.pdf)
- [Interview guide and code-reading sequence](docs/interview.md)
- [Build log and verification status](docs/build-log.md)

The insurance examples are fabricated. The local demo identity selector assumes a trusted workstation. The Temporal developer server and SQLite store are sized for a single-workstation demonstration. See the technical notes for production boundaries.
