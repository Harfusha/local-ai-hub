from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.services import LocalAIServices


def _services(config, tmp_path, *, llama_online=False, ollama_online=False, mode=""):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {**config, "server": {"state_dir": str(tmp_path)}}
    services.runtime = SimpleNamespace(
        is_online=lambda: ollama_online,
        installed_models=lambda: ["model"] if ollama_online else [],
        llama_cpp=SimpleNamespace(is_online=lambda: llama_online),
        llama_cpp_managed=SimpleNamespace(status=lambda: {"mode": mode}),
    )
    services.preprocessor = None
    return services


def test_doctor_reports_disabled_backends_as_off_not_failure(tmp_path):
    service = _services({"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}, tmp_path)
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        checks = service.run_doctor()["checks"]
    backend = next(row for row in checks if row["component"] == "Inference Backend")
    assert backend["status"] == "OFF"


def test_doctor_reports_both_mixed_backends_independently(tmp_path):
    service = _services(
        {"ollama": {"enabled": True}, "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True}},
        tmp_path, llama_online=False, ollama_online=True, mode="CUDA0",
    )
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        checks = service.run_doctor()["checks"]
    backends = {row["component"]: row for row in checks}
    assert backends["Inference Backend (Ollama)"]["status"] == "OK"
    assert backends["Inference Backend (llama.cpp)"]["status"] == "FAIL"
    assert "CUDA0" in backends["Inference Backend (llama.cpp)"]["detail"]


def test_doctor_reports_managed_llama_cpu_fallback_as_healthy(tmp_path):
    service = _services(
        {"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}},
        tmp_path,
        llama_online=True,
        mode="none",
    )
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        checks = service.run_doctor()["checks"]
    backend = next(row for row in checks if row["component"] == "Inference Backend (llama.cpp)")
    assert backend["status"] == "OK"
    assert "execution device: none" in backend["detail"]


def test_doctor_uses_ollama_only_when_selected(tmp_path):
    service = _services(
        {"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}},
        tmp_path,
        llama_online=True,
        ollama_online=False,
    )
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        checks = service.run_doctor()["checks"]
    backend = next(row for row in checks if row["component"].startswith("Inference Backend"))
    assert backend["component"] == "Inference Backend (Ollama)"
    assert backend["status"] == "FAIL"


def _native_doctor_service(tmp_path):
    import json
    from unittest.mock import Mock
    from local_ai_hub.basalt_identity import prepare_basalt_identity_receipt
    from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
    from local_ai_hub.basalt_runtime import BasaltConfig
    from local_ai_hub.ollama import OllamaRuntime
    from tests.unit.test_basalt_identity import pack

    model = "basalt:fixture"
    weights = pack(tmp_path / "weight.basalt")
    engine = tmp_path / "basalt.exe"
    engine.write_bytes(b"engine")
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")
    receipt = tmp_path / "proof.json"
    receipt.write_text(json.dumps(prepare_basalt_identity_receipt(weights, engine, runtime_version="0.11.0")))
    config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"},
              "basalt": {"enabled": True, "models": {model: {"pack": str(weights), "alias": "fixture", "executable": str(engine), "python": str(python), "identity_proof": str(receipt)}}}}
    service = _services(config, tmp_path)
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = service.config
    runtime._meta_cache = {}; runtime._meta_cache_at = {}
    runtime.llama_cpp = SimpleNamespace(is_online=Mock(return_value=False))
    native = SimpleNamespace(ready=None, request_json=Mock(side_effect=AssertionError("doctor must not start or probe a native server")))
    provider = BasaltProvider(BasaltRoute(model, BasaltConfig(engine, python, weights, "fixture"), identity_proof=receipt), runtime=native)
    runtime.basalt = BasaltProviderRouter([provider])
    runtime.model_listing_inventory = Mock(wraps=runtime.model_listing_inventory)
    runtime.ensure_running = Mock(side_effect=AssertionError("doctor must not start a provider"))
    service.runtime = runtime
    return service, runtime, native, engine, weights


def test_doctor_native_only_reports_exact_installed_identity_not_running(tmp_path):
    service, runtime, native, engine, weights = _native_doctor_service(tmp_path)
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        installed = service.run_doctor()
        engine.write_bytes(b"changed-engine")
        runtime._meta_cache_at["installed"] = 0
        unverified = service.run_doctor()
        weights.unlink()
        runtime._meta_cache_at["installed"] = 0
        absent = service.run_doctor()
    for result, status, expected_installed, expected_verified in (
        (installed, "OK", True, True), (unverified, "WARN", True, False), (absent, "WARN", False, None)
    ):
        rows = {row["component"]: row for row in result["checks"]}
        assert "Inference Backend" not in rows  # native is not globally off
        backend = rows["Inference Backend (Basalt)"]
        assert backend["status"] == status and "residency not checked" in backend["detail"]
        native_summary = result["native_backend"]
        assert native_summary["running"] is None
        [row] = native_summary["models"]
        assert row["installed"] is expected_installed and row["artifact_identity_verified"] is expected_verified
        assert row["resident"] is None and "digest" not in row
    assert runtime.model_listing_inventory.call_count == 3
    runtime.ensure_running.assert_not_called()
    native.request_json.assert_not_called()


def test_mixed_doctor_reuses_one_inventory_and_never_promotes_partial_native_row(tmp_path):
    from unittest.mock import Mock
    model = "basalt:fixture"
    config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True},
              "basalt": {"enabled": True, "models": {model: {"pack": "fixture.basalt", "alias": "fixture", "executable": "fixture.exe", "python": "fixture-python.exe"}}}}
    service = _services(config, tmp_path, ollama_online=True, llama_online=True)
    service.runtime.basalt = SimpleNamespace(supports=lambda target: target == model)
    service.runtime.model_listing_inventory = Mock(return_value={"complete": False, "models": [
        {"name": model, "backend": "basalt-cuda", "installed": True, "digest": "a" * 64}]})
    service.runtime.installed_models = Mock(side_effect=AssertionError("a second inventory would repeat artifact verification"))
    with patch("local_ai_hub.gpu_monitor.get_gpu_telemetry", return_value={"available": False}):
        result = service.run_doctor()
    rows = {row["component"]: row for row in result["checks"]}
    assert rows["Inference Backend (Ollama)"]["status"] == "OK"
    assert rows["Inference Backend (llama.cpp)"]["status"] == "OK"
    assert rows["Inference Backend (Basalt)"]["status"] == "WARN"
    [row] = result["native_backend"]["models"]
    assert row["installed"] is None and row["artifact_identity_verified"] is None
    service.runtime.model_listing_inventory.assert_called_once()
    service.runtime.installed_models.assert_not_called()
