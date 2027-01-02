from __future__ import annotations

import hashlib
import os
import zipfile

import pytest

from local_ai_hub import llama_cpp_runtime as module
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


NPU_ASSET = "llama-b13871-bin-win-openvino-2026.5.1-x64.zip"
NPU_SHA = "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6"


def _cfg(tmp_path):
    return {
        "server": {"state_dir": str(tmp_path)},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "on", "managed_model_filename": "local.gguf", "models": {
            "prep": {"url": "http://127.0.0.1:12439"}}},
        "_hardware": {"gpus": [{"vendor": "Intel", "name": "Intel Arc Graphics"}]},
        "_preprocessing_npu": {"name": "Gemma E2B QAT", "model_dir": str(tmp_path / "models-npu"),
                               "device": "OPENVINO2"},
    }


def test_exact_npu_pin_and_isolated_runtime_paths(tmp_path):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    fore_cfg = _cfg(tmp_path)
    del fore_cfg["_preprocessing_npu"]
    fore = LlamaCppManagedRuntime(fore_cfg)

    assert module.OPENVINO_NPU_PREPROCESSING_VERSION == "b13871"
    assert module.OPENVINO_NPU_PREPROCESSING_DEVICE == "OPENVINO2"
    assert module.OPENVINO_NPU_PREPROCESSING_ENV == ("GGML_OPENVINO_DEVICE", "NPU")
    assert module.OPENVINO_NPU_PREPROCESSING_WINDOWS_X64 == (NPU_ASSET, NPU_SHA, "zip")
    assert runtime.runtime_dir.name == "llama.cpp-b13871-openvino-npu-preprocessing"
    assert runtime.model_dir == (tmp_path / "models-npu").resolve()
    assert runtime.pid_path != fore.pid_path and runtime.log_path != fore.log_path


def test_npu_compiled_cache_is_persistent_and_scoped_to_runtime(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    monkeypatch.setenv("GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY", "1")
    monkeypatch.setenv("GGML_OPENVINO_SELF_CONTAINED_MMAP", "1")

    env = runtime._child_environment("OPENVINO2")
    expected = (
        tmp_path / "cache" / "openvino-compiled"
        / f"llama.cpp-b13871-{NPU_SHA}" / "NPU"
    )
    assert env is not None
    assert env["GGML_OPENVINO_DEVICE"] == "NPU"
    assert env["GGML_OPENVINO_COMPILED_MODEL_CACHE_DIR"] == str(expected.resolve())
    assert expected.is_dir()
    assert env["GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY"] == "0"
    assert env["GGML_OPENVINO_SELF_CONTAINED_MMAP"] == "0"
    assert os.environ["GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY"] == "1"
    assert runtime._child_environment("OPENVINO2")["GGML_OPENVINO_COMPILED_MODEL_CACHE_DIR"] == str(expected.resolve())


def test_npu_marker_is_exclusive_and_typed(tmp_path):
    cfg = _cfg(tmp_path)
    cfg["_preprocessing_npu"]["device"] = "NPU"
    with pytest.raises(ValueError, match="exclusive OPENVINO2"):
        LlamaCppManagedRuntime(cfg)
    cfg = _cfg(tmp_path)
    cfg["_preprocessing_igpu"] = {"name": "Arc", "model_dir": str(tmp_path / "models-igpu")}
    with pytest.raises(ValueError, match="exclusive OPENVINO2"):
        LlamaCppManagedRuntime(cfg)
    cfg = _cfg(tmp_path)
    cfg["_preprocessing_npu"] = "OPENVINO2"
    with pytest.raises(ValueError, match="marker must be an object"):
        LlamaCppManagedRuntime(cfg)
    cfg = _cfg(tmp_path)
    cfg["llama_cpp"]["backend"] = "cuda"
    with pytest.raises(ValueError, match="competing CUDA"):
        LlamaCppManagedRuntime(cfg)


def test_child_environment_and_router_args_are_exact_and_fail_closed(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    monkeypatch.setenv("GGML_OPENVINO_DEVICE", "GPU")
    child = runtime._child_environment("OPENVINO2")
    assert child is not None and child["GGML_OPENVINO_DEVICE"] == "NPU"
    assert os.environ["GGML_OPENVINO_DEVICE"] == "GPU"
    args = runtime._router_start_args(tmp_path / "llama-server.exe", 24567, "OPENVINO2", frozenset())
    assert args.count("--device") == 1
    assert args[args.index("--device") + 1] == "OPENVINO2"
    with pytest.raises(ValueError, match="fallback"):
        runtime._child_environment("CPU")
    with pytest.raises(ValueError, match="fallback"):
        runtime._router_start_args(tmp_path / "llama-server.exe", 24567, "CPU", frozenset())


def test_npu_provision_uses_exact_pinned_archive_without_download(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    runtime.runtime_dir.mkdir(parents=True)
    runtime.model_dir.mkdir(parents=True)
    runtime.model_path.write_bytes(b"synthetic-model")
    archive = runtime.runtime_dir / NPU_ASSET
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("llama-server.exe", b"synthetic-server")
        bundle.writestr("openvino.dll", b"synthetic-openvino")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setattr(module, "OPENVINO_NPU_PREPROCESSING_WINDOWS_X64", (NPU_ASSET, digest, "zip"))
    monkeypatch.setattr(runtime, "_host_platform", lambda: ("win32", "amd64"))
    monkeypatch.setattr(runtime, "_write_preset", lambda: None)
    monkeypatch.setattr(runtime, "_download", lambda *_a, **_k: pytest.fail("must not download"))
    binary = runtime.provision(allow_download=False)
    assert binary.read_bytes() == b"synthetic-server"
    assert (binary.parent / "openvino.dll").read_bytes() == b"synthetic-openvino"
    assert (runtime.runtime_dir / ".runtime-sha256").read_text(encoding="utf-8") == digest


def test_npu_provision_rejects_non_windows_without_fallback(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    monkeypatch.setattr(runtime, "_host_platform", lambda: ("linux", "x86_64"))
    with pytest.raises(RuntimeError, match="Windows x64"):
        runtime.provision(allow_download=False)


def test_npu_stop_confirms_owned_pre_spawn_cleanup_without_listener(tmp_path):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    runtime._startup_attempted = True
    runtime._startup_cleanup_confirmed = True
    assert not runtime.pid_path.exists()
    assert runtime.stop() is True


def test_npu_unique_device_probe_is_cached_only_for_same_owned_generation(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path))
    binary = tmp_path / "llama-server.exe"
    binary.write_bytes(b"synthetic-server")
    monkeypatch.setattr(runtime, "_find_server", lambda _root: binary)
    current = {"identity": (1234, 5678), "generation": ("route-a", 1234, 5678)}
    monkeypatch.setattr(runtime, "process_identity", lambda: current["identity"])
    monkeypatch.setattr(runtime, "owned_startup_generation", lambda: current["generation"])
    calls = []

    class Result:
        returncode = 0
        stdout = "OPENVINO2: Intel NPU 3720 Gemma E2B QAT"
        stderr = ""
        stdout_truncated = False
        stderr_truncated = False

    monkeypatch.setattr(module, "run_hidden", lambda *_a, **_k: calls.append(1) or Result())
    expected = [("OPENVINO2", 180.0)]
    assert runtime.device_attempts() == expected
    assert runtime.device_attempts() == expected
    assert len(calls) == 1

    current["identity"] = (4321, 8765)
    current["generation"] = ("route-b", 4321, 8765)
    assert runtime.device_attempts() == expected
    assert len(calls) == 2