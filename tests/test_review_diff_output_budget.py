from types import SimpleNamespace

from local_ai_hub import services as services_module
from local_ai_hub.service_review_diff import _review_failure_details
from local_ai_hub.services import LocalAIServices


def test_review_scope_and_ast_remain_available_without_a_text_model():
    from local_ai_hub.features import FeatureSet

    features = FeatureSet({"models": {}, "ollama": {"enabled": False}})
    assert not features.tasks
    assert features.operation_enabled("local_ai_repo", "review_diff")
    assert not FeatureSet({"features": {"repo": False}}).operation_enabled("local_ai_repo", "review_diff")


def test_model_review_reports_missing_route_before_dispatch():
    service = SimpleNamespace(
        config={}, _battery_context_budget_factor=lambda: 1.0, deterministic=None, incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        delegate=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("unexpected dispatch")),
    )
    result = LocalAIServices.review_diff(service, {"diff": "diff --git a/a.py b/a.py\n+change\n"})
    assert result["error_code"] == "model_unavailable" and result["operation_not_started"]


def test_supplied_diff_does_not_trigger_repository_retrieval(tmp_path):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("supplied diff must not initiate repository retrieval")

    service = SimpleNamespace(
        config={}, deterministic=None, _hybrid_context=unexpected,
        router=SimpleNamespace(classify=lambda *_args: {"model": "", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
    )
    result = LocalAIServices.review_diff(service, {
        "root": str(tmp_path), "diff": "diff --git a/a.py b/a.py\n+change\n",
    })
    assert result["error_code"] == "model_unavailable"


def test_review_diff_passes_explicit_context_without_retrieval(tmp_path):
    payloads = []

    def delegate(payload, **_kwargs):
        payloads.append(payload)
        return {"success": True, "model": "fixture",
                "text": 'SUMMARY: No actionable defects found.\n\x60\x60\x60json\n{"verdict":"pass","findings":[]}\n\x60\x60\x60\n'}

    service = SimpleNamespace(
        config={}, deterministic=None, _battery_context_budget_factor=lambda: 1.0,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fixture", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=8192)),
        vram_balancer=None, delegate=delegate,
        _hybrid_context=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("duplicate retrieval")),
        repo_diff=lambda *_args, **_kwargs: {"success": True, "diff": "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n", "changed_files": ["a.py"]},
    )
    result = LocalAIServices.review_diff(service, {"root": str(tmp_path), "context": "Task facts for review"})
    assert result["success"] is True
    assert payloads and "Task facts for review" in payloads[0]["task"]


def test_supplied_diff_does_not_read_project_incidents(tmp_path, monkeypatch):
    from local_ai_hub import repo_project_incidents
    from local_ai_hub.deterministic import DeterministicEngine

    calls = []
    monkeypatch.setattr(repo_project_incidents, "find_project_incidents",
                        lambda *args, **kwargs: calls.append(args) or [])
    service = SimpleNamespace(deterministic=object.__new__(DeterministicEngine))
    result = LocalAIServices.review_diff(service, {
        "root": str(tmp_path), "diff": "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n",
        "mode": "ast",
    })
    assert result["success"] and result["changed_files"] == ["a.py"]
    assert not calls


def test_review_failure_preserves_safe_http_status_code():
    assert _review_failure_details({"status_code": 422}) == {"status_code": 422}
    assert _review_failure_details({"status_code": True}) == {}


def test_unsplittable_review_diff_returns_terminal_client_error():
    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=8192),
        ),
        vram_balancer=None,
        delegate=lambda _payload: {"success": True, "text": "unused"},
    )
    result = LocalAIServices.review_diff(
        service,
        {"diff": "diff --git a/minified.js b/minified.js\n+" + ("x" * 20000), "max_tokens": 1024},
    )

    assert result["success"] is False
    assert result["error_code"] == "review_diff_fragment_exceeds_budget"
    assert result["status_code"] == 422
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_review_diff_reduces_output_budget_to_fit_selected_model_context():
    requested_outputs = []
    payloads = []

    def profile(_model, *, output_tokens, **_kwargs):
        requested_outputs.append(output_tokens)
        if output_tokens > 1024:
            raise ValueError("context cannot fit requested output, reserve and minimum prompt budget")
        return SimpleNamespace(prompt_budget_tokens=8192)

    def delegate(payload, **_kwargs):
        payloads.append(payload)
        return {
            "success": True,
            "model": "fast-model",
            "text": 'SUMMARY: No actionable defects found.\n```json\n{"verdict":"pass","findings":[]}\n```',
        }

    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=profile,
        ),
        vram_balancer=None,
        delegate=delegate,
    )

    result = LocalAIServices.review_diff(
        service,
        {"diff": "diff --git a/file.py b/file.py\n+def changed(): pass\n", "max_tokens": 4096},
    )

    review_calls = [payload for payload in payloads if payload.get("operation") == "review_diff"]
    assert result["success"] is True
    assert requested_outputs == [4096, 2048, 1024]
    assert len(review_calls) == 1
    assert review_calls[0]["max_tokens"] == 1024


def test_review_diff_preserves_full_caller_instructions():
    payloads = []

    def delegate(payload, **_kwargs):
        payloads.append(payload)
        return {"success": True, "model": "model", "text": '{"verdict":"pass","findings":[]}'}

    service = SimpleNamespace(
        config={}, _battery_context_budget_factor=lambda: 1.0, deterministic=None, incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(tier_for=lambda _: "fast",
                                     profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=8192)),
        vram_balancer=None, delegate=delegate,
    )
    instructions = "Inspect the changed code. " * 180 + "Preserve the final constraint."
    result = LocalAIServices.review_diff(service, {
        "diff": "diff --git a/file.py b/file.py\n+def changed(): pass\n", "instructions": instructions,
    })
    assert result["success"] is True
    assert instructions in payloads[0]["task"]


def test_review_diff_fails_before_dispatch_when_even_minimum_output_cannot_fit():
    delegate_calls = []

    def profile(*_args, **_kwargs):
        raise ValueError("context cannot fit requested output, reserve and minimum prompt budget")

    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(tier_for=lambda _model: "fast", profile=profile),
        vram_balancer=None,
        delegate=lambda payload: delegate_calls.append(payload),
    )

    result = LocalAIServices.review_diff(
        service,
        {"diff": "diff --git a/file.py b/file.py\n+def changed(): pass\n", "max_tokens": 4096},
    )

    assert result["success"] is False
    assert result["error_code"] == "review_context_budget_too_small"
    assert result["status_code"] == 422
    assert delegate_calls == []


def test_chunked_review_uses_available_synthesis_output_budget(monkeypatch):
    monkeypatch.setattr(services_module, "_REVIEW_SYNTHESIS_CONTEXT_TOKENS", 4096)
    monkeypatch.setattr(services_module, "_REVIEW_DIFF_CONTEXT_FRACTION", 0.15)
    payloads = []

    def delegate(payload, **_kwargs):
        payloads.append(payload)
        return {
            "success": True,
            "model": "fast-model",
            "text": 'SUMMARY: No actionable defects found.\n```json\n{"verdict":"pass","findings":[]}\n```',
        }

    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=32000),
        ),
        vram_balancer=None,
        delegate=delegate,
    )
    sections = []
    for filename in ("first.py", "second.py"):
        removed = "".join(f"-old_{index}_{'x' * 110}\n" for index in range(80))
        added = "".join(f"+new_{index}_{'y' * 110}\n" for index in range(80))
        sections.append(
            f"diff --git a/{filename} b/{filename}\n"
            f"--- a/{filename}\n+++ b/{filename}\n"
            f"@@ -1,80 +1,80 @@\n{removed}{added}"
        )

    result = LocalAIServices.review_diff(
        service,
        {"diff": "".join(sections), "max_tokens": 4096},
    )

    review_budgets = [payload["max_tokens"] for payload in payloads if payload.get("operation") == "review_diff"]
    assert result["success"] is True
    assert len(review_budgets) >= 2
    assert min(review_budgets) > 700


def test_truncated_review_segment_is_resegmented_without_replaying_same_input():
    payloads = []

    def delegate(payload):
        payloads.append(payload)
        if payload.get("task", "").startswith("SYNTHESIZE REVIEW FINDINGS ONLY."):
            return {"success": True, "model": "fast-model", "text": "SUMMARY: Review complete."}
        if sum(item.get("operation") == "review_diff" for item in payloads) == 1:
            return {
                "success": False,
                "error": "model output truncated",
                "error_code": "model_output_truncated",
                "output_truncated": True,
                "retryable": False,
                "terminal": True,
                "model": "fast-model",
            }
        return {
            "success": True,
            "model": "fast-model",
            "text": "SUMMARY: No actionable defects found.",
        }

    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=32000),
        ),
        vram_balancer=None,
        delegate=delegate,
    )
    changes = "".join(f"-old_{i}_{'x' * 48}\n+new_{i}_{'y' * 48}\n" for i in range(24))
    diff = f"diff --git a/file.py b/file.py\n--- a/file.py\n+++ b/file.py\n@@ -1,24 +1,24 @@\n{changes}"

    result = LocalAIServices.review_diff(service, {"diff": diff, "max_tokens": 4096})

    review_contexts = [item["context"] for item in payloads if item.get("operation") == "review_diff"]
    assert result["success"] is True
    assert len(review_contexts) >= 3
    assert all(len(context) < len(review_contexts[0]) for context in review_contexts[1:])
    retried_lines = [
        line for context in review_contexts[1:] for line in context.splitlines()
        if line.startswith(("+new_", "-old_"))
    ]
    assert sorted(retried_lines) == sorted(
        line for line in diff.splitlines() if line.startswith(("+new_", "-old_"))
    )


def test_chunked_review_keeps_safe_output_floor_when_synthesis_budget_is_empty(monkeypatch):
    monkeypatch.setattr(services_module, "_REVIEW_SYNTHESIS_CONTEXT_TOKENS", 0)
    monkeypatch.setattr(services_module, "_REVIEW_DIFF_CONTEXT_FRACTION", 0.05)
    payloads = []

    def delegate(payload, **_kwargs):
        payloads.append(payload)
        return {
            "success": True,
            "model": "fast-model",
            "text": 'SUMMARY: No actionable defects found.\n```json\n{"verdict":"pass","findings":[]}\n```',
        }

    service = SimpleNamespace(
        config={},
        _battery_context_budget_factor=lambda: 1.0,
        deterministic=None,
        incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=32000),
        ),
        vram_balancer=None,
        delegate=delegate,
    )
    sections = []
    for filename in ("first.py", "second.py"):
        removed = "".join(f"-old_{index}_{'x' * 110}\n" for index in range(80))
        added = "".join(f"+new_{index}_{'y' * 110}\n" for index in range(80))
        sections.append(
            f"diff --git a/{filename} b/{filename}\n"
            f"--- a/{filename}\n+++ b/{filename}\n"
            f"@@ -1,80 +1,80 @@\n{removed}{added}"
        )
    diff = "".join(sections)

    result = LocalAIServices.review_diff(service, {"diff": diff, "max_tokens": 4096})

    review_budgets = [item["max_tokens"] for item in payloads if item.get("operation") == "review_diff"]
    assert result["success"] is True
    assert 2 <= len(review_budgets) <= 8
    assert min(review_budgets) >= 256
    assert max(review_budgets) <= 4096


def test_review_uses_nonblocking_vram_snapshot():
    calls = []
    service = SimpleNamespace(
        config={}, _battery_context_budget_factor=lambda: 1.0, deterministic=None, incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(
            tier_for=lambda _model: "fast",
            profile=lambda *_args, **_kwargs: SimpleNamespace(prompt_budget_tokens=32000),
        ),
        vram_balancer=SimpleNamespace(status=lambda *, force: calls.append(force) or {"available": False}),
        delegate=lambda _payload: {"success": True, "model": "fast-model", "text": "SUMMARY: No findings."},
    )
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
    result = LocalAIServices.review_diff(service, {"diff": diff})
    assert result["success"] is True
    assert calls == [False]

def test_review_diff_respects_small_requested_output():
    calls = []

    def delegate(payload, **_kwargs):
        calls.append(payload)
        return {"success": True, "model": "fast-model",
                "text": 'SUMMARY: No actionable defects found.\n```json\n{"verdict":"pass","findings":[]}\n```'}

    service = SimpleNamespace(
        config={}, _battery_context_budget_factor=lambda: 1.0, deterministic=None, incident_store=None,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fast-model", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(tier_for=lambda _: "fast",
                                     profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=8192)),
        vram_balancer=None, delegate=delegate,
    )
    result = LocalAIServices.review_diff(service, {"diff": "diff --git a/a.py b/a.py\n+x=1\n", "max_tokens": 16})
    assert result["success"] is True
    assert next(call for call in calls if call.get("operation") == "review_diff")["max_tokens"] == 16


def test_invalid_review_budget_does_not_start_project_retrieval():
    calls = []
    service = SimpleNamespace(
        config={}, deterministic=None, incident_store=None,
        _hybrid_context=lambda *a, **k: calls.append((a, k)),
    )
    result = LocalAIServices.review_diff(
        service, {"root": ".", "diff": "diff --git a/a.py b/a.py\n+x=1\n", "max_tokens": 0}
    )
    assert result["error_code"] == "invalid_output_budget"
    assert result["operation_not_started"] is True
    assert calls == []


def test_review_cancelled_during_project_retrieval_never_dispatches():
    import threading

    cancel = threading.Event()
    calls = []

    def retrieve(*_args, **_kwargs):
        calls.append("retrieve")
        cancel.set()
        return {"success": True, "context": "context", "evidence": []}

    service = SimpleNamespace(
        config={}, deterministic=None, incident_store=None, _hybrid_context=retrieve,
        repo_diff=lambda *_a, **_kw: {"success": True, "diff": "diff --git a/a.py b/a.py\n+x=1\n",
                                     "changed_files": ["a.py"], "untracked_inventory_complete": True},
        delegate=lambda *_a, **_k: calls.append("delegate"),
    )
    result = LocalAIServices.review_diff(
        service, {"root": "."}, cancel_event=cancel
    )
    assert result["cancelled"] is True
    assert calls == ["retrieve"]
