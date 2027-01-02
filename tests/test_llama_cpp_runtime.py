from __future__ import annotations

import pytest

import hashlib
import io
import json
import os
import socket
import threading
import time
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, llama_cpp_backend_selection, llama_cpp_managed_selected
from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.inference_route import scoped_required_inference_device
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("separate_directory", [False, True])
def test_vision_preset_matches_route_model_and_global_projector(tmp_path, separate_directory):
    from local_ai_hub.model_file_identity import model_file_stat_identity

    route = {"model_filename": "model.gguf", "mmproj_filename": "proj.gguf"}
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"vision": "candidate"},
        "llama_cpp": {"managed_model_logicals": ["candidate"], "models": {"candidate": route}},
    })
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
    directory = runtime.model_dir
    if separate_directory:
        directory = tmp_path / "other-models"
        directory.mkdir()
        route["model_dir"] = str(directory)
        (runtime.model_dir / "model.gguf").write_bytes(b"wrong model")
    model = directory / "model.gguf"
    projector = runtime.model_dir / "proj.gguf"
    model.write_bytes(b"model")
    projector.write_bytes(b"projector")
    preset = runtime.runtime_dir / "hub.models.ini"
    preset.write_bytes(b"preset")
    proof = {
        "route": runtime._vision_route_digest(),
        "preset_stat": list(model_file_stat_identity(preset)),
        "assets": {
            "model_filename": {"filename": model.name, "stat": runtime._lazy_asset_stat(model)},
            "mmproj_filename": {"filename": projector.name, "stat": runtime._lazy_asset_stat(projector)},
        },
    }
    assert runtime._vision_preset_matches(proof)
    if separate_directory:
        proof["assets"]["model_filename"]["stat"] = runtime._lazy_asset_stat(runtime.model_dir / "model.gguf")
    else:
        model.write_bytes(b"changed model")
    assert not runtime._vision_preset_matches(proof)


def test_managed_preset_hash_reused_until_preset_changes(tmp_path, monkeypatch):
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime.runtime_dir = tmp_path
    monkeypatch.setattr(runtime, "_vision_route_digest", lambda: "route")
    preset, binary = tmp_path / "hub.models.ini", tmp_path / "llama-server.exe"
    preset.write_bytes(b"first preset")
    binary.write_bytes(b"runtime fixture")
    hashes = []
    original = runtime._sha256

    def counted(path):
        hashes.append(path)
        return original(path)

    monkeypatch.setattr(runtime, "_sha256", counted)
    native = {"executable": str(binary)}
    first = runtime._inventory_artifact_proof(native)
    second = runtime._inventory_artifact_proof(native)
    assert first["preset_sha256"] == second["preset_sha256"]
    assert hashes == [preset]
    preset.write_bytes(b"replacement preset")
    third = runtime._inventory_artifact_proof(native)
    assert third["preset_sha256"] != first["preset_sha256"]
    assert hashes == [preset, preset]


def test_managed_asset_hash_reused_across_model_switches(tmp_path, monkeypatch):
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime.model_dir = tmp_path
    first, second = tmp_path / "first.gguf", tmp_path / "second.gguf"
    first.write_bytes(b"first model")
    second.write_bytes(b"second model")

    def digest(data):
        return hashlib.sha256(data).hexdigest()

    hashes = []
    original = runtime._sha256

    def counted(path):
        hashes.append(path)
        return original(path)

    monkeypatch.setattr(runtime, "_sha256", counted)
    for path, expected in ((first, digest(b"first model")), (second, digest(b"second model")),
                           (first, digest(b"first model")), (second, digest(b"second model"))):
        assert runtime._verify_model_asset_once(path, expected)
    assert hashes == [first, second]
    first.write_bytes(b"replacement model")
    assert not runtime._verify_model_asset_once(first, digest(b"first model"))
    assert runtime._verify_model_asset_once(first, digest(b"replacement model"))
    assert hashes == [first, second, first, first]


@pytest.mark.parametrize(("allow_download", "allow_models", "expected"), [
    (True, False, 0), (False, True, 0), (True, True, 1),
])
def test_provision_requires_separate_model_download_consent(tmp_path, allow_download, allow_models, expected):
    # This fixture is explicitly a synthetic Windows executable. The Debian
    # host's managed Linux distribution rejection is tested separately.
    with patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("win32", "amd64")):
        runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"mode": "on"}})
        runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
        binary = runtime.runtime_dir / "llama-server.exe"
        binary.write_bytes(b"synthetic server")
        (runtime.runtime_dir / ".runtime-sha256").write_text(runtime.runtime_asset()[1], encoding="utf-8")
        with patch.object(runtime, "_find_server", return_value=binary), \
             patch.object(runtime, "_uses_global_model_file", return_value=False), \
             patch.object(runtime, "_configured_routes", return_value=((), ())), \
             patch.object(runtime, "_download") as download, \
             patch.object(runtime, "_provision_catalog_models") as provision_models:
            assert runtime.provision(allow_download=allow_download, allow_model_download=allow_models) == binary
            assert provision_models.call_count == expected
            download.assert_not_called()


def test_preprocessing_sycl_qualifies_by_name_and_rejects_ambiguity():
    from local_ai_hub.llama_cpp_runtime import qualified_sycl_device
    output = "SYCL0: Intel(R) Arc A770 (8192 MiB)\nSYCL1: Intel(R) Iris(R) Xe Graphics (4096 MiB)"
    assert qualified_sycl_device(output, "Intel Iris Xe Graphics") == "SYCL1"
    assert qualified_sycl_device("SYCL0: Intel Arc A770", "Intel Iris Xe Graphics") is None
    assert qualified_sycl_device(output + "\nSYCL2: Intel Iris Xe Graphics", "Intel Iris Xe Graphics") is None


def test_preprocessing_sycl_rejects_truncated_device_inventory(tmp_path, monkeypatch):
    from local_ai_hub import llama_cpp_runtime as module
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on"},
        "_preprocessing_igpu": {"name": "Intel Iris Xe Graphics", "model_dir": str(tmp_path / "trained")},
    })
    binary = tmp_path / "llama-server.exe"
    binary.write_bytes(b"synthetic runner")
    monkeypatch.setattr(runtime, "_find_server", lambda _root: binary)
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="SYCL0: Intel Iris Xe Graphics", stderr="",
                               stdout_truncated=True, stderr_truncated=False)

    monkeypatch.setattr(module, "run_hidden", run_hidden)
    assert runtime.device_attempts() == []
    assert calls[0][1]["max_output_bytes"] == 128_000


def test_preprocessing_managed_instance_is_separate_from_foreground(tmp_path):
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11438"},
           "llama_cpp": {"mode": "on", "models": {"prep": {"url": "http://127.0.0.1:12439"}}},
           "ollama": {"enabled": False}}
    foreground = LlamaCppManagedRuntime(cfg)
    background = LlamaCppManagedRuntime({**cfg, "_preprocessing_igpu": {"name": "Intel Iris Xe Graphics", "model_dir": str(tmp_path / "trained")}})
    assert background.runtime_dir != foreground.runtime_dir
    assert background.pid_path != foreground.pid_path
    assert background.mode_path != foreground.mode_path
    assert background.log_path != foreground.log_path
    assert background.model_dir == tmp_path / "trained"
    assert background._port_and_url() == (12439, "http://127.0.0.1:12439")
    assert background.current_device() is None
    assert background.device_attempts() == []


def test_preprocessing_does_not_accept_old_ollama_ownership(tmp_path, monkeypatch):
    from local_ai_hub import ollama
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11438"},
           "llama_cpp": {"mode": "on"}, "ollama": {"enabled": False},
           "_preprocessing_igpu": {"name": "Intel Iris Xe", "model_dir": str(tmp_path / "trained")}}
    runtime = OllamaRuntime(cfg, managed_name="ollama-background")
    monkeypatch.setattr(runtime, "_read_managed_owner", lambda: {"pid": 123})
    monkeypatch.setattr(ollama, "process_owner_state", lambda *_: "owned")
    monkeypatch.setattr(runtime.llama_cpp, "available_models", lambda: [])
    monkeypatch.setattr(runtime.llama_cpp_managed, "status", lambda: {"url": "http://127.0.0.1:12439"})
    assert runtime.managed_profile_status()["managed"] is False
    assert runtime.managed_profile_status()["pid"] is None


@pytest.mark.parametrize("profile", ["short-q4", "long-q4"])
def test_pinned_qwen_q4_prompt_cache_matches_measurement(tmp_path, monkeypatch, profile):
    from local_ai_hub.preprocessing_speculative_presets import (
        RUNNER_CAPABILITY, short_speculation_options, short_speculation_parameters,
    )

    logical = "qwen3.5:4b-q4_K_M"
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    entry = short_speculation_parameters(logical, profile=profile)
    for key in ("model_filename", "spec_draft_model_filename"):
        (model_dir / entry[key]).write_bytes(b"synthetic asset")
    options = frozenset({
        RUNNER_CAPABILITY, "spec-type:draft-dflash2",
        "--spec-type", "--model-draft", "--spec-draft-n-max",
        "--cache-type-k", "--cache-type-v", "--flash-attn", "--parallel",
        "--no-models-autoload", "--ctx-size", "--n-gpu-layers", "--threads",
        "--threads-batch", "--batch-size", "--ubatch-size", "--load-mode",
        "--lazy-mode", "--fit", "--context-shift", "--no-context-shift", "--cache-ram",
        *("--" + key for key in short_speculation_options(logical, entry)),
    })

    def runtime(cache, named=True):
        route = entry if named else short_speculation_parameters(logical)
        config = {
            "server": {"state_dir": str(tmp_path / "state")},
            "_preprocessing_cuda": {"model_dir": str(model_dir)},
            "llama_cpp": {"backend": "cuda", "mode": "on", "parallel": 1,
                          "managed_model_logicals": [logical], "models": {logical: {
                              **route, "url": "http://127.0.0.1:12441",
                              "served_model": "hub-prep-test"}}},
        }
        if cache is not None:
            config["background_gpu"] = {"prompt_cache_mib": cache}
        result = LlamaCppManagedRuntime(config)
        # This is a preset rendering test, not a model identity qualification.
        monkeypatch.setattr(result, "_verify_model_asset_once", lambda *a, **k: True)
        return result

    for require_capabilities in (False, True):
        for cache in (None, 1, 512, 8192):
            with pytest.raises(ValueError, match="prompt_cache_mib=0"):
                runtime(cache)._write_preset(device="CUDA0", supported_options=options,
                                             require_capabilities=require_capabilities)
        good = runtime(0)
        good._write_preset(device="CUDA0", supported_options=options,
                           require_capabilities=require_capabilities)
        assert "cache-ram = 0\n" in (good.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
        legacy = runtime(None, named=False)
        legacy._write_preset(device="CUDA0", supported_options=options,
                             require_capabilities=require_capabilities)
        assert "cache-ram = 512\n" in (legacy.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")


@pytest.mark.parametrize("first_role,device", [("cuda", "CUDA0"), ("cpu", "none")])
def test_managed_preprocessing_asset_hashes_once_per_process_across_presets_and_roles(tmp_path, monkeypatch, first_role, device):
    from local_ai_hub import llama_cpp_runtime as module
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model = model_dir / "candidate-q4.gguf"
    model.write_bytes(b"first synthetic model bytes")
    original_digest = hashlib.sha256(model.read_bytes()).hexdigest()
    raw_sha = LlamaCppManagedRuntime._sha256
    hashed = []
    def counted(path):
        hashed.append(path.resolve())
        return raw_sha(path)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_sha256", staticmethod(counted))
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(module, "_windows_avx512f_available", lambda: True)

    def runtime(role, digest=original_digest):
        flag = "_preprocessing_" + role
        return LlamaCppManagedRuntime({
            "server": {"state_dir": str(tmp_path / "state")},
            "_hardware": {"gpus": [{"vendor": "nvidia", "name": "Synthetic NVIDIA"}]},
            flag: {"model_dir": str(model_dir), "name": "Synthetic NVIDIA"},
            "llama_cpp": {"backend": "cuda" if role == "cuda" else "auto", "mode": "on",
                "managed_model_logicals": ["candidate"], "models": {"candidate": {
                    "url": "http://127.0.0.1:12441", "served_model": "hub-prep-test",
                    "model_filename": model.name, "model_sha256": digest, "context_length": 8192}}},
        })

    first = runtime(first_role)
    first.runtime_dir.mkdir(parents=True)
    binary = first.runtime_dir / "llama-server.exe"
    binary.write_bytes(b"synthetic server")
    if first_role == "cuda":
        (first.runtime_dir / "cudart64_13.dll").write_bytes(b"synthetic CUDA")
    marker = ":".join(asset[1] for asset in module.CUDA_WINDOWS_X64) if first_role == "cuda" else first.runtime_asset()[1]
    (first.runtime_dir / ".runtime-sha256").write_text(marker, encoding="utf-8")
    assert first.provision(allow_download=False) == binary  # first preset in actual provision
    first._write_preset(device=device, supported_options=frozenset({"--cache-ram"}), require_capabilities=True)
    assert first.provision(allow_download=False) == binary  # normal server reactivation
    assert hashed == [model.resolve()]
    other = runtime("cpu" if first_role == "cuda" else "cuda")
    other._write_preset(device="none" if first_role == "cuda" else "CUDA0")
    assert hashed == [model.resolve()]  # same asset across separate runtime instances/roles
    assert "model = " + model.resolve().as_posix() in (other.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")

    before = model.stat()
    model.write_bytes(b"other synthetic model bytes")
    os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert model.stat().st_size == before.st_size and model.stat().st_mtime_ns == before.st_mtime_ns
    for _ in range(2):
        with pytest.raises(RuntimeError, match="wrong SHA-256"):
            first._write_preset(device=device)
    assert len(hashed) == 3  # changed bytes cannot reuse success, and failed verification is never cached
    replacement_digest = hashlib.sha256(model.read_bytes()).hexdigest()
    replacement = runtime(first_role, replacement_digest)
    replacement._write_preset(device=device)
    replacement._write_preset(device=device)
    assert len(hashed) == 4  # new configured digest verifies once, then reuses
    assert replacement._sha256(model) == replacement_digest  # explicit/raw verification is still independent
    assert len(hashed) == 5
    model.unlink()
    with pytest.raises(RuntimeError, match="missing"):
        replacement._write_preset(device=device)
    assert len(hashed) == 5


def test_global_pinned_model_provision_and_preset_share_verification(tmp_path, monkeypatch):
    from local_ai_hub import llama_cpp_runtime as module
    content = b"synthetic pinned global model"
    digest = hashlib.sha256(content).hexdigest()
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        "backend": "auto", "managed_model_filename": "global.gguf", "managed_model_sha256": digest,
        "managed_model_logicals": ["global"], "models": {"global": {"url": "http://127.0.0.1:12438",
            "served_model": "hub-global", "model_filename": "global.gguf", "model_sha256": digest}}}})
    runtime.model_dir.mkdir(parents=True)
    runtime.model_path.write_bytes(content)
    runtime.runtime_dir.mkdir(parents=True)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(module, "_windows_avx512f_available", lambda: True)
    (runtime.runtime_dir / "llama-server.exe").write_bytes(b"synthetic server")
    (runtime.runtime_dir / ".runtime-sha256").write_text(runtime.runtime_asset()[1], encoding="utf-8")
    calls = []
    original = runtime._sha256
    monkeypatch.setattr(runtime, "_sha256", lambda path: calls.append(path) or original(path))
    runtime.provision(allow_download=False)
    runtime._write_preset(device="none")
    runtime.provision(allow_download=False)
    assert calls == [runtime.model_path.resolve()]


class LlamaCppRuntimeTests(unittest.TestCase):
    def test_exact_managed_cuda_runner_reports_no_in_place_resize(self):
        router = object.__new__(LlamaCppRouter)
        router.managed_runtime = SimpleNamespace(
            cuda_selected=True,
            current_device=lambda: "CUDA0",
        )

        self.assertEqual(router._managed_runner_resize_capabilities(), {
            "in_place_context_resize": False,
            "in_place_moe_placement_resize": False,
        })

        router.managed_runtime.current_device = lambda: None
        self.assertIsNone(router._managed_runner_resize_capabilities())

    def test_cuda_runtime_pin_matches_upstream_b13584_attestation_subjects(self):
        from local_ai_hub import llama_cpp_runtime

        self.assertEqual(llama_cpp_runtime.CUDA_VERSION, "b13584")
        self.assertEqual(llama_cpp_runtime.CUDA_WINDOWS_X64, (
            ("llama-b13584-bin-win-cuda-13.5-x64.zip",
             "3517d60026fdd97df5e972770d32ac14096fe00934a475dadf09d3ad52d573cd", "zip"),
            ("cudart-llama-bin-win-cuda-13.5-x64.zip",
             "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba", "zip"),
        ))

    def _prepared_fallback(self, runtime):
        # These fixtures represent the installed Ollama artifact without contacting a server.
        runtime.model_digest = lambda _model, **_kwargs: "a" * 64
        port, _ = runtime.llama_cpp_managed._port_and_url()
        probe = socket.socket()
        try:
            probe.bind(("127.0.0.1", port))
            probe.close()
        except OSError:
            probe.close()
            free_probe = socket.socket()
            free_probe.bind(("127.0.0.1", 0))
            free_port = free_probe.getsockname()[1]
            free_probe.close()
            port_patch = patch.object(
                runtime.llama_cpp_managed,
                "_port_and_url",
                return_value=(free_port, f"http://127.0.0.1:{free_port}"),
            )
            port_patch.start()
            self.addCleanup(port_patch.stop)
            if "candidate" in runtime.config.get("llama_cpp", {}).get("models", {}):
                runtime.config["llama_cpp"]["models"]["candidate"]["url"] = f"http://127.0.0.1:{free_port}"
        guard = runtime._reserve_mixed_cuda_endpoint()
        self.assertIsNotNone(guard)
        runtime._mixed_fallback_guard = guard
        runtime._mixed_fallback_model = "candidate"
        runtime._mixed_fallback_admitted = True
        self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")

    def test_mixed_route_uses_cuda_only_for_explicit_model(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            calls = []
            def llama_request(endpoint, payload, callback, **kwargs):
                calls.append(payload["model"])
                return {"message": {"content": "CUDA"}, "done": True}
            runtime.llama_cpp = SimpleNamespace(request_stream=llama_request)
            ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                  patch.object(runtime.llama_cpp_managed, "status", return_value={"mode": "CUDA0"})):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result["message"]["content"], "CUDA")
            self.assertEqual(result["_lah_provider"], "llama.cpp-cuda")
            self.assertEqual(calls, ["candidate"])

    def test_mixed_runtime_wires_managed_owner_to_router(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"},
                                         "other": {"url": "http://127.0.0.1:12438"}}},
            })
            self.assertIs(runtime.llama_cpp.managed_runtime, runtime.llama_cpp_managed)
            self.assertTrue(runtime.llama_cpp.supports_model("candidate"))
            self.assertFalse(runtime.llama_cpp.supports_model("other"))
            self.assertIsNone(runtime.llama_cpp._entry("other"))
            self.assertTrue(runtime.supports_post_unload_admission("candidate"))
            with patch.object(runtime.llama_cpp_managed, "is_online", return_value=True):
                status = runtime.llama_cpp_managed.status()
            self.assertTrue(status["selected"])
            self.assertTrue(status["online"])
            runtime.config["llama_cpp"]["fallback_to_ollama"] = False
            runtime.config.setdefault("headless", {})["autostart_ollama"] = False
            # Generic online status can refer to native llama.cpp. Starting or
            # borrowing Ollama requires its own live /api/version receipt.
            with (patch.object(runtime, "is_online", return_value=True),
                  patch.object(runtime, "request", return_value={"error": "Ollama offline"}) as probe,
                  patch.object(runtime, "_start_managed_server_locked") as start):
                self.assertFalse(runtime.ensure_running())
                self.assertEqual(probe.call_args.args[0], "/api/version")
                start.assert_not_called()
            with (patch.object(runtime, "request", return_value={"version": "synthetic"}) as probe,
                  patch.object(runtime, "_start_managed_server_locked") as start):
                self.assertTrue(runtime.ensure_running())
                self.assertEqual(probe.call_args.args[0], "/api/version")
                start.assert_not_called()

    def test_mixed_inventory_reports_only_selected_logical_model(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {"mode": "on", "managed_with_ollama": True,
            "managed_model_logical": "candidate", "models": {
                "candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4-alias"},
                "other": {"url": "http://127.0.0.1:12438", "served_model": "other-alias"},
            }}}, managed_runtime=SimpleNamespace(status=lambda: {"mode": "CUDA0"}))
        with patch.object(router, "_model_info", return_value={"fp4-alias": {"status": {"value": "loaded"}}}):
            snapshot = router.loaded_model_inventory()
        self.assertTrue(snapshot["complete"])
        self.assertEqual(snapshot["models"][0]["name"], "candidate")
        self.assertEqual(snapshot["models"][0]["backend"], "llama.cpp-cuda")
        self.assertEqual(snapshot["models"][0]["served_model"], "fp4-alias")

    def test_auto_without_configured_models_reports_complete_empty_inventory(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {"mode": "auto", "models": {}}})
        snapshot = router.loaded_model_inventory()

        self.assertTrue(snapshot["complete"])
        self.assertIs(snapshot["backend_available"], False)
        self.assertEqual(snapshot["backends"], {})
        self.assertEqual(snapshot["models"], [])
        self.assertEqual(snapshot["errors"], {})
        self.assertNotIn("other", snapshot["endpoint_status"])

    def test_runner_effective_memory_projects_observed_weight_placement(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {"mode": "on", "managed_with_ollama": True,
            "managed_model_logical": "candidate", "models": {
                "candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4-alias"},
            }}}, managed_runtime=SimpleNamespace(status=lambda: {"mode": "CUDA0"}))
        detail = {
            "status": {"value": "loaded"},
            "memory": {"status": "measured", "effective": {"n_ctx": 8192, "devices": [
                {"kind": "device", "name": "CUDA0", "total": 16 * 1024**3,
                 "free": 2 * 1024**3, "model": 9 * 1024**3,
                 "context": 1024**3, "compute": 1024**3},
                {"kind": "host", "name": "Host", "model": 24 * 1024**3,
                 "context": 0, "compute": 256 * 1024**2},
            ]}},
        }
        with patch.object(router, "_model_info", return_value={"fp4-alias": detail}):
            snapshot = router.loaded_model_inventory()

        row = snapshot["models"][0]
        self.assertEqual(row["runner_memory_status"], "measured")
        self.assertEqual(row["runner_memory_effective_state"], "observed")
        self.assertEqual(row["runner_memory_effective"]["context_length"], 8192)
        self.assertEqual(row["runner_memory_effective"]["devices"][1]["model_bytes"], 24 * 1024**3)
        self.assertIs(row["placement_observed"], True)
        self.assertEqual(row["placement_source"], "runner_memory_effective")
        self.assertEqual(row["size_bytes"], 33 * 1024**3)
        self.assertEqual(row["vram_bytes"], 9 * 1024**3)
        self.assertEqual(row["cpu_bytes"], 24 * 1024**3)
        self.assertEqual(row["context_length"], 8192)
        self.assertAlmostEqual(row["gpu_fraction"], 9 / 33)
        self.assertAlmostEqual(row["cpu_offload_fraction"], 24 / 33)

    def test_runner_effective_memory_keeps_invalid_and_missing_values_unknown(self):
        from local_ai_hub.llama_cpp import _runner_memory_fields

        missing = _runner_memory_fields({"status": {"value": "loaded"}})
        loaded_unknown = _runner_memory_fields({"status": {"value": "loaded"},
            "memory": {"status": "measured", "effective": None}})
        unloaded = _runner_memory_fields({"status": {"value": "unloaded"},
            "memory": {"status": "measured", "effective": None}})
        loading = _runner_memory_fields({"status": {"value": "loading"},
            "memory": {"status": "measured", "effective": {"n_ctx": 8192, "devices": [
                {"kind": "device", "name": "CUDA0", "total": 1024,
                 "free": 512, "model": 256, "context": 128, "compute": 64},
            ]}}})
        invalid = _runner_memory_fields({"status": {"value": "loaded"},
            "memory": {"status": "measured", "effective": {
            "n_ctx": True, "devices": [{"kind": "device", "name": "CUDA0", "total": 1,
                "free": 0, "model": 0, "context": 0, "compute": 0}],
        }}})
        self.assertEqual(missing["runner_memory_status"], "unavailable")
        self.assertEqual(missing["runner_memory_effective_state"], "unknown")
        self.assertIsNone(missing["runner_memory_effective"])
        self.assertEqual(loaded_unknown["runner_memory_effective_state"], "unknown")
        self.assertIs(loaded_unknown["placement_observed"], False)
        self.assertIsNone(loaded_unknown["size_bytes"])
        self.assertIsNone(loaded_unknown["vram_bytes"])
        self.assertIsNone(loaded_unknown["cpu_bytes"])
        self.assertEqual(unloaded["runner_memory_effective_state"], "not_loaded")
        self.assertEqual(loading["runner_memory_effective_state"], "not_loaded")
        self.assertIs(loading["placement_observed"], False)
        self.assertIsNone(loading["size_bytes"])
        self.assertEqual(invalid["runner_memory_status"], "measured")
        self.assertEqual(invalid["runner_memory_effective_state"], "invalid")
        self.assertIsNone(invalid["runner_memory_effective"])
        self.assertIs(invalid["placement_observed"], False)
        self.assertIsNone(invalid["size_bytes"])

    def test_mixed_fallback_never_replays_partial_cuda_output(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            def partial(_endpoint, _payload, callback, **kwargs):
                callback("partial")
                return {"_lah_backend_unavailable": "interrupted", "error": "interrupted"}
            runtime.llama_cpp = SimpleNamespace(request_stream=partial)
            ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                  patch("local_ai_hub.ollama.urlopen") as opener):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, lambda _: None, timeout=10)
            opener.assert_not_called()
            self.assertTrue(result.get("_lah_partial_response"))
            self.assertIn("error", result)

    def test_mixed_fallback_uses_ollama_only_when_explicitly_enabled(self):
        from local_ai_hub.ollama import OllamaRuntime

        for fallback, expected in ((True, "ollama"), (False, "error")):
            with self.subTest(fallback=fallback), tempfile.TemporaryDirectory() as temp:
                probe = socket.socket()
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
                probe.close()
                runtime = OllamaRuntime({
                    "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                    "ollama": {"enabled": True, "request_attempts": 1},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "fallback_to_ollama": fallback, "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
                })
                runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: None)
                runtime.model_digest = lambda _model, **_kwargs: "a" * 64
                if fallback:
                    self._prepared_fallback(runtime)
                with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "warm-alias", "backend": "ollama", "context_length": 131072, "digest": "a" * 64}]}),
                      patch("local_ai_hub.ollama.socket.create_connection", side_effect=ConnectionRefusedError),
                      patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"message":{"content":"ok"},"done":true}\n')) as opener):
                    result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": [],
                                                                  "options": {"num_ctx": 131072}}, None, timeout=10)
                self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
                if expected == "ollama":
                    self.assertEqual(result.get("message", {}).get("content"), "ok", result)
                    self.assertEqual(result["_lah_provider"], "ollama")
                    self.assertTrue(opener.called)
                else:
                    self.assertIn("error", result)
                    opener.assert_not_called()

    def test_mixed_route_does_not_replay_cancelled_or_unknown_outcomes(self):
        from local_ai_hub.ollama import OllamaRuntime

        for flag in ("timed_out", "preempted", "cancelled", "outcome_unknown"):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as temp:
                runtime = OllamaRuntime({
                    "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                    "ollama": {"enabled": True},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
                })
                runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "failed", flag: True})
                ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
                with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                      patch("local_ai_hub.ollama.urlopen") as opener):
                    result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
                self.assertTrue(result.get(flag))
                opener.assert_not_called()

    def test_mixed_fallback_does_not_load_ollama_while_cuda_process_is_alive(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "unhealthy"})
            with (patch.object(runtime.llama_cpp_managed, "_managed_pid_alive", return_value=True),
                  patch("local_ai_hub.ollama.urlopen") as opener):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            opener.assert_not_called()
            self.assertIn("error", result)

    def test_mixed_fallback_holds_cuda_port_until_ollama_unload_confirmed(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            probe = socket.socket()
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "offline"})
            runtime.model_digest = lambda _model, **_kwargs: "a" * 64
            self._prepared_fallback(runtime)
            def ollama_response(*_args, **_kwargs):
                other = socket.socket()
                try:
                    with self.assertRaises(OSError):
                        other.bind(("127.0.0.1", port))
                finally:
                    other.close()
                return io.BytesIO(b'{"message":{"content":"fallback"},"done":true}\n')
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": runtime.model_policy.profile("candidate").num_ctx, "digest": "a" * 64}]}),
                  patch("local_ai_hub.ollama.urlopen", side_effect=ollama_response)):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result.get("message", {}).get("content"), "fallback", result)
            after = socket.socket()
            try:
                with self.assertRaises(OSError):
                    after.bind(("127.0.0.1", port))
                with (patch.object(runtime, "_request_stream_tracked", return_value={"done_reason": "unload"}),
                      patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []})):
                    self.assertTrue(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
                after.bind(("127.0.0.1", port))
            finally:
                after.close()

    def test_mixed_generation_refuses_cuda_when_ollama_model_is_also_resident(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            inventory = {"complete": True, "models": [{"name": "candidate", "backend": "ollama"},
                         {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438"}]}
            with patch.object(runtime, "loaded_model_inventory", return_value=inventory):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)

    def test_mixed_fallback_timeout_retains_residency_guard(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            probe = socket.socket()
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "fallback_to_ollama": True,
                              "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: None)
            self._prepared_fallback(runtime)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": runtime.model_policy.profile("candidate").num_ctx, "digest": "a" * 64}]}),
                  patch("local_ai_hub.ollama.urlopen", side_effect=TimeoutError("unknown outcome")) as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_called_once()
            self.assertIsNotNone(runtime._mixed_fallback_guard, result)
            with socket.socket() as other:
                with self.assertRaises(OSError):
                    other.bind(("127.0.0.1", port))

    def test_mixed_fallback_does_not_infer_without_admitted_preparation(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_mixed_fallback_rejects_unloaded_previously_admitted_model(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            self._prepared_fallback(runtime)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_mixed_fallback_rejects_resident_model_with_insufficient_context(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            self._prepared_fallback(runtime)
            snapshot = {"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 128, "digest": "a" * 64}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=snapshot),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=1)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_legacy_load_contract_maps_to_prepare_model_admission(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime, "loaded_model_inventory") as inventory,
                  patch.object(runtime.llama_cpp, "ensure_model") as load):
                with self.assertRaises(ModelPreparationAdmissionRejected) as rejected:
                    runtime.prepare_model("candidate")
            self.assertEqual(rejected.exception.admission["reason"], "mixed_vram_admission_required")
            inventory.assert_not_called()
            load.assert_not_called()

    def test_mixed_cuda_rejects_context_smaller_than_execution_profile(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "context_length": 512}}},
            })
            with (patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected) as rejected:
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            self.assertEqual(rejected.exception.admission["reason"], "mixed_cuda_context_insufficient")
            load.assert_not_called()

    def test_uncertain_fallback_preparation_keeps_cuda_guard(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", side_effect=TimeoutError("unknown outcome"))):
                with self.assertRaises(TimeoutError):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            self.assertFalse(guard.closed)
            self.assertIs(runtime._mixed_fallback_guard, guard)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_fallback_resize_keeps_guard_during_confirmed_unload(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            def prepare(*_args, **_kwargs):
                with patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}):
                    self.assertTrue(runtime._confirm_mixed_fallback_unloaded("candidate", should_stop=None, deadline=None))
                self.assertFalse(guard.closed)
                return []
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", side_effect=prepare)):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), [])

    def test_mixed_preparation_lock_respects_deadline(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            results = []
            def prepare():
                try:
                    runtime.prepare_model("candidate", deadline=time.monotonic() + 0.1)
                except Exception as exc:
                    results.append(exc)
            with runtime._mixed_provider_lock:
                thread = threading.Thread(target=prepare)
                thread.start()
                thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(results), 1)
            self.assertIsInstance(results[0], TimeoutError)
            self.assertTrue(getattr(results[0], "operation_not_started", False))

    def test_mixed_fallback_can_reuse_ollama_when_cuda_is_stopped(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            runtime.model_digest = lambda _model, **_kwargs: "a" * 64
            inventory = {"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": runtime.model_policy.profile("candidate").num_ctx, "digest": "a" * 64}]}
            self._prepared_fallback(runtime)
            with (patch.object(runtime, "loaded_model_inventory", return_value=inventory),
                  patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"message":{"content":"fallback"},"done":true}\n'))):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result.get("message", {}).get("content"), "fallback", result)
            runtime._release_mixed_fallback_guard("candidate")

    def test_mixed_inventory_unloads_ollama_row_on_ollama_backend(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"error": "wrong backend"})
            row = {"name": "candidate", "backend": "ollama", "digest": "a" * 64,
                   "endpoint_id": runtime.base_url, "context_length": 8192}
            # A name-only internal unload still requires fresh Ollama resident
            # identity, and must not dispatch when this evidence is missing.
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as opener):
                self.assertFalse(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
                opener.assert_not_called()
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [row]}) as inventory,
                  patch.object(runtime, "model_digest", return_value="a" * 64),
                  patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"done":true,"done_reason":"unload"}\n')) as opener):
                self.assertTrue(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
                self.assertEqual(inventory.call_count, 1)
                self.assertEqual(opener.call_count, 1)
                self.assertEqual(opener.call_args.args[0].full_url, runtime.base_url + "/api/generate")
                self.assertEqual(json.loads(opener.call_args.args[0].data)["keep_alive"], 0)
            runtime.config["ollama"]["enabled"] = False
            with patch("local_ai_hub.ollama.urlopen") as opener:
                self.assertFalse(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
            opener.assert_not_called()

    def test_fallback_guard_stays_held_until_unload_is_verified(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            runtime._mixed_fallback_guard, runtime._mixed_fallback_model = guard, "candidate"
            with (patch.object(runtime, "_request_stream_tracked", return_value={"done_reason": "unload"}),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama"}]})):
                self.assertFalse(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
            self.assertFalse(guard.closed)
            runtime._release_mixed_fallback_guard("candidate")

    def test_mixed_inventory_unloads_configured_cuda_alias_by_its_logical_name(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4-alias"}}},
            })
            row = {"name": "candidate", "served_model": "fp4-alias", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438"}
            with patch.object(runtime.llama_cpp, "unload_model", return_value=True) as unload:
                self.assertTrue(runtime.unload_inventory_model(row))
            self.assertEqual(unload.call_args.args[0], "fp4-alias")
            with patch.object(runtime.llama_cpp, "unload_model", return_value=True) as unload:
                self.assertFalse(runtime.unload_inventory_model({**row, "endpoint_url": "http://127.0.0.1:12439"}))
            unload.assert_not_called()

    def test_mixed_preparation_unloads_other_backend_then_checks_admission(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4", "context_length": 131072}}},
            })
            events = []
            row = {"name": "candidate", "backend": "ollama", "endpoint_id": "http://127.0.0.1:11434"}
            selected_row = {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}
            snapshots = [{"complete": True, "models": [row]}, {"complete": True, "models": []}, {"complete": True, "models": [selected_row]}]
            with (patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime, "unload_inventory_model", side_effect=lambda *_a, **_kw: events.append("unload") or True),
                  patch.object(runtime.llama_cpp, "ensure_model", side_effect=lambda *_a, **_kw: events.append("load") or True)):
                evicted = runtime.prepare_model("candidate", post_unload_admission=lambda: events.append("admit") or {"state": "admitted"})
            self.assertEqual(events, ["unload", "admit", "load"])
            self.assertEqual(evicted, ["candidate"])

    def test_mixed_preparation_rejects_cpu_fallback_for_cuda_route(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            snapshots = [{"complete": True, "models": []}, {"complete": True, "models": [
                {"name": "candidate", "backend": "llama.cpp-cpu", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}]
            with (patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True)):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate")

    def test_mixed_preparation_does_not_load_when_managed_server_is_cpu_only(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime.llama_cpp_managed, "status", return_value={"online": True, "mode": "none"}),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate")
            load.assert_not_called()

    def test_mixed_preparation_never_loads_when_unload_is_unconfirmed(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            row = {"name": "other", "backend": "ollama", "endpoint_id": "http://127.0.0.1:11434"}
            snapshot = {"complete": True, "models": [row]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=snapshot),
                  patch.object(runtime, "unload_inventory_model", return_value=True),
                  patch.object(runtime.llama_cpp, "ensure_model") as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            load.assert_not_called()

    def test_mixed_preparation_rejects_unadmitted_loading_model(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            row = {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loading"}
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [row]}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            load.assert_not_called()

    def test_mixed_preparation_falls_back_only_with_reserved_cuda_endpoint(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", return_value=["other"]) as fallback):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), ["other"])
            self.assertTrue(fallback.called)
            self.assertFalse(guard.closed)
            runtime._release_mixed_fallback_guard("candidate")
            self.assertTrue(guard.closed)

    def test_mixed_fallback_preparation_unloads_conflicts_and_checks_admission(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True}, "models": {"fast_code": "candidate"},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(close=lambda: None)
            events = []
            other = {"name": "other", "backend": "ollama", "context_length": 4096, "digest": "b" * 64}
            snapshots = [{"complete": False}, {"complete": True, "models": [other]}, {"complete": True, "models": []},
                         {"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": runtime.model_policy.profile("candidate").num_ctx, "digest": "a" * 64}]}]
            with (patch.object(runtime, "model_digest", return_value="a" * 64),
                  patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "ensure_running", return_value=True),
                  patch.object(runtime, "unload_inventory_model", side_effect=lambda *_a, **_kw: events.append("unload") or True),
                  patch.object(runtime, "_request_stream_tracked", side_effect=lambda *_a, **kw: events.append("load" if kw.get("force_ollama") else "wrong") or {"done": True})):
                result = runtime.prepare_model("candidate", post_unload_admission=lambda: events.append("admit") or {"state": "admitted"})
            self.assertEqual(events, ["unload", "admit", "load"])
            self.assertEqual(result, ["other"])

    def test_mixed_failed_cuda_load_can_fall_back_after_owner_is_gone(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438", "context_length": 131072}}},
            })
            guard = SimpleNamespace(close=lambda: None)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=False),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", return_value=[]) as fallback):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), [])
            self.assertTrue(fallback.called)
            runtime._release_mixed_fallback_guard("candidate")

    def test_custom_model_selects_only_explicit_route_among_merged_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "models": {"fast_code": "default"},
                "llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": {
                    "default": {"url": "http://127.0.0.1:12438", "served_model": "default-alias"},
                    "candidate": {"url": "http://127.0.0.1:12439", "served_model": "candidate-alias"},
                }},
            })
            self.assertEqual(runtime._configured_routes(), (12439, [("candidate-alias", "candidate")]))
            self.assertEqual(runtime._default_alias(), "candidate-alias")
            runtime._write_preset()
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[candidate-alias]", preset)
            self.assertIn("load-on-startup = true", preset)
            self.assertNotIn("[default-alias]", preset)

    def test_cpu_route_is_guaranteed_only_when_managed_start_has_no_gpu_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.guaranteed_cpu_device(), "none")
            self.assertEqual([device for device, _ in runtime.device_attempts()], ["none"])

            runtime._intel_windows_gpu_available = lambda: True
            self.assertIsNone(runtime.guaranteed_cpu_device())
            self.assertEqual([device for device, _ in runtime.device_attempts()], ["SYCL0", "none"])

    def test_cpu_route_reconnect_rejects_changed_device_policy_before_provision(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.guaranteed_cpu_device(), "none")
            runtime._intel_windows_gpu_available = lambda: True
            with scoped_required_inference_device("none"), patch.object(runtime, "provision") as provision:
                self.assertFalse(runtime.ensure_running())
            provision.assert_not_called()

    def test_ollama_runtime_exposes_cpu_route_only_for_mapped_managed_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.cpu_route_device_for_model("cpu-model"), "none")
            self.assertIsNone(runtime.cpu_route_device_for_model("unmapped"))
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: True
            self.assertIsNone(runtime.cpu_route_device_for_model("cpu-model"))

    def test_adaptive_moe_fit_forwarding_is_bound_to_exact_managed_model_route(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "cuda",
                    "models": {
                        "smart-model": {
                            "url": "http://127.0.0.1:12438", "moe_cache_fit": True,
                        },
                        "unmapped": {"url": "http://127.0.0.1:12438"},
                        "fixed-moe": {
                            "url": "http://127.0.0.1:12438", "moe_cache_fit": True,
                            "n_cpu_moe": 11, "moe_cache_mib": 1024,
                        },
                    },
                },
            })

            self.assertTrue(runtime.adaptive_moe_fit_for_model("smart-model"))
            self.assertFalse(runtime.adaptive_moe_fit_for_model("unmapped"))
            self.assertFalse(runtime.adaptive_moe_fit_for_model("fixed-moe"))
            self.assertFalse(runtime.adaptive_moe_fit_for_model("external"))

    def test_cpu_route_is_rejected_if_actual_managed_process_device_differs(self):
        with tempfile.TemporaryDirectory() as temp:
            config = {
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            }
            managed = LlamaCppManagedRuntime(config)
            managed._intel_windows_gpu_available = lambda: False
            managed.current_device = lambda: "SYCL0"
            router = LlamaCppRouter(config, managed_runtime=managed)
            router.ensure_model = lambda *_args, **_kwargs: True
            self.assertEqual(router.cpu_route_device_for_model("cpu-model"), "none")
            with scoped_required_inference_device("none"), patch(
                "local_ai_hub.llama_cpp.urlopen",
            ) as urlopen:
                result = router.request_stream(
                    "/api/chat", {"model": "cpu-model", "messages": []}, None, timeout=1.0,
                )
            self.assertEqual(result["_lah_backend_unavailable"], "required CPU backend/device changed")
            self.assertTrue(result["request_not_sent"])
            urlopen.assert_not_called()

    def test_admitted_cpu_route_cannot_fallback_to_ollama(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            with scoped_required_inference_device("none"), patch("local_ai_hub.ollama.urlopen") as urlopen:
                result = runtime._request_stream_impl(
                    "/api/chat", {"model": "cpu-model", "messages": []}, None,
                    timeout=1.0, force_ollama=True,
                )
            self.assertEqual(result["error_code"], "inference_route_changed")
            self.assertTrue(result["request_not_sent"])
            urlopen.assert_not_called()

    def test_mixed_managed_server_starts_without_loading_gpu_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            runtime._write_preset(device="CUDA0")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[fp4]", preset)
            self.assertIn("load-on-startup = false", preset)
            self.assertNotIn("load-on-startup = true", preset)
            self.assertEqual([device for device, _timeout in runtime._device_attempts(False)], ["CUDA0"])

    def test_mixed_readiness_accepts_unloaded_configured_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            data = b'{"data":[{"id":"fp4","status":{"value":"unloaded"}}]}'
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", side_effect=lambda *args, **kwargs: io.BytesIO(data)):
                self.assertTrue(runtime._ready("http://127.0.0.1:12438", 1, SimpleNamespace(poll=lambda: None)))

    def test_isolated_preprocessing_router_ready_without_loading_weights(self):
        for lane in ("cuda", "igpu", "cpu"):
            with self.subTest(lane=lane), tempfile.TemporaryDirectory() as temp:
                runtime = LlamaCppManagedRuntime({
                    "server": {"state_dir": temp},
                    "_preprocessing_" + lane: {"model_dir": temp, "name": "Intel Arc"},
                    "llama_cpp": {"mode": "on", "backend": "cuda" if lane == "cuda" else "auto",
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "models": {"candidate": {"url": "http://127.0.0.1:12441", "served_model": "hub-prep-test"}}},
                })
                runtime._write_preset(device={"cuda": "CUDA0", "igpu": "SYCL0", "cpu": "none"}[lane])
                preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
                self.assertIn("[hub-prep-test]", preset)
                self.assertNotIn("load-on-startup = true", preset)
                data = b'{"data":[{"id":"hub-prep-test","status":{"value":"unloaded"}}]}'
                with patch("local_ai_hub.llama_cpp_runtime.urlopen", side_effect=lambda *a, **k: io.BytesIO(data)):
                    self.assertTrue(runtime._ready("http://127.0.0.1:12441", 1, SimpleNamespace(poll=lambda: None)))

    def test_managed_start_does_not_spawn_after_cancellation_during_provision(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"mode": "on"}})
            cancelled = [False]
            def provision(*, allow_download):
                self.assertFalse(allow_download)
                cancelled[0] = True
                return runtime.runtime_dir / "llama-server.exe"
            with (patch.object(runtime, "is_online", return_value=False),
                  patch.object(runtime, "provision", side_effect=provision),
                  patch("local_ai_hub.llama_cpp_runtime.popen_managed") as popen):
                self.assertFalse(runtime.ensure_running(should_stop=lambda: cancelled[0]))
            popen.assert_not_called()
            self.assertTrue(cancelled[0])

    def test_mixed_start_does_not_provision_while_fallback_reserves_port(self):
        with tempfile.TemporaryDirectory() as temp:
            port_guard = socket.socket()
            port_guard.bind(("127.0.0.1", 0))
            port_guard.listen(1)
            port = port_guard.getsockname()[1]
            try:
                runtime = LlamaCppManagedRuntime({
                    "server": {"state_dir": temp},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
                })
                with (patch.object(runtime, "is_online", return_value=False),
                      patch.object(runtime, "provision") as provision):
                    self.assertFalse(runtime.ensure_running())
                provision.assert_not_called()
            finally:
                port_guard.close()

    def test_custom_model_selector_fails_closed_for_invalid_or_unknown_values(self):
        for value in (None, [], "", " candidate", "missing"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                runtime = LlamaCppManagedRuntime({
                    "server": {"state_dir": temp},
                    "llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": value,
                                  "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
                })
                with self.assertRaisesRegex(ValueError, "managed_model_logical"):
                    runtime._configured_routes()

    def test_managed_cuda_response_reports_cuda_provider(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "backend": "cuda"},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            with patch.object(runtime.llama_cpp_managed, "status", return_value={"mode": "CUDA0"}):
                self.assertEqual(runtime._llama_version_label(), "llama.cpp CUDA")
                response = runtime.request_stream("/api/chat", {"model": "test"}, None, timeout=10)
            self.assertEqual(response["_lah_provider"], "llama.cpp-cuda")

    def test_managed_version_label_reports_actual_device(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "backend": "cuda"},
            })
            for mode, expected in (("Vulkan0", "llama.cpp Vulkan"), ("SYCL0", "llama.cpp SYCL"),
                                   ("none", "llama.cpp CPU"), ("CUDA0", "llama.cpp CUDA"),
                                   ("unknown", "llama.cpp"), ("", "llama.cpp")):
                with self.subTest(mode=mode), patch.object(runtime.llama_cpp_managed, "status", return_value={"mode": mode}):
                    self.assertEqual(runtime._llama_version_label(), expected)

    def test_custom_model_cannot_be_served_under_multiple_logical_model_names(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_sha256": "a" * 64, "models": {
                    "first": {"url": "http://127.0.0.1:12438", "served_model": "first"},
                    "second": {"url": "http://127.0.0.1:12438", "served_model": "second"},
                }},
            })
            with self.assertRaisesRegex(ValueError, "one logical model"):
                runtime._write_preset()

    def test_config_validation_rejects_invalid_cuda_backend_and_model_digest(self):
        from local_ai_hub.config import ConfigError, validate_config

        def canonical(config):
            return {"local_ai_hub": {"config_schema_version": 1}, **config}

        validate_config(canonical({"llama_cpp": {"backend": "cuda", "managed_model_sha256": "a" * 64}}))
        for invalid in ([], None, "CUDA", "bogus"):
            with self.subTest(backend=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"backend": invalid}}))
        for invalid in (False, None, "A" * 64, "a" * 63, "z" * 64):
            with self.subTest(digest=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"managed_model_sha256": invalid}}))

        route = {"candidate": {"url": "http://127.0.0.1:12438"}}
        validate_config(canonical({"llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": route}}))
        for invalid in (None, "", " candidate", "missing", [], "vision-vl"):
            with self.subTest(logical=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": invalid, "models": route}}))
        validate_config(canonical({"llama_cpp": {"managed_model_logical": "candidate", "models": route}}))
        local_asset_route = {"candidate": {"url": "http://127.0.0.1:12438", "model_filename": "candidate.gguf"}}
        validate_config(canonical({"llama_cpp": {"managed_model_logical": "candidate", "models": local_asset_route}}))
        valid_mixed = {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                       "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": route}
        validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": valid_mixed}))
        for invalid in (None, "true", 1):
            with self.subTest(mixed=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": {**valid_mixed, "managed_with_ollama": invalid}}))
        for key, value in (("mode", "auto"), ("backend", "auto"), ("managed_model_logical", None)):
            with self.subTest(key=key), self.assertRaises(ConfigError):
                validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": {**valid_mixed, key: value}}))
        with self.assertRaises(ConfigError):
            validate_config(canonical({"ollama": {"enabled": True}, "smart_ollama": {"enabled": True}, "llama_cpp": valid_mixed}))

    def test_config_validation_bounds_per_model_moe_runner_options(self):
        from local_ai_hub.config import ConfigError, validate_config

        def canonical(config):
            return {"local_ai_hub": {"config_schema_version": 1}, **config}

        base = {"mode": "on", "backend": "cuda", "models": {"candidate": {"url": "http://127.0.0.1:12438"}}}
        validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
            "url": "http://127.0.0.1:12438", "n_cpu_moe": 11, "moe_cache_mib": 1024,
            "load_mode": "dio", "no_repack": True, "cache_type_k": "q4_0", "cache_type_v": "q4_0",
            "batch_size": 128, "ubatch_size": 32, "lazy_mode": "auto",
            "spec_type": "draft-mtp", "spec_draft_n_max": 4,
            "moe_cache_fit": True, "moe_cache_cpu_share": 0.25, "moe_ram_cache_mib": 1024,
            "moe_vram_reserve_mib": 3072,
        }}}}))
        validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
            "url": "http://127.0.0.1:12438", "spec_type": "draft-eagle3",
            "spec_draft_model_filename": "draft.gguf",
        }}}}))
        validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
            "url": "http://127.0.0.1:12438", "moe_ram_cache_mib": 0,
        }}}}))
        validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
            "url": "http://127.0.0.1:12438", "moe_cache_cpu_share": 0.25, "moe_cache_fit": True,
        }}}}))
        for incomplete_cache in (
            {"moe_cache_cpu_share": 0.25},
            {"moe_cache_cpu_share": 0.25, "n_cpu_moe": 11},
            {"moe_cache_cpu_share": 0.25, "moe_cache_mib": 1024},
            {"moe_cache_cpu_share": 0.25, "moe_cache_fit": True, "n_cpu_moe": 0},
            {"moe_cache_cpu_share": 0.25, "moe_cache_fit": True, "moe_cache_mib": 0},
        ):
            with self.subTest(incomplete_cache=incomplete_cache), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                    "url": "http://127.0.0.1:12438", **incomplete_cache,
                }}}}))
        for key, invalid in (("n_cpu_moe", True), ("n_cpu_moe", -1), ("n_cpu_moe", 1000),
                             ("moe_cache_mib", False), ("moe_cache_mib", -1), ("moe_cache_mib", 262145),
                             ("moe_cache_mib", "512"), ("load_mode", "direct-io"), ("load_mode", []),
                             ("no_repack", 1), ("no_host", 1), ("fit", []), ("cache_type_k", "bf16"), ("batch_size", 0),
                             ("ubatch_size", 131073), ("lazy_mode", "sometimes"),
                              ("spec_type", "draft-unknown"), ("spec_draft_n_max", 257),
                              ("moe_cache_fit", 1), ("moe_cache_cpu_share", -0.01),
                              ("moe_cache_cpu_share", 1.01), ("moe_cache_cpu_share", True),
                              ("moe_ram_cache_mib", -1), ("moe_ram_cache_mib", 262145),
                              ("moe_ram_cache_mib", True), ("moe_ram_cache_mib", "1024")):
            with self.subTest(key=key, value=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                    "url": "http://127.0.0.1:12438", key: invalid,
                }}}}))
        for invalid in (False, 0, -1, 262145, "2048"):
            with self.subTest(reserve=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                    "url": "http://127.0.0.1:12438", "moe_cache_fit": True, "moe_vram_reserve_mib": invalid,
                }}}}))
        with self.assertRaisesRegex(ConfigError, "must not exceed"):
            validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "batch_size": 32, "ubatch_size": 128,
            }}}}))
        with self.assertRaises(ConfigError):
            validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "spec_draft_n_max": 4,
            }}}}))
        with self.assertRaises(ConfigError):
            validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "spec_type": "draft-dflash",
            }}}}))
        with self.assertRaisesRegex(ConfigError, "managed CUDA b13584 runner"):
            validate_config(canonical({"llama_cpp": {"mode": "on", "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "moe_cache_mib": 512,
            }}}}))
        with self.assertRaisesRegex(ConfigError, "requires MoE CPU experts"):
            validate_config(canonical({"llama_cpp": {**base, "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "moe_ram_cache_mib": 1024,
            }}}}))
        with self.assertRaisesRegex(ConfigError, "llama_cpp.backend must be auto or cuda"):
            validate_config(canonical({"llama_cpp": {"mode": "on", "backend": "cpu", "models": {"candidate": {
                "url": "http://127.0.0.1:12438", "n_cpu_moe": 11, "moe_ram_cache_mib": 1024,
            }}}}))

    def test_custom_managed_model_requires_matching_existing_file_without_downloading_default(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            model_bytes = b"local candidate"
            digest = hashlib.sha256(model_bytes).hexdigest()
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_filename": "candidate.gguf", "managed_model_sha256": digest},
            })
            runtime.runtime_dir.mkdir(parents=True)
            runtime.model_dir.mkdir(parents=True)
            binary = runtime.runtime_dir / "llama-server"
            binary.write_bytes(b"server")
            _, asset_digest, _ = runtime.runtime_asset()
            (runtime.runtime_dir / ".runtime-sha256").write_text(asset_digest, encoding="utf-8")
            with patch.object(runtime, "_download") as download:
                with self.assertRaisesRegex(RuntimeError, "managed model"):
                    runtime.provision()
                runtime.model_path.write_bytes(b"wrong")
                with self.assertRaisesRegex(RuntimeError, "managed model"):
                    runtime.provision()
                runtime.model_path.write_bytes(model_bytes)
                self.assertEqual(runtime.provision(), binary)
            download.assert_not_called()

    def test_catalog_provisioning_is_opt_in_and_exact(self):
        logical = "minicpm5:15b-a2.5b-q4-k-m"
        payload = b"verified-model"
        filename = "MiniCPM5-15B-A2.5B-Q4_K_M.gguf"
        asset = ("owner/repo", "abc", filename, len(payload), hashlib.sha256(payload).hexdigest())
        with tempfile.TemporaryDirectory() as temp:
            cfg = {"server": {"state_dir": temp}, "features": {}, "llama_cpp": {
                "managed_model_logicals": [logical], "models": {logical: {"model_filename": filename}}}}
            runtime = LlamaCppManagedRuntime(cfg)
            runtime.model_dir = Path(temp) / "models"
            runtime.model_dir.mkdir(parents=True)
            def fetch(url, destination, expected_sha256, max_bytes, timeout):
                self.assertEqual(expected_sha256, asset[4])
                self.assertEqual(max_bytes, len(payload))
                destination.write_bytes(payload)
            with (
                patch("local_ai_hub.llama_cpp_runtime.MANAGED_MODEL_ASSETS", {logical: asset}),
                patch("local_ai_hub.llama_cpp_runtime.shutil.disk_usage", return_value=SimpleNamespace(free=2 * 1024**3)),
                patch.object(runtime, "_download", side_effect=fetch) as download,
            ):
                runtime._provision_catalog_models()
                download.assert_not_called()
                cfg["features"]["pull_models_during_setup"] = True
                runtime._provision_catalog_models()
                self.assertEqual((runtime.model_dir / filename).read_bytes(), payload)
                runtime._provision_catalog_models()
                download.assert_called_once()
                (runtime.model_dir / filename).write_bytes(b"corrupt")
                with self.assertRaisesRegex(RuntimeError, "unexpected size"):
                    runtime._provision_catalog_models()
                download.assert_called_once()

    def test_explicit_local_model_asset_needs_no_manual_digest_or_default_download(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {
                    "managed_model_logical": "candidate",
                    "models": {"candidate": {
                        "url": "http://127.0.0.1:12438", "model_filename": "candidate.gguf",
                    }},
                },
            })
            runtime.runtime_dir.mkdir(parents=True)
            runtime.model_dir.mkdir(parents=True)
            (runtime.model_dir / "candidate.gguf").write_bytes(b"operator supplied local model")
            binary = runtime.runtime_dir / "llama-server"
            binary.write_bytes(b"server")
            _, asset_digest, _ = runtime.runtime_asset()
            (runtime.runtime_dir / ".runtime-sha256").write_text(asset_digest, encoding="utf-8")
            self.assertEqual(runtime._configured_routes()[1], [("candidate", "candidate")])
            with patch.object(runtime, "_download") as download:
                self.assertEqual(runtime.provision(), binary)
            download.assert_not_called()

    def test_custom_model_filename_without_digest_uses_only_existing_local_file(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_filename": "candidate.gguf"},
            })
            runtime.runtime_dir.mkdir(parents=True)
            (runtime.runtime_dir / "llama-server").write_bytes(b"server")
            (runtime.runtime_dir / ".runtime-sha256").write_text(runtime.runtime_asset()[1], encoding="utf-8")
            runtime.model_dir.mkdir(parents=True)
            with patch.object(runtime, "_download") as download:
                with self.assertRaisesRegex(RuntimeError, "configured local managed model is missing"):
                    runtime.provision()
                runtime.model_path.write_bytes(b"local model")
                self.assertTrue(runtime.provision().is_file())
            download.assert_not_called()

    def test_custom_model_refuses_symlink(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_filename": "candidate.gguf", "managed_model_sha256": "a" * 64},
            })
            runtime.runtime_dir.mkdir(parents=True)
            (runtime.runtime_dir / "llama-server").write_bytes(b"server")
            (runtime.runtime_dir / ".runtime-sha256").write_text(runtime.runtime_asset()[1], encoding="utf-8")
            original_is_symlink = Path.is_symlink
            with patch.object(
                Path, "is_symlink",
                lambda candidate: candidate == runtime.model_path or original_is_symlink(candidate),
            ):
                with self.assertRaisesRegex(RuntimeError, "managed model.*link"):
                    runtime.provision()

    def test_cuda_rejects_unsupported_host_and_invalid_backend(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"backend": "cuda"}})
            with patch.object(runtime, "_host_platform", return_value=("win32", "amd64")):
                with self.assertRaisesRegex(RuntimeError, "detected NVIDIA GPU"):
                    runtime.provision()
            for invalid in ([], None, "CUDA", "other"):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "backend"):
                    LlamaCppManagedRuntime({"llama_cpp": {"backend": invalid}})

    def test_explicit_vulkan_fails_before_any_managed_runtime_setup(self):
        with patch("local_ai_hub.llama_cpp_runtime.Path") as path:
            with self.assertRaisesRegex(ValueError, "Vulkan"):
                LlamaCppManagedRuntime({"llama_cpp": {"backend": "vulkan"}})
            path.assert_not_called()

    def test_isolated_preprocessing_reuses_exact_runtime_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}})
            foreground = runtime.runtime_dir
            foreground.mkdir(parents=True)
            source = foreground / "runtime.zip"
            source.write_bytes(b"verified archive")
            runtime.runtime_dir = foreground.with_name(foreground.name + "-preprocessing")
            runtime.runtime_dir.mkdir()
            destination = runtime.runtime_dir / source.name
            self.assertFalse(runtime._reuse_verified_runtime_archive(destination, "0" * 64))
            self.assertFalse(destination.exists())
            self.assertTrue(runtime._reuse_verified_runtime_archive(
                destination, hashlib.sha256(source.read_bytes()).hexdigest()))
            self.assertEqual(source.read_bytes(), destination.read_bytes())
            self.assertNotEqual(source.parent, destination.parent)

    def test_explicit_cuda_provision_installs_both_verified_archives_in_separate_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"backend": "cuda"},
                "_hardware": {"gpus": [{"vendor": "nvidia"}]},
            })
            archives = {}
            for name, member, payload in (
                ("cuda-server.zip", "llama-server.exe", b"server"),
                ("cuda-libs.zip", "cudart64_13.dll", b"runtime"),
            ):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as bundle:
                    bundle.writestr(member, payload)
                archives[name] = data.getvalue()
            specs = tuple((name, hashlib.sha256(data).hexdigest(), "zip") for name, data in archives.items())
            runtime.model_path.parent.mkdir(parents=True)
            runtime.model_path.write_bytes(b"model")

            def download(url, destination, expected_sha256, max_bytes, timeout):
                data = archives[Path(destination).name]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected_sha256)
                destination.write_bytes(data)

            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch.object(runtime, "managed_model_sha256", hashlib.sha256(b"model").hexdigest()),
                patch.object(runtime, "_download", side_effect=download),
            ):
                binary = runtime.provision()
            self.assertEqual(binary.read_bytes(), b"server")
            self.assertEqual((binary.parent / "cudart64_13.dll").read_bytes(), b"runtime")
            self.assertIn("cuda", runtime.runtime_dir.name)
            self.assertEqual(runtime._device_attempts(False)[0][0], "CUDA0")
            (binary.parent / "cudart64_13.dll").unlink()
            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch.object(runtime, "managed_model_sha256", hashlib.sha256(b"model").hexdigest()),
                patch.object(runtime, "_download", side_effect=download),
            ):
                runtime.provision()
            self.assertEqual((binary.parent / "cudart64_13.dll").read_bytes(), b"runtime")

    def test_cuda_provision_omits_cpu_variants_not_enabled_by_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"backend": "cuda"},
                "_hardware": {"gpus": [{"vendor": "nvidia"}]},
            })
            archives = {}
            for name, members in (
                ("cuda-server.zip", {
                    "llama-server.exe": b"server",
                    "ggml-cpu-x64.dll": b"generic",
                    "ggml-cpu-haswell.dll": b"avx2",
                    "ggml-cpu-alderlake.dll": b"avx-vnni",
                    "ggml-cpu-zen4.dll": b"avx512",
                }),
                ("cuda-libs.zip", {"cudart64_13.dll": b"runtime"}),
            ):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as bundle:
                    for member, payload in members.items():
                        bundle.writestr(member, payload)
                archives[name] = data.getvalue()
            specs = tuple((name, hashlib.sha256(data).hexdigest(), "zip") for name, data in archives.items())
            runtime.model_path.parent.mkdir(parents=True)
            runtime.model_path.write_bytes(b"model")

            def download(_url, destination, expected_sha256, _max_bytes, timeout):
                data = archives[Path(destination).name]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected_sha256)
                destination.write_bytes(data)

            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch.object(runtime, "managed_model_sha256", hashlib.sha256(b"model").hexdigest()),
                patch("local_ai_hub.llama_cpp_runtime._windows_avx512f_available", return_value=False),
                patch.object(runtime, "_download", side_effect=download),
            ):
                binary = runtime.provision()
                self.assertEqual((binary.parent / "ggml-cpu-x64.dll").read_bytes(), b"generic")
                self.assertEqual((binary.parent / "ggml-cpu-haswell.dll").read_bytes(), b"avx2")
                self.assertFalse((binary.parent / "ggml-cpu-alderlake.dll").exists())
                self.assertFalse((binary.parent / "ggml-cpu-zen4.dll").exists())

                (binary.parent / "ggml-cpu-zen4.dll").write_bytes(b"stale installed variant")
                runtime.provision()
                self.assertFalse((binary.parent / "ggml-cpu-zen4.dll").exists())

    def test_backend_selection_is_explicit_and_ollama_has_precedence(self):
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}}), "ollama")
        self.assertFalse(llama_cpp_managed_selected({"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}}))
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}}), "llama.cpp (managed)")
        self.assertTrue(llama_cpp_managed_selected({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}}))
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "auto"}}), "llama.cpp (external, auto-detect)")
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}), "disabled")

    def test_runtime_assets_are_pinned_and_unsupported_platforms_fail(self):
        self.assertEqual(LlamaCppManagedRuntime.runtime_asset("win32", "amd64")[0], "llama-b10964-bin-win-cpu-x64.zip")
        self.assertEqual(LlamaCppManagedRuntime.runtime_asset("darwin", "arm64")[0], "llama-b10964-bin-macos-arm64.tar.gz")
        with self.assertRaisesRegex(RuntimeError, "not supported"):
            LlamaCppManagedRuntime.runtime_asset("freebsd", "x86_64")
        with (
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "debian"}),
            self.assertRaisesRegex(RuntimeError, "requires Ubuntu"),
        ):
            LlamaCppManagedRuntime.runtime_asset()

    def test_download_requires_expected_sha256_and_removes_partial_files(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / "artifact.bin"
            payload = b"verified runtime bytes"
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", return_value=io.BytesIO(payload)):
                LlamaCppManagedRuntime._download("https://example.invalid/artifact", destination, hashlib.sha256(payload).hexdigest(), 100, 1)
            self.assertEqual(destination.read_bytes(), payload)
            destination.unlink()
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", return_value=io.BytesIO(payload)):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    LlamaCppManagedRuntime._download("https://example.invalid/artifact", destination, "0" * 64, 100, 1)
            self.assertFalse(destination.exists())
            self.assertFalse(destination.with_name(destination.name + ".part").exists())

    def test_archive_extraction_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "malicious.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../outside.txt", "bad")
            with self.assertRaisesRegex(RuntimeError, "Unsafe path"):
                LlamaCppManagedRuntime._extract(archive, Path(temp) / "extract", "zip")
            self.assertFalse((Path(temp) / "outside.txt").exists())

    def test_preset_maps_configured_text_aliases_to_verified_default_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "models": {"fast_code": "qwen2.5-coder:1.5b"},
                "llama_cpp": {"models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15", "url": "http://127.0.0.1:12438"},
                    "qwen2.5-coder:3b": {"served_model": "hub-qwen-3", "url": "http://127.0.0.1:12438"},
                    "qwen3-vl:4b": {"served_model": "hub-qwen-vl", "url": "http://127.0.0.1:12438"},
                }},
            })
            runtime._write_preset()
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[hub-qwen-15]", preset)
            self.assertIn("[hub-qwen-3]", preset)
            self.assertNotIn("[hub-qwen-vl]", preset)
            model_path = runtime.model_path.resolve().as_posix()
            self.assertIn(f"model = {model_path}", preset)
            self.assertNotIn(f'model = "{model_path}"', preset)
            self.assertIn("load-on-startup = true", preset)
            self.assertIn("load-on-startup = false", preset)
            runtime._write_preset(device="SYCL0")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn(
                "[*]\nn-gpu-layers = 99\ndevice = SYCL0\n"
                "cache-type-k = q4_0\ncache-type-v = q4_0\nmodels-max = 1",
                preset,
            )
            runtime._write_preset(device="none")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("device = none", preset)

    def test_preset_emits_per_model_moe_runner_options(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"backend": "cuda", "models": {"gemma26": {
                    "url": "http://127.0.0.1:12438", "served_model": "gemma26",
                    "context_length": 8192, "n_cpu_moe": 11, "moe_cache_mib": 1024,
                    "load_mode": "dio", "no_repack": True,
                    "cache_type_k": "q4_0", "cache_type_v": "q4_0",
                    "batch_size": 128, "ubatch_size": 32, "lazy_mode": "on",
                    "spec_type": "draft-eagle3", "spec_draft_n_max": 4,
                    "moe_cache_fit": True, "moe_cache_cpu_share": 0.25,
                    "spec_draft_model_filename": "draft.gguf",
                }}},
            })
            runtime.model_dir.mkdir(parents=True, exist_ok=True)
            (runtime.model_dir / "draft.gguf").write_bytes(b"synthetic draft fixture")
            runtime._write_preset(device="none")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[gemma26]", preset)
            self.assertIn("n-cpu-moe = 11", preset)
            self.assertIn("moe-cache-mib = 1024", preset)
            self.assertNotIn("moe-cache-fit", preset)
            self.assertNotIn("moe-cache-cpu-share", preset)
            runtime._write_preset(
                device="CUDA0", supported_options=frozenset({
                    "--n-cpu-moe", "--moe-cache-mib", "--load-mode", "--no-repack",
                    "--cache-type-k", "--cache-type-v", "--batch-size", "--ubatch-size",
                    "--lazy-mode", "--spec-type", "--spec-draft-n-max",
                    "--model-draft", "--moe-cache-fit", "--moe-cache-cpu-share",
                    "--fit-target", "--fit-ctx",
                }), require_capabilities=True,
            )
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("moe-cache-fit = true", preset)
            self.assertIn("moe-cache-cpu-share = 0.25", preset)
            self.assertIn("fit-target = 2048", preset)
            self.assertIn("fit-ctx = 8192", preset)
            self.assertIn("fit-ctx = 4096", preset)
            self.assertIn("model-draft = ", preset)
            for expected in ("load-mode = dio", "no-repack = true", "cache-type-k = q4_0",
                             "cache-type-v = q4_0", "batch-size = 128", "ubatch-size = 32",
                              "lazy-mode = on", "spec-type = draft-eagle3", "spec-draft-n-max = 4"):
                self.assertIn(expected, preset)
            with self.assertRaisesRegex(ValueError, "does not advertise --no-repack"):
                runtime._write_preset(
                    device="CUDA0", supported_options=frozenset({
                        "--n-cpu-moe", "--moe-cache-mib", "--load-mode",
                        "--cache-type-k", "--cache-type-v", "--batch-size", "--ubatch-size",
                        "--lazy-mode", "--spec-type", "--spec-draft-n-max", "--model-draft",
                        "--moe-cache-fit", "--moe-cache-cpu-share",
                    }), require_capabilities=True,
                )

    def test_dspark_requires_advertised_value_and_draft_asset(self):
        from local_ai_hub.config import ConfigError, validate_config
        model = {"url": "http://127.0.0.1:12438", "served_model": "vision",
                 "spec_type": "draft-dspark", "spec_draft_n_max": 4,
                 "spec_draft_model_filename": "draft.gguf"}
        config = {"local_ai_hub": {"config_schema_version": 1},
                  "llama_cpp": {"mode": "on", "backend": "cuda", "models": {"vision": model}}}
        validate_config(config)
        with self.assertRaises(ConfigError):
            validate_config({**config, "llama_cpp": {**config["llama_cpp"], "models": {"vision": {
                key: value for key, value in model.items() if key != "spec_draft_model_filename"
            }}}})
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({**config, "server": {"state_dir": temp}})
            runtime.model_dir.mkdir(parents=True, exist_ok=True)
            (runtime.model_dir / "draft.gguf").write_bytes(b"synthetic draft fixture")
            options = frozenset({"--spec-type", "--model-draft", "--spec-draft-n-max"})
            with self.assertRaisesRegex(ValueError, "does not advertise spec-type:draft-dspark"):
                runtime._write_preset(device="CUDA0", supported_options=options, require_capabilities=True)
            runtime._write_preset(device="CUDA0", supported_options=options | {"spec-type:draft-dspark"}, require_capabilities=True)
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("spec-type = draft-dspark", preset)
            self.assertIn("spec-draft-n-max = 4", preset)
            self.assertIn("model-draft = ", preset)

    def test_runner_options_are_detected_from_exact_binary_help_and_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"backend": "cuda"}})
            binary = runtime.runtime_dir / "llama-server"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"fixture runner")
            help_result = SimpleNamespace(
                returncode=0,
                stdout="--models-memory-margin N --lazy-mode MODE --moe-cache-fit --moe-cache-cpu-share F --spec-type none,draft-dspark\n(env: LLAMA_MOE_RAM_CACHE_MIB)",
                stderr="",
                stdout_truncated=False,
                stderr_truncated=False,
            )
            with patch("local_ai_hub.llama_cpp_runtime.run_hidden", return_value=help_result) as run:
                options = runtime._runner_options(binary)
                self.assertIn("--models-memory-margin", options)
                self.assertIn("spec-type:draft-dspark", options)
                self.assertIn("--moe-cache-fit", options)
                self.assertIn("--moe-cache-cpu-share", options)
                self.assertIn("env:LLAMA_MOE_RAM_CACHE_MIB", options)
                self.assertNotIn("--moe-cache-mib", options)
                self.assertIs(runtime._runner_options(binary), options)
                run.assert_called_once()
                self.assertEqual(run.call_args.kwargs["max_output_bytes"], 1_000_000)

    def test_runner_options_ignore_truncated_help(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"backend": "auto"}})
            binary = runtime.runtime_dir / "llama-server"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"fixture runner")
            help_result = SimpleNamespace(returncode=0, stdout="--moe-cache-fit", stderr="",
                                          stdout_truncated=True, stderr_truncated=False)
            with patch("local_ai_hub.llama_cpp_runtime.run_hidden", return_value=help_result) as run:
                options = runtime._runner_options(binary)
            self.assertNotIn("--moe-cache-fit", options)
            self.assertEqual(run.call_args.kwargs["max_output_bytes"], 1_000_000)

    def test_cpu_pinned_runner_rejects_unsupported_moe_cache_flag(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"models": {"gemma26": {
                    "url": "http://127.0.0.1:12438", "served_model": "gemma26",
                    "n_cpu_moe": 11, "moe_cache_mib": 512,
                }}},
            })
            with self.assertRaisesRegex(ValueError, "b10964 runner does not support moe-cache-mib"):
                runtime._write_preset(device="none")

    def test_vision_route_requires_explicit_feature_and_model_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "features": {"vision": True},
                "models": {"vision": "qwen3-vl:4b"},
                "llama_cpp": {"models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15"},
                    "qwen3-vl:4b": {"served_model": "hub-qwen-vl"},
                }},
            })

            _port, routes = runtime._configured_routes()

            self.assertIn(("hub-qwen-vl", "qwen3-vl:4b"), routes)
            self.assertIn(("hub-qwen-15", "qwen2.5-coder:1.5b"), routes)

    def test_disabled_vision_feature_omits_vision_projector_route(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "features": {"vision": False},
                "models": {"vision": "qwen3-vl:4b"},
                "llama_cpp": {"models": {"qwen3-vl:4b": {"served_model": "hub-qwen-vl"}}},
            })

            _port, routes = runtime._configured_routes()

            assert ("hub-qwen-vl", "qwen3-vl:4b") not in routes

    def test_intel_start_retries_on_cpu_after_sycl_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "_hardware": {"gpus": [{"vendor": "Intel", "name": "Intel Arc"}]},
                "models": {"fast_code": "qwen2.5-coder:1.5b"},
                "llama_cpp": {"mode": "on", "startup_timeout_seconds": 3, "models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15", "url": "http://127.0.0.1:12438"},
                }},
            })
            processes = []

            class FakeProc:
                def __init__(self, pid):
                    self.pid = pid
                    self.wait_calls = 0

                def poll(self):
                    return None

                def wait(self, timeout=None):
                    self.wait_calls += 1
                    return -9

            def fake_popen(*_args, **_kwargs):
                process = FakeProc(42 + len(processes))
                processes.append(process)
                return process

            with (
                patch.object(runtime, "is_online", return_value=False),
                patch.object(runtime, "provision", return_value=runtime.runtime_dir / "bin" / "llama-server.exe"),
                patch.object(runtime, "_find_server", return_value=runtime.runtime_dir / "bin" / "llama-server.exe"),
                patch.object(runtime, "_device_attempts", return_value=[("SYCL0", 0.1), ("none", 0.1)]),
                patch.object(runtime, "_write_preset") as write_preset,
                patch.object(runtime, "_ready", side_effect=[False, True]),
                patch("local_ai_hub.llama_cpp_runtime.popen_managed", side_effect=fake_popen) as popen,
                patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value={"creation_identity": 7}),
                patch("local_ai_hub.llama_cpp_runtime.find_listening_pid", side_effect=lambda _port: 43),
                patch("local_ai_hub.llama_cpp_runtime.terminate_tree", return_value=True),
            ):
                self.assertTrue(runtime.ensure_running())
            self.assertEqual(popen.call_count, 2)
            self.assertEqual(popen.call_args_list[0].args[0][-1], "SYCL0")
            self.assertEqual(popen.call_args_list[0].kwargs["env"]["GGML_SYCL_ENABLE_VMM"], "0")
            self.assertEqual(popen.call_args_list[1].args[0][-1], "none")
            self.assertNotIn("env", popen.call_args_list[1].kwargs)
            self.assertEqual([item.kwargs["device"] for item in write_preset.call_args_list], ["SYCL0", "none"])
            self.assertTrue(all(item.kwargs["require_capabilities"] for item in write_preset.call_args_list))
            self.assertEqual(processes[0].wait_calls, 1)
            self.assertEqual(runtime.mode_path.read_text(encoding="utf-8"), "none")

    def test_intel_sycl_attempt_uses_bounded_configured_startup_window(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"startup_timeout_seconds": 240},
            })
            self.assertEqual(runtime._device_attempts(True), [("SYCL0", 180.0), ("none", 240.0)])
            self.assertEqual(runtime._device_attempts(False), [("none", 240.0)])

            runtime.llama_config["startup_timeout_seconds"] = 90
            self.assertEqual(runtime._device_attempts(True), [("SYCL0", 90.0), ("none", 90.0)])

    def test_openvino_intel_gpu_inventory_enables_sycl_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"startup_timeout_seconds": 240},
                "_hardware": {
                    "gpus": [],
                    "openvino_gpu_devices": [{
                        "vendor": "intel",
                        "device": "GPU",
                        "name": "Intel(R) Arc(TM) Graphics (iGPU)",
                    }],
                },
            })
            with patch("local_ai_hub.llama_cpp_runtime.os.name", "nt"):
                intel_gpu = runtime._intel_windows_gpu_available()
            self.assertTrue(intel_gpu)
            self.assertEqual(runtime._device_attempts(intel_gpu), [("SYCL0", 180.0), ("none", 240.0)])

    def test_adaptive_cuda_auto_child_ignores_inherited_direct_io_disable(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen3-next:80b": {"moe_cache_fit": True},
                }},
            })
            with patch.dict("os.environ", {"LLAMA_MOE_CACHE_DIRECT_IO": "0"}):
                child_env = runtime._child_environment("CUDA0")
                self.assertIsNotNone(child_env)
                self.assertNotIn("LLAMA_MOE_CACHE_DIRECT_IO", child_env)
                self.assertEqual(os.environ["LLAMA_MOE_CACHE_DIRECT_IO"], "0")
                self.assertIsNone(runtime._child_environment("none"))

    def test_memory_budget_requires_direct_io_by_exact_model_bytes(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        reserve = 4 * 1024**3
        self.assertTrue(LlamaCppManagedRuntime._memory_budget_requires_direct_io(7, reserve + 6))
        self.assertFalse(LlamaCppManagedRuntime._memory_budget_requires_direct_io(7, reserve + 7))
        self.assertFalse(LlamaCppManagedRuntime._memory_budget_requires_direct_io(True, reserve))
        self.assertFalse(LlamaCppManagedRuntime._memory_budget_requires_direct_io(7, None))

    @unittest.skipUnless(os.name == "nt", "requires Windows commit telemetry")
    def test_adaptive_moe_selects_direct_io_when_windows_commit_cannot_hold_model(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen": {"model_filename": "qwen.gguf", "moe_cache_fit": True},
                }},
            })
            runtime.model_dir.mkdir(parents=True, exist_ok=True)
            (runtime.model_dir / "qwen.gguf").write_bytes(b"g")
            capabilities = frozenset({"--moe-cache-fit", "--load-mode"})
            commit_threshold = 4 * 1024**3 + 1
            with (patch.dict("os.environ", {"LLAMA_MOE_CACHE_DIRECT_IO": "0"}),
                  patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=commit_threshold - 1)):
                child_env = runtime._child_environment("CUDA0", capabilities)
                self.assertIsNotNone(child_env)
                self.assertEqual(child_env["LLAMA_MOE_CACHE_DIRECT_IO"], "1")
                self.assertEqual(os.environ["LLAMA_MOE_CACHE_DIRECT_IO"], "0")

            with (patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=commit_threshold),
                  patch("local_ai_hub.hardware.available_memory_mb", return_value=8192)):
                self.assertFalse(runtime._adaptive_moe_prefers_direct_io())

            with (patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=None),
                  patch("local_ai_hub.hardware.available_memory_mb", return_value=None)):
                self.assertTrue(runtime._adaptive_moe_prefers_direct_io())

            with (patch("local_ai_hub.hardware._windows_commit_available_bytes", side_effect=OSError),
                  patch("local_ai_hub.hardware.available_memory_mb", return_value=3072)):
                self.assertTrue(runtime._adaptive_moe_prefers_direct_io())

            # A large Windows page file is not free physical memory. Choose DIO,
            # rather than reject the request, while the user is using RAM.
            with (patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=commit_threshold * 8),
                  patch("local_ai_hub.hardware.available_memory_mb", return_value=3072)):
                self.assertTrue(runtime._adaptive_moe_prefers_direct_io())
                child_env = runtime._child_environment("CUDA0", capabilities)
                self.assertEqual(child_env["LLAMA_MOE_CACHE_DIRECT_IO"], "1")

    def test_explicit_moe_ram_cache_is_scoped_to_selected_capable_cuda_child(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen": {"n_cpu_moe": 11, "moe_ram_cache_mib": 1024},
                }},
            })
            capability = frozenset({"env:LLAMA_MOE_RAM_CACHE_MIB"})
            with (patch.dict("os.environ", {"LLAMA_MOE_RAM_CACHE_MIB": "7"}),
                  patch("local_ai_hub.hardware.available_memory_mb", return_value=8192),
                  patch("local_ai_hub.hardware.linux_cgroup_headroom_bytes", return_value=(True, None)),
                  patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=8192 * 1024**2)):
                child_env = runtime._child_environment("CUDA0", capability)
                self.assertIsNotNone(child_env)
                self.assertEqual(child_env["LLAMA_MOE_RAM_CACHE_MIB"], "1024")
                self.assertEqual(os.environ["LLAMA_MOE_RAM_CACHE_MIB"], "7")
                self.assertEqual(runtime._child_environment("CUDA0", frozenset())["LLAMA_MOE_RAM_CACHE_MIB"], "0")
                self.assertEqual(runtime._child_environment("none", capability)["LLAMA_MOE_RAM_CACHE_MIB"], "0")

    def test_moe_ram_cache_plan_respects_physical_commit_and_unknown(self):
        from types import SimpleNamespace
        with (patch("local_ai_hub.llama_cpp_runtime.os", SimpleNamespace(name="nt")),
              patch("local_ai_hub.llama_cpp_runtime.sys", SimpleNamespace(platform="win32")),
              patch("local_ai_hub.hardware.available_memory_mb", return_value=6000),
              patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=5000 * 1024**2)):
            plan = LlamaCppManagedRuntime._plan_moe_ram_cache(2048)
            self.assertEqual(plan["effective_mib"], 904)
            self.assertEqual(plan["reason"], "memory_headroom")
        with (patch("local_ai_hub.llama_cpp_runtime.os", SimpleNamespace(name="nt")),
              patch("local_ai_hub.llama_cpp_runtime.sys", SimpleNamespace(platform="win32")),
              patch("local_ai_hub.hardware.available_memory_mb", return_value=6000),
              patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=None)):
            plan = LlamaCppManagedRuntime._plan_moe_ram_cache(2048)
            self.assertEqual(plan["effective_mib"], 0)
            self.assertEqual(plan["reason"], "memory_headroom_unknown")

    def test_moe_ram_cache_rejects_mixed_multi_route_values(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "first": {"n_cpu_moe": 2, "moe_ram_cache_mib": 512},
                    "second": {"n_cpu_moe": 3},
                }},
            })
            with self.assertRaisesRegex(ValueError, "same explicit value for every managed model route"):
                runtime._configured_moe_ram_cache_mib()

    def test_moe_ram_cache_accepts_same_explicit_value_for_every_route(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "first": {"n_cpu_moe": 2, "moe_ram_cache_mib": 512},
                    "second": {"n_cpu_moe": 3, "moe_ram_cache_mib": 512},
                }},
            })
            self.assertEqual(runtime._configured_moe_ram_cache_mib(), 512)

    def test_explicit_zero_disables_inherited_moe_ram_cache_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen": {"moe_ram_cache_mib": 0},
                }},
            })
            with patch.dict("os.environ", {"LLAMA_MOE_RAM_CACHE_MIB": "1024"}):
                child_env = runtime._child_environment(
                    "CUDA0", frozenset(),
                )
                self.assertIsNotNone(child_env)
                self.assertEqual(child_env["LLAMA_MOE_RAM_CACHE_MIB"], "0")
                self.assertEqual(os.environ["LLAMA_MOE_RAM_CACHE_MIB"], "1024")

    def test_explicit_moe_ram_cache_refuses_runner_without_exact_help_capability(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen": {"n_cpu_moe": 11, "moe_ram_cache_mib": 1024},
                }},
            })
            runtime.is_online = lambda: False
            runtime.provision = lambda **_kwargs: None
            runtime._find_server = lambda _directory: Path("llama-server.exe")
            runtime.device_attempts = lambda: [("CUDA0", 1.0)]
            runtime._runner_options = lambda _binary: frozenset()
            with patch("local_ai_hub.llama_cpp_runtime.popen_managed") as popen:
                self.assertFalse(runtime.ensure_running())
            self.assertIn("advertises LLAMA_MOE_RAM_CACHE_MIB", runtime._last_error)
            popen.assert_not_called()

    def test_adaptive_cuda_auto_router_enables_runner_memory_reporting_when_supported(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen3-next:80b": {"moe_cache_fit": True},
                }},
            })
            args = runtime._router_start_args(
                Path("llama-server.exe"), 12438, "CUDA0",
                frozenset({"--models-memory-margin"}),
            )
            self.assertEqual(args[-2:], ["--models-memory-margin", "1"])

            unsupported = runtime._router_start_args(Path("llama-server.exe"), 12438, "CUDA0", frozenset())
            self.assertNotIn("--models-memory-margin", unsupported)
            self.assertNotIn("--models-memory-margin", runtime._router_start_args(
                Path("llama-server.exe"), 12438, "none", frozenset({"--models-memory-margin"}),
            ))

    def test_isolated_igpu_preprocessing_enables_runner_memory_reporting_when_supported(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            config = {"server": {"state_dir": temp}, "llama_cpp": {
                "mode": "on", "backend": "auto",
                "models": {"gemma": {"context_length": 8192}},
            }}
            isolated = LlamaCppManagedRuntime({
                **config, "_preprocessing_igpu": {"model_dir": temp},
            })
            ordinary = LlamaCppManagedRuntime(config)
            supported = frozenset({"--models-memory-margin"})
            args = isolated._router_start_args(Path("llama-server.exe"), 12439, "SYCL0", supported)
            self.assertEqual(args[-2:], ["--models-memory-margin", "1"])
            self.assertNotIn("--models-memory-margin", isolated._router_start_args(
                Path("llama-server.exe"), 12439, "SYCL0", frozenset(),
            ))
            self.assertNotIn("--models-memory-margin", isolated._router_start_args(
                Path("llama-server.exe"), 12439, "none", supported,
            ))
            self.assertNotIn("--models-memory-margin", ordinary._router_start_args(
                Path("llama-server.exe"), 12439, "SYCL0", supported,
            ))

    def test_isolated_cuda_preprocessing_enables_existing_runner_memory_reporting(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
        with tempfile.TemporaryDirectory() as temp:
            cfg = {"server": {"state_dir": temp}, "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                "qwen4": {"context_length": 65536},
            }}}
            ordinary = LlamaCppManagedRuntime(cfg)
            isolated = LlamaCppManagedRuntime({**cfg, "_preprocessing_cuda": {"model_dir": temp}})
            supported = frozenset({"--models-memory-margin"})
            for runtime, device, caps, wanted in ((isolated, "CUDA0", supported, True),
                    (isolated, "CUDA0", frozenset(), False), (isolated, "none", supported, False),
                    (ordinary, "CUDA0", supported, False)):
                args = runtime._router_start_args(Path("llama-server.exe"), 12441, device, caps)
                self.assertEqual("--models-memory-margin" in args, wanted)
                if wanted:
                    self.assertEqual(args[-2:], ["--models-memory-margin", "1"])

    def test_pinned_named_managed_cuda_vision_enables_runner_memory_reporting(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            model = "qwen3.5:9b-nvfp4-vision"
            entry = {"model_filename": "model.gguf", "model_sha256": "a" * 64,
                     "mmproj_filename": "projector.gguf", "mmproj_sha256": "b" * 64}
            text = {"model_filename": "text.gguf", "model_sha256": "c" * 64}
            supported = frozenset({"--models-memory-margin"})
            base = {"mode": "on", "backend": "cuda", "managed_model_logicals": [model],
                    "models": {model: entry, "text": text}, "fallback_to_ollama": False,
                    "lazy_load_models": True, "allow_cpu_fallback": False}
            cases = [
                ("lazy", base, {}, "CUDA0", supported, True),
                ("mixed", {**base, "lazy_load_models": False, "managed_with_ollama": True}, {}, "CUDA0", supported, True),
                ("unsupported", base, {}, "CUDA0", frozenset(), False),
                ("cpu", base, {}, "none", supported, False),
                ("disabled", base, {"vision": False}, "CUDA0", supported, False),
                ("unselected", {**base, "managed_model_logicals": ["text"]}, {}, "CUDA0", supported, False),
                ("ordinary", {**base, "lazy_load_models": False}, {}, "CUDA0", supported, False),
                ("fallback", {**base, "fallback_to_ollama": True}, {}, "CUDA0", supported, False),
                ("no-projector", {**base, "models": {model: text}}, {}, "CUDA0", supported, False),
                ("no-projector-pin", {**base, "models": {model: {**entry, "mmproj_sha256": ""}}}, {}, "CUDA0", supported, False),
                ("no-model-pin", {**base, "models": {model: {**entry, "model_sha256": "bad"}}}, {}, "CUDA0", supported, False),
            ]
            for label, settings, features, device, caps, wanted in cases:
                with self.subTest(label=label):
                    runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": settings,
                        "models": {"vision": model}, "features": features})
                    args = runtime._router_start_args(Path("llama-server.exe"), 12438, device, caps)
                    self.assertEqual("--models-memory-margin" in args, wanted)
                    self.assertEqual(args[args.index("--models-max") + 1], "1")
                    if wanted:
                        self.assertEqual(args[-2:], ["--models-memory-margin", "1"])

    def test_fixed_moe_profile_enables_runner_memory_reporting_when_supported(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "gemma": {
                        "n_cpu_moe": 11, "moe_cache_mib": 1024, "load_mode": "dio",
                    },
                }},
            })
            args = runtime._router_start_args(
                Path("llama-server.exe"), 12438, "CUDA0",
                frozenset({"--models-memory-margin"}),
            )
            self.assertEqual(args[-2:], ["--models-memory-margin", "1"])

            cpu_args = runtime._router_start_args(
                Path("llama-server.exe"), 12438, "none",
                frozenset({"--models-memory-margin"}),
            )
            self.assertNotIn("--models-memory-margin", cpu_args)

    def test_direct_io_override_is_preserved_for_fixed_or_ambiguous_routes(self):
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as temp:
            fixed = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen3-next:80b": {"moe_cache_fit": True, "load_mode": "dio"},
                }},
            })
            with patch.dict("os.environ", {"LLAMA_MOE_CACHE_DIRECT_IO": "0"}):
                self.assertIsNone(fixed._child_environment("CUDA0"))

            ambiguous = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
                    "qwen3-next:80b": {"moe_cache_fit": True},
                    "other": {"moe_cache_fit": True},
                }},
            })
            with patch.dict("os.environ", {"LLAMA_MOE_CACHE_DIRECT_IO": "0"}):
                self.assertIsNone(ambiguous._child_environment("CUDA0"))

    def test_install_and_update_guidance_share_provider_selection_policy(self):
        for relative in ("docs/INSTALLATION.md", "docs/OPERATIONS.md", "docs/INSTALL_PROMPT.md", "docs/UPDATE_PROMPT.md", "docs/LLAMA_CPP_SYCL.md"):
            guidance = (ROOT / relative).read_text(encoding="utf-8").lower()
            self.assertIn('llama_cpp.mode = "on"', guidance, relative)
            self.assertIn('"auto"', guidance, relative)
            self.assertNotIn("never installs or starts llama.cpp automatically", guidance, relative)


    def test_ensure_model_aborts_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "_healthy", return_value=False) as health:
            self.assertFalse(router.ensure_model("candidate", timeout=1, should_stop=cancel_check))
        health.assert_not_called()

    def test_request_stream_preempts_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "ensure_model", return_value=False) as load:
            result = router.request_stream(
                "/api/chat", {"model": "candidate", "messages": []}, None,
                timeout=1, should_stop=cancel_check,
            )
        self.assertTrue(result.get("preempted"))
        load.assert_not_called()

    def test_unload_model_preserves_recovery_state_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})
        recovery = {"served_model": "fp4", "recovery_original_alias": "original"}
        details = {"model": "candidate"}
        router._active_recoveries["candidate"] = recovery
        router._models["__loaded_details__"] = details

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "_unload_model_once", return_value=False) as unload:
            self.assertFalse(router.unload_model(
                "candidate", should_stop=cancel_check, deadline=time.monotonic() + 1,
            ))
        unload.assert_not_called()
        self.assertIs(router._active_recoveries["candidate"], recovery)
        self.assertIs(router._models["__loaded_details__"], details)

    def test_managed_cuda_unload_waits_for_child_exit(self):
        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }}, managed_runtime=SimpleNamespace(cuda_selected=True))
        requested_urls = []

        def capture_request(_runtime, request, *_args):
            requested_urls.append(request.full_url)
            return io.BytesIO(b'{"success": true}')

        with patch("local_ai_hub.llama_cpp._open_managed_route_response", side_effect=capture_request):
            self.assertTrue(router._unload_model_once("candidate", deadline=time.monotonic() + 2.0))

        self.assertEqual(requested_urls, ["http://127.0.0.1:12438/models/unload?wait=1"])

    def test_managed_stop_never_terminates_pid_file_process_without_owned_handle(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {}},
            })
            runtime.pid_path.parent.mkdir(parents=True, exist_ok=True)
            runtime.pid_path.write_text("8123", encoding="utf-8")
            with patch("local_ai_hub.llama_cpp_runtime.pid_alive", return_value=True), patch(
                "local_ai_hub.llama_cpp_runtime.terminate_tree",
                side_effect=AssertionError("unowned PID must not be terminated"),
            ):
                self.assertFalse(runtime.stop())
            self.assertTrue(runtime.pid_path.exists())

    def test_managed_stop_refuses_pid_file_mismatch_with_owned_handle(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "models": {}},
            })
            runtime.pid_path.parent.mkdir(parents=True, exist_ok=True)
            runtime.pid_path.write_text("8124", encoding="utf-8")
            runtime._managed_process = SimpleNamespace(pid=8123)
            with patch.object(
                runtime, "_terminate_owned_process",
                side_effect=AssertionError("mismatched PID must not be terminated"),
            ):
                self.assertFalse(runtime.stop())
            self.assertTrue(runtime.pid_path.exists())

    def test_cpu_route_rejects_earlier_model_entry_on_different_port(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {
                        "first": {"url": "http://127.0.0.1:12438"},
                        "second": {"url": "http://127.0.0.1:12439"},
                    },
                },
            })
            process = SimpleNamespace(pid=8123, poll=lambda: None)
            expected_process_identity = {"creation_identity": 991}
            runtime._managed_process = process
            runtime._managed_process_identity = expected_process_identity
            runtime._managed_device = "none"
            runtime.pid_path.parent.mkdir(parents=True, exist_ok=True)
            runtime.pid_path.write_text(str(process.pid), encoding="utf-8")
            runtime.mode_path.write_text("none", encoding="utf-8")
            runtime._intel_windows_gpu_available = lambda: False
            identity = (process.pid, expected_process_identity["creation_identity"])
            with patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=expected_process_identity), patch(
                "local_ai_hub.llama_cpp_runtime.find_listening_pid",
                side_effect=lambda port: process.pid if port == 12439 else 7777,
            ):
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12438/v1/chat/completions", ("127.0.0.1", 12439),
                ))
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("127.0.0.1", 12438),
                ))
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("::1", 12439),
                ))
                self.assertTrue(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("127.0.0.1", 12439),
                ))

    def test_prepare_rejects_model_on_foreign_port_before_any_request(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected

        with tempfile.TemporaryDirectory() as temp:
            foreign_listener = socket.socket()
            foreign_listener.bind(("127.0.0.1", 0))
            foreign_listener.listen(1)
            foreign_listener.settimeout(0.2)
            foreign_port = foreign_listener.getsockname()[1]
            with socket.socket() as managed_probe:
                managed_probe.bind(("127.0.0.1", 0))
                managed_port = managed_probe.getsockname()[1]
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {
                        "first": {"url": f"http://127.0.0.1:{foreign_port}"},
                        "second": {"url": f"http://127.0.0.1:{managed_port}"},
                    },
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            try:
                with scoped_required_inference_device("none"), self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("first", unload_others=False, deadline=time.monotonic() + 1.0)
                with self.assertRaises(socket.timeout):
                    foreign_listener.accept()
            finally:
                foreign_listener.close()

    def test_cpu_prepare_does_not_fall_back_to_ollama_when_managed_load_fails(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto", "fallback_to_ollama": True,
                    "models": {"candidate": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            with scoped_required_inference_device("none"), patch.object(
                runtime.llama_cpp, "ensure_model", return_value=False,
            ) as load, patch.object(runtime, "ensure_running") as ensure_ollama:
                with self.assertRaises(ModelPreparationAdmissionRejected) as exc:
                    runtime.prepare_model("candidate", deadline=time.monotonic() + 1.0)
            self.assertEqual(exc.exception.admission["reason"], "inference_route_unavailable")
            load.assert_called_once()
            ensure_ollama.assert_not_called()

    def test_normal_managed_gpu_start_does_not_require_cpu_route_identity_probe(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {
                    "mode": "on", "backend": "cuda", "managed_with_ollama": True,
                    "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}},
                },
            })
            process = SimpleNamespace(pid=43, poll=lambda: None)
            with (
                patch.object(runtime, "is_online", return_value=False),
                patch.object(runtime, "provision", return_value=runtime.runtime_dir),
                patch.object(runtime, "_find_server", return_value=runtime.runtime_dir / "llama-server.exe"),
                patch.object(runtime, "_ready", return_value=True),
                patch("local_ai_hub.llama_cpp_runtime.popen_managed", return_value=process),
                patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=None),
                patch("local_ai_hub.llama_cpp_runtime.find_listening_pid", return_value=None),
            ):
                self.assertTrue(runtime.ensure_running())
            self.assertEqual(runtime.mode_path.read_text(encoding="utf-8"), "CUDA0")
            self.assertIs(runtime._managed_process, process)

    def test_cpu_route_rejects_changed_listener_before_sending(self):
        from contextlib import contextmanager
        from urllib.request import Request
        from local_ai_hub.llama_cpp import _ManagedInferenceRouteViolation, _open_managed_route_response

        class FakeRuntime:
            @contextmanager
            def inference_route_guard(self, _device, *, deadline, should_stop=None):
                yield {"identity": (1, 2), "stable": True}

            def verify_inference_endpoint(self, _identity, _device, _url, peer):
                return False

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        received: list[bytes] = []

        def accept_and_read():
            conn, _address = listener.accept()
            with conn:
                received.append(conn.recv(4096))

        worker = threading.Thread(target=accept_and_read, daemon=True)
        worker.start()
        try:
            request = Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=b"payload")
            with scoped_required_inference_device("none"), pytest.raises(_ManagedInferenceRouteViolation) as exc:
                with _open_managed_route_response(FakeRuntime(), request, time.monotonic() + 2, None):
                    self.fail("route verification must reject the socket before sending")
            self.assertFalse(exc.value.request_sent)
        finally:
            listener.close()
            worker.join(timeout=1)
        self.assertEqual(received, [b""])

    def test_cpu_route_rejects_http_proxy_peer_before_sending(self):
        from urllib.request import Request
        from local_ai_hub.llama_cpp import _ManagedInferenceRouteViolation, _open_managed_route_response

        with tempfile.TemporaryDirectory() as temp:
            proxy_listener = socket.socket()
            proxy_listener.bind(("127.0.0.1", 0))
            proxy_listener.listen(1)
            proxy_listener.settimeout(1)
            proxy_port = proxy_listener.getsockname()[1]
            with socket.socket() as managed_probe:
                managed_probe.bind(("127.0.0.1", 0))
                managed_port = managed_probe.getsockname()[1]
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {
                    "mode": "on", "models": {
                        "candidate": {"url": f"http://127.0.0.1:{managed_port}"},
                    },
                },
            })
            process = SimpleNamespace(pid=9123, poll=lambda: None)
            process_identity = {"creation_identity": 991}
            runtime._managed_process = process
            runtime._managed_process_identity = process_identity
            runtime._managed_device = "none"
            runtime.pid_path.write_text(str(process.pid), encoding="utf-8")
            runtime.mode_path.write_text("none", encoding="utf-8")
            received: list[bytes] = []

            def accept_and_read():
                try:
                    conn, _address = proxy_listener.accept()
                except socket.timeout:
                    received.append(b"no connection")
                    return
                with conn:
                    received.append(conn.recv(4096))

            worker = threading.Thread(target=accept_and_read, daemon=True)
            worker.start()
            try:
                req = Request(f"http://127.0.0.1:{managed_port}/models/load", data=b"payload")
                with patch("local_ai_hub.llama_cpp._http_proxy_for_url", return_value=("127.0.0.1", proxy_port, None)), patch(
                    "local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=process_identity,
                ), patch(
                    "local_ai_hub.llama_cpp_runtime.find_listening_pid", return_value=process.pid,
                ), scoped_required_inference_device("none"), pytest.raises(_ManagedInferenceRouteViolation) as exc:
                    with _open_managed_route_response(runtime, req, time.monotonic() + 2, None):
                        self.fail("proxy must be rejected before request bytes are sent")
                self.assertFalse(exc.value.request_sent)
            finally:
                worker.join(timeout=1.5)
                proxy_listener.close()
            self.assertEqual(received, [b"no connection"])

    def test_cpu_route_redirect_violation_retains_first_send_state(self):
        from contextlib import contextmanager
        from urllib.parse import urlsplit
        from urllib.request import Request
        from local_ai_hub.llama_cpp import (
            _ManagedInferenceRouteViolation,
            _open_managed_route_response,
        )

        @contextmanager
        def fake_guard(_device, *, deadline, should_stop=None):
            yield {"identity": (1, 2), "stable": True}

        class FakeRuntime:
            inference_route_guard = staticmethod(fake_guard)

            @staticmethod
            def verify_inference_endpoint(_identity, _device, url, peer):
                return urlsplit(url).port == 12345 and peer[1] == 12345

        @contextmanager
        def redirecting_transport(request, deadline, should_stop, *, before_send=None):
            assert before_send is not None
            before_send("http://127.0.0.1:12345/v1/chat/completions", ("127.0.0.1", 12345))
            before_send("http://127.0.0.1:12346/v1/chat/completions", ("127.0.0.1", 12346))
            yield None

        req = Request("http://127.0.0.1:12345/v1/chat/completions", data=b"payload")
        with patch("local_ai_hub.llama_cpp._open_interruptible_response", redirecting_transport), scoped_required_inference_device("none"), pytest.raises(
            _ManagedInferenceRouteViolation,
        ) as exc:
            with _open_managed_route_response(FakeRuntime(), req, time.monotonic() + 1, None):
                self.fail("redirect to an unverified endpoint must be rejected")
        self.assertTrue(exc.value.request_sent)

    def test_cpu_route_recovery_attempt_inherits_prior_send_state(self):
        from contextlib import contextmanager
        from urllib.request import Request
        from local_ai_hub.llama_cpp import (
            _MANAGED_ROUTE_SEND_STATE,
            _ManagedInferenceRouteViolation,
            LlamaCppRouter,
            _open_managed_route_response,
        )

        class FakeRuntime:
            @staticmethod
            @contextmanager
            def inference_route_guard(_device, *, deadline, should_stop=None):
                yield None

            @staticmethod
            def recovery_entry(_model):
                return {"served_model": "reduced", "context_length": 2048,
                        "recovery_original_context": 4096}

        router = LlamaCppRouter({
            "llama_cpp": {"mode": "on", "models": {
                "candidate": {"url": "http://127.0.0.1:12438", "context_length": 4096},
            }},
        }, managed_runtime=FakeRuntime())
        calls = 0

        def attempt(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            state = _MANAGED_ROUTE_SEND_STATE.get()
            assert isinstance(state, dict)
            if calls == 1:
                state["request_sent"] = True
                return {"error": "out of memory"}
            assert state["request_sent"] is True
            try:
                with _open_managed_route_response(
                    router.managed_runtime,
                    Request("http://127.0.0.1:12438/v1/chat/completions", data=b"retry"),
                    time.monotonic() + 1, None,
                ):
                    pass
            except _ManagedInferenceRouteViolation as exc:
                return {"request_not_sent": not exc.request_sent,
                        "outcome_unknown": exc.request_sent}
            raise AssertionError("recovery should fail closed before sending")

        with scoped_required_inference_device("none"), patch.object(
            router, "_request_stream_once", side_effect=attempt,
        ), patch.object(router, "_quiesce_for_recovery", return_value=True), patch(
            "local_ai_hub.llama_cpp.fit_recovered_context",
            return_value=({"model": "candidate", "messages": []}, {"recovered": True}),
        ):
            result = router.request_stream(
                "/api/chat", {"model": "candidate", "messages": []}, None, timeout=1,
            )
        self.assertEqual(calls, 2)
        self.assertFalse(result["request_not_sent"])
        self.assertTrue(result["outcome_unknown"])


if __name__ == "__main__":
    unittest.main()


def test_managed_server_discovery_respects_target_platform_and_rejects_symlinks(tmp_path):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}})
    runtime.runtime_dir.mkdir(parents=True)
    win_binary = runtime.runtime_dir / "llama-server.exe"
    linux_binary = runtime.runtime_dir / "llama-server"
    win_binary.write_bytes(b"windows server")
    linux_binary.write_bytes(b"linux server")
    with patch.object(runtime, "_host_platform", return_value=("win32", "amd64")):
        assert runtime._find_server(runtime.runtime_dir) == win_binary
    with patch.object(runtime, "_host_platform", return_value=("linux", "x86_64")):
        assert runtime._find_server(runtime.runtime_dir) == linux_binary
    link = tmp_path / "symlink-bin"
    link.mkdir()
    target = tmp_path / "external"
    target.write_bytes(b"external payload")
    try:
        (link / "llama-server").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable on this platform")
    with patch.object(runtime, "_host_platform", return_value=("linux", "x86_64")):
        assert runtime._find_server(link) is None
