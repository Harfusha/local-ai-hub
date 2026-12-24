from __future__ import annotations

import hashlib
import zipfile

import pytest

from local_ai_hub import llama_cpp_runtime as module
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


OFFICIAL_ASSET = "llama-b13584-bin-win-sycl-x64.zip"
OFFICIAL_SHA = "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915"


def _cfg(tmp_path, *, auxiliary=False, cpu=False):
    cfg = {"server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": False},
           "llama_cpp": {"mode": "on", "managed_model_filename": "local.gguf", "models": {
               "prep": {"url": "http://127.0.0.1:12439"}}},
           "_hardware": {"gpus": [{"vendor": "Intel", "name": "Intel Arc Graphics"}]}}
    if auxiliary:
        cfg["_preprocessing_igpu"] = {"name": "Intel Arc Graphics", "model_dir": str(tmp_path / "models-local")}
    if cpu:
        cfg["_preprocessing_cpu"] = {"model_dir": str(tmp_path / "models-local")}
    return cfg


def test_dedicated_sycl_pin_is_separate_from_existing_cpu_and_foreground(tmp_path):
    igpu = LlamaCppManagedRuntime(_cfg(tmp_path, auxiliary=True))
    cpu = LlamaCppManagedRuntime(_cfg(tmp_path, cpu=True))
    fore = LlamaCppManagedRuntime(_cfg(tmp_path))
    assert module.SYCL_PREPROCESSING_VERSION == "b13584"
    assert module.SYCL_PREPROCESSING_WINDOWS_X64 == (OFFICIAL_ASSET, OFFICIAL_SHA, "zip")
    assert igpu.runtime_dir.name == "llama.cpp-b13584-preprocessing"
    assert cpu.runtime_dir.name == "llama.cpp-b10964-preprocessing-cpu"
    assert fore.runtime_dir.name == "llama.cpp-b10964"
    assert igpu.pid_path != fore.pid_path and igpu.runtime_dir != fore.runtime_dir


@pytest.mark.parametrize("corrupt", [False, True])
def test_dedicated_sycl_provision_uses_verified_archive_not_fake_marker(tmp_path, monkeypatch, corrupt):
    runtime = LlamaCppManagedRuntime(_cfg(tmp_path, auxiliary=True))
    runtime.runtime_dir.mkdir(parents=True)
    runtime.model_dir.mkdir(parents=True)
    runtime.model_path.write_bytes(b"synthetic-model")
    archive = runtime.runtime_dir / OFFICIAL_ASSET
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("llama-server.exe", b"synthetic-server")
        bundle.writestr("ggml-sycl.dll", b"synthetic-sycl")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setattr(module, "SYCL_PREPROCESSING_WINDOWS_X64", (OFFICIAL_ASSET, "0" * 64 if corrupt else digest, "zip"))
    monkeypatch.setattr(runtime, "_host_platform", lambda: ("win32", "amd64"))
    monkeypatch.setattr(runtime, "_write_preset", lambda: None)
    monkeypatch.setattr(runtime, "_download", lambda *_args, **_kwargs: pytest.fail("must use staged verified asset"))
    marker = runtime.runtime_dir / ".runtime-sha256"
    if corrupt:
        with pytest.raises(RuntimeError, match="not provisioned"):
            runtime.provision(allow_download=False)
        assert not marker.exists()
        assert not (runtime.runtime_dir / "bin" / "llama-server.exe").exists()
    else:
        binary = runtime.provision(allow_download=False)
        assert binary.read_bytes() == b"synthetic-server"
        assert (binary.parent / "ggml-sycl.dll").read_bytes() == b"synthetic-sycl"
        assert marker.read_text(encoding="utf-8") == digest
