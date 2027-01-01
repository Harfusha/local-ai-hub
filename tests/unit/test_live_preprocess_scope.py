import time
import json
from urllib.request import urlopen

from local_ai_hub import preprocess_project_page as pages, preprocess_status
from local_ai_hub.preprocess_project_page import scope_live_preprocessing
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot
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


def _serve_inventory(monkeypatch, rows, *, interrupt=None):
    """Use the live reader's real authorization, batching and summary path."""
    entries = tuple(RegisteredProjectRow(row["root"], 1.0) for row in rows)
    snapshot = RegisteredProjectSnapshot(len(entries), entries, True, "a" * 64)
    monkeypatch.setattr(pages, "registered_project_roots", lambda *a, **kw: snapshot)

    def derive(_preprocessor, *, selected_roots, **kwargs):
        if interrupt in selected_roots:
            raise TimeoutError()
        selected = [row for row in rows if row["root"] in selected_roots]
        return {"success": True, "projects": selected, "queue_summary": {}}

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive)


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
    monkeypatch.setitem(app.config["security"], "allowed_roots", [str(root)])
    _serve_inventory(monkeypatch, [{"root": str(root), "status": "queued", "content_coverage": coverage}])
    with urlopen(base + "/api/live/status?light=1", timeout=20) as response:
        preprocessing = json.load(response)["preprocessing"]
    assert preprocessing["status_read_complete"] is True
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
    _serve_inventory(monkeypatch, rows)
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


def test_live_http_reports_only_authorized_recorded_states_during_deferred_checks(
        running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    roots = [tmp_path / name for name in ("queued", "running", "other")]
    for root in roots:
        root.mkdir()
    monkeypatch.setitem(app.config["security"], "allowed_roots", [str(root) for root in roots[:2]])
    _serve_inventory(monkeypatch, [
        {"root": str(root), "status": "unavailable", "filesystem_identity_state": "deferred",
         "paused": False, "recorded_status": state}
        for root, state in zip(roots, ["queued", "running", "error"], strict=True)
    ])
    with urlopen(base + "/api/live/status?light=1", timeout=20) as response:
        result = json.load(response)["preprocessing"]
    assert result["status_read_complete"] is True
    assert result["status_counts"] == {"unavailable": 2}
    queue = result["queue_summary"]
    assert queue["registered_projects"] == 2
    assert queue["recorded_status_counts"] == {"queued": 1, "running": 1}
    assert queue["running_slots"] is None and queue["queued_projects"] is None
    assert result["activity_snapshot"]["executing_projects"] is None
    assert str(roots[-1]) not in repr(result)


def test_light_http_distinguishes_complete_registration_from_partial_read(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    roots = [tmp_path / name for name in ("ready", "delayed")]
    for root in roots:
        root.mkdir()
    monkeypatch.setitem(app.config["security"], "allowed_roots", list(map(str, roots)))
    monkeypatch.setattr(pages, "MAX_LIVE_STATUS_BATCH_SIZE", 1)
    _serve_inventory(monkeypatch, [{"root": str(root), "status": "queued"} for root in roots],
                     interrupt=str(roots[1]))
    with urlopen(base + "/api/live/status?light=1", timeout=20) as response:
        result = json.load(response)["preprocessing"]
    assert result["scope_complete"] is True
    assert result["status_read_complete"] is False
    assert result["queue_summary"]["queued_projects"] is None
    assert result["queue_summary"]["registered_projects"] == 2
    assert result["status_counts"] == {"queued": 1, "unknown": 1}
    known, unknown = result["projects"]
    assert known["root"] == str(roots[0]) and known["status"] == "queued"
    assert unknown["root"] == str(roots[1]) and unknown["status_read_complete"] is False
    assert "files" not in unknown and "phase_progress_pct" not in unknown
