import asyncio
from unittest.mock import patch

from local_ai_hub import services as hub_services
from local_ai_hub import mcp_server


def test_benchmark_dispatch_omits_injected_budget_and_rejects_unsupported_controls(
    configured_mcp_text_route, mcp_diagnostics_enabled
):
    validation_calls = []
    original_validate = mcp_server.validate_operation_arguments

    def record_validation(tool, action, arguments, **kwargs):
        validation_calls.append((tool, action, dict(arguments)))
        return original_validate(tool, action, arguments, **kwargs)

    with (
        patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post,
        patch.object(mcp_server, "validate_operation_arguments", side_effect=record_validation),
    ):
        for controls in ({}, {"response_profile": "compact"}):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark", **controls}))
            assert result[1].get("success") is True
        benchmark_calls = [call for call in post.call_args_list if call.args[0] == "/api/benchmark"]
        assert len(benchmark_calls) == 2
        assert all(call.args[1] == {} for call in benchmark_calls)
        assert len(validation_calls) == 2
        assert all("execution_budget" not in call[2] for call in validation_calls)

        post.reset_mock()
        validation_calls.clear()
        for extra in (
            {"execution_budget": {"max_model_calls": 1}},
            {"execution_budget": None},
            {"model": "fixture"},
        ):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark", **extra}))
            assert result[1].get("success") is False
        assert not any(call.args[0] == "/api/benchmark" for call in post.call_args_list)


def test_mcp_benchmark_reaches_configured_service_runner_without_loading_models(
    configured_mcp_text_route, mcp_diagnostics_enabled,
):
    generated = []
    observed = []

    class Tuner:
        def observe(self, model, result, elapsed_ms):
            observed.append((model, result["success"], elapsed_ms))

        def stats(self):
            return {"observations": len(observed)}

    class Service(hub_services.ServiceDelegationMixin):
        pass

    service = Service()
    service.config = {"models": {"fast_code": "model-a", "heavy_code": "model-a",
                                  "reasoning": "model-b", "general": ""}}
    service.tuner = Tuner()

    def generate(model, prompt, context, max_tokens, temperature, **kwargs):
        generated.append((model, prompt, context, max_tokens, temperature, kwargs))
        return {"success": True, "model": model, "text": "OK", "eval_count": max_tokens}

    service._generate = generate

    def post(path, payload, **_kwargs):
        if path == "/api/benchmark":
            assert payload == {}
            return service.benchmark()
        return {"success": True}

    with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark"}))

    response = result[1]
    assert response["success"] is True
    assert [row[0] for row in generated] == ["model-a", "model-b"]
    assert all(row[1:5] == ("Reply exactly: OK", "", 32, 0.0) for row in generated)
    assert all(row[5] == {"source": "benchmark", "priority": 2,
                          "allow_model_fallback": False, "use_cache": False}
               for row in generated)
    assert len(observed) == 2
    assert response["autotune"] == {"observations": 2}


def test_unregistered_benchmark_action_is_refused_over_mcp_protocol(mcp_diagnostics_enabled):
    from mcp.shared.memory import create_connected_server_and_client_session

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {"action": "benchmark"})
            return result.structuredContent

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        result = asyncio.run(exercise())
    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "invalid action 'benchmark'" in result["error"]
    assert not any(call.args[0] == "/api/benchmark" for call in post.call_args_list)


def test_hardware_benchmark_mcp_dispatches_supported_controls(
    configured_mcp_text_route, mcp_diagnostics_enabled
):
    arguments = {
        "action": "hardware_benchmark",
        "model": "fixture-model",
        "prompt": "Reply exactly: OK",
        "max_tokens": 3,
        "context_tokens": 4096,
    }
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", arguments))

    assert result[1]["success"] is True
    calls = [call for call in post.call_args_list if call.args[0] == "/api/benchmark/run"]
    assert len(calls) == 1
    assert calls[0].args[1] == {
        "model": "fixture-model",
        "prompt": "Reply exactly: OK",
        "num_tokens": 3,
        "context_tokens": 4096,
    }


def test_hardware_benchmark_mcp_preserves_preparation_failure(
    configured_mcp_text_route, mcp_diagnostics_enabled,
):
    failure = {
        "stage": "model_preparation", "reason": "unclassified_failure",
        "exception_type": "ValueError", "generation_dispatched": False,
    }
    response = {
        "success": False, "error_code": "model_preparation_failed",
        "error": "model_preparation: unclassified_failure",
        "preparation_failure": failure, "terminal": True, "retryable": False,
        "vram_admission": "rejected", "vram_admission_phase": "post_unload",
        "vram_estimate_source": "configured", "vram_required_bytes": 200,
        "vram_admission_budget_bytes": 100,
    }
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "hardware_benchmark", "model": "fixture-model", "prompt": "test",
            "response_profile": "compact",
        }))
    assert result[1]["preparation_failure"] == failure
    for key in ("vram_admission", "vram_admission_phase", "vram_estimate_source",
                "vram_required_bytes", "vram_admission_budget_bytes"):
        assert result[1][key] == response[key]


def test_benchmark_continues_only_after_confirmed_unstarted_model():
    class Service(hub_services.ServiceDelegationMixin):
        config = {"models": {"fast_code": "a", "heavy_code": "b"}}
        tuner = None

    for failure, expected in [
        ({"success": False, "operation_not_started": True, "error_code": "model_unavailable"}, ["a", "b"]),
        ({"success": False, "outcome_unknown": True, "operation_not_started": True}, ["a"]),
    ]:
        calls = []
        service = Service()

        def generate(model, *_args, **_kwargs):
            calls.append(model)
            return failure if model == "a" else {"success": True, "model": model, "text": "OK"}

        service._generate = generate
        result = service.benchmark()
        assert calls == expected
        assert result["success"] is False
        assert len(result["results"]) == len(expected)
        if len(expected) == 2:
            assert result["partial"] is True and "operation_not_started" not in result


def test_mcp_benchmark_preserves_partial_model_results(configured_mcp_text_route, mcp_diagnostics_enabled):
    response = {
        "success": False, "partial": True, "error_code": "benchmark_partial_failure",
        "error": "Some configured models could not start.",
        "results": [{"model": "a", "success": False, "operation_not_started": True},
                    {"model": "b", "success": True, "elapsed_ms": 12}],
    }
    def post(path, payload, **_kwargs):
        return response if path == "/api/benchmark" else {"success": True}

    with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark"}))
    body = result[1]
    assert body["success"] is False
    assert body["partial"] is True
    assert body["error_code"] == "benchmark_partial_failure"
    assert [(row["model"], row["success"]) for row in body["results"]] == [("a", False), ("b", True)]


def test_benchmark_does_not_count_missing_output_as_a_model_result():
    class Service(hub_services.ServiceDelegationMixin):
        config = {"models": {"fast_code": "a"}}
        tuner = None

    service = Service()
    service._generate = lambda *_args, **_kwargs: {"success": True, "model": "a", "text": "  "}
    result = service.benchmark()
    assert result["success"] is False
    assert result["results"][0]["error_code"] == "benchmark_output_missing"


def test_speculative_draft_options_reach_http_and_invalid_options_stop_before_dispatch(
    configured_mcp_text_route, mcp_diagnostics_enabled
):
    from mcp.shared.memory import create_connected_server_and_client_session
    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            good = await session.call_tool("local_ai_task", {
                "action": "speculative_draft", "task": "adjust function", "root": ".",
                "candidate": "sample.py", "use_cascade": True, "smart_review": True,
                "verify_tests": True,
            })
            bad = await session.call_tool("local_ai_task", {
                "action": "speculative_draft", "task": "adjust function", "verify_tests": "true",
            })
            wrong_action = await session.call_tool("local_ai_task", {"action": "reason", "problem": "why", "use_cascade": True})
            return good.structuredContent, bad.structuredContent, wrong_action.structuredContent

    def post(path, payload, **_kwargs):
        assert path == "/api/task/speculative_draft"
        return {"success": True, "verified": payload.get("verify_tests", False), "received": payload}

    with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post) as post_mock:
        good, bad, wrong_action = asyncio.run(exercise())
    assert good["success"] is True, good.get("error")
    assert good["received"]["use_cascade"] is True
    assert good["received"]["smart_review"] is True
    assert good["received"]["verify_tests"] is True
    assert good["received"]["root"] == "." and good["received"]["file"] == "sample.py"
    assert bad["success"] is False
    assert wrong_action["success"] is False
    assert sum(call.args[0] == "/api/task/speculative_draft" for call in post_mock.call_args_list) == 1
    assert not any(call.args[0] == "/api/reason" for call in post_mock.call_args_list)
