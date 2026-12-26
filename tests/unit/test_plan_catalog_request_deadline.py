import time

from local_ai_hub import registered_plan_catalog as catalog
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.registered_project_snapshot import RegisteredProjectSnapshot


def test_catalog_snapshot_respects_parent_deadline(monkeypatch):
    deadlines = []

    def snapshot(*args, deadline):
        deadlines.append(deadline)
        return RegisteredProjectSnapshot(0, (), True, "a" * 64)

    monkeypatch.setattr(catalog, "registered_project_roots", snapshot)
    before = time.monotonic()
    with deadline_scope(MonotonicDeadline(0.5)):
        status, _ = catalog.build_plan_catalog({}, object())
    assert status == 200
    assert before < deadlines[0] <= before + 0.6


def test_expired_catalog_does_not_read_registry(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("expired request started registry read")

    monkeypatch.setattr(catalog, "registered_project_roots", unexpected)
    with deadline_scope(MonotonicDeadline(0)):
        status, result = catalog.build_plan_catalog({}, object())
    assert status == 408 and result["operation_not_started"]
