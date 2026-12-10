import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from claimiq.domain import LABEL, Store, assess
from claimiq.seed import seed

ORACLES = [
    json.loads(line)
    for line in (Path(__file__).resolve().parents[1] / "evaluations/cases.jsonl").read_text().splitlines()
]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("corpus")
    inventory = seed(root)
    return Store(root), inventory


@pytest.fixture
def store(tmp_path):
    seed(tmp_path)
    return Store(tmp_path)


@pytest.mark.parametrize("case", ORACLES, ids=[case["claim_id"] for case in ORACLES])
def test_expected_rules_and_canonical_facts(corpus, case):
    store, _ = corpus
    claim_id = case["claim_id"]
    result = store.rules(claim_id)
    assert result == case["expected"]
    claim = store.claim(claim_id)
    assert {key: claim[key] for key in ("policy_id", "loss_type", "loss_date")} | {
        "claim_id": claim_id,
    } == case["extracted"]


def test_seed_reproducibility_and_document_integrity(corpus, tmp_path):
    store, inventory = corpus
    assert inventory == {
        "policyholders": 5, "vehicles": 5, "policies": 5, "claims": 17,
        "declaration": 5, "estimate": 11, "guideline": 2, "image": 3,
        "notes": 5, "police_report": 5, "statement": 17, "wording": 5,
    }
    assert seed(tmp_path) == inventory
    for path in store.root.rglob("*"):
        if path.is_file() and path.suffix != ".sqlite3":
            assert path.read_bytes() == (tmp_path / path.relative_to(store.root)).read_bytes()
    with store.connect() as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    for claim in store.list_claims():
        if claim["policy_id"]:
            assert store.policy(claim["policy_id"])["vehicle"]["id"] == claim["vehicle_id"]
        for doc in store.documents(claim["id"]):
            assert doc["claim_id"] == claim["id"]
            if doc["kind"] == "estimate" and doc["id"].endswith("-1"):
                assert doc["amount_cents"] == claim["estimate_cents"]
    for index in range(1, 6):
        policy_id = f"P{index:03}"
        wording = next(item for item in store.policy_documents(policy_id) if item["kind"] == "wording")
        assert store.policy(policy_id)["holder"]["name"] not in wording["text"]
    for path in (store.root / "documents").iterdir():
        if path.suffix == ".pdf":
            actual = " ".join(page.extract_text() for page in PdfReader(path).pages)
            assert LABEL in actual
        elif path.suffix == ".png":
            with Image.open(path) as image:
                image.verify()
                assert image.size == (1000, 600)
        else:
            assert path.read_text().startswith(LABEL)


def test_date_boundaries_and_coverage_mismatch(corpus):
    store, _ = corpus
    claim = store.claim("C001")
    policy = store.policy("P001")
    documents = store.documents("C001")
    def check(day):
        return assess(claim | {"loss_date": day}, policy, documents)

    assert not check(policy["effective"])["flags"]
    assert check(policy["expiration"])["flags"] == ["policy_out_of_term"]
    assert "coverage_mismatch" in assess(claim | {"loss_type": "unknown"}, policy, [])["flags"]
    assert "vehicle_mismatch" in assess(claim | {"vehicle_id": "OTHER"}, policy, documents)["flags"]


def test_document_path_is_contained(corpus):
    store, _ = corpus
    with pytest.raises(ValueError, match="filename"):
        store.document_path({"filename": "../claims.json"})
    with pytest.raises(ValueError, match="unavailable"):
        store.document_path({"filename": "no-file.pdf"})


def review_payload(decision="approve", **overrides):
    return {
        "reviewer": "demo-adjuster", "decision": decision,
        "timestamp": "2026-12-01T16:00:00Z", "comments": "Checked fixture evidence",
        "recommendation_version": "1",
    } | overrides


def test_simulated_approval_is_atomic_and_uses_deterministic_amount(store):
    with pytest.raises(ValueError, match="stored recommendation"):
        store.save_review("C001", review_payload())
    analysis = {"recommendation_version": "1", "provisional_cents": 999}
    assert store.save_analysis("C001", analysis) == analysis
    assert store.save_analysis("C001", {"recommendation_version": "2"}) == analysis
    assert store.claim("C001")["status"] == "awaiting_review"
    with pytest.raises(PermissionError):
        store.save_review("C001", review_payload(reviewer="demo-observer"))
    with pytest.raises(ValueError, match="version mismatch"):
        store.save_review("C001", review_payload(recommendation_version="2"))
    review = review_payload(claim_id="C001")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: store.save_review("C001", review), range(2))) == [review, review]
    with pytest.raises(ValueError, match="different terminal review"):
        store.save_review("C001", review_payload("reject"))
    assert store.claim("C001")["status"] == "approved"
    assert store.settlement("C001")["amount_cents"] == 310000
    assert [event["event"] for event in store.history("C001")] == ["analysis_saved", "review_saved"]


@pytest.mark.parametrize(("claim_id", "decision", "status"), [
    ("C015", "reject", "rejected"), ("C002", "request_information", "information_requested"),
])
def test_resolution_without_settlement(store, claim_id, decision, status):
    store.save_analysis(claim_id, {"recommendation_version": "1"})
    store.save_review(claim_id, review_payload(decision))
    assert store.claim(claim_id)["status"] == status
    assert store.settlement(claim_id) is None


def test_duplicate_intake_and_audit_are_idempotent(store):
    claim = store.claim("C001") | {"id": "NEW001"}
    created = store.create_claim(claim, "new-intake")
    assert store.create_claim(claim, "new-intake") == created
    with pytest.raises(ValueError, match="different data"):
        store.create_claim(claim | {"description": "different"}, "new-intake")
    with pytest.raises(ValueError, match="already exists"):
        store.create_claim(claim, "different-intake")
    for _ in range(2):
        store.audit("NEW001", "review_requested", {}, operation_id="scope-1")
    assert [entry["event"] for entry in store.history("NEW001")] == ["claim_created", "review_requested"]
    assert store.claim("NEW001")["status"] == "submitted"
