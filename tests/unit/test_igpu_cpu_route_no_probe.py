from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub import llama_cpp_runtime as module
from local_ai_hub.model_policy import resource_device_for_model
from local_ai_hub.ollama import OllamaRuntime


def _runtime(tmp_path, *, backend="auto", igpu=False, cpu=False, cuda=False):
    config = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11438"},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "on", "backend": backend,
                      "models": {"prep": {"url": "http://127.0.0.1:12439"}}},
    }
    if igpu:
        config["_preprocessing_igpu"] = {"name": "Intel Iris Xe Graphics", "model_dir": str(tmp_path / "trained")}
    if cpu:
        config["_preprocessing_cpu"] = {"model_dir": str(tmp_path / "cpu")}
    if cuda:
        config["_preprocessing_cuda"] = {"model_dir": str(tmp_path / "cuda"), "name": "fixture"}
    return OllamaRuntime(config)


@pytest.mark.parametrize("stdout,returncode,qualified", [
    ("SYCL0: Intel Iris Xe Graphics", 0, [("SYCL0", 180.0)]),
    ("SYCL0: another device", 0, []),
    ("SYCL0: Intel Iris Xe Graphics\nSYCL1: Intel Iris Xe Graphics", 0, []),
    ("SYCL0: Intel Iris Xe Graphics", 1, []),
])
def test_igpu_cpu_capability_never_runs_device_probe_but_startup_still_qualifies(tmp_path, monkeypatch, stdout, returncode, qualified):
    runtime = _runtime(tmp_path, igpu=True)
    managed = runtime.llama_cpp_managed
    binary = tmp_path / "llama-server.exe"
    binary.write_bytes(b"synthetic executable never launched")
    monkeypatch.setattr(managed, "_find_server", lambda _root: binary)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(module, "run_hidden", fake_run)
    for _ in range(20):
        assert resource_device_for_model(runtime, "prep") is None
    assert runtime.cpu_route_device_for_model("unmapped") is None
    assert calls == []
    assert managed.device_attempts() == qualified
    assert len(calls) == 1 and calls[0][0] == [str(binary), "--list-devices"]
    assert calls[0][1]["timeout"] == 15


def test_cpu_cuda_and_ordinary_sycl_policy_unchanged(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path / "normal")
    managed = runtime.llama_cpp_managed
    monkeypatch.setattr(managed, "_intel_windows_gpu_available", lambda: False)
    assert resource_device_for_model(runtime, "prep") == "cpu"
    monkeypatch.setattr(managed, "_intel_windows_gpu_available", lambda: True)
    assert resource_device_for_model(runtime, "prep") is None
    assert [device for device, _ in managed.device_attempts()] == ["SYCL0", "none"]

    explicit_cpu = _runtime(tmp_path / "cpu", cpu=True)
    assert resource_device_for_model(explicit_cpu, "prep") == "cpu"
    assert explicit_cpu.llama_cpp_managed.device_attempts() == [("none", 180.0)]

    explicit_cuda = _runtime(tmp_path / "cuda", backend="cuda", cuda=True)
    assert resource_device_for_model(explicit_cuda, "prep") is None
    assert explicit_cuda.llama_cpp_managed.device_attempts() == [("CUDA0", 180.0)]


def test_earlier_explicit_cpu_marker_keeps_existing_device_attempt_precedence(tmp_path):
    runtime = _runtime(tmp_path, igpu=True, cpu=True)
    # CPU marker precedes iGPU in device_attempts(). Even if an unusual
    # fixture supplies both, keep the old exact precedence.
    assert runtime.llama_cpp_managed.device_attempts() == [("none", 180.0)]
    assert resource_device_for_model(runtime, "prep") == "cpu"
