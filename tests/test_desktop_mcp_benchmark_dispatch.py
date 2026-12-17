import asyncio
from unittest.mock import patch

from local_ai_hub import services as hub_services
from local_ai_hub import mcp_server


def test_benchmark_dispatch_omits_injected_budget_and_rejects_unsupported_controls(mcp_diagnostics_enabled):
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
    mcp_diagnostics_enabled,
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
        return {"success": True, "model": model, "eval_count": max_tokens}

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
    assert all(row[1:5] == ("Reply exactly: OK", "", 8, 0.0) for row in generated)
    assert all(row[5] == {"source": "benchmark", "priority": 2,
                          "allow_model_fallback": False, "use_cache": False}
               for row in generated)
    assert len(observed) == 2
    assert response["autotune"] == {"observations": 2}


def test_benchmark_over_mcp_protocol_preserves_explicit_arguments(mcp_diagnostics_enabled):
    from mcp.shared.memory import create_connected_server_and_client_session

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            for extra in ({}, {"response_profile": "compact"}, {"execution_budget": None},
                          {"model": "fixture"}):
                result = await session.call_tool("local_ai_task", {"action": "benchmark", **extra})
                yield_result = result.structuredContent
                assert isinstance(yield_result, dict)
                assert yield_result["success"] is ("execution_budget" not in extra and "model" not in extra)

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        asyncio.run(exercise())
        calls = [call for call in post.call_args_list if call.args[0] == "/api/benchmark"]
        assert len(calls) == 2
        assert all(call.args[1] == {} for call in calls)
