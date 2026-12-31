import pytest

from tools.desktop_dispatch import dispatch


def test_teacher_control_fences_and_confirms_each_operation():
    class Bridge:
        def __init__(self):
            self.calls = []

        def checked_post(self, control, route, payload):
            self.calls.append((route, payload))
            return {"success": True}

    bridge = Bridge()
    valid = {"queue_id": "a" * 32, "revision": 3, "operation": "pause", "confirmed": True}
    for change in ({"confirmed": False}, {"revision": True}, {"revision": 0},
                   {"queue_id": "../x"}, {"operation": "run"}, {"extra": 1}):
        with pytest.raises(ValueError):
            dispatch(bridge, None, {"op": "training_teacher_control", "args": {**valid, **change}})
    assert not bridge.calls
    dispatch(bridge, None, {"op": "training_teacher_control", "args": valid})
    assert bridge.calls == [("/api/model-training/teacher/queue", {
        "action": "control", "queue_id": "a" * 32, "expected_revision": 3,
        "operation": "pause", "confirm": "pause",
    })]
