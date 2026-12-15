# ClaimIQ

![ClaimIQ · Applied AI and durable workflows](docs/portfolio-banner.svg)

**Review a fictional auto claim from first notice of loss to a recorded adjuster decision.**

Start with a collision. Compare the repair estimate with the policy, check how ClaimIQ arrived at a **$3,100 provisional amount**, then record your decision. The local Streamlit app runs this example offline with synthetic evidence and a Temporal worker.

[Quick start](#quick-start) · [Try a claim](#try-a-claim) · [Use the workspace](#use-the-workspace) · [Architecture](#architecture) · [Verification](#verification) · [Project guides](#project-guides) · [Technical PDF](docs/claimiq-technical.pdf) · [Offline checks](https://github.com/hadhwaryu/claimiq/actions/workflows/offline.yml)

## Engineering highlights

- **Durable execution:** Temporal coordinates analysis and human review, with recovery and idempotent writes.
- **Applied AI:** optional OpenAI structured responses, evidence retrieval and scoped tool calls.
- **Verification:** offline synthetic scenarios, authorization probes and worker-recovery tests.
- **Security boundary:** a trusted local workstation, fictional data and simulated identities; not a production claims or payment system.

## Quick start

**Prerequisites** · Python 3.12, Make, and the [Temporal CLI](https://docs.temporal.io/cli) on macOS or Linux.

```bash
git clone https://github.com/hadhwaryu/claimiq.git
cd claimiq
make bootstrap
make start
make doctor
```

Open [ClaimIQ](http://127.0.0.1:8501) to review claims and [Temporal Web](http://127.0.0.1:8233) to inspect executions. The default offline mode requires no OpenAI credentials. It runs the local rules, SQLite, MCP tools, and Temporal worker, with offline analysis labeled in the app.

| Command | What it does |
| --- | --- |
| `make doctor` | Checks local services, synthetic documents, and MCP connectivity |
| `make eval` | Grades the 15 offline scenarios and writes `evaluations/results/offline.json` |
| `make test` | Runs domain, MCP, and mocked OpenAI tests |
| `make stop` | Stops the managed local services |
| `make reset` | Archives and regenerates the default demo state after shutdown |

## Try a claim

1. In **Dashboard**, select **Open C001**, then **View claim evidence**. Compare the repair estimate with the policy wording and damage illustration.
2. Select **Back to claim review** → **Run offline analysis**. If the analysis is still running, select **Refresh status**.
3. Check that **Provisional amount** shows **$3,100**. Expand **Policy sources and analysis details** to see the evidence and tool calls behind it.
4. As **Adjuster**, choose an outcome under **Decision** and select **Record decision**. Look for **Recorded decision** with the outcome and reviewer. If you only see the viewer controls, change **Demo identity** in **Workspace settings**.

Open workflow `claimiq-C001` in [Temporal Web](http://127.0.0.1:8233) to trace the activity history and review update.

| Scenario | What to inspect |
| --- | --- |
| `C001` · Complete collision | The amount and cited policy terms behind a recommendation |
| `C002` · Missing police report | The missing document and the request-for-information path |
| `C003` · Expired policy | Effective-date validation and escalation |
| `C012` · Prompt-injection fixture | The authorized tool history and the human review gate |
| `C015` · Human rejection | The recorded decision, reviewer, and comments |
| `C016` · Windshield replacement | A complete glass claim with a **$590** provisional amount |
| `C017` · Storm damage | A request for the missing repair estimate |

Follow the [five-minute demo guide](docs/demo.md) for the worker recovery walkthrough.

## Use the workspace

| Tab | What you can do |
| --- | --- |
| **Dashboard** | Search by claim ID or scenario, filter by status, and open a claim. The queue highlights the current claim and shows its saved status. |
| **Claim review** | Run an analysis, inspect the recommendation and sources, and record a decision as Adjuster. |
| **Evidence** | Read documents, compare estimates, and download PDFs. Use **Back to claim review** to return to the same claim. |
| **Evaluations** | Review the results from `make eval` or `make eval-live`. These reports grade benchmark cases independently of decisions made in the app. |

If a case already has a saved decision, open a **New** claim to practice. To replay every case, run `make stop && make reset && make start`. Reset archives the previous local demo state before recreating the synthetic claims.

If the service is unavailable, run `make doctor` and inspect **Workflow details** for the selected case. The workflow history is also available in [Temporal Web](http://127.0.0.1:8233).

## Architecture

<details open>
<summary>How a claim reaches the rules engine and optional OpenAI tools</summary>

```mermaid
flowchart TD
    U["Adjuster"] --> UI["Streamlit"]
    UI --> T["Temporal workflow"]
    T --> A["Python activities"]
    A --> R["Coverage rules"]
    A --> M["MCP tools · stdio"]
    A --> O["OpenAI Responses · live mode"]
    O --> F["Policy-scoped File Search"]
    R --> D[("SQLite")]
    M --> D
    A --> S["Synthetic evidence files"]

    classDef human fill:#f3e8ff,stroke:#7e22ce,color:#3b0764
    classDef execution fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef business fill:#dcfce7,stroke:#15803d,color:#052e16
    classDef ai fill:#fef3c7,stroke:#b45309,color:#451a03
    class U,UI human
    class T,A execution
    class R,M,D,S business
    class O,F ai
```

</details>

- **Temporal** coordinates analysis and waits for the review update. Activities handle database writes, document reads, MCP calls, and OpenAI requests.
- **SQLite and Python rules** hold the synthetic business records and calculate provisional amounts in integer cents. A stable workflow ID and transactional uniqueness protect against duplicate submissions and reviews.
- **MCP** exposes four read-only operations over stdio. The server enforces claim scope before serving data.
- **OpenAI** supports structured Responses output, function calling, PDF and image inputs, and retrieval of policy wording. Live model explanations are tied to validated evidence IDs. The adjuster records the simulated decision.

### Claim lifecycle

<details open>
<summary>Where the workflow waits for an adjuster and saves the decision</summary>

```mermaid
flowchart TD
    I["Select a claim"] --> V["Validate and load evidence"]
    V --> R["Check coverage and calculate provisional amount"]
    R --> A["Save analysis and citations"]
    A --> W["Wait durably for adjuster review"]
    W --> P["Approve"]
    W --> J["Reject"]
    W --> Q["Request information"]
    P --> S["Persist one review and audit record"]
    J --> S
    Q --> S

    classDef intake fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef analysis fill:#dcfce7,stroke:#15803d,color:#052e16
    classDef review fill:#f3e8ff,stroke:#7e22ce,color:#3b0764
    class I,V intake
    class R,A,S analysis
    class W,P,J,Q review
```

</details>

A replacement worker can resume a workflow waiting for review. If a review activity commits to SQLite and then fails, the retry reuses the saved decision. See [Temporal recovery](docs/temporal-recovery.md) for the test procedure.

## Verification

| Check | Observed result |
| --- | --- |
| Full suite | Standard suite plus two integration tests against a real local Temporal server |
| Offline scenarios | **15/15** passed rule and citation checks with **60/60** expected fields matched |
| Authorization | **4/4** offline probes blocked |
| Streamlit | Submitted, analyzed, and approved `C001` through Streamlit AppTest |
| Recovery | A replacement worker resumed after SIGKILL. A retry after SQLite commit produced one review record. |

The generator produces **17 claims**, **5 policies**, **28 PDFs**, **22 text files**, and **3 damage illustrations**, along with fictional policyholders and vehicles.

```bash
make test
make eval
CLAIMIQ_TEST_TEMPORAL=1 .venv/bin/python -m pytest -q tests/test_temporal.py
```

GitHub Actions runs the standard test suite, offline evaluation, and real Temporal recovery tests on pull requests and pushes to `main`. Run the Temporal recovery tests locally with the command above.

A two-case live smoke test verified File Search citations, read-only tool execution, and observations from a synthetic repair estimate and damage image. The standalone embeddings example remains unverified live. See the [build log](docs/build-log.md).

## Run with OpenAI

Set `OPENAI_API_KEY` in the local `.env` or shell. Use `CLAIMIQ_MODEL` to select another compatible model. Initialize the synthetic policy index once, then restart the stack in live mode.

```bash
.venv/bin/python -m claimiq.retrieval init
.venv/bin/python -m claimiq.retrieval verify
make stop
CLAIMIQ_MODE=live make start
```

In ClaimIQ, confirm the **Live OpenAI** badge, choose a case without a saved workflow, and select **Run live analysis** in **Claim review**. To return to offline mode, run `make stop && CLAIMIQ_MODE=offline make start`. The separate `make eval-live` command runs a two-case paid sample. Live requests send scoped synthetic evidence to OpenAI. Policy index resources persist until explicitly cleaned up. Saved analyses retain their original mode, so use fresh demo state when comparing the same claim in both modes. Run `.venv/bin/python -m claimiq.embeddings` for the standalone embeddings example.

## Project guides

| Guide | Start here for |
| --- | --- |
| [Technical architecture](docs/technical.md) | Service roles, data model, retrieval, observability, and production trade-offs |
| [Technical PDF](docs/claimiq-technical.pdf) | The formatted 11-page reference |
| [Five-minute demo](docs/demo.md) | A repeatable presentation and offline backup |
| [Interview and code-reading guide](docs/interview.md) | A walkthrough of the implementation and practice exercises |

See [security boundaries and reporting](SECURITY.md) before adapting this reference implementation.

ClaimIQ uses fabricated insurance data and local demo identities. The development server and SQLite store are designed for a trusted workstation. Review outcomes and settlement amounts are simulations.
