from local_ai_hub.app_status import _mark_stale_activity


def test_stale_snapshot_marks_preprocessing_without_mutating_original():
    original = {"activity_snapshot": {"executing_projects": 2}, "paused": False}
    snapshot = {"snapshot_stale": True, "preprocessing": original, "dependency_status": {}}
    _mark_stale_activity(snapshot)
    assert snapshot["preprocessing"]["stale"] is True
    assert snapshot["preprocessing"]["activity_snapshot"]["executing_projects"] == 2
    assert "stale" not in original


def test_fresh_preprocessing_is_not_marked_stale():
    snapshot = {"preprocessing": {"paused": True}, "dependency_status": {}}
    _mark_stale_activity(snapshot)
    assert "stale" not in snapshot["preprocessing"]


def test_degraded_preprocessing_probe_marks_nested_activity_stale():
    snapshot = {
        "preprocessing": {"activity_snapshot": {"executing_projects": 0}},
        "dependency_status": {"preprocessing.status": {"degraded": True}},
    }
    _mark_stale_activity(snapshot)
    assert snapshot["preprocessing"]["stale"] is True
    assert snapshot["preprocessing"]["activity_snapshot"]["executing_projects"] == 0
