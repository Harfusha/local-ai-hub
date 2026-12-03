from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.pipeline import LocalAgentPipeline
from local_ai_hub.repo_tools import RepositoryTools


def pipeline(tmp_path):
    config = {"server": {"state_dir": str(tmp_path / "state"), "request_timeout_seconds": 10},
              "security": {"allowed_roots": [str(tmp_path)]},
              "models": {"fast_code": "small", "heavy_code": "strong"}}
    calls = []

    def unexpected(*_args, **_kwargs):
        raise AssertionError("named source needs must not trigger a broad lookup")

    def generate(model, prompt, *_args, **_kwargs):
        calls.append(prompt)
        return {"success": True, "model": model, "text": "The exception is controlled by the supplied configuration."}

    service = SimpleNamespace(config=config, artifacts=ArtifactStore(tmp_path / "state"),
                              repo_tools=RepositoryTools(config), evidence_store=None,
                              deterministic=SimpleNamespace(), code_index=SimpleNamespace(),
                              deterministic_query=unexpected, code_query=unexpected, _hybrid_context=unexpected,
                              router=SimpleNamespace(classify=lambda *_args: {
                                  "task_type": "reasoning", "complexity": "heavy", "semantic_required": True}),
                              _repo_cache_state=lambda *_args: {}, _generate=generate)
    return LocalAgentPipeline(config, service, None), calls


def request(tmp_path):
    return {"root": str(tmp_path), "task": "Explain the exceptional timeout condition", "mode": "quality",
            "evidence_gaps": [{"name": "implementation", "path": "handler.py", "start_line": 1, "end_line": 1},
                              {"name": "exception_config", "path": "settings.py", "start_line": 1, "end_line": 1}]}


def test_named_evidence_is_exact_and_only_changed_product_is_replaced(tmp_path):
    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    (tmp_path / "settings.py").write_text("configured_timeout = 0\n")
    runner, calls = pipeline(tmp_path)
    first = runner.solve_repo(request(tmp_path))
    assert first["success"] and not first["complete"] and first["advisory_only"]
    assert "configured_timeout = 0" in calls[0]
    assert first["repo_context"]["context_source"] == "named_evidence"
    assert all(not product["goal_complete"] for product in first["canonical"]["task_products"])
    second = runner.solve_repo(request(tmp_path))
    assert all(product["reused"] for product in second["canonical"]["task_products"])
    (tmp_path / "settings.py").write_text("configured_timeout = 5\n")
    third = runner.solve_repo(request(tmp_path))
    products = {product["name"]: product for product in third["canonical"]["task_products"]}
    assert products["implementation"]["reused"]
    assert not products["exception_config"]["reused"]
    assert "configured_timeout = 5" in calls[-1]


def test_missing_named_source_retains_existing_product_without_inference_or_scope_expansion(tmp_path):
    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    runner, calls = pipeline(tmp_path)
    result = runner.solve_repo(request(tmp_path))
    assert not result["success"] and not result["complete"]
    assert result["result_kind"] == "partial_evidence" and result["operation_not_started"]
    assert result["coverage"]["unresolved"][0]["name"] == "exception_config"
    assert result["canonical"]["task_products"][0]["name"] == "implementation"
    assert result["repo_context"]["evidence"][0]["text"].startswith("if configured_timeout")
    assert calls == []
