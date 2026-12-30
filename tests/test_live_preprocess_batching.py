import time

import pytest

from local_ai_hub import preprocess_project_page as page, preprocess_status
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


@pytest.mark.parametrize("count,expected", [(9, [9]), (101, [100, 1]), (201, [100, 100, 1])])
def test_live_batches_keep_public_page_bound_and_recheck(monkeypatch, count, expected):
    rows = tuple(RegisteredProjectRow(f"C:/project/{i}", 1.0) for i in range(count))
    snapshot = RegisteredProjectSnapshot(count, rows, True, "a" * 64)
    snapshots = []
    batches = []

    def registry(*_args):
        snapshots.append(True)
        return snapshot

    def derive(_pre, *, selected_roots, **kwargs):
        batches.append(len(selected_roots))
        return {"success": True, "projects": [{"root": root, "status": "queued"} for root in selected_roots],
                "status_counts": {"queued": len(selected_roots)}, "queue_summary": {},
                "activity_snapshot": {"state": "unknown"}}

    monkeypatch.setattr(page, "_authorized_snapshot", registry)
    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive)
    code, result = page.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 2)
    assert code == 200 and len(result["projects"]) == count
    assert batches == expected and len(snapshots) == 2
    batches.clear()
    code, result = page.preprocessing_projects_page(object(), config={}, offset=0, limit=100, revision=None)
    assert code == 200 and len(result["projects"]) == 8 and result["next_offset"] == 8
    assert batches == [8]


def test_live_batch_rejects_changed_registration(monkeypatch):
    rows = tuple(RegisteredProjectRow(f"C:/project/{i}", 1.0) for i in range(101))
    snapshots = iter((RegisteredProjectSnapshot(101, rows, True, "a" * 64),
                      RegisteredProjectSnapshot(101, rows, True, "b" * 64)))
    monkeypatch.setattr(page, "_authorized_snapshot", lambda *_args: next(snapshots))
    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", lambda _pre, *, selected_roots, **kwargs: {
        "success": True, "projects": [{"root": root, "status": "queued"} for root in selected_roots],
        "status_counts": {"queued": len(selected_roots)}, "queue_summary": {},
        "activity_snapshot": {"state": "unknown"}})
    code, result = page.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 2)
    assert code == 409 and result["error_code"] == "inventory_changed" and result["projects"] == []
