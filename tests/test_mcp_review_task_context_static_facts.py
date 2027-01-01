"""Compiled task context must reach direct review as advisory facts, never as code."""
from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.router import ModelRouter
from local_ai_hub.services import LocalAIServices


CODE = "def sample(value):\n    return value\n"
FACT = "Task evidence: keep literal input invariant."
CONTEXT_ID = "fixture-review-context"
ETAG = "fixture-review-etag"


@pytest.fixture(autouse=True)
def isolated_review_context(monkeypatch):
    from capability_evidence_support import execution_manifest_for_operations
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest",
                        execution_manifest_for_operations((("local_ai_task", "review"),)))


def _fake_review_backend():
    generated = []
    config = {"models": {"heavy_code": "fixture", "fast_code": "fixture"}}
    hub = SimpleNamespace(
        config=config, router=ModelRouter(config),
        _resolve_local_task_project=lambda *_: (None, "", "", ""),
        _resident_optimize=lambda route, *_: route,
        _request_laya_model_route=lambda *_args, **_kwargs: None,
    )

    def generate(model, prompt, system, max_tokens, temperature, **kwargs):
        generated.append({"model": model, "prompt": prompt, "system": system, **kwargs})
        return {"success": True, "model": model, "text": '{"verdict":"pass","findings":[]}'}

    hub._generate = generate
    hub.delegate = lambda payload, **kwargs: LocalAIServices.delegate(hub, payload, **kwargs)
    return hub, generated


def _compiled():
    return {"success": True, "complete": True, "task_context": {
        "success": True, "complete": True, "context_id": CONTEXT_ID, "etag": ETAG,
        "text": FACT, "evidence_ids": ["E1"],
    }}


@pytest.mark.parametrize("delivery", ["sync", "auto"])
def test_direct_review_uses_compiled_context_as_static_facts(monkeypatch, delivery):
    calls = []
    hub, generated = _fake_review_backend()

    def post(path, payload, **_kwargs):
        calls.append((path, payload))
        if path == "/api/agent-state/context":
            return _compiled()
        if path == "/api/review":
            return LocalAIServices.review(hub, payload)
        raise AssertionError(f"Unexpected fixture route: {path}")

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="review", task="Review the supplied function.", code=CODE,
        task_id="fixture-review-" + delivery, include_task_context=True,
        root="C:\\repo", changed_paths=["src/example.py"], delivery=delivery, latency_budget_ms=0,
    )
    assert result["success"], result
    assert result["task_context_id"] == CONTEXT_ID
    assert result["task_context_etag"] == ETAG
    assert result["task_context_evidence_ids"] == ["E1"]
    model_payload = next(payload for path, payload in calls if path == "/api/review")
    assert model_payload["code"] == CODE
    assert "context" not in model_payload
    assert FACT in model_payload["static_facts"]
    assert FACT not in model_payload["instructions"]
    assert len(generated) == 1
    prompt = generated[0]["prompt"]
    assert prompt.count(FACT) == 1
    assert "STATIC FACTS:\nTask-scoped context:\n" + FACT in prompt
    assert "CONTEXT:\n" + CODE in prompt
    assert CONTEXT_ID not in prompt and ETAG not in prompt
    assert generated[0]["route"]["local_only"] is True


@pytest.mark.parametrize(("delivery", "latency"), [("async", 0), ("auto", 500)])
def test_contextual_review_that_can_queue_rejects_before_compilation(monkeypatch, delivery, latency):
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **_kw: calls.append(path) or _compiled())
    result = mcp_server.local_ai_task(
        action="review", task="Review the supplied function.", code=CODE,
        task_id="fixture-review-unsupported", include_task_context=True, root="C:\\repo",
        delivery=delivery, latency_budget_ms=latency,
    )
    assert result["success"] is False
    assert "synchronous delivery" in result["error"]
    assert "/api/agent-state/context" not in calls and "/api/review" not in calls
    assert "task_context_id" not in result


def test_unopted_async_review_keeps_existing_delivery(monkeypatch):
    calls = []

    def post(path, payload, **_kwargs):
        calls.append((path, payload))
        return {"success": True, "job_id": "fixture-job", "state": "queued"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="review", task="Review the supplied function.", code=CODE, delivery="async",
    )
    assert result["success"] and result["job_id"] == "fixture-job"
    payload = next(payload for path, payload in calls if path == "/api/review")
    assert payload["delivery"] == "async" and payload["code"] == CODE
    assert "static_facts" not in payload and "task_context_id" not in result
    assert not any(path == "/api/agent-state/context" for path, _ in calls)


def test_failed_context_compilation_does_not_dispatch_review(monkeypatch):
    calls = []

    def post(path, payload, **_kwargs):
        calls.append(path)
        return {"success": False, "terminal": True, "retryable": False, "error": "task context is incomplete"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="review", task="Review the supplied function.", code=CODE,
        task_id="fixture-review-incomplete", include_task_context=True, root="C:\\repo",
    )
    assert result["success"] is False
    assert "task context is incomplete" in result["error"]
    assert "/api/agent-state/context" in calls and "/api/review" not in calls
    assert "task_context_id" not in result
