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
    assert any(item.value == "Start with a claim" for item in app.subheader)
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
    assert any(item.value == "Decision recorded" for item in app.success)
    assert demo.review("C002")["decision"] == "request_information"
