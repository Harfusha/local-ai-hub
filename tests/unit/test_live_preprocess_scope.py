import time
import json
from urllib.request import urlopen

from local_ai_hub.preprocess_project_page import scope_live_preprocessing
from tests.test_http_route_operation_acceptance import running_http_hub


def test_live_scope_recomputes_counts_without_global_metadata(tmp_path):
    allowed, denied = tmp_path / "allowed", tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    status = {
        "success": True, "enabled": True, "status_counts": {"running": 2},
        "global_diagnostic": str(denied), "storage_maintenance": {"private": str(denied)},
        "projects": [
            {"root": str(allowed), "status": "running", "paused": False,
             "step_activity": {"state": "executing"}},
            {"root": str(denied), "status": "running", "paused": False,
             "step_activity": {"state": "executing"}},
        ],
        "activity_snapshot": {"state": "observed", "executing_projects": 2},
    }
    config = {"security": {"allowed_roots": [str(allowed)]}}
    scoped = scope_live_preprocessing(status, config, deadline=time.monotonic() + 2)
    assert scoped["status_counts"] == {"running": 1}
    assert scoped["queue_summary"]["running_slots"] == 1
    assert scoped["activity_snapshot"]["executing_projects"] == 1
    assert scoped["scope_complete"] is True
    assert str(denied) not in str(scoped)
    assert "storage_maintenance" not in scoped


def test_live_scope_expiration_is_unknown_not_empty_inventory():
    result = scope_live_preprocessing(
        {"success": True, "projects": [{"root": "anything"}]},
        {"security": {"allowed_roots": []}}, deadline=time.monotonic() - 1,
    )
    assert result == {"success": False, "projects": [], "scope_complete": False}


def test_light_live_http_preserves_passive_project_inventory(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    coverage = {
        "scope": "inventory_metadata_only", "preprocessing_eligibility": "checkout_candidate",
        "inventory_state": "known_nonempty", "observed_inventory_files": 12,
        "configured_phases_complete": True, "state": "not_measured",
        "source_index_current_files": None, "linked_current_card_files": None, "content_ready": None,
    }
    summary = {"scope": "all_registered", "checkout_candidates": 1}
    status = {"success": True, "projects": [{"root": str(root), "content_coverage": coverage}],
              "registered_content_summary": summary}
    monkeypatch.setattr(app.preprocessor, "status", lambda: status)
    with urlopen(base + "/api/live/status?light=1", timeout=20) as response:
        preprocessing = json.load(response)["preprocessing"]
    assert preprocessing["projects"][0]["content_coverage"] == coverage
    projected = preprocessing["registered_content_summary"]
    assert projected["scope"] in {"all_registered", "authorized_registered"}
    assert projected["checkout_candidates"] == 1
    assert projected.get("source_index_current_files") is None


def test_live_http_refreshes_when_repository_scope_changes(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    rows = [{"root": str(root), "status": "queued", "paused": False} for root in (first, second)]
    monkeypatch.setattr(app.preprocessor, "status", lambda: {"success": True, "projects": rows})
    monkeypatch.setitem(app.config["security"], "allowed_roots", [str(first)])

    def read():
        with urlopen(base + "/api/live/status?light=1", timeout=20) as response:
            return json.load(response)["preprocessing"]

    initial = read()
    assert [row["root"] for row in initial["projects"]] == [str(first)]
    monkeypatch.setitem(app.config["security"], "allowed_roots", [str(second)])
    changed = read()
    assert [row["root"] for row in changed["projects"]] == [str(second)]
    assert changed["status_counts"] == {"queued": 1}
