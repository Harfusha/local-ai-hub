import time

from local_ai_hub import preprocess_project_page as pages
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


def test_live_status_reuses_authorized_snapshot_and_rechecks(monkeypatch):
    rows = tuple(RegisteredProjectRow(f"/project/{i}", 1.0) for i in range(25))
    snapshot = RegisteredProjectSnapshot(len(rows), rows, True, "a" * 64)
    reads = []

    def read(_preprocessor, _config, _deadline):
        reads.append(True)
        return snapshot

    def derive(_preprocessor, *, selected_roots, **_kwargs):
        return {"success": True, "projects": [{"root": root, "status": "queued"} for root in selected_roots],
                "queue_summary": {}}

    monkeypatch.setattr(pages, "_authorized_snapshot", read)
    monkeypatch.setattr("local_ai_hub.preprocess_status._derive_preprocess_status", derive)
    status, result = pages.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 10)
    assert status == 200 and result["scope_complete"] is True
    assert len(result["projects"]) == len(rows)
    assert len(reads) == 2  # Initial authorization and final publication check.


def test_live_status_discards_data_when_final_authorization_changes(monkeypatch):
    rows = tuple(RegisteredProjectRow(f"/project/{i}", 1.0) for i in range(9))
    snapshots = iter((RegisteredProjectSnapshot(len(rows), rows, True, "a" * 64),
                      RegisteredProjectSnapshot(0, (), True, "b" * 64)))

    def derive(_preprocessor, *, selected_roots, **_kwargs):
        return {"success": True, "projects": [{"root": root, "status": "queued"} for root in selected_roots],
                "queue_summary": {}}

    monkeypatch.setattr(pages, "_authorized_snapshot", lambda *_args: next(snapshots))
    monkeypatch.setattr("local_ai_hub.preprocess_status._derive_preprocess_status", derive)
    status, result = pages.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 10)
    assert status == 409 and result["error_code"] == "inventory_changed"
    assert result["projects"] == [] and result["scope_complete"] is False
