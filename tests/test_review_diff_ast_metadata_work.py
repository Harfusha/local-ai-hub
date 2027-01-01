"""Only model reviews need formatted deterministic prompt metadata."""
from types import SimpleNamespace

from local_ai_hub import repo_project_incidents, service_review
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.services import LocalAIServices


def _diff(count):
    return "".join(
        f"diff --git a/src/file_{i}.py b/src/file_{i}.py\n"
        f"--- a/src/file_{i}.py\n+++ b/src/file_{i}.py\n@@ -1 +1 @@\n"
        f"-def sample_{i}(value):\n+def sample_{i}(value, option):\n"
        for i in range(count)
    )


def test_ast_review_does_not_serialize_model_only_metadata(monkeypatch, tmp_path):
    diff = _diff(80)
    engine = object.__new__(DeterministicEngine)
    expected = engine.diff_facts(diff)
    calls = []
    actual_dumps = service_review.json_dumps

    def counted(*args, **kwargs):
        value = actual_dumps(*args, **kwargs)
        calls.append(len(value.encode("utf-8")))
        return value

    monkeypatch.setattr(service_review, "json_dumps", counted)
    incident_calls = []

    def incidents(*args, **kwargs):
        incident_calls.append((args, kwargs))
        return [{"id": "fixture-incident", "payload": {
            "resolved": True, "error_class": "FixtureError",
            "affected_paths": ["src/file_0.py"], "verified_fix": "Preserve the expected argument.",
        }}]

    monkeypatch.setattr(repo_project_incidents, "find_project_incidents", incidents)
    service = SimpleNamespace(
        config={}, deterministic=engine,
        repo_diff=lambda *_args, **_kwargs: {
            "success": True, "diff": diff, "changed_files": expected["files"],
            "untracked_inventory_complete": True, "truncated": False,
        },
        delegate=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("AST must not use a model")),
    )
    supplied = LocalAIServices.review_diff(service, {"diff": diff, "mode": "ast"})
    tracked = LocalAIServices.review_diff(service, {"root": str(tmp_path), "mode": "ast"})
    assert supplied["success"] and tracked["success"]
    assert supplied["diff_facts"] == tracked["diff_facts"] == expected
    assert supplied["breaking_changes"] == tracked["breaking_changes"] == expected["breaking_changes"]
    assert supplied["regressions"] == []
    assert tracked["regressions"] == [{
        "incident_id": "fixture-incident", "error_class": "FixtureError",
        "affected_paths": ["src/file_0.py"], "verified_fix": "Preserve the expected argument.",
    }]
    assert supplied["review_scope_complete"] is False
    assert tracked["review_scope_complete"] is True
    assert len(incident_calls) == 1
    assert calls == []


def test_adaptive_review_keeps_existing_model_metadata(monkeypatch):
    diff = _diff(1)
    engine = object.__new__(DeterministicEngine)
    facts = engine.diff_facts(diff)
    original_dumps = service_review.json_dumps
    calls = []
    payloads = []

    def counted(*args, **kwargs):
        calls.append(True)
        return original_dumps(*args, **kwargs)

    monkeypatch.setattr(service_review, "json_dumps", counted)
    service = SimpleNamespace(
        config={}, deterministic=engine, _battery_context_budget_factor=lambda: 1.0,
        router=SimpleNamespace(classify=lambda *_args: {"model": "fixture", "complexity": "fast"}),
        _resident_optimize=lambda route, *_args: route,
        model_policy=SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(prompt_budget_tokens=8192)),
        vram_balancer=None,
        delegate=lambda payload, **_kw: payloads.append(payload) or {
            "success": True, "model": "fixture", "text": '{"verdict":"pass","findings":[]}',
        },
    )
    result = LocalAIServices.review_diff(service, {"diff": diff})
    assert result["success"], result
    assert len(payloads) == 1 and calls == [True]
    expected_metadata = original_dumps(facts, ensure_ascii=False, separators=(",", ":"))
    assert expected_metadata in payloads[0]["static_facts"]
    assert payloads[0]["context"] == diff
    assert result["diff"]["deterministic"] == facts
