"""Exercise demo startup diagnostics and evidence visibility."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from claimiq.domain import Store
from claimiq.seed import seed
from scripts import manage

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIMIQ_DATA", str(tmp_path))
    monkeypatch.setenv("CLAIMIQ_MODE", "offline")
    monkeypatch.setattr(manage, "DATA", tmp_path)
    monkeypatch.setattr(manage, "MODE", "offline")
    monkeypatch.setattr(manage, "occupied", lambda port: False)
    monkeypatch.setattr(manage.shutil, "which", lambda command: "/demo/temporal")

    async def status(claim_id):
        return {"execution_status": "NOT_STARTED"}

    monkeypatch.setattr("claimiq.durable.status", status)
    return Store(tmp_path)


def test_unseeded_demo_explains_setup(demo):
    with pytest.raises(RuntimeError, match="make seed"):
        manage.doctor()
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert any("make seed" in item.value for item in app.info)
    assert not demo.database.exists()


def test_missing_document_reports_error_and_other_evidence_renders(demo):
    seed(demo.root)
    demo.document_path(demo.documents("C001")[0]).unlink()
    with pytest.raises(RuntimeError, match="1 documents unavailable"):
        manage.doctor()
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert any("Document file unavailable" in item.value for item in app.warning)
    assert len(app.get("download_button")) > 1


def test_ui_rejects_policy_for_mismatched_vehicle(demo):
    seed(demo.root)
    claim = demo.claim("C001")
    claim.update(id="C999", vehicle_id=demo.policy("P002")["vehicle"]["id"])
    demo.create_claim(claim, "test-mismatch")
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C999").run()
    assert not app.exception
    assert any("No matching policy" in item.value for item in app.warning)
    assert not app.get("download_button")


def test_unreadable_database_reports_recovery(demo):
    demo.database.write_bytes(b"invalid SQLite")
    with pytest.raises(RuntimeError, match="make reset"):
        manage.doctor()
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert any("make reset" in item.value for item in app.error)


def test_complete_claim_shows_guided_next_step_and_named_evidence(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert app.selectbox[0].label == "Current claim"
    assert any(item.label == "Run offline analysis" for item in app.button)
    assert any(item.label == "Repair estimate" for item in app.expander)
    assert any(item.label == "Police report" for item in app.expander)


def test_missing_report_is_visible_before_analysis(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C002").run()
    assert not app.exception
    assert any("Police report" in item.value and "missing" in item.value.lower() for item in app.warning)


def test_incomplete_analysis_points_adjuster_to_information_request(demo, monkeypatch):
    import asyncio

    from claimiq.ai import analyze

    seed(demo.root)
    demo.save_analysis("C002", asyncio.run(analyze(demo, "C002", "offline")))

    async def submit(claim_id, decision, comments, identity):
        demo.save_review(claim_id, {
            "claim_id": claim_id,
            "decision": decision,
            "comments": comments,
            "reviewer": identity.id,
            "recommendation_version": "1",
            "timestamp": "2026-12-10T12:00:00+00:00",
        })

    monkeypatch.setattr("claimiq.durable.submit_review", submit)
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C002").run()
    assert app.selectbox[1].value == "request_information"
    app.text_area[0].set_value("Please send the police report.")
    next(button for button in app.button if button.label == "Record decision").click().run()
    assert not app.exception
    assert any(item.value == "Recorded decision" for item in app.subheader)
    assert demo.review("C002")["decision"] == "request_information"


def test_practice_cases_show_distinct_readiness_alerts(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C016").run()
    assert not app.exception
    assert any("Evidence ready" in item.value for item in app.success)
    assert demo.rules("C016")["provisional_cents"] == 59000
    app.selectbox[0].select("C017").run()
    assert not app.exception
    assert any("Repair estimate" in item.value and "missing" in item.value.lower() for item in app.warning)


def test_conflicting_estimates_show_comparison_chart(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C007").run()
    assert not app.exception
    assert any("repair estimates disagree" in item.value for item in app.warning)
    assert app.get("vega_lite_chart")


@pytest.mark.parametrize(("decision", "status_name"), [("approve", "Approved"), ("reject", "Rejected")])
def test_dashboard_opens_claim_and_reflects_saved_status(demo, monkeypatch, decision, status_name):
    seed(demo.root)
    demo.save_analysis("C001", {
        "mode": "offline", "action": "ready_for_review", "recommendation": "Review the claim.",
        "provisional_cents": 310000, "missing": [], "flags": [], "conflicts": [], "evidence": [],
    })

    async def submit(claim_id, decision, comments, identity):
        demo.save_review(claim_id, {
            "claim_id": claim_id, "decision": decision, "comments": comments,
            "reviewer": identity.id, "recommendation_version": "1",
            "timestamp": "2026-12-10T12:00:00+00:00",
        })

    monkeypatch.setattr("claimiq.durable.submit_review", submit)
    app = AppTest.from_file(str(APP)).run()
    next(button for button in app.button if button.label == "Open C001").click().run()
    assert app.session_state["workspace_tab"] == "Claim review"
    assert app.selectbox[0].value == "C001"
    app.selectbox[1].select(decision)
    app.text_area[0].set_value("Exercise this review decision.")
    next(button for button in app.button if button.label == "Record decision").click().run()
    assert not app.exception
    assert demo.claim("C001")["status"] == status_name.lower()
    assert any(item.label == status_name and item.value == "1" for item in app.metric)


def test_expired_policy_explains_alert_before_analysis(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    app.selectbox[0].select("C003").run()
    assert any("Policy was inactive on the loss date" in item.value for item in app.error)


def test_review_persistence_failure_surfaces_workflow_error(demo, monkeypatch):
    seed(demo.root)
    demo.save_analysis("C001", {
        "mode": "offline", "action": "ready_for_review", "recommendation": "Review the claim.",
        "provisional_cents": 310000, "missing": [], "flags": [], "conflicts": [], "evidence": [],
    })

    async def status(claim_id):
        return {
            "execution_status": "FAILED", "stage": "failed",
            "failed_stage": "persisting_review", "failure_message": "Review storage failed.",
        }

    monkeypatch.setattr("claimiq.durable.status", status)
    app = AppTest.from_file(str(APP))
    app.session_state["workspace_tab"] = "Claim review"
    app.run()
    assert not app.exception
    assert any("Review storage failed" in item.value for item in app.error)
    assert not any("Ready for adjuster review" in item.value for item in app.success)
    assert all(button.label != "Record decision" for button in app.button)


def test_slow_workflow_status_leaves_decision_available(demo, monkeypatch):
    seed(demo.root)
    demo.save_analysis("C001", {
        "mode": "offline", "action": "ready_for_review", "recommendation": "Review the claim.",
        "provisional_cents": 310000, "missing": [], "flags": [], "conflicts": [], "evidence": [],
    })

    async def status(claim_id):
        raise TimeoutError

    monkeypatch.setattr("claimiq.durable.status", status)
    app = AppTest.from_file(str(APP))
    app.session_state["workspace_tab"] = "Claim review"
    app.run()
    assert any("Workflow status unavailable" in item.value for item in app.warning)
    assert any(button.label == "Record decision" for button in app.button)


def test_completion_observed_during_status_lookup_shows_saved_review(demo, monkeypatch):
    seed(demo.root)
    demo.save_analysis("C001", {
        "mode": "offline", "action": "ready_for_review", "recommendation": "Review the claim.",
        "provisional_cents": 310000, "missing": [], "flags": [], "conflicts": [], "evidence": [],
    })

    async def status(claim_id):
        demo.save_review(claim_id, {
            "claim_id": claim_id, "decision": "approve", "comments": "",
            "reviewer": "demo-adjuster", "recommendation_version": "1",
            "timestamp": "2026-12-10T12:00:00+00:00",
        })
        return {"execution_status": "COMPLETED", "stage": "completed"}

    monkeypatch.setattr("claimiq.durable.status", status)
    app = AppTest.from_file(str(APP))
    app.session_state["workspace_tab"] = "Claim review"
    app.run()
    assert not app.exception
    assert not app.error
    assert any(item.value == "Recorded decision" for item in app.subheader)



def test_dashboard_opens_while_workflow_service_is_unavailable(demo, monkeypatch):
    seed(demo.root)
    looked_up = []

    async def status(claim_id):
        looked_up.append(claim_id)
        raise TimeoutError

    monkeypatch.setattr("claimiq.durable.status", status)
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert not looked_up
    next(button for button in app.button if button.label == "Open C001").click().run()
    assert looked_up == ["C001"]
    assert any("Workflow status unavailable" in item.value for item in app.warning)


def test_running_workflow_offers_refresh_without_duplicate_start(demo, monkeypatch):
    seed(demo.root)

    async def status(claim_id):
        return {"execution_status": "RUNNING", "stage": "analyzing"}

    monkeypatch.setattr("claimiq.durable.status", status)
    app = AppTest.from_file(str(APP)).run()
    next(button for button in app.button if button.label == "Open C001").click().run()
    labels = {button.label for button in app.button}
    assert "Refresh status" in labels
    assert "Run offline analysis" not in labels


def test_malformed_evaluation_report_does_not_break_workspace(demo, monkeypatch, tmp_path):
    seed(demo.root)
    monkeypatch.chdir(tmp_path)
    results = tmp_path / "evaluations" / "results"
    results.mkdir(parents=True)
    (results / "offline.json").write_text('{"summary": [], "cases": []}')
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert any("Could not read offline.json" in item.value for item in app.warning)


def test_claim_selection_follows_reviewer_between_tabs(demo):
    seed(demo.root)
    app = AppTest.from_file(str(APP)).run()
    app.text_input(key="claim_search").set_value("storm damage").run()
    assert not any(button.label == "Open C001" for button in app.button)
    next(button for button in app.button if button.label == "Open C017").click().run()
    assert app.selectbox[0].label == "Current claim"
    assert app.selectbox[0].value == "C017"
    assert any("Current claim" in row.value for row in app.get("html"))
    next(button for button in app.button if button.label == "View claim evidence").click().run()
    assert app.session_state["workspace_tab"] == "Evidence"
    assert app.selectbox[0].value == "C017"
    next(button for button in app.button if button.label == "Back to claim review").click().run()
    assert app.session_state["workspace_tab"] == "Claim review"
    assert app.selectbox[0].value == "C017"
    assert not app.exception
