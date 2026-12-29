import sqlite3

from local_ai_hub import preprocess_project_page as page
from local_ai_hub import preprocess_status
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


def test_status_interrupt_preserves_only_known_registration(monkeypatch, tmp_path):
    root = str(tmp_path)
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(root, 1.0),), True, "a" * 64)
    reads = []

    def registry(*_args):
        reads.append(True)
        return snapshot

    def interrupted(*_args, **_kwargs):
        error = sqlite3.OperationalError("interrupted")
        error.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
        raise error

    monkeypatch.setattr(page, "_authorized_snapshot", registry)
    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", interrupted)
    status, result = page.preprocessing_projects_page(object(), config={}, offset=0, limit=8, revision=None)
    assert status == 200 and len(reads) == 2
    assert result["projects"] == [{"root": root, "status": "unknown", "status_read_complete": False}]
    assert result["inventory_revision"] == "a" * 64
    scoped = page.scope_live_preprocessing(result, {}, deadline=float("inf"), authorized_projects=True)
    assert scoped["status_read_complete"] is False
    assert scoped["queue_summary"]["running_slots"] is None
    assert scoped["queue_summary"]["registered_projects"] == 1
    assert scoped["activity_snapshot"]["state"] == "unknown"


def test_degraded_page_still_rejects_changed_registration(monkeypatch, tmp_path):
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(str(tmp_path), 1.0),), True, "a" * 64)
    changed = RegisteredProjectSnapshot(1, snapshot.rows, True, "b" * 64)
    snapshots = iter((snapshot, changed))
    monkeypatch.setattr(page, "_authorized_snapshot", lambda *_args: next(snapshots))
    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError()))
    status, result = page.preprocessing_projects_page(object(), config={}, offset=0, limit=8, revision=None)
    assert status == 409 and result["error_code"] == "inventory_changed"
