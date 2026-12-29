"""Public reason sync/async admission uses one exact input contract."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.app_runtime import AppRuntimeMixin
from local_ai_hub.http_api_post import HttpPostHelpersMixin
from local_ai_hub.service_delegation import ServiceDelegationMixin


BAD = [
    ({}, "empty_reason_input"),
    ({"problem": ""}, "empty_reason_input"),
    ({"problem": " \u001c\u0085\u00a0\u2000\r\n"}, "empty_reason_input"),
    ({"problem": None}, "invalid_reason_input"),
    ({"problem": 42}, "invalid_reason_input"),
    ({"problem": False}, "invalid_reason_input"),
    ({"problem": []}, "invalid_reason_input"),
    ({"problem": {"text": "synthetic"}}, "invalid_reason_input"),
    ({"task": "retired alias"}, "invalid_reason_input"),
    ({"problem": "valid", "task": ""}, "invalid_reason_input"),
    ({"problem": "valid", "task": None}, "invalid_reason_input"),
]
VALID = "  Explain the synthetic result.\r\nčíslo  "


def _fixture(monkeypatch):
    delegates = []
    queued = []
    history_reads = []
    replies = []

    def delegate(payload, **kwargs):
        delegates.append((dict(payload), kwargs))
        return {"success": True, "text": "Synthetic response."}

    def submit(action, payload):
        queued.append((action, dict(payload)))
        return {"success": True, "state": "queued", "job_id": "fixture"}

    def estimate(path):
        history_reads.append(path)
        return {"samples": 20, "p95_duration_ms": 100}

    owner = SimpleNamespace(config={}, delegate=delegate)
    owner.reason = lambda args, **kwargs: ServiceDelegationMixin.reason(owner, args, **kwargs)
    app = SimpleNamespace(config={}, services=owner,
                          async_jobs=SimpleNamespace(ACTIONS={"reason"}, submit=submit),
                          telemetry=SimpleNamespace(http_latency_estimate=estimate))
    monkeypatch.setattr(http_server, "APP", app)
    router = SimpleNamespace(headers={}, _send=lambda status, receipt: replies.append((status, receipt)))
    return owner, router, delegates, queued, history_reads, replies


def _assert_rejected(status, receipt, code):
    assert status == 400 == receipt["status_code"]
    assert receipt["success"] is False
    assert receipt["terminal"] is True and receipt["retryable"] is False
    assert receipt["operation_not_started"] is True and receipt["outcome_unknown"] is False
    assert receipt["error_code"] == code
    assert "problem" in receipt["error"] or "reason" in receipt["error"]


@pytest.mark.parametrize(("bad", "code"), BAD)
@pytest.mark.parametrize("delivery", ({}, {"delivery": "sync"}, {"delivery": "async"},
                                     {"delivery": "auto", "latency_budget_ms": 1},
                                     {"delivery": "sync", "conversation": True}))
def test_invalid_public_reason_fails_before_queue_or_model(monkeypatch, bad, code, delivery):
    owner, router, delegates, queued, history_reads, replies = _fixture(monkeypatch)
    payload = {**bad, **delivery}
    before = dict(payload)
    # This is the actual common HTTP helper invoked before sync/async branch selection.
    status, receipt = HttpPostHelpersMixin._async_delivery(router, "/api/reason", payload)
    _assert_rejected(status, receipt, code)
    assert payload == before
    assert delegates == queued == history_reads == []
    # Direct service and sync route independently retain the same exact receipt.
    direct = owner.reason(payload)
    _assert_rejected(*http_server._api_result_http_response(direct), code)
    HttpPostHelpersMixin._handle_post_cancellable_task_service(router, payload, route_ids=("post_reason_1",))
    _assert_rejected(*replies.pop(), code)
    assert direct == receipt
    assert delegates == queued == history_reads == []


@pytest.mark.parametrize("delivery", ({}, {"delivery": "sync"},
                                     {"delivery": "sync", "conversation": True}))
def test_valid_sync_reason_preserves_raw_text(monkeypatch, delivery):
    owner, router, delegates, queued, history_reads, replies = _fixture(monkeypatch)
    payload = {"problem": VALID, "context": "Synthetic context.", **delivery}
    before = dict(payload)
    assert HttpPostHelpersMixin._async_delivery(router, "/api/reason", payload) is None
    HttpPostHelpersMixin._handle_post_cancellable_task_service(router, payload, route_ids=("post_reason_1",))
    assert replies == [(200, {"success": True, "text": "Synthetic response."})]
    assert len(delegates) == 1 and delegates[0][0]["task"] == VALID
    assert delegates[0][0]["task_type"] == "reasoning"
    assert delegates[0][0]["operation"] == "reason"
    assert "problem" not in delegates[0][0]
    assert payload == before
    assert queued == history_reads == []


@pytest.mark.parametrize("delivery", ({"delivery": "async"}, {"delivery": "auto", "latency_budget_ms": 1}))
def test_valid_async_reason_preserves_raw_text_and_internal_job_contract(monkeypatch, delivery):
    owner, router, delegates, queued, history_reads, replies = _fixture(monkeypatch)
    payload = {"problem": VALID, "context": "Synthetic context.", **delivery}
    before = dict(payload)
    status, receipt = HttpPostHelpersMixin._async_delivery(router, "/api/reason", payload)
    assert status == 200 and receipt["success"] is True and receipt["delivery"]["mode"] == "async"
    assert len(queued) == 1
    assert queued[0][0] == "reason" and queued[0][1]["task"] == VALID
    assert queued[0][1]["problem"] == VALID
    assert payload == before and delegates == []
    assert history_reads == (["/api/reason"] if delivery["delivery"] == "auto" else [])

    # Internal durable jobs still use task (not the public reason problem parameter).
    internal = {"action": "submit", "job_action": "reason", "task": VALID, "context": "Synthetic context."}
    assert HttpPostHelpersMixin._async_delivery(router, "/api/async-jobs", internal) is None
    HttpPostHelpersMixin._handle_post_async_jobs(router, internal)
    assert replies[-1][0] == 200 and queued[-1] == ("reason", internal)
    assert len(queued) == 2 and delegates == []
    # Invoke the actual admitted worker transformation against a fake service only.
    # No worker process, durable storage, or real queue is constructed.
    result = AppRuntimeMixin._execute_async_task_admitted(SimpleNamespace(config={}, services=owner),
                                                         "reason", internal)
    assert result["success"] is True
    assert len(delegates) == 1 and delegates[0][0]["task"] == VALID
    assert delegates[0][0]["task_type"] == "reasoning"
    assert "problem" not in delegates[0][0]


def test_other_delivery_route_is_unchanged(monkeypatch):
    _, router, delegates, queued, _, _ = _fixture(monkeypatch)
    payload = {"task": "another operation", "delivery": "async"}
    status, receipt = HttpPostHelpersMixin._async_delivery(router, "/api/delegate", payload)
    assert status == 200 and receipt["success"] is True
    assert queued == [("delegate", {"task": "another operation"})] and delegates == []
