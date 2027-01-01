"""Async review must never turn compiled task facts into its citation source."""
from types import SimpleNamespace
import json

import pytest

from local_ai_hub import http_server, request_budget
from local_ai_hub.agent_context import CompiledContext, ContextElement
from local_ai_hub.app_runtime import AppRuntimeMixin
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.request_budget import RequestBudget
from local_ai_hub.router import ModelRouter
from local_ai_hub.services import LocalAIServices


CODE = "\r\n  # supplied source with exact leading/trailing whitespace\r\ndef sample(value):\r\n    return value  \r\n\r\n"
AGENT_FACT = "Task evidence: preserve the declared input invariant."
REPO_FACT = "Indexed evidence: current documented invariant."


def _app(monkeypatch, tmp_path, *, stale=False):
    monkeypatch.setattr(http_server, "_trusted_project_context", lambda _root: None)
    monkeypatch.setattr(request_budget, "remaining_request_seconds", lambda: None)
    calls = []
    compiles = []

    def compile_context(req):
        compiles.append(req)
        return CompiledContext(
            elements=[ContextElement("fixture-goal", "task_goal", AGENT_FACT, 16, "fixture")],
            estimated_tokens=16, token_budget=req.token_budget,
            repo_revision="fixture-revision" if req.root else "", stale=stale,
        )

    def repository_context(req, *, mode):
        assert mode == "adaptive"
        return {"success": True, "context": REPO_FACT, "evidence_ids": ["E1", "E2", "E1"],
                "repo_revision": "fixture-revision", "context_id": "fixture-repo"}

    def service(action):
        def run(payload):
            calls.append((action, payload))
            return {"success": True, "text": "fixture answer"}
        return run

    app = SimpleNamespace(
        config={"security": {"allowed_roots": [str(tmp_path)]}},
        agent_context=SimpleNamespace(state_store=SimpleNamespace(enabled=True), compile=compile_context),
        services=SimpleNamespace(
            adaptive_context_pack=repository_context,
            **{name: service(name) for name in ("review", "reason", "delegate", "review_diff", "second_opinion")},
        ),
    )
    return app, calls, compiles


def _payload(tmp_path, *, rooted=True, include=True, **extra):
    return AsyncJobManager._safe_payload({
        "task": "Review supplied source.", "context": CODE,
        "task_id": "fixture-task", "include_task_context": include,
        "root": str(tmp_path) if rooted else "", "changed_paths": ["src/example.py"], "max_tokens": 256,
        **extra,
    })


@pytest.mark.parametrize("rooted", [True, False])
def test_worker_review_keeps_code_and_compiled_advisory_facts_separate(monkeypatch, tmp_path, rooted):
    app, calls, compiles = _app(monkeypatch, tmp_path)
    payload = _payload(tmp_path, rooted=rooted, static_facts="caller fixture", evidence_ids=["caller-id"])
    assert "static_facts" not in payload and "evidence_ids" not in payload
    result = AppRuntimeMixin._execute_async_task_admitted(app, "review", payload)
    assert result["success"], result
    assert len(calls) == len(compiles) == 1
    action, review = calls[0]
    assert action == "review"
    assert review["code"] == CODE and "context" not in review
    assert review["instructions"] == payload["task"]
    assert review["static_facts"] == "Task-scoped context:\n" + AGENT_FACT + ("\n\n" + REPO_FACT if rooted else "")
    assert review["evidence_ids"] == result["task_context_evidence_ids"] == (["E1", "E2"] if rooted else [])
    assert result["task_context_id"] and result["task_context_etag"]
    assert "caller fixture" not in review["static_facts"]

    opts = dict(max_attempts=1, deadline_seconds=30, completion_reserve_seconds=3)
    contextual = RequestBudget.create("review", payload, **opts)
    tracking = RequestBudget.create("review", {**payload, "include_task_context": False}, **opts)
    assert contextual.input_tokens_per_attempt >= tracking.input_tokens_per_attempt + 256


def test_unopted_review_keeps_exact_code_and_no_receipt(monkeypatch, tmp_path):
    app, calls, compiles = _app(monkeypatch, tmp_path)
    result = AppRuntimeMixin._execute_async_task_admitted(app, "review", _payload(tmp_path, include=False))
    assert result["success"]
    assert compiles == [] and len(calls) == 1
    assert calls[0][1]["code"] == CODE
    assert "static_facts" not in calls[0][1] and "task_context_id" not in result


@pytest.mark.parametrize("action", ["reason", "delegate", "review_diff", "second_opinion"])
def test_other_contextual_async_actions_keep_existing_context(monkeypatch, tmp_path, action):
    app, calls, compiles = _app(monkeypatch, tmp_path)
    payload = _payload(tmp_path, context="Caller notes.", diff="Fixture supplied diff.")
    result = AppRuntimeMixin._execute_async_task_admitted(app, action, payload)
    assert result["success"] and len(compiles) == len(calls) == 1
    assert calls[0][0] == action
    assert calls[0][1]["context"] == "Caller notes.\n\nTask-scoped context:\n" + AGENT_FACT + "\n\n" + REPO_FACT
    assert "static_facts" not in calls[0][1]


def test_stale_compiled_context_does_not_dispatch_review(monkeypatch, tmp_path):
    app, calls, compiles = _app(monkeypatch, tmp_path, stale=True)
    result = AppRuntimeMixin._execute_async_task_admitted(app, "review", _payload(tmp_path))
    assert result["success"] is False
    assert result["error_code"] == "task_context_incomplete"
    assert len(compiles) == 1 and calls == []
    assert "task_context_id" not in result


def test_task_fact_is_not_a_valid_review_source_quote(monkeypatch, tmp_path):
    app, calls, _ = _app(monkeypatch, tmp_path)
    result = AppRuntimeMixin._execute_async_task_admitted(app, "review", _payload(tmp_path))
    assert result["success"]
    review_payload = calls[0][1]
    config = {"models": {"heavy_code": "fixture", "fast_code": "fixture"}}
    hub = SimpleNamespace(
        config=config, router=ModelRouter(config),
        _resolve_local_task_project=lambda *_: (None, "", "", ""),
        _resident_optimize=lambda route, *_: route,
        _request_laya_model_route=lambda *_a, **_kw: None,
    )
    generated = []

    def generate(model, prompt, system, max_tokens, temperature, **kwargs):
        generated.append({"prompt": prompt, "system": system, **kwargs})
        return {"success": True, "model": model, "text": json.dumps({"verdict": "fail", "findings": [{
            "title": "Fixture finding", "body": "This fixture must not be a source citation.",
            "citation": {"path": "src/example.py", "line": 6, "quote": AGENT_FACT},
        }]})}

    hub._generate = generate
    hub.delegate = lambda payload, **kw: LocalAIServices.delegate(hub, payload, **kw)
    result = LocalAIServices.review(hub, review_payload)
    assert len(generated) == 1
    assert "CONTEXT:\n" + CODE in generated[0]["prompt"]
    assert "STATIC FACTS:\nTask-scoped context:\n" + AGENT_FACT in generated[0]["prompt"]
    assert AGENT_FACT not in json.dumps(generated[0]["format"])
    assert result["review_consistency"]["reason"] == "invalid_citation"
