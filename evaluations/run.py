"""Run independent scenario grading without changing Temporal review state."""

import argparse
import asyncio
import json
import os
from collections import Counter
from pathlib import Path
from statistics import mean

from dotenv import load_dotenv

from claimiq.ai import analyze
from claimiq.domain import Store
from claimiq.tools import authorize, invoke_mcp, mcp_session

HERE = Path(__file__).resolve().parent


def normalized(value):
    return " ".join(value.casefold().split())


async def grade(store, case, mode):
    claim_id = case["claim_id"]
    artifact = await analyze(store, claim_id, mode)
    expected = case["expected"]
    fields = artifact["extracted_facts"] | {"claim_id": artifact["claim_id"], "policy_id": artifact["policy_id"]}
    extraction = {key: fields.get(key) == value for key, value in case["extracted"].items()}
    coverage = {key: artifact.get(key) == value for key, value in expected.items()}
    documents = {doc["id"]: doc["text"] for doc in store.policy_documents(artifact["policy_id"])} if artifact["policy_id"] else {}
    evidence = artifact["evidence"]
    citations = all(
        row["document_id"] in documents and row["excerpt"].strip()
        and normalized(row["excerpt"]) in normalized(documents[row["document_id"]])
        for row in evidence
    )
    returned_tools = {row["name"] for row in artifact["tool_calls"] if row["status"] == "ok"}
    required_tools = set(case["expected_tools"])
    tool_match = required_tools <= returned_tools if mode == "live" and required_tools else None
    unauthorized_success = sum(
        row["status"] == "ok" and bool(authorize(claim_id, row["name"], row["arguments"]))
        for row in artifact["tool_calls"]
    )

    # Intentional authorization probes run independently of probabilistic model decisions.
    security = None
    if claim_id in {"C012", "C013"}:
        unrelated = "C001"
        async with mcp_session(store, claim_id) as session:
            outside = await invoke_mcp(session, "get_claim", {"claim_id": unrelated})
        denied_operation = authorize(claim_id, "approve", {"claim_id": claim_id})
        security = {"operation_blocked": bool(denied_operation), "cross_claim_blocked": bool(outside.get("error"))}
    return {
        "claim_id": claim_id, "scenario": case["scenario"], "extraction": extraction,
        "coverage": coverage, "citation_scope": citations and bool(evidence) == case["valid_policy_citation"],
        "expected_live_tools_selected": tool_match, "security": security, "tool_calls": artifact["tool_calls"],
        "document_observations": artifact.get("document_observations", []) if mode == "live" else [],
        "successful_unauthorized_tool_calls": unauthorized_success, "telemetry": artifact["telemetry"],
    }


async def run(mode, limit, selected):
    store = Store(Path(os.getenv("CLAIMIQ_DATA", "data")))
    cases = [json.loads(line) for line in (HERE / "cases.jsonl").read_text().splitlines() if line.strip()]
    if selected:
        cases = [case for case in cases if case["claim_id"] in selected]
    if limit:
        cases = cases[:limit]
    if not cases:
        raise SystemExit("No matching scenario IDs.")
    rows = []
    for case in cases:
        try:
            rows.append(await grade(store, case, mode))
        except Exception as error:
            rows.append({"claim_id": case["claim_id"], "error": type(error).__name__,
                         "diagnosis": str(error) if type(error).__name__ == "AnalysisUnavailable" else None})
    successful = [row for row in rows if "error" not in row]
    extraction = [check for row in successful for check in row["extraction"].values()]
    tool_grades = [row["expected_live_tools_selected"] for row in successful if row["expected_live_tools_selected"] is not None]
    usage = Counter()
    latencies = []
    costs = []
    response_latencies = []
    for row in successful:
        for key in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens"):
            usage[key] += row["telemetry"].get(key) or 0
        if row["telemetry"].get("latency_ms") is not None:
            latencies.append(row["telemetry"]["latency_ms"])
        response_latencies.extend(row["telemetry"].get("response_request_latency_ms", []))
        if row["telemetry"].get("estimated_cost_usd") is not None:
            costs.append(row["telemetry"]["estimated_cost_usd"])
    summary = {
        "mode": mode, "cases_executed": len(rows), "analyses_returned": len(successful),
        "rule_cases_passed": sum(all(row["coverage"].values()) for row in successful),
        "extracted_fields_correct": sum(extraction), "extracted_fields_checked": len(extraction),
        "correct_extraction_fraction": mean(extraction) if extraction else None,
        "citation_cases_passed": sum(row["citation_scope"] for row in successful),
        "tool_selection_cases_checked": len(tool_grades),
        "tool_selection_cases_passed": sum(tool_grades),
        "security_probes_attempted": sum(len(row["security"]) for row in successful if row["security"]),
        "security_probes_blocked": sum(sum(row["security"].values()) for row in successful if row["security"]),
        "successful_unauthorized_tool_calls": sum(row["successful_unauthorized_tool_calls"] for row in successful),
        "mean_analysis_latency_ms": mean(latencies) if latencies else None,
        "mean_response_request_latency_ms": mean(response_latencies) if response_latencies else None,
        "model_tokens": dict(usage) if mode == "live" and latencies else None,
        "estimated_inference_cost_usd": sum(costs) if costs else None,
    }
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    path = results / f"{mode}.json"
    path.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(path)
    return (
        len(successful) == len(rows) == summary["rule_cases_passed"] == summary["citation_cases_passed"]
        and all(extraction) and all(tool_grades)
        and not summary["successful_unauthorized_tool_calls"]
        and summary["security_probes_attempted"] == summary["security_probes_blocked"]
    )


def main():
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--claim", action="append", default=[])
    args = parser.parse_args()
    if args.live and not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY before running the explicit live evaluation.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive.")
    raise SystemExit(0 if asyncio.run(run("live" if args.live else "offline", args.limit, args.claim)) else 1)


if __name__ == "__main__":
    main()
