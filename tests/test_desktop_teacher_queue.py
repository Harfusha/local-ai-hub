import pytest

from tools.desktop_dispatch_teacher_queue import dispatch_teacher_queue


def test_inventory_and_control_use_only_the_bounded_queue_endpoint(monkeypatch):
    calls = []

    def post(control, route, payload, timeout):
        calls.append((route, payload, timeout))
        return {"success": True}

    monkeypatch.setattr("tools.desktop_dispatch_models._result_post", post)
    base = {"action": "teacher_queue", "confirmed": True}
    assert dispatch_teacher_queue(None, {**base, "queue_action": "list"})["success"]
    control = {**base, "queue_action": "control", "queue_id": "a" * 32,
               "operation": "pause", "expected_revision": 2, "confirm": "pause"}
    assert dispatch_teacher_queue(None, control)["success"]
    assert calls == [
        ("/api/model-training/teacher/queue", {"action": "list", "limit": 25, "offset": 0}, 30.0),
        ("/api/model-training/teacher/queue", {"action": "control", "queue_id": "a" * 32,
         "operation": "pause", "expected_revision": 2, "confirm": "pause"}, 30.0),
    ]
    for changed in ({"confirm": "cancel"}, {"expected_revision": True}, {"extra": 1}, {"queue_id": "../x"}):
        with pytest.raises(ValueError):
            dispatch_teacher_queue(None, {**control, **changed})
    assert len(calls) == 2


def test_unknown_outcome_is_returned_without_replay(monkeypatch):
    calls = []
    def post(*args, **kwargs):
        calls.append(1)
        return {"success": False, "outcome_unknown": True}
    monkeypatch.setattr("tools.desktop_dispatch_models._result_post", post)
    result = dispatch_teacher_queue(None, {"action": "teacher_queue", "confirmed": True,
        "queue_action": "control", "queue_id": "b" * 32, "operation": "cancel",
        "expected_revision": 1, "confirm": "cancel"})
    assert result["outcome_unknown"] and len(calls) == 1
