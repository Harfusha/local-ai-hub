import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.delivery import decide_delivery
from local_ai_hub.mcp_lifecycle_contracts import task_delivery_contract
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub import http_server


def test_async_delivery_docs_match_supported_actions_and_cold_start_rules():
    docs = Path(__file__).resolve().parents[1] / "docs"
    http = (docs / "HTTP_API.md").read_text(encoding="utf-8")
    contract = task_delivery_contract()

    action_list = re.search(r"Direct `submit` job_action accepts (.+?);", contract)
    assert action_list is not None
    actions = re.findall(r"`([^`]+)`", action_list.group(1))
    assert actions == sorted(AsyncJobManager.ACTIONS)

    assert "at least ten observations" in http
    assert "sparse history stays inline" in contract
    assert "fewer than five samples" in contract
    assert "`cold_start_review_diff`" in http and "`cold_start_rag_index`" in contract
    assert ("`POST /api/review/diff` defaults to `delivery=sync` for deterministic AST mode, "
            "and to `delivery=auto` otherwise with a 20-second latency budget") in http
    assert "`POST /api/rag/index` defaults to `delivery=auto` with a 30-second latency budget" in http
    assert "explicit `delivery=sync` remains synchronous" in http


def test_install_and_update_prompts_link_async_and_conversation_contracts():
    docs = Path(__file__).resolve().parents[1] / "docs"
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        assert "(MCP_AND_AGENTS.md)" in (docs / name).read_text(encoding="utf-8")

    mcp = (docs / "MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    assert "(HTTP_API.md)" in mcp and "(PYTHON_SDK.md)" in mcp
    assert "`status`, bounded `wait`, `result` or `cancel`" in mcp

    contract = task_delivery_contract()
    for path in (
        "/api/delegate",
        "/api/reason",
        "/api/review",
        "/api/review/diff",
        "/api/second-opinion",
        "/api/compress",
        "/api/route",
        "/api/delegate/batch",
        "/api/rag/index",
    ):
        assert f"`{path}`" in contract

    http = (docs / "HTTP_API.md").read_text(encoding="utf-8")
    for phrase in (
        "`review.max_queue_age_ms`",
        "`POST /api/delegate` and `POST /api/reason`",
        "`POST /api/conversations/continue`",
        "12 user turns",
        "56,000 tokens",
        "900 seconds idle TTL, 1,800 seconds active TTL",
        "not recovered after restart",
    ):
        assert phrase in http

    sdk = (docs / "PYTHON_SDK.md").read_text(encoding="utf-8")
    for phrase in (
        "`POST /api/async-jobs`",
        "`submit_async_job`",
        "`job_action`",
        "`request_id`",
        "`job_id`",
        "`timeout_seconds`",
        "`continue_conversation`",
        "`POST /api/conversations/continue`",
    ):
        assert phrase in sdk


def test_mcp_task_description_exposes_async_and_conversation_contracts():
    contract = task_delivery_contract()
    for phrase in (
        "`POST /api/async-jobs`",
        "`local_ai_task(action=submit|status|wait|result|cancel, ...)`",
        "`HubClient.submit_async_job`",
        "job_action",
        "request_id",
        "job_id",
        "timeout_seconds",
        "`/api/delegate/batch`",
        "`delivery=auto`",
        "`review.max_queue_age_ms`",
        "`cold_start_review_diff`",
        "`cold_start_rag_index`",
        "defaults to `auto` with a 30-second latency budget",
        "explicit `delivery=sync` stays inline",
        "body `request_id` is the job idempotency key",
        "Retryable async queue rejection maps to HTTP 429",
        "`speculative_lint`",
        "`X-LocalAI-Request-ID`",
        "12 turns",
        "`model_conversations.max_prompt_tokens`",
        "default 56,000",
        "900/1,800 seconds",
        "capacity 1,000",
        "lost on restart",
        "conversation_id=..., task=..., context=...",
        "artifact_id",
        "expires_at",
        "259,200 seconds",
        "wait_timeout_seconds",
        "cancel_requested=true",
        "replay-safe actions",
        "terminal `outcome_unknown`",
        "HubClient.continue_conversation",
        "POST /api/conversations/continue",
    ):
        assert phrase in contract
def test_auto_delivery_uses_async_when_observed_p95_exceeds_budget():
    decision = decide_delivery("auto", latency_budget_ms=5_000, observed_p95_ms=5_001, samples=20)

    assert decision == {
        "mode": "async",
        "reason": "p95_latency_budget_exceeded",
        "observed_p95_ms": 5_001.0,
        "samples": 20,
    }


def test_auto_delivery_uses_p99_to_avoid_known_long_tail():
    decision = decide_delivery(
        "auto", latency_budget_ms=30_000, observed_p95_ms=24_298,
        observed_p99_ms=120_012, samples=53,
    )

    assert decision == {
        "mode": "async",
        "reason": "p99_latency_budget_exceeded",
        "observed_p95_ms": 24_298.0,
        "observed_p99_ms": 120_012.0,
        "samples": 53,
    }


def test_auto_delivery_ignores_unstable_p99_with_fewer_than_twenty_samples():
    decision = decide_delivery(
        "auto", latency_budget_ms=30_000, observed_p95_ms=24_298,
        observed_p99_ms=120_012, samples=19,
    )

    assert decision["mode"] == "sync"
    assert decision["reason"] == "p95_within_latency_budget"


def test_auto_delivery_stays_sync_without_enough_history():
    decision = decide_delivery("auto", latency_budget_ms=5_000, observed_p95_ms=9_000, samples=3)

    assert decision["mode"] == "sync"
    assert decision["reason"] == "insufficient_latency_history"


def test_sync_is_default_even_when_tail_is_high():
    decision = decide_delivery("sync", latency_budget_ms=1, observed_p95_ms=9_000, samples=100)

    assert decision["mode"] == "sync"
    assert decision["reason"] == "sync_requested"


def test_http_latency_estimate_uses_bounded_endpoint_history(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(action="/api/reason", duration_ms=100, stage="sync_completed", success=True, status_code=200)
        store.record_http(action="/api/reason", duration_ms=200, stage="sync_completed", success=True, status_code=200)
        store.flush(1)
        assert store.http_latency_estimate("/api/reason") == {
            "samples": 2, "p95_duration_ms": 200.0, "p99_duration_ms": 200.0,
        }
    finally:
        store.close()


def test_async_delivery_maps_reason_payload_to_the_existing_job_contract(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 12, "p95_duration_ms": 9_000}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-1", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, response = handler._async_delivery(
        "/api/reason", {"delivery": "auto", "latency_budget_ms": 5_000, "problem": "find cause", "context": "facts"}
    )

    assert status == 200
    assert response["delivery"]["reason"] == "p95_latency_budget_exceeded"
    assert submitted == {"action": "reason", "payload": {"problem": "find cause", "context": "facts", "task": "find cause"}}


def test_async_delivery_maps_review_diff_to_durable_review_job(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 20, "p95_duration_ms": 70_000}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-review", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, response = handler._async_delivery(
        "/api/review/diff",
        {
            "delivery": "auto",
            "latency_budget_ms": 5_000,
            "instructions": "find defects",
            "root": "C:/repo",
            "diff": "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n # Title\n+Description\n",
        },
    )

    assert status == 200
    assert response["job_id"] == "job-review"
    assert submitted == {
        "action": "review_diff",
        "payload": {
            "instructions": "find defects",
            "root": "C:/repo",
            "diff": "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n # Title\n+Description\n",
            "_async_job": True,
        },
    }


def test_cold_start_review_diff_auto_delivery_is_async(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 0, "p95_duration_ms": 0}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-cold-review", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, response = handler._async_delivery(
        "/api/review/diff",
        {"delivery": "auto", "latency_budget_ms": 30_000, "instructions": "find defects"},
    )

    assert status == 200
    assert response["job_id"] == "job-cold-review"
    assert submitted["action"] == "review_diff"


def test_review_diff_defaults_to_auto_and_defers_slow_history_but_keeps_explicit_sync(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 69, "p95_duration_ms": 900_236, "p99_duration_ms": 900_402}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-review-diff", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()
        config = {}

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}

    status, response = handler._async_delivery(
        "/api/review/diff", {"instructions": "find defects", "context": "large diff"}
    )

    assert status == 200
    assert response["job_id"] == "job-review-diff"
    assert response["delivery"]["mode"] == "async"
    assert submitted["action"] == "review_diff"
    assert submitted["payload"]["_async_job"] is True

    submitted.clear()
    assert handler._async_delivery(
        "/api/review/diff", {"delivery": "sync", "instructions": "find defects", "context": "diff"}
    ) is None
    assert submitted == {}


def test_review_endpoint_automatically_defers_over_budget_latency(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 24, "p95_duration_ms": 28_197}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-review", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()
        config = {}

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}

    status, response = handler._async_delivery("/api/review", {"instructions": "review this", "code": "source"})

    assert status == 200
    assert response["job_id"] == "job-review"
    assert response["delivery"]["reason"] == "p95_latency_budget_exceeded"
    assert submitted == {
        "action": "review",
        "payload": {"instructions": "review this", "code": "source", "task": "review this", "context": "source"},
    }


def test_review_diff_auto_delivery_defers_on_long_tail_latency(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 53, "p95_duration_ms": 24_298, "p99_duration_ms": 120_012}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-review-tail", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()
        config = {}

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}

    status, response = handler._async_delivery(
        "/api/review/diff",
        {"delivery": "auto", "latency_budget_ms": 30_000, "instructions": "find defects", "context": "large diff"},
    )

    assert status == 200
    assert response["job_id"] == "job-review-tail"
    assert response["delivery"]["reason"] == "p99_latency_budget_exceeded"
    assert submitted == {
        "action": "review_diff",
        "payload": {"instructions": "find defects", "context": "large diff", "_async_job": True},
    }


def test_cold_start_rag_index_auto_delivery_uses_durable_job(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 8, "p95_duration_ms": 0}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-rag-index", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, response = handler._async_delivery(
        "/api/rag/index",
        {
            "delivery": "auto",
            "latency_budget_ms": 30_000,
            "root": "C:/project",
            "workspace": "workspace-1",
        },
    )

    assert status == 200
    assert response["job_id"] == "job-rag-index"
    assert response["delivery"]["reason"] == "cold_start_rag_index"
    assert submitted == {
        "action": "rag_index",
        "payload": {"root": "C:/project", "workspace": "workspace-1"},
    }


def test_rag_index_defaults_to_bounded_async_delivery_but_keeps_explicit_sync(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 0, "p95_duration_ms": 0}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-default-rag", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}

    status, response = handler._async_delivery(
        "/api/rag/index", {"root": "C:/project", "workspace": "workspace-1"}
    )

    assert status == 200
    assert response["job_id"] == "job-default-rag"
    assert response["delivery"] == {"mode": "async", "reason": "cold_start_rag_index"}
    assert submitted == {
        "action": "rag_index",
        "payload": {"root": "C:/project", "workspace": "workspace-1"},
    }

    submitted.clear()
    assert handler._async_delivery(
        "/api/rag/index",
        {"delivery": "sync", "root": "C:/project", "workspace": "workspace-1"},
    ) is None
    assert submitted == {}

    class _SlowTelemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 12, "p95_duration_ms": 30_001}

    http_server.APP.telemetry = _SlowTelemetry()
    status, response = handler._async_delivery(
        "/api/rag/index", {"root": "C:/project", "workspace": "workspace-1"}
    )
    assert status == 200
    assert response["delivery"] == {
        "mode": "async",
        "reason": "p95_latency_budget_exceeded",
        "observed_p95_ms": 30_001.0,
        "samples": 12,
    }


@pytest.mark.parametrize("age", [None, 0, 100])
def test_review_queue_limit_does_not_block_rag_or_invent_age(monkeypatch, age):
    estimate = {"samples": 20, "p95_duration_ms": 31_000}
    if age is not None:
        estimate["queue_age_ms"] = age
    app = SimpleNamespace(
        config={"review": {"max_queue_age_ms": 50}},
        telemetry=SimpleNamespace(http_latency_estimate=lambda path: estimate),
        async_jobs=SimpleNamespace(submit=lambda *_: {"success": True, "job_id": "job1", "state": "queued"}),
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    status, result = handler._async_delivery("/api/rag/index", {"root": "C:/project"})
    assert status == 200 and result["job_id"] == "job1"
    if age is None:
        assert "queue_age_ms" not in result["delivery"]
    else:
        assert result["delivery"]["queue_age_ms"] == age
    if age == 100:
        status, result = handler._async_delivery("/api/rag/index", {"root": "C:/project", "max_queue_age_ms": 50})
        assert status == 503 and result["delivery"]["reason"] == "queue_age_budget_exceeded"
        status, result = handler._async_delivery("/api/review/diff", {"context": "diff"})
        assert status == 503 and result["delivery"]["reason"] == "queue_age_budget_exceeded"


def test_missing_history_keeps_cold_start_and_respects_caller_limit(monkeypatch):
    calls = []

    def unavailable(path):
        raise TimeoutError("history unavailable")

    def submit(action, payload):
        calls.append(action)
        return {"success": True, "job_id": "job1", "state": "queued"}

    app = SimpleNamespace(telemetry=SimpleNamespace(http_latency_estimate=unavailable),
                          async_jobs=SimpleNamespace(submit=submit))
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    payload = {"root": "C:/project"}
    status, result = handler._async_delivery("/api/rag/index", payload)
    assert status == 200 and result["delivery"]["reason"] == "cold_start_rag_index"
    status, result = handler._async_delivery("/api/rag/index", {
        **payload, "queue_age_ms": 200, "max_queue_age_ms": 100,
    })
    assert status == 503 and result["delivery"]["reason"] == "queue_age_budget_exceeded"
    assert calls == ["rag_index"]


def test_async_delivery_keeps_journal_header_separate_from_body_idempotency(monkeypatch):
    submitted = {}

    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 0, "p95_duration_ms": 0}

    class _Jobs:
        def submit(self, action, payload):
            submitted.update(action=action, payload=payload)
            return {"success": True, "job_id": "job-request-id", "state": "queued"}

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {"X-LocalAI-Request-ID": "journal-id"}

    status, response = handler._async_delivery(
        "/api/rag/index",
        {"root": "C:/project", "workspace": "workspace-1", "request_id": "body-idempotency-id"},
    )

    assert status == 200
    assert response["job_id"] == "job-request-id"
    assert submitted["payload"]["request_id"] == "body-idempotency-id"


@pytest.mark.parametrize(("reply", "event", "status"), [
    ({"success": True, "state": "queued", "job_id": "job1"}, "async_job_submitted", 200),
    ({"success": True, "state": "running", "job_id": "job1", "coalesced": True}, "async_job_coalesced", 200),
    ({"success": False, "state": "cancelled", "job_id": "job1", "idempotent_replay": True}, "async_job_replayed", 409),
    ({"success": False, "state": "rejected", "retryable": True}, "async_job_rejected", 429),
    ({"success": False, "state": "conflict", "job_id": "other"}, "async_job_rejected", 409),
])
def test_async_delivery_trace_reflects_actual_admission(monkeypatch, reply, event, status):
    events, links = [], []
    traces = SimpleNamespace(
        event=lambda trace, name, data: events.append(name),
        link=lambda trace, async_job_id: links.append(async_job_id),
    )
    app = SimpleNamespace(async_jobs=SimpleNamespace(submit=lambda *_: dict(reply)), debug_traces=traces)
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    handler._debug_trace_id = "trace"
    code, response = handler._async_delivery("/api/reason", {"delivery": "async", "problem": "sample"})
    assert code == status and response["success"] is reply["success"]
    assert events == [event]
    assert links == ([] if event == "async_job_rejected" else ["job1"])


def test_async_delivery_trace_failure_preserves_admission(monkeypatch):
    def unavailable(*args, **kwargs):
        raise TimeoutError("trace write timed out")

    receipt = {"success": True, "state": "queued", "job_id": "job1"}
    app = SimpleNamespace(async_jobs=SimpleNamespace(submit=lambda *_: dict(receipt)),
                          debug_traces=SimpleNamespace(link=unavailable, event=unavailable))
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    handler._debug_trace_id = "trace"
    code, result = handler._async_delivery("/api/reason", {"delivery": "async", "problem": "sample"})
    assert code == 200 and result["job_id"] == "job1"


def test_async_delivery_returns_http_429_for_retryable_queue_rejection(monkeypatch):
    class _Telemetry:
        def http_latency_estimate(self, _action):
            return {"samples": 0, "p95_duration_ms": 0}

    class _Jobs:
        def submit(self, _action, _payload):
            return {
                "success": False,
                "state": "rejected",
                "retryable": True,
                "error": "async job queue is full",
            }

    class _App:
        telemetry = _Telemetry()
        async_jobs = _Jobs()

    monkeypatch.setattr(http_server, "APP", _App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, response = handler._async_delivery(
        "/api/rag/index", {"root": "C:/project", "workspace": "workspace-1"}
    )

    assert status == 429
    assert response["status_code"] == 429
    assert response["state"] == "rejected"
    assert response["retryable"] is True
    assert response["delivery"]["reason"] == "cold_start_rag_index"

def test_docset_index_uses_durable_rag_job_with_named_workspace(monkeypatch):
    submitted = []

    class Jobs:
        def submit(self, action, payload):
            submitted.append((action, payload))
            return {"success": True, "job_id": "job-docset", "state": "queued"}

    class Telemetry:
        def http_latency_estimate(self, _path):
            return {"samples": 0}

    class App:
        config = {}
        async_jobs = Jobs()
        telemetry = Telemetry()

    monkeypatch.setattr(http_server, "APP", App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    status, result = handler._async_delivery("/api/rag/docset/index", {
        "name": "Developer Docs", "root": "C:/project", "delivery": "async",
        "workspace": "ignored",
    })
    assert status == 200 and result["job_id"] == "job-docset"
    assert submitted == [("rag_index", {"root": "C:/project", "workspace": "docset:developer_docs"})]
    assert handler._async_delivery("/api/rag/docset/index", {
        "name": "Developer Docs", "delivery": "sync",
    }) is None
    status, result = handler._async_delivery("/api/rag/docset/index", {"delivery": "async"})
    assert status == 400 and result["terminal"] is True
    status, result = handler._async_delivery("/api/rag/docset/index", {
        "name": "Developer Docs", "root": "C:/project",
    })
    assert status == 200 and result["delivery"]["reason"] == "cold_start_rag_index"
    assert submitted[-1] == ("rag_index", {"root": "C:/project", "workspace": "docset:developer_docs"})
    assert len(submitted) == 2
