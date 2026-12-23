import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize("operation", ["delegate", "delegate_profile", "second_opinion", "speculative_draft"])
@pytest.mark.parametrize("source", ["explicit", "request"])
def test_cancelled_delegation_does_not_prepare_or_dispatch(operation, source):
    service = ServiceDelegationMixin()
    service._resolve_local_task_project = lambda *_: pytest.fail("project lookup started")
    service._generate = lambda *_a, **_kw: pytest.fail("model started")
    stop = threading.Event()
    stop.set()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(stop if source == "request" else None)
    try:
        result = getattr(service, operation)({"task": "inspect"}, **({"cancel_event": stop} if source == "explicit" else {}))
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["cancelled"] is True
    assert not result.get("success")


def test_cancellation_during_evidence_lookup_skips_laya(tmp_path):
    service = ServiceDelegationMixin()
    stop = threading.Event()
    service.laya_advisory_available = lambda: True
    service._available_laya_model_route_options = lambda *_a, **_kw: ["fast", "smart"]
    service.evaluate_laya_advisory = lambda *_a, **_kw: pytest.fail("advisory model started")

    def get_many(ids, **_kwargs):
        stop.set()
        return [{"success": True, "evidence_id": ids[0], "root": str(tmp_path.resolve()), "stale": False}]

    service.evidence_store = SimpleNamespace(get_many=get_many)
    result = service._request_laya_model_route(
        {"root": str(tmp_path), "evidence_ids": ["ev-test"]},
        {"task_type": "code", "complexity": "fast"}, "inspect", "", cancel_event=stop,
    )
    assert result is None


def test_cancellation_during_advice_stops_main_generation():
    service = ServiceDelegationMixin()
    stop = threading.Event()
    service._resolve_local_task_project = lambda *_a: (None, "", "", "")
    service.router = SimpleNamespace(
        classify=lambda *_a: {"task_type": "code", "complexity": "fast"},
        apply_model_override=lambda route, _model: route,
    )
    service._resident_optimize = lambda route, *_a: route

    def advise(*_a, **_kw):
        stop.set()
        return None

    service._request_laya_model_route = advise
    service._generate = lambda *_a, **_kw: pytest.fail("main model started")
    result = service.delegate({"task": "inspect"}, cancel_event=stop)
    assert result["cancelled"] is True
    assert result["operation_not_started"] is True


def test_cancellation_reaches_isolated_advisory_budget(tmp_path):
    from local_ai_hub.auxiliary_execution import check_auxiliary_budget
    from local_ai_hub.request_budget import BudgetExceededError

    service = ServiceDelegationMixin()
    stop = threading.Event()
    observed = []
    service.laya_advisory_available = lambda: True
    service._available_laya_model_route_options = lambda *_a, **_kw: ["fast", "smart"]
    service.evidence_store = SimpleNamespace(get_many=lambda ids, **_kw: [
        {"success": True, "evidence_id": ids[0], "root": str(tmp_path.resolve()), "stale": False}
    ])

    def evaluate(*_a, **_kw):
        stop.set()
        with pytest.raises(BudgetExceededError):
            try:
                check_auxiliary_budget("synthetic worker response")
            finally:
                observed.append(True)
        return "smart"

    service.evaluate_laya_advisory = evaluate
    previous = CURRENT_REQUEST_CANCEL_EVENT.get()
    result = service._request_laya_model_route(
        {"root": str(tmp_path), "evidence_ids": ["ev-test"]},
        {"task_type": "code", "complexity": "fast"}, "inspect", "", cancel_event=stop,
    )
    assert result is None
    assert observed == [True]
    assert CURRENT_REQUEST_CANCEL_EVENT.get() is previous
