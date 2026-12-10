# Build log

| Milestone | Verification |
| --- | --- |
| Synthetic insurance vertical slice | Seeded corpus, 15 independent scenario oracles, SQLite services, deterministic rules and simulated settlement records. |
| AI and integrations | Bounded Responses loop, structured output, scoped File Search lifecycle, embeddings example, live/offline modes and real stdio MCP. |
| Durable workflow and UI | Stable workflow ID, typed review update and authorization, durable wait, transaction-level deduplication, startup manager and Streamlit. |
| Verification and handoff | Offline evaluation, real Temporal recovery, Streamlit round trip, visual inspection of synthetic documents and technical PDF. |

## Verification record

- [x] The pinned Python 3.12 dependencies installed. `make bootstrap` built the editable package and seeded SQLite.
- [x] Generated 5 policyholders, 5 vehicles, 5 policies, 15 claim records, 27 PDFs, 20 text files and 3 PNGs. Rendered and visually inspected all generated PDFs and PNGs. Tested byte reproducibility and referential integrity.
- [x] Standard tests covered SQLite, deterministic rules, versioned analysis, authorization, real MCP transport, and mocked Responses API and File Search requests.
- [x] A real local Temporal server and worker executed end-to-end offline. Two opt-in integration tests covered hard worker interruption and replacement, replay, approval and rejection, a request for information, retry after SQLite commit, a non-retryable failure and duplicate protection.
- [x] `make start` brought up both loopback web endpoints. A Streamlit AppTest session rendered all five tabs, submitted C001, persisted analysis, approved it and observed a completed workflow.
- [x] Offline evaluation executed 15 cases, with 15 rule checks, 60 extracted-field checks, 15 citation checks and 4 authorization probes passing. Those results describe local fixtures and cannot measure a live model's accuracy.
- [x] Generated and visually inspected all 11 pages of the technical PDF.
- [x] Live OpenAI ingestion, File Search evidence, read-only tool execution, and PDF and image observations were verified in the two-case smoke test below. The separate embeddings example has not been verified live.
- [ ] The engineering lab's Quarto project is retained for navigation. The standalone technical PDF was built using ReportLab from the canonical Markdown.

Production identity and tenant separation, carrier contract interpretation and generalizable model quality need separate validation. The local worker may repeat external calls after a crash, while SQLite protects business records against duplicate persistence.

## Offline resilience follow-up

- Added Streamlit regression checks for an unseeded workspace, an unreadable claims database, missing evidence files, and a claim linked to the wrong insured vehicle.
- Verified that the evidence panel uses the same policy scope as MCP and the analysis activity. A missing file leaves the rest of the claim visible.
- Updated the health check to give recovery commands for missing synthetic data and to fail when the Temporal CLI is unavailable.
- Reran all 15 offline scenarios. Live OpenAI behavior and live usage estimates remain unverified.

## Live OpenAI smoke test

- Verified five synthetic policy files in the OpenAI index. C001 and C002 both returned structured analyses, passed citation and rule checks, and matched all eight expected fields.
- C001 completed after the tool round-trip stopped replaying SDK-only parsed fields. Its estimate and damage image observations matched the synthetic artifacts.
- C002 completed the required policy and document checks. The application specifies these read-only verification calls, so this run checks successful tool execution rather than unprompted tool selection.
