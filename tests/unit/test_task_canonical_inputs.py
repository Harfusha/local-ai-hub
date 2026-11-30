from __future__ import annotations

import asyncio
from typing import Literal

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.operation_contracts import operation_actions, validate_operation_arguments


@pytest.fixture(autouse=True)
def _active_task_mode(monkeypatch, tmp_path):
<<<<<<< HEAD
    # Exercise canonical dispatch after the operator diagnostics opt-in.
=======
    # Exercise canonical dispatch after the diagnostics opt-in.
>>>>>>> origin/feat/verified-execution-engine
    diagnostic_config = tmp_path / "diagnostic-config.toml"
    diagnostic_config.write_text('[telemetry]\nmode="full"\n', encoding="utf-8")
    monkeypatch.setattr(mcp_server, "CFG", {
        **mcp_server.CFG,
        "_defaults_path": None,
        "_config_path": str(diagnostic_config),
        "_runtime_override_path": None,
    })
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "high")
    monkeypatch.setattr(mcp_server.FEATURES, "local_semantic_analysis", True)
    monkeypatch.setattr(mcp_server.FEATURES, "local_code_generation_qualified", True)
    monkeypatch.setattr(mcp_server.FEATURES, "vision", True)
    monkeypatch.setattr(mcp_server.FEATURES, "local_vision_qualified", True)
    snapshot = OperationalModeSnapshot("active", 1, None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _state_dir: snapshot)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "_tools", dict(mcp_server.mcp._tool_manager._tools))
    if "local_ai_task" not in mcp_server.mcp._tool_manager._tools:
        mcp_server.mcp.add_tool(mcp_server.local_ai_task, name="local_ai_task")


class DummyClient:
    def __init__(self):
        self.calls = []

    def post(self, path, payload, **kwargs):
        self.calls.append((path, payload))
        return {"success": True}


@pytest.mark.parametrize(("action", "canonical", "retired"), [
    ("hardware_benchmark", {"prompt": "benchmark prompt"}, {"task": "old prompt"}),
    ("speculative_draft", {"task": "draft task"}, {"prompt": "old task"}),
    ("speculative_draft", {"candidate": "src/a.py"}, {"workspace": "src/a.py"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"task": "old prompt"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"context": "old image"}),
    ("eval_drift", {"task": "suite-a"}, {"prompt": "suite-a"}),
    ("complete_code", {"prompt": "prefix", "candidate": "suffix"}, {"context": "old prefix"}),
    ("complete_code", {"prompt": "prefix", "candidate": "suffix"}, {"task": "old suffix"}),
    ("scaffold", {"prompt": "spec", "language": "rust"}, {"task": "old spec"}),
    ("scaffold", {"prompt": "spec", "language": "rust"}, {"candidate": "rust"}),
    ("transcribe", {"candidate": "audio.wav"}, {"context": "old audio"}),
    ("transcribe", {"candidate": "audio.wav"}, {"task": "old audio"}),
    ("transcribe", {"candidate": "audio.wav"}, {"prompt": "old audio"}),
    ("eval_suite", {"task": "suite"}, {"prompt": "old suite"}),
    ("prompt_eval", {"prompt": "template"}, {"task": "old template"}),
    ("prompt_eval", {"prompt": "template"}, {"context": "old variables"}),
    ("candidate_create", {"candidate_data": {"name": "candidate-a"}}, {"task": "old name"}),
    ("candidate_create", {"candidate_data": {"name": "candidate-a"}}, {"candidate": "old name"}),
    ("candidate_create", {"candidate_data": {"name": "candidate-a"}}, {"prompt": "old name"}),
    ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, {"task": "old id"}),
    ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, {"evaluation_task_id": "old id"}),
    ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, {"prompt": "old id"}),
])
def test_registered_task_handler_rejects_retired_aliases_before_dispatch(
    action, canonical, retired, monkeypatch,
):
    client = DummyClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "high")
    monkeypatch.setattr(mcp_server.FEATURES, "local_semantic_analysis", True)
    monkeypatch.setattr(mcp_server.FEATURES, "local_code_generation_qualified", True)
    monkeypatch.setattr(mcp_server.FEATURES, "local_vision_qualified", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)

    result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_task", {"action": action, **canonical, **retired},
    ))

    assert client.calls == []
    assert "400" in str(result)


@pytest.mark.parametrize(("action", "arguments"), [
    ("candidate_create", {}),
    ("candidate_promote", {"candidate": "cand-a"}),
])
def test_registered_candidate_handler_requires_canonical_fields(action, arguments, monkeypatch):
    client = DummyClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_task", {"action": action, **arguments},
    ))

    assert client.calls == []
    assert "400" in str(result)


@pytest.mark.parametrize(("action", "arguments", "path", "expected"), [
    ("hardware_benchmark", {"prompt": "measure", "model": "m"}, "/api/benchmark/run",
     {"model": "m", "prompt": "measure", "num_tokens": 40}),
    ("hardware_benchmark", {"prompt": "measure", "model": "m", "context_tokens": 16384}, "/api/benchmark/run",
     {"model": "m", "prompt": "measure", "num_tokens": 40, "context_tokens": 16384}),
    ("speculative_draft", {"task": "draft", "candidate": "src/a.py", "context": "ctx", "root": "repo"},
     "/api/task/speculative_draft", {"task": "draft", "file": "src/a.py", "context": "ctx", "root": "repo"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png", "image_artifact_id": "image-id",
                 "screenshot_artifact_id": "shot-id", "bundle_artifact_id": "bundle-id"},
     "/api/task/vision", {"prompt": "inspect", "image": "image.png", "image_artifact_id": "image-id",
                          "screenshot_artifact_id": "shot-id", "bundle_artifact_id": "bundle-id"}),
    ("eval_drift", {}, "/api/task/eval_drift", {"suite_name": "default"}),
    ("complete_code", {"prompt": "prefix", "candidate": "suffix"}, "/api/complete",
     {"prefix": "prefix", "suffix": "suffix", "max_tokens": 80}),
    ("complete_code", {}, "/api/complete", {"prefix": "", "suffix": "", "max_tokens": 80}),
    ("scaffold", {"prompt": "spec", "language": "auto", "context": "ctx"}, "/api/task/scaffold",
     {"spec": "spec", "context": "ctx", "language": "python", "max_tokens": 4096, "model": ""}),
    ("transcribe", {"candidate": "audio.wav", "model": "m", "language": "fr"}, "/api/task/transcribe",
     {"audio_path": "audio.wav", "model": "m", "language": "fr"}),
    ("eval_suite", {"task": "suite-a", "model": "m", "cases": [
        {"id": "smoke", "input": "x", "expected": "y"},
    ]}, "/api/task/eval_suite", {
        "suite_name": "suite-a", "model": "m",
        "cases": [{"id": "smoke", "input": "x", "expected": "y"}],
    }),
    ("eval_suite", {}, "/api/task/eval_suite", {"suite_name": "default"}),
    ("prompt_eval", {"prompt": "template", "candidate_data": {}}, "/api/task/prompt_eval",
     {"template": "template", "variables": {}}),
    ("candidate_create", {"candidate_data": {
        "name": "candidate-a", "baseline_version": "v1", "candidate_version": "v2",
    }}, "/api/agent-state/learning", {"action": "create_candidate", "candidate": {
        "name": "candidate-a", "baseline_version": "v1", "candidate_version": "v2",
    }}),
    ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, "/api/agent-state/learning",
     {"action": "promote", "candidate_id": "cand-a", "approver": "user"}),
])
def test_registered_task_handler_dispatches_canonical_inputs(
    action, arguments, path, expected, monkeypatch,
):
    client = DummyClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    # MCP's registered Literal is a startup snapshot. Exercise handler mapping directly;
    # live schema gating is covered by the MCP contract tests.
    monkeypatch.setattr(mcp_server, "TaskAction", Literal[action])
    mcp_server.local_ai_task(action=action, **arguments)

    assert len(client.calls) == 1
    assert client.calls[0][0] == path
    assert {key: client.calls[0][1][key] for key in expected} == expected


def test_hardware_benchmark_projection_keeps_measurements_inside_response_budget(monkeypatch):
    class BenchmarkClient:
        def post(self, path, payload, **kwargs):
            assert path == "/api/benchmark/run"
            assert payload["context_tokens"] == 16384
            return {
                "success": True,
                "model": "qwen3.5:4b-nvfp4",
                "model_digest": "a" * 64,
                "model_digest_status": "verified_installed",
                "loaded_model_vram_bytes": 123456,
                "loaded_model_vram_status": "observed_loaded_model",
                "tokens_generated": 8,
                "token_count_method": "backend_eval_count",
                "ttft_ms": 12.3,
                "call_latency_ms": 45.6,
                "latency_basis": "ttft",
                "tokens_per_second": 100.2,
                "hardware_score": 80.1,
                "generation_duration_ms": 8.0,
                "load_duration_ms": 1.2,
                "requested_context_tokens": 16384,
                "loaded_model_context_tokens": 16384,
                "context_qualified": True,
                "context_qualification_status": "verified",
                "prompt_eval_count": 8192,
                "prompt_eval_count_method": "backend_prompt_eval_count",
                "prompt_eval_duration_ms": 250.0,
                "prefill_tokens_per_second": 32768.0,
                "queue_wait_ms": 2.1,
                "peak_vram_bytes": 987654,
                "peak_vram_scope": "device_wide_sampled_during_inference",
                "initial_vram": {"vram_used_mb": 3, "vram_total_mb": 15},
                "final_vram": {"vram_used_mb": 4, "vram_total_mb": 15},
                "verbose_debug_detail": "x" * 8000,
            }

    monkeypatch.setattr(mcp_server, "CLIENT", BenchmarkClient())
    monkeypatch.setattr(mcp_server, "TaskAction", Literal["hardware_benchmark"])
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda *_args: True)

    result = mcp_server.local_ai_task(
        action="hardware_benchmark", model="qwen3.5:4b-nvfp4", prompt="measure",
        max_tokens=8, context_tokens=16384,
        max_response_tokens=512, response_profile="compact",
    )

    assert result["success"] is True
    assert result["tokens_per_second"] == 100.2
    assert result["requested_context_tokens"] == 16384
    assert result["loaded_model_context_tokens"] == 16384
    assert result["context_qualified"] is True
    assert result["context_qualification_status"] == "verified"
    assert result["prompt_eval_count"] == 8192
    assert result["prompt_eval_count_method"] == "backend_prompt_eval_count"
    assert result["prompt_eval_duration_ms"] == 250.0
    assert result["prefill_tokens_per_second"] == 32768.0
    assert result["peak_vram_bytes"] == 987654
    assert result["loaded_model_vram_bytes"] == 123456
    assert result["response_budget"]["returned_tokens"] <= 512
    assert result["response_budget"]["truncated"] is True


def test_vision_contract_keeps_distinct_artifact_inputs():
    values = {
        "prompt": "inspect", "candidate": "image.png", "root": "repo",
        "image_artifact_id": "image", "screenshot_artifact_id": "screen",
        "baseline_screenshot_artifact_id": "baseline", "bundle_artifact_id": "bundle",
        "dom_artifact_id": "dom-id", "accessibility_artifact_id": "a11y-id",
        "computed_styles_artifact_id": "styles-id", "runtime_artifact_id": "runtime-id",
        "network_artifact_id": "network-id", "source": "browser",
        "cloud_fallback": True, "dom": {}, "accessibility": {}, "computed_styles": {},
        "runtime": {}, "viewport": {}, "page": {}, "bundle": {},
        "json_schema": {},
    }
    assert validate_operation_arguments("local_ai_task", "vision", values) is None


@pytest.mark.parametrize("alias", [
    {"html": "<main />"},
    {"accessibility_snapshot": {}},
    {"computed_style_data": {}},
    {"runtime_context": {}},
])
def test_vision_contract_rejects_retired_inline_aliases(alias):
    values = {"prompt": "inspect", "candidate": "image.png", **alias}
    assert validate_operation_arguments("local_ai_task", "vision", values) is not None


@pytest.mark.parametrize(("action", "arguments", "alias"), [
    ("hardware_benchmark", {"prompt": "benchmark"}, {"task": "old prompt"}),
    ("speculative_draft", {"task": "draft"}, {"prompt": "old task"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"context": "old image"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"html": "<main />"}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"accessibility_snapshot": {}}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"computed_style_data": {}}),
    ("vision", {"prompt": "inspect", "candidate": "image.png"}, {"runtime_context": {}}),
    ("eval_drift", {"task": "suite"}, {"prompt": "old suite"}),
    ("complete_code", {"prompt": "prefix", "candidate": "suffix"}, {"task": "old suffix"}),
    ("scaffold", {"prompt": "spec", "language": "rust"}, {"candidate": "old language"}),
    ("transcribe", {"candidate": "audio.wav"}, {"prompt": "old audio"}),
    ("eval_suite", {"task": "suite"}, {"prompt": "old suite"}),
    ("prompt_eval", {"prompt": "template"}, {"context": "old variables"}),
    ("candidate_create", {"candidate_data": {}}, {"task": "old name"}),
    ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, {"evaluation_task_id": "old id"}),
])
def test_direct_task_impl_rejects_retired_aliases(action, arguments, alias, monkeypatch):
    client = DummyClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    implementation = mcp_server.local_ai_task
    while hasattr(implementation, "__wrapped__"):
        implementation = implementation.__wrapped__

    result = implementation(action=action, **arguments, **alias)

    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert client.calls == []


def test_task_action_contract_accepts_canonical_task_inputs_and_rejects_aliases():
    cases = [
        ("hardware_benchmark", {"prompt": "benchmark"}, {"task": "alias"}),
        ("speculative_draft", {"task": "draft", "candidate": "src/a.py"}, {"prompt": "alias"}),
        ("vision", {"prompt": "inspect", "candidate": "image.png", "screenshot_artifact_id": "shot"},
         {"task": "alias"}),
        ("eval_drift", {}, {"prompt": "alias"}),
        ("complete_code", {"prompt": "prefix", "candidate": "suffix"}, {"task": "alias"}),
        ("scaffold", {"prompt": "spec", "language": "auto"}, {"candidate": "alias"}),
        ("transcribe", {"candidate": "audio.wav"}, {"context": "alias"}),
        ("eval_suite", {"task": "suite"}, {"prompt": "alias"}),
        ("prompt_eval", {"prompt": "template"}, {"task": "alias"}),
        ("candidate_create", {"candidate_data": {}}, {"candidate": "alias"}),
        ("candidate_promote", {"candidate": "cand-a", "approver": "user"}, {"task": "alias"}),
    ]
    for action, canonical, alias in cases:
        assert validate_operation_arguments("local_ai_task", action, canonical) is None
        assert validate_operation_arguments("local_ai_task", action, {**canonical, **alias}) is not None


def test_benchmark_rejects_fields_outside_its_action_contract():
    assert validate_operation_arguments("local_ai_task", "benchmark", {}) is None
<<<<<<< HEAD
    assert validate_operation_arguments("local_ai_task", "benchmark", {"path": ""}) is None
    assert validate_operation_arguments("local_ai_task", "benchmark", {"audio_path": ""}) is not None
    assert validate_operation_arguments("local_ai_task", "benchmark", {"cloud_fallback": False}) is None
    assert validate_operation_arguments("local_ai_task", "benchmark", {"complexity": "auto"}) is None
    assert validate_operation_arguments(
        "local_ai_task", "benchmark", {"audio_path": "clip.wav"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_task", "benchmark", {"path": "clip.wav"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_task", "benchmark", {"cloud_fallback": True},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_task", "benchmark", {"complexity": "hard"},
    ) is not None
=======
    for field, value in (("path", ""), ("audio_path", ""), ("cloud_fallback", False), ("complexity", "auto")):
        assert validate_operation_arguments("local_ai_task", "benchmark", {field: value}) is not None
>>>>>>> origin/feat/git-change-intelligence


def test_candidate_action_schema_requires_canonical_inputs():
    assert validate_operation_arguments("local_ai_task", "candidate_create", {"candidate_data": {}}) is None
    assert validate_operation_arguments("local_ai_task", "candidate_create", {}) is not None
    assert validate_operation_arguments("local_ai_task", "candidate_promote", {
        "candidate": "cand-a", "approver": "user",
    }) is None
    assert validate_operation_arguments("local_ai_task", "candidate_promote", {
        "candidate": "cand-a",
    }) is not None


def test_hardware_benchmark_context_window_schema_is_bounded_and_strict():
    assert validate_operation_arguments("local_ai_task", "hardware_benchmark", {
        "prompt": "measure", "context_tokens": 4096,
    }) is None
    for invalid in (True, 4095, 32769, "16384"):
        assert validate_operation_arguments("local_ai_task", "hardware_benchmark", {
            "prompt": "measure", "context_tokens": invalid,
        }) is not None
