from __future__ import annotations

from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.tiered_ollama import TieredOllamaRuntime


class RuntimeStub:
    def __init__(self):
        self.requests = []

    def request(self, endpoint, payload=None, timeout=None, **_kwargs):
        self.requests.append((endpoint, payload, timeout))
        return {"success": True}


def _admitted_cpu_request(model: str) -> dict:
    payload = {
        "model": model,
        "options": {
            "num_gpu": 0,
            "num_thread": 4,
            "num_ctx": 8192,
            "num_predict": 128,
            "temperature": 0.1,
        },
    }
    resource = {
        "route_kind": "runtime_cpu",
        "model": model,
        "provider": "ollama",
        "device_kind": "cpu",
        "model_digest": None,
        "model_size_bytes": 2_000_000_000,
        "required_memory_bytes": 3_000_000_000,
        "cpu_threads": 4,
        "execution_settings_hash": execution_settings_identity(payload),
        "payload": payload,
    }
    return resource


def test_runtime_cpu_dispatch_uses_current_resource_admission_without_quality_manifest(monkeypatch):
    import local_ai_hub.model_capability_matrix as capability_matrix

    model = "qwen2.5-coder:7b"
    target = RuntimeStub()
    runtime = TieredOllamaRuntime(
        {"models": {"fast_code": model}},
        fast_runtime=target,
        smart_runtime=target,
    )
    resource = _admitted_cpu_request(model)
    name, selected, _peer = runtime._runtime_for_model(model)
    assert selected is target
    runtime._cpu_dispatch[(name, model)] = (target, resource)

    def forbidden_manifest_read(_config):
        raise AssertionError("runtime CPU dispatch must not consult a quality manifest")

    monkeypatch.setattr(capability_matrix, "load_execution_manifest", forbidden_manifest_read)

    result = runtime.request("/api/generate", resource["payload"])

    assert result == {"success": True}
    assert len(target.requests) == 1
    assert target.requests[0][0] == "/api/generate"


def test_runtime_cpu_dispatch_rejects_changed_settings_or_excess_output():
    model = "qwen2.5-coder:7b"
    target = RuntimeStub()
    runtime = TieredOllamaRuntime(
        {"models": {"fast_code": model}},
        fast_runtime=target,
        smart_runtime=target,
    )
    resource = _admitted_cpu_request(model)
    name, _selected, _peer = runtime._runtime_for_model(model)
    runtime._cpu_dispatch[(name, model)] = (target, resource)

    changed_settings = {**resource["payload"], "options": {**resource["payload"]["options"], "temperature": 0.2}}
    excessive_output = {**resource["payload"], "options": {**resource["payload"]["options"], "num_predict": 129}}

    assert not runtime._cpu_dispatch_current(name, target, model, changed_settings)
    assert not runtime._cpu_dispatch_current(name, target, model, excessive_output)


def test_cpu_dispatch_error_names_missing_resource_admission():
    model = "qwen2.5-coder:7b"
    target = RuntimeStub()
    runtime = TieredOllamaRuntime(
        {"models": {"fast_code": model}},
        fast_runtime=target,
        smart_runtime=target,
    )

    result = runtime.request("/api/generate", _admitted_cpu_request(model)["payload"])

    assert result["error_code"] == "execution_contract_mismatch"
    assert result["error"] == "CPU dispatch requires a current scheduler resource admission."
    assert result["operation_not_started"] is True
    assert target.requests == []

