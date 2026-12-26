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
    return {"root": str(tmp_path), "task": "Explain the exceptional timeout condition", "mode": "quality", "publish_task_products": True,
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


def test_named_request_does_not_reject_on_global_gpu_status(tmp_path):
    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    (tmp_path / "settings.py").write_text("configured_timeout = 0\n")
    runner, calls = pipeline(tmp_path)
    runner.services.scheduler = SimpleNamespace(
        status=lambda: {"gpu_admission_state": "outcome_unknown"}
    )
    result = runner.solve_repo(request(tmp_path))
    assert result["success"]
    assert calls


def test_named_evidence_does_not_run_unused_context_budget_advice(tmp_path):
    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    (tmp_path / "settings.py").write_text("configured_timeout = 0\n")
    runner, calls = pipeline(tmp_path)
    class EvidenceStore:
        def __init__(self):
            self.rows = {}

        def put(self, root, item):
            key = "evidence_" + item["gap_name"]
            self.rows[key] = dict(item)
            return key

        def get(self, key, **_kwargs):
            return {**self.rows[key], "success": True, "source_verified": True}

    runner.services.evidence_store = EvidenceStore()
    runner.services.router.classify = lambda *_: {"task_type": "general", "complexity": "fast", "semantic_required": True}
    advice = []
    runner.services.evaluate_laya_advisory = lambda *a, **kw: advice.append(a) or "compact"
    result = runner.solve_repo(request(tmp_path))
    assert result["success"] and calls
    assert advice == []


def test_named_source_reads_do_not_publish_artifacts_by_default(tmp_path):
    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    (tmp_path / "settings.py").write_text("configured_timeout = 0\n")
    runner, calls = pipeline(tmp_path)

    class UnexpectedProducts:
        def lookup(self, **_kwargs):
            raise AssertionError("ordinary source reads must not look up stored products")

        def publish(self, **_kwargs):
            raise AssertionError("ordinary source reads must not persist source excerpts")

    runner.services.evidence_store = UnexpectedProducts()
    runner.task_products = UnexpectedProducts()
    args = request(tmp_path)
    del args["publish_task_products"]
    result = runner.solve_repo(args)
    assert result["success"] and calls
    assert "task_products" not in result["canonical"]
    assert len(result["repo_context"]["evidence"]) == 2


def test_named_source_product_publication_is_explicit_over_mcp(tmp_path, mcp_diagnostics_enabled, configured_mcp_text_route):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        for enabled in (None, True):
            args = {"action": "solve", "root": str(tmp_path), "task": "Explain the source"}
            if enabled is not None:
                args["publish_task_products"] = enabled
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", args))
            assert result[1]["success"] is True
        calls = [call for call in post.call_args_list if call.args[0] == "/api/solve/repo"]
        assert len(calls) == 2
        assert "publish_task_products" not in calls[0].args[1]
        assert calls[1].args[1]["publish_task_products"] is True
        post.reset_mock()
        result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_repo", {"action": "search", "root": str(tmp_path), "query": "source",
                              "publish_task_products": True}))
        assert result[1]["success"] is False
        assert not any(call.args[0] == "/api/solve/repo" for call in post.call_args_list)


def test_named_sources_remain_scoped_when_pipeline_is_disabled(tmp_path):
    from local_ai_hub.service_context import ServiceContextMixin

    (tmp_path / "handler.py").write_text("if configured_timeout == 0: return None\n")
    (tmp_path / "settings.py").write_text("configured_timeout = 0\n")
    runner, _ = pipeline(tmp_path)
    runner.enabled = False

    class Service(ServiceContextMixin):
        config = runner.config
        repo_tools = RepositoryTools(config)
        router = runner.services.router
        pipeline = runner

        def __init__(self):
            self.calls = []

        def _hybrid_context(self, *_args, **_kwargs):
            raise AssertionError("named sources must not broaden to repository search")

        def delegate(self, payload, **_kwargs):
            self.calls.append(payload)
            return {"success": True, "text": "synthetic answer"}

    service = Service()
    runner.services = service
    args = request(tmp_path)
    del args["publish_task_products"]
    result = service.solve_repo(args)
    assert result["success"] and result["repo_context"]["context_source"] == "named_evidence"
    assert len(service.calls) == 1
    assert "configured_timeout = 0" in service.calls[0]["context"]
    assert "task_products" not in result.get("canonical", {})

    args["publish_task_products"] = True
    result = service.solve_repo(args)
    assert len(result["canonical"]["task_products"]) == 2

    service.pipeline = None
    result = service.solve_repo(args)
    assert result["success"]
    assert all(product["error_code"] == "product_store_unavailable"
               for product in result["canonical"]["task_products"])
    service.pipeline = runner

    (tmp_path / "settings.py").unlink()
    result = service.solve_repo(args)
    assert not result["success"] and result["operation_not_started"]
    assert len(service.calls) == 3

    service.pipeline = None
    result = service.solve_repo(args)
    assert not result["success"] and result["operation_not_started"]
    assert len(service.calls) == 3
