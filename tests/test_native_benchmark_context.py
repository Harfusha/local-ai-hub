"""Long context benchmark uses one exact admitted native worker; no actual model."""
from dataclasses import replace
import hashlib
import json
import struct
from types import SimpleNamespace
import time
from unittest.mock import patch

import pytest
from jsonschema import Draft202012Validator
from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.basalt_capacity import scoped_native_capacity_grant
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.operation_contracts import operation_tool_input_schema
from test_magnitude_provider import route as base_route, grant
from test_magnitude_runtime_integration import fake_service, _runtime
from test_backend_execution_identity import gguf_bytes, string


@pytest.fixture(params=[65536, 131072, 262144])
def route(request, base_route):
    # The merged benchmark requires exact owned GGUF identity as well as native
    # context. Use the existing tiny valid metadata fixture, not an 8-byte stub.
    data = gguf_bytes()
    prefix = string("test.context_length") + struct.pack("<I", 4)
    previous = prefix + struct.pack("<I", 8192)
    assert data.count(previous) == 1
    data = data.replace(previous, prefix + struct.pack("<I", request.param), 1)
    base_route.model_path.write_bytes(data)
    return replace(base_route, context=request.param, sha256=hashlib.sha256(data).hexdigest())


class Sample:
    def __init__(self, *, available=True, factor=1.0, battery=False):
        self.available, self.factor, self.battery = available, factor, battery
    def sample_vram(self):
        return {"available": self.available, "telemetry_stale": False,
                "context_budget_factor": self.factor, "dynamic_context_tokens": int(32768*self.factor),
                "vram_available_mb": 13000, "battery_saver": self.battery}
    def status(self):
        return self.sample_vram()


def build(route, monkeypatch, tmp_path, *, sample=None, state="ok"):
    runtime = _runtime(route, monkeypatch)
    config = runtime.config
    config.update(_execution_manifest={}, _explicit_model_execution_limits={"generic": []},
                  model_execution={"generic": {"context_tokens": 32768, "large_context_tokens": 32768,
                      "max_context_tokens": 32768, "max_prompt_tokens": 24000}})
    runtime.model_policy = ModelExecutionPolicy(config)
    scheduled = []
    def submit(model, *, execute, **kwargs):
        scheduled.append((model, kwargs))
        if state == "scheduler_denied":
            return {"success": False, "error_code": "resource_pressure", "error": "denied",
                    "operation_not_started": True, "retryable": True}
        with scoped_native_capacity_grant(grant(route)):
            if state != "not_loaded":
                runtime.prepare_model(model, post_unload_admission=lambda: {"state": "admitted"},
                                      deadline=time.monotonic()+3)
            if state == "route_drift":
                runtime.magnitude.route = replace(route)
            elif state == "grant_drift":
                runtime.magnitude.grant = grant(replace(route, context=route.context//2))
            elif state == "alias_missing":
                runtime.magnitude.native_id = None
            return execute()
    runner = HardwareBenchmarkRunner(tmp_path/"history.json", runtime=runtime,
                                     scheduler=SimpleNamespace(submit=submit), config=config,
                                     vram_balancer=sample or Sample())
    return runner, runtime, scheduled


def test_exact_physical_context_dispatches_once(route, fake_service, monkeypatch, tmp_path):
    calls, _ = fake_service
    runner, runtime, scheduled = build(route, monkeypatch, tmp_path)
    with patch.object(runtime, "request_stream", wraps=runtime.request_stream) as stream:
        result = runner.run(model=route.model, prompt="Reply OK", num_tokens=3, context_tokens=route.context)
    assert result["success"] is True, result
    assert stream.call_count == 1
    assert stream.call_args.args[1]["options"]["num_ctx"] == route.context
    assert scheduled[0][1]["request_context_tokens"] == route.context
    assert calls.count("verify") == calls.count("dispatch") == calls.count("load") == 1
    assert calls.count("properties") == 2
    assert result["context_qualified"] is True and result["backend_provider"] == "magnitude"
    assert result["inference_attempts"] == 1 and result["inference_attempts_status"] == "observed"
    assert result["requested_context_tokens"] == result["loaded_model_context_tokens"] == route.context
    assert json.loads((tmp_path/"history.json").read_text())[-1]["loaded_model_context_tokens"] == route.context


@pytest.mark.parametrize("state", ["not_loaded", "route_drift", "scheduler_denied", "grant_drift", "alias_missing"])
def test_failed_admission_never_dispatches(route, fake_service, monkeypatch, tmp_path, state):
    calls, _ = fake_service
    runner, runtime, scheduled = build(route, monkeypatch, tmp_path, state=state)
    with patch.object(runtime, "request_stream", wraps=runtime.request_stream) as stream:
        result = runner.run(model=route.model, prompt="Reply OK", num_tokens=3, context_tokens=route.context)
    assert result["success"] is False and result["operation_not_started"] is True, result
    assert result["inference_attempts"] == 0
    assert len(scheduled) == 1 and scheduled[0][1]["request_context_tokens"] == route.context
    assert stream.call_count == calls.count("dispatch") == 0


@pytest.mark.parametrize("state", ["wrong_context", "oversize", "unsupported", "no_scheduler", "unavailable", "pressure", "battery", "explicit_tier_cap", "implicit_model", "role_alias"])
def test_preflight_invalid_never_loads(route, fake_service, monkeypatch, tmp_path, state):
    calls, _ = fake_service
    sample = Sample(available=state != "unavailable", factor=0.5 if state == "pressure" else 1.0,
                    battery=state == "battery")
    runner, runtime, scheduled = build(route, monkeypatch, tmp_path, sample=sample)
    model, context = route.model, route.context
    if state == "wrong_context": context -= 1
    elif state == "oversize": context = 262145
    elif state == "unsupported": model = "ordinary:fixture"
    elif state == "no_scheduler": runner.scheduler = None
    elif state == "explicit_tier_cap": runner.config["_explicit_model_execution_limits"]["generic"] = ["max_context_tokens"]
    elif state == "implicit_model": model = ""
    elif state == "role_alias": model = "general"
    result = runner.run(model=model, prompt="Reply OK", num_tokens=3, context_tokens=context)
    assert result["success"] is False and result["operation_not_started"] is True, result
    assert result["inference_attempts"] == 0 and not scheduled and "load" not in calls and "dispatch" not in calls and "verify" not in calls
    assert "error_code" in result


@pytest.mark.parametrize("compact", [False, True])
def test_long_context_is_representable_in_registered_action_schema(compact):
    validator = Draft202012Validator(operation_tool_input_schema("local_ai_task", compact=compact))
    for value in (4096, 32768, 65536, 131072, 262144):
        assert validator.is_valid({"action": "hardware_benchmark", "model": "fixture", "context_tokens": value})
    for value in (True, 4095, 32769, 65535, 65537, 262145):
        assert not validator.is_valid({"action": "hardware_benchmark", "model": "fixture", "context_tokens": value})


@pytest.mark.parametrize("when", ["before_transport", "after_transport"])
def test_owner_replacement_between_receipt_and_physical_call(route, fake_service, monkeypatch, tmp_path, when):
    calls, _ = fake_service
    runner, runtime, _scheduled = build(route, monkeypatch, tmp_path)
    original = runtime.request_stream
    def race(*args, **kwargs):
        if when == "before_transport": runtime.magnitude.route = replace(route)
        result = original(*args, **kwargs)
        if when == "after_transport": runtime.magnitude.route = replace(route)
        return result
    monkeypatch.setattr(runtime, "request_stream", race)
    result = runner.run(model=route.model, prompt="Reply OK", num_tokens=3, context_tokens=route.context)
    assert result["success"] is False and result["retryable"] is False, result
    assert calls.count("dispatch") == (1 if when == "after_transport" else 0)
    if when == "before_transport": assert result["operation_not_started"] is True
    else:
        assert result["error_code"] == "benchmark_context_unverified"
        assert result["inference_attempts"] == 1 and result["inference_attempts_status"] == "observed"


def test_configuration_drift_in_scheduler_prevents_dispatch(route, fake_service, monkeypatch, tmp_path):
    calls, _ = fake_service
    runner, runtime, _scheduled = build(route, monkeypatch, tmp_path)
    original = runner.scheduler.submit
    def submit(*args, execute, **kwargs):
        def changed():
            runtime.config["magnitude"]["context_tokens"] -= 1
            return execute()
        return original(*args, execute=changed, **kwargs)
    runner.scheduler.submit = submit
    result = runner.run(model=route.model, prompt="Reply OK", num_tokens=3, context_tokens=route.context)
    assert result["success"] is False and result["operation_not_started"] is True
    assert calls.count("dispatch") == 0


@pytest.mark.parametrize("context,condition", [(131072,"ok"),(262144,"ok"),(65536,"not_qualified"),
    (131072,"wrong_engine"),(131072,"wrong_pack"),(131072,"wrong_kv"),(131072,"loaded_lower"),
    (131072,"configured_drift"),(131072,"owner_drift")])
def test_pinned_stq3_exact_existing_long_context_reference(tmp_path, monkeypatch, context, condition):
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE, WINDOWS_X64_V011
    from local_ai_hub.ollama import OllamaRuntime
    from test_basalt_provider import Fake
    model = STQ3_REFERENCE["logical_model"]
    hardware = {"basalt": {"compatible": True, "candidate": True}}
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: hardware)
    paths = {key: str(tmp_path/key) for key in ("pack", "executable", "python", "identity_proof")}
    for value in paths.values():
        from pathlib import Path
        Path(value).touch()
    entry = {**paths, "alias": "native", "context_tokens": context, "kv": "nvfp4", "spec": 8,
             "resident_budget_gib": 3, "prefill_chunk_tokens": 4096, "ram_reserve_mib": 6144,
             "vram_reserve_mib": 2560, "vram_cap_bytes": 16_000_000_000}
    if condition == "wrong_kv": entry["kv"] = "int8"
    config = {"server": {"state_dir": str(tmp_path/"state"), "ollama_url": "http://127.0.0.1:11434"},
              "ollama": {"enabled": False}, "llama_cpp": {"mode": "off"},
              "basalt": {"enabled": True, "models": {model: entry}}, "_hardware": hardware,
              "_execution_manifest": {}, "_explicit_model_execution_limits": {"generic": []},
              "model_execution": {"generic": {"context_tokens": 32768, "large_context_tokens": 32768,
                                                "max_context_tokens": 32768, "max_prompt_tokens": 24000}}}
    runtime = OllamaRuntime(config)
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", lambda *a, **k: pytest.fail("ordinary transport reached"))
    provider = runtime.basalt.provider_for_model(model)
    proof = {"runtime_version": WINDOWS_X64_V011["version"],
             "pack": {"sha256": STQ3_REFERENCE["sha256"], "file_identity": {"size_bytes": 1}},
             "engine": {"sha256": WINDOWS_X64_V011["engine_sha256"]},
             "metadata": {"architecture": "qwen4", "quantization": "stq3", "tokenizer_digest": "c"*64},
             "template_digest": "d"*64, "template_source": "fixture"}
    if condition == "wrong_pack": proof["pack"]["sha256"] = "0"*64
    if condition == "wrong_engine": proof["engine"]["sha256"] = "0"*64
    # The physical artifact is synthetic; exact existing pack/engine proof
    # policy and ready/health/model/plan verification remain actual source.
    monkeypatch.setattr(provider, "_read_identity_proof", lambda: proof)
    monkeypatch.setattr("local_ai_hub.basalt_provider.valid_basalt_artifact_proof", lambda *_: True)
    monkeypatch.setattr("local_ai_hub.basalt_identity.valid_basalt_artifact_proof", lambda *_: True)
    class Synthetic(Fake):
        dispatched = 0
        def start(self, **kwargs):
            super().start(**kwargs)
            allocated = context//2 if condition == "loaded_lower" else context
            self.ready = SimpleNamespace(alias="native", architecture="qwen4", context=allocated, gpu_index=0,
                health={"loaded": True, "model": "native"}, native_model="fixture-native",
                prefill_chunk_tokens=4096, model={"id": "native", "owned_by": "basalt", "context_length": allocated,
                "status": {"value": "loaded"}, "basalt": {"gpu_ids": [0], "kv": entry["kv"]}},
                plan={"cards": [{"smi": 0, "name": "fixture"}], "spec": 8, "arch": "qwen4",
                      "model": "fixture-native", "memory": {"context": allocated, "kv": entry["kv"]}})
        def open_stream(self, *args, **kwargs):
            self.dispatched += 1
            return super().open_stream(*args, **kwargs)
    fake = Synthetic()
    provider.runtime = fake
    scheduled = []
    def submit(target, *, execute, **kwargs):
        scheduled.append(kwargs)
        provider.prepare(target, deadline=time.monotonic()+3, should_stop=None, admit=lambda: {"state": "admitted"})
        if condition == "owner_drift": provider.route = replace(provider.route)
        if condition == "configured_drift": entry["context_tokens"] -= 1
        return execute()
    runner = HardwareBenchmarkRunner(tmp_path/"history.json", runtime=runtime,
        scheduler=SimpleNamespace(submit=submit), config=config, vram_balancer=Sample())
    with patch.object(runtime, "request_stream", wraps=runtime.request_stream) as stream:
        result = runner.run(model=model, prompt="Reply OK", num_tokens=3, context_tokens=context)
    if condition == "ok":
        assert result["success"] is True, result
        assert stream.call_count == fake.dispatched == fake.calls == 1
        assert stream.call_args.args[1]["options"]["num_ctx"] == context
        assert result["loaded_model_context_tokens"] == context and result["backend_provider"] == "basalt-cuda"
        assert result["model_digest"] == STQ3_REFERENCE["sha256"] and result["context_qualified"] is True
    else:
        assert result["success"] is False and result["operation_not_started"] is True, result
        assert stream.call_count == fake.dispatched == 0
        if condition in {"not_qualified","wrong_engine","wrong_pack","wrong_kv"}:
            assert not scheduled and fake.calls == 0
    if scheduled: assert scheduled[0]["request_context_tokens"] == context


@pytest.mark.parametrize("adapter", ["generic_mcp", "opencode"])
def test_actual_sdk_catalog_and_dispatch_preserve_exact_native_window(adapter, tmp_path, monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server as server
    from local_ai_hub.client_adapters.registry import ClientRegistry
    from local_ai_hub.config import load_config
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import set_operational_mode
    from local_ai_hub.operation_contracts import validate_operation_call
    cfg_path = tmp_path/"config.toml"
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/"state"))
        +'\n[hardware]\nprofile="high"\nauto_tune=false\n[features]\ntasks=true\nlocal_models=true\n'
        +'[models]\nprimary="fixture"\ngeneral="fixture"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n', encoding="utf-8")
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    set_operational_mode(cfg["server"]["state_dir"], "active")
    features = FeatureSet(cfg)
    monkeypatch.setattr(server, "CFG", cfg)
    monkeypatch.setattr(server, "_STATIC_SURFACE_ATTEMPTED", True)
    monkeypatch.setattr(server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    old_features, old_adapter = server.FEATURES, server._client_adapter
    monkeypatch.setattr(server, "FEATURES", old_features)
    monkeypatch.setattr(server, "_client_adapter", ClientRegistry.get(client_id=adapter))
    calls=[]
    def post(path, payload, **_kwargs):
        calls.append((path, dict(payload)))
        return {"success": True, "requested_context_tokens": payload["context_tokens"]}
    monkeypatch.setattr(server.CLIENT, "post", post)
    try:
        server._reconcile_feature_catalog(features)
        catalog = {tool.name: tool.inputSchema for tool in asyncio.run(server.mcp.list_tools())}
        schema = Draft202012Validator(catalog["local_ai_task"])
        for value in (32768, 65536, 131072, 262144, 32769, 65537, 262145):
            args = {"action": "hardware_benchmark", "model": "fixture", "prompt": "Synthetic", "max_tokens": 3,
                    "context_tokens": value}
            result = asyncio.run(server.mcp.call_tool("local_ai_task", args))[1]
            if value in (32768,65536,131072,262144):
                assert schema.is_valid(args) and validate_operation_call("local_ai_task",args,features) is None
                assert result["success"] is True, result
                assert calls[-1] == ("/api/benchmark/run", {"model": "fixture", "prompt": "Synthetic", "num_tokens": 3,
                                                            "context_tokens": value})
            else:
                assert not schema.is_valid(args) and validate_operation_call("local_ai_task",args,features) is not None
                assert result["success"] is False and result["status_code"] == 400
        assert len(calls) == 4
    finally:
        server._client_adapter = old_adapter
        server._reconcile_feature_catalog(old_features)
