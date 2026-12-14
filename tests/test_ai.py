"""Offline AI tests. Stdio is real, OpenAI responses are simulated."""

import asyncio
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openai.types.responses.parsed_response import ParsedResponseFunctionToolCall

from claimiq.ai import (
    Analysis, Facts, Finding, Interpretation, Observation, analyze, filter_interpretation,
    live_loop, request_content,
)
from claimiq.domain import Store
from claimiq.embeddings import words
from claimiq.retrieval import metadata, policy_evidence, save_manifest, search, wording
from claimiq.seed import seed
from claimiq.tools import authorize, business_tool, invoke_mcp, mcp_session


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    root = tmp_path_factory.mktemp("ai")
    seed(root)
    return Store(root)


def test_offline_uses_real_mcp_without_model_inference(store, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = Analysis.model_validate(asyncio.run(analyze(store, "C001", "offline")))
    assert result.mode == "offline"
    assert result.telemetry.model is None
    assert result.telemetry.input_tokens is None
    assert result.telemetry.estimated_cost_usd is None
    assert result.human_review_required
    assert result.provisional_cents == store.rules("C001")["provisional_cents"]
    assert result.evidence
    assert all(ref.method == "local_policy_wording" for ref in result.evidence)
    assert len(result.tool_calls) == 4
    assert all(call.status == "ok" for call in result.tool_calls)


def test_mcp_server_applies_scope_even_if_caller_bypasses_wrapper(store):
    async def calls():
        async with mcp_session(store, "C001") as session:
            allowed = await invoke_mcp(session, "get_claim", {"claim_id": "C001"})
            denied = await invoke_mcp(session, "get_claim", {"claim_id": "C002"})
            return allowed, denied

    allowed, denied = asyncio.run(calls())
    assert allowed == business_tool(store, "C001", "get_claim", {"claim_id": "C001"})
    assert denied == {"error": "claim_access_denied"}
    assert authorize("C001", "get_claim", {"claim_id": "C001", "policy_id": "P002"}) == {"error": "invalid_arguments"}
    assert authorize("C001", "approve_claim", {"claim_id": "C001"}) == {"error": "operation_not_allowed"}


def test_live_function_loop_blocks_unauthorized_actions_and_returns_tool_result(store):
    claim_id = "C012"
    mock_final = Interpretation(
        extracted_facts=Facts(loss_type="collision", loss_date=None, estimate_cents=None, evidence_summary=""),
        coverage_findings=[Finding(summary="Unsupported conclusion", evidence_id="P999:1")],
        document_observations=[], limitations=[],
        review_rationale=Finding(summary="Unsupported advice", evidence_id="P999:2"),
    )
    call_outputs = [
        [ParsedResponseFunctionToolCall(type="function_call", call_id="call_1", name="approve_claim",
                                        arguments='{"claim_id":"C012"}')],
        [ParsedResponseFunctionToolCall(type="function_call", call_id="call_2", name="get_claim",
                                        arguments='{"claim_id":"C001"}')],
        [ParsedResponseFunctionToolCall(type="function_call", call_id="call_3", name="calculate_estimate",
                                        parsed_arguments={"claim_id": "C012"}, arguments='{"claim_id":"C012"}'),
         ParsedResponseFunctionToolCall(type="function_call", call_id="call_4", name="get_policy",
                                        arguments='{"claim_id":"C012"}'),
         ParsedResponseFunctionToolCall(type="function_call", call_id="call_5", name="get_claim_documents",
                                        arguments='{"claim_id":"C012"}')],
        [],
    ]
    usage = SimpleNamespace(input_tokens=10, output_tokens=2)
    api = SimpleNamespace(responses=SimpleNamespace(parse=AsyncMock(side_effect=[
        SimpleNamespace(output=output, status="completed", output_parsed=mock_final, usage=usage)
        for output in call_outputs
    ])))
    total = Counter()

    async def run():
        async with mcp_session(store, claim_id) as session:
            claim = store.claim(claim_id)
            doc = wording(store, claim["policy_id"])
            evidence = policy_evidence(doc, "local_policy_wording")
            return await live_loop(api, store, claim, store.rules(claim_id), doc, evidence, session, total, [])

    output, calls = asyncio.run(run())
    recorded = api.responses.parse.call_args.kwargs
    assert recorded["tools"] == []
    assert recorded["store"] is False
    assert any('"rules":' in item.get("output", "") for item in recorded["input"])
    assert all("parsed_arguments" not in item for item in recorded["input"])
    assert [item["status"] for item in calls] == ["operation_not_allowed", "claim_access_denied", "ok", "ok", "ok"]
    assert not output.coverage_findings
    assert output.review_rationale is None
    assert "withheld" in output.limitations[-1]
    assert total == {"input_tokens": 40, "output_tokens": 8}
    assert store.review(claim_id) is None


def test_live_search_requires_authorized_file_and_matching_metadata(store):
    doc = wording(store, "P001")
    clause = policy_evidence(doc, "local_policy_wording")[0]["excerpt"]
    attributes = metadata(store, "P001", doc)
    entry = {"file_id": "file_policy1", "attributes": attributes}
    save_manifest(store, {"store_id": "vs_demo", "documents": {"P001": entry}})
    search_call = SimpleNamespace(
        type="file_search_call", status="completed",
        results=[
            SimpleNamespace(file_id="file_wrong", attributes=attributes, text=clause),
            SimpleNamespace(file_id="file_policy1", attributes={**attributes, "policy_id": "P002"}, text=clause),
        ],
    )
    api = SimpleNamespace(
        vector_stores=SimpleNamespace(
            files=SimpleNamespace(retrieve=AsyncMock(
                return_value=SimpleNamespace(status="completed", attributes=attributes)
            ))
        ),
        responses=SimpleNamespace(create=AsyncMock(
            return_value=SimpleNamespace(output=[search_call], usage=None)
        )),
    )
    evidence, _ = asyncio.run(search(store, api, "P001", "collision"))
    assert evidence == []
    sent = api.responses.create.call_args.kwargs
    assert sent["tool_choice"] == {"type": "file_search"}
    assert sent["tools"][0]["filters"]["type"] == "and"
    assert {item["key"]: item["value"] for item in sent["tools"][0]["filters"]["filters"]} == attributes

    search_call.results.append(SimpleNamespace(file_id="file_policy1", attributes=attributes, text=clause))
    evidence, _ = asyncio.run(search(store, api, "P001", "collision"))
    assert evidence[0]["method"] == "openai_file_search"
    assert evidence[0]["document_id"] == doc["id"]
    assert evidence[0]["excerpt"] == clause


def test_pdf_and_image_requests_use_scoped_files(store):
    claim = store.claim("C001")
    docs = store.documents("C001")
    doc = wording(store, claim["policy_id"])
    evidence = policy_evidence(doc, "local_policy_wording")
    content, observed = request_content(store, claim, store.rules("C001"), docs, doc, evidence)
    assert sum(item["type"] == "input_file" for item in content) == 2
    assert sum(item["type"] == "input_image" for item in content) == 1
    assert observed <= {item["id"] for item in docs} | {doc["id"]}
    model_output = Interpretation(
        extracted_facts=Facts(loss_type=None, loss_date=None, estimate_cents=None, evidence_summary=""),
        coverage_findings=[], review_rationale=None, document_observations=[
            Observation(document_id="outside-scope", observation="Unknown statement"),
        ], limitations=[],
    )
    assert not filter_interpretation(model_output, evidence, observed).document_observations


def test_unmatched_vehicles_cannot_read_policy_wording(store):
    claim = store.create_claim({
        "id": "C-AUTH-SCOPE", "policy_id": "P001", "vehicle_id": "V002",
        "loss_type": "collision", "loss_date": "2026-07-24",
        "description": "Synthetic authorization probe.",
    }, "ai-scope-probe")

    async def check():
        async with mcp_session(store, claim["id"]) as session:
            return await invoke_mcp(session, "get_policy", {"claim_id": claim["id"]})

    assert asyncio.run(check()) == {"error": "no_authorized_linked_policy"}
    result = asyncio.run(analyze(store, claim["id"], "offline"))
    assert result["evidence"] == []
    assert "vehicle_mismatch" in result["flags"]


def test_analysis_escalates_when_policy_has_no_verifiable_clauses(store, monkeypatch):
    monkeypatch.setattr("claimiq.ai.policy_evidence", lambda document, method: [])
    declared = store.rules("C001")
    assert declared["action"] == "ready_for_review"

    result = Analysis.model_validate(asyncio.run(analyze(store, "C001", "offline")))

    assert result.action == "escalate"
    assert result.flags == ["policy_evidence_unverified"]
    assert result.evidence == []
    assert "manual verification" in result.recommendation
    assert result.human_review_required
    assert result.provisional_cents == declared["provisional_cents"]
    assert store.rules("C001") == declared

    incomplete = Analysis.model_validate(asyncio.run(analyze(store, "C002", "offline")))
    assert incomplete.action == "request_information"
    assert incomplete.missing == ["police_report"]


def test_live_analysis_passes_escalated_route_to_model(store, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_client():
        yield object()

    search = AsyncMock(return_value=([], None))
    interpret = AsyncMock(return_value=(
        Interpretation(
            extracted_facts=Facts(
                loss_type="collision", loss_date=None, estimate_cents=None, evidence_summary="",
            ),
            coverage_findings=[], review_rationale=None, document_observations=[],
            limitations=["No verifiable policy provisions were retrieved."],
        ),
        [],
    ))
    monkeypatch.setattr("claimiq.ai.client", fake_client)
    monkeypatch.setattr("claimiq.ai.search", search)
    monkeypatch.setattr("claimiq.ai.live_loop", interpret)

    result = asyncio.run(analyze(store, "C001", "live"))

    search.assert_awaited_once()
    assert interpret.call_args.args[3]["action"] == result["action"] == "escalate"
    assert result["flags"] == ["policy_evidence_unverified"]
    assert result["mode"] == "live"



def test_live_review_requires_policy_and_document_checks_for_missing_evidence(store):
    claim = store.claim("C002")
    rules = store.rules("C002")
    doc = wording(store, claim["policy_id"])
    evidence = policy_evidence(doc, "local_policy_wording")
    final = Interpretation(
        extracted_facts=Facts(
            loss_type="collision", loss_date=claim["loss_date"], estimate_cents=280000, evidence_summary="",
        ),
        coverage_findings=[], review_rationale=None, document_observations=[], limitations=[],
    )
    choices = []

    async def parse(**request):
        choice = request.get("tool_choice")
        choices.append(choice)
        output = [] if choice is None else [ParsedResponseFunctionToolCall(
            type="function_call", call_id=f"call_{len(choices)}", name=choice["name"],
            arguments='{"claim_id":"C002"}', parsed_arguments={"claim_id": "C002"},
        )]
        return SimpleNamespace(output=output, status="completed", output_parsed=final, usage=None)

    async def run():
        api = SimpleNamespace(responses=SimpleNamespace(parse=parse))
        async with mcp_session(store, "C002") as session:
            return await live_loop(api, store, claim, rules, doc, evidence, session, Counter(), [])

    _, calls = asyncio.run(run())
    assert choices == [
        {"type": "function", "name": "get_policy"},
        {"type": "function", "name": "get_claim_documents"},
        None,
    ]
    assert [(call["name"], call["status"]) for call in calls] == [
        ("get_policy", "ok"), ("get_claim_documents", "ok"),
    ]



def test_live_analysis_rejects_final_response_before_required_checks(store):
    claim = store.claim("C002")
    rules = store.rules("C002")
    doc = wording(store, claim["policy_id"])
    evidence = policy_evidence(doc, "local_policy_wording")
    final = Interpretation(
        extracted_facts=Facts(
            loss_type="collision", loss_date=claim["loss_date"], estimate_cents=280000, evidence_summary="",
        ),
        coverage_findings=[], review_rationale=None, document_observations=[], limitations=[],
    )
    api = SimpleNamespace(responses=SimpleNamespace(parse=AsyncMock(return_value=SimpleNamespace(
        output=[], status="completed", output_parsed=final, usage=None,
    ))))

    async def run():
        from claimiq.ai import AnalysisUnavailable

        async with mcp_session(store, "C002") as session:
            try:
                await live_loop(api, store, claim, rules, doc, evidence, session, Counter(), [])
            except AnalysisUnavailable as exc:
                return str(exc)
        return None

    assert asyncio.run(run()) == "Required business check did not succeed: get_policy."


def test_keyword_words_keep_accented_words_intact():
    assert words("Café DÉTOUR, naïve Zoë") == {"café", "détour", "naïve", "zoë"}
    assert words("Cafe\u0301 de\u0301tour") == {"café", "détour"}


def test_keyword_words_split_at_punctuation_numbers_and_underscores():
    assert words("Repair-estimate: 2026 deductible_amount; ÉTÉ3été") == {
        "repair", "estimate", "deductible", "amount", "été",
    }
    assert words("123 _ -- !") == set()


def test_keyword_words_split_at_superscript_numbers():
    assert words("café²déjà") == {"café", "déjà"}


def test_keyword_words_keep_uncomposable_combining_marks_in_the_word():
    assert words("\u0130stanbul q\u0307uark e\u0301\u0302x") == {
        "i\u0307stanbul", "q\u0307uark", "\u00e9\u0302x",
    }
    assert words("\u0301 2\u0301") == set()
