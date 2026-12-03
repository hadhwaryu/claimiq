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
