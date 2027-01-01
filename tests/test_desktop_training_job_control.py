import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.desktop_dispatch import dispatch


def test_training_job_list_is_bounded_and_excludes_private_data(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    store.save_job("job-one", {"private": "recipe"}, "a" * 64, "queued")
    assert store.list_training_jobs() == [
        {"job_id": "job-one", "state": "queued", "revision": 1, "control_request": None}
    ]
    store.save_job("job-one", {"private": "recipe"}, "a" * 64, "running", expected_revision=1)
    store.request_job_control("job-one", "pause", expected_revision=2)
    assert store.list_training_jobs() == [
        {"job_id": "job-one", "state": "running", "revision": 3, "control_request": "pause"}
    ]
    with pytest.raises(ValueError):
        store.list_training_jobs(limit=True)


def test_training_job_control_requires_confirmation_and_revision():
    class Bridge:
        def __init__(self):
            self.calls = []

        def checked_post(self, control, route, payload):
            self.calls.append((route, payload))
            return {"success": True}

    bridge = Bridge()
    valid = {"job_id": "job-one", "revision": 2, "operation": "pause", "confirmed": True}
    for change in ({"confirmed": False}, {"revision": True}, {"revision": 0},
                   {"job_id": "../x"}, {"operation": "run"}):
        with pytest.raises(ValueError):
            dispatch(bridge, None, {"op": "training_job_control", "args": {**valid, **change}})
    assert not bridge.calls
    dispatch(bridge, None, {"op": "training_job_control", "args": valid})
    assert bridge.calls == [("/api/model-training/control", {
        "job_id": "job-one", "expected_revision": 2, "operation": "pause",
    })]
