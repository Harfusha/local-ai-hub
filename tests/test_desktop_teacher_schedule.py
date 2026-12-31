import pytest

from tools.desktop_dispatch import dispatch


def test_teacher_schedule_requires_confirmation_and_supported_task():
    class Bridge:
        def __init__(self):
            self.calls = []

        def checked_post(self, control, route, payload):
            self.calls.append((route, payload))
            return {"success": True}

    bridge = Bridge()
    for args in ({"confirmed": False, "task": "decision"},
                 {"confirmed": True, "task": "unknown"},
                 {"confirmed": True, "task": "decision", "limit": 16}):
        with pytest.raises(ValueError):
            dispatch(bridge, None, {"op": "training_teacher_schedule", "args": args})
    assert not bridge.calls
    for task in ("decision", "embedding", "preprocessing"):
        assert dispatch(bridge, None, {
            "op": "training_teacher_schedule", "args": {"confirmed": True, "task": task},
        })["success"]
        assert bridge.calls[-1] == ("/api/model-training/teacher/run", {
            "action": "schedule_next", "limit": 1, "offset": 0, "task": task,
        })
