# Five-minute ClaimIQ demonstration

Run `make bootstrap`, `make start`, `make doctor` and `make eval` from the project directory. Use a fresh C001 workflow. For repeat demonstrations, `make stop && make reset && make start && make eval` archives the previous local run. Start the first demo offline to verify local tools and ports.

1. **Business problem.** Open ClaimIQ at http://127.0.0.1:8501. Show how claims intake, evidence review, policy reconciliation and adjuster accountability connect. Point out the mode badge and fictional insurance context.
2. **Evidence and analysis.** Select C001. In Evidence, open the policy declaration and terms, the repair-estimate PDF and bumper illustration. In Claim review, select Run offline analysis. Use Refresh status if the workflow is still running. Show structured facts, the cited policy clauses, tool calls and the $3,100 provisional amount. C002 illustrates a missing report and no provisional amount.
3. **Durability.** Open http://127.0.0.1:8233 and select `claimiq-C001`. Before review, run `make stop && make start`. Refresh ClaimIQ and confirm the waiting workflow has the same run ID. To demonstrate a worker-only hard crash and post-commit retry, run the automated procedure below before the interview and keep its output at hand.
4. **Governance.** As the demo adjuster, approve with a synthetic review note. Refresh and show the recorded decision. Open Claim activity to find the workflow ID and saved business events. Use C015 to demonstrate rejection or switch to Viewer and show that the service denies review.
5. **Readiness.** Open Evaluations and show the measured offline scenario checks and authorization probes. Open the technical reference and discuss tenant isolation, retention, retries, test coverage and the difference between offline timing and paid model telemetry.

## Worker-only recovery and replay

```sh
CLAIMIQ_TEST_TEMPORAL=1 .venv/bin/python -m pytest -q tests/test_temporal.py
```

Uses temporary SQLite databases and isolated Temporal ports. See [Temporal recovery notes](temporal-recovery.md) for the exact assertions. A successful replay checks command compatibility against recorded history.

## Offline backup

Keep `CLAIMIQ_MODE=offline` in `.env` and restart the stack if switching modes. Use the same steps and describe the interpretation and local wording as fixtures. SQLite, MCP stdio, the Temporal worker, history and review remain real. If C001 was already reviewed, use C015 or archive/reset the demo state.

## Live variation

Configure credentials and a ready policy index as described in the README before the timed demonstration. The default two-case paid evaluation covers C001 and C002. C001 supplies the PDF and image in a single analysis. Use its evidence and observation fields to discuss what the model extracted. Inspect the measured telemetry and mention File Search and storage charges separately. Keep the offline plan if the API is unavailable.
