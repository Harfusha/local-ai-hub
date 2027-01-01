from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from local_ai_hub import managed_stock_smoke as smoke


def _write(path: Path, data: bytes) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return len(data), hashlib.sha256(data).hexdigest()


def _fixture(monkeypatch, tmp_path: Path):
    model_path = tmp_path / "models" / "model.gguf"
    model_size, model_sha = _write(model_path, b"synthetic model")
    runtime_path = tmp_path / "runtime" / "libfixture.so"
    runtime_size, runtime_sha = _write(runtime_path, b"synthetic runtime dependency")
    executable = Path(sys.executable).resolve()
    executable_sha = hashlib.sha256(executable.read_bytes()).hexdigest()
    executable_size = executable.stat().st_size
    profile = {
        "profile_id": "fixture-profile",
        "model": "fixture-model",
        "artifacts": [{"filename": "model.gguf", "kind": "model", "size_bytes": model_size,
                        "sha256": model_sha}],
        "runtime_files": (("libfixture.so", runtime_size, runtime_sha),
                          (executable.name, executable_size, executable_sha)),
        "runtime": {"executable_sha256": executable_sha},
    }
    monkeypatch.setattr(smoke.stock, "_profile", lambda profile_id: profile)
    members = (
        SimpleNamespace(kind="model", destination=str(model_path), size_bytes=model_size, sha256=model_sha),
        SimpleNamespace(kind="runtime", destination=str(runtime_path), size_bytes=runtime_size, sha256=runtime_sha),
        SimpleNamespace(kind="runtime", destination=str(executable), size_bytes=executable_size,
                        sha256=executable_sha),
    )
    stage = SimpleNamespace(profile_id="fixture-profile", manifest_sha256="a" * 64, members=members)
    return stage, profile, model_path, executable


def _server_factory(profile, paths, executable, port, model_id):
    model_path = paths["model:model.gguf"]
    server_script = r'''
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
alias = sys.argv[1]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = b'{"status":"ok"}'
        elif self.path == "/v1/models":
            body = json.dumps({"data": [{"id": alias}]}).encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *_):
        pass
HTTPServer(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()
'''
    return smoke.SmokeInvocation(
        argv=(str(executable), "-c", server_script, model_id, str(port), "--model", model_path),
        base_url=f"http://127.0.0.1:{port}",
        model_path=model_path,
        model_alias=model_id,
    )


def test_native_smoke_verifies_closure_health_identity_and_cleanup(monkeypatch, tmp_path):
    stage, _, _, executable = _fixture(monkeypatch, tmp_path)
    runner = smoke.NativeStockPackSmoke(executable, _server_factory)

    receipt = runner(stage, 5)

    assert receipt["status"] == "passed"
    assert receipt["profile_id"] == "fixture-profile"
    assert receipt["model_id"] == f"fixture-model@sha256:{stage.members[0].sha256}"
    assert receipt["health_checked"] is True
    assert receipt["model_identity_checked"] is True
    assert receipt["process_started"] is True
    assert receipt["process_terminated"] is True
    assert receipt["physical_qualification"] is False


def test_native_smoke_fails_before_launch_when_staged_file_drifts(monkeypatch, tmp_path):
    stage, _, model_path, executable = _fixture(monkeypatch, tmp_path)
    model_path.write_bytes(b"corrupt model")
    launched = []

    def popen_factory(*args, **kwargs):
        launched.append(args)
        raise AssertionError("must not launch after closure mismatch")

    runner = smoke.NativeStockPackSmoke(executable, _server_factory, popen_factory=popen_factory)
    with pytest.raises(smoke.ManagedStockSmokeError, match="stage_receipt_drift"):
        runner(stage, 5)
    assert launched == []


def test_native_smoke_fails_closed_when_runtime_executable_pin_mismatches(monkeypatch, tmp_path):
    stage, profile, _, executable = _fixture(monkeypatch, tmp_path)
    profile["runtime"]["executable_sha256"] = "0" * 64
    launched = []
    runner = smoke.NativeStockPackSmoke(
        executable,
        _server_factory,
        popen_factory=lambda *args, **kwargs: launched.append(args),
    )

    with pytest.raises(smoke.ManagedStockSmokeError, match="executable_digest_mismatch"):
        runner(stage, 5)
    assert launched == []


def test_native_smoke_terminates_process_when_health_deadline_expires(monkeypatch, tmp_path):
    stage, _, _, executable = _fixture(monkeypatch, tmp_path)

    def sleeping_factory(profile, paths, executable, port, model_id):
        return smoke.SmokeInvocation(
            argv=(str(executable), "-c", "import time; time.sleep(20)",
                  str(paths["model:model.gguf"]), model_id),
            base_url=f"http://127.0.0.1:{port}",
            model_path=paths["model:model.gguf"],
            model_alias=model_id,
        )

    runner = smoke.NativeStockPackSmoke(
        executable,
        sleeping_factory,
        health_probe=lambda _url, _timeout: False,
        identity_probe=lambda _url, _timeout: None,
    )
    with pytest.raises(smoke.ManagedStockSmokeError, match="health_timeout"):
        runner(stage, 1)


def _server_flags():
    return frozenset({
        "--model", "--ctx-size", "--parallel", "--threads", "--threads-batch",
        "--batch-size", "--ubatch-size", "--n-gpu-layers", "--gpu-layers",
        "--cache-type-k", "--cache-type-v", "--cache-ram", "--flash-attn",
        "--pooling", "--embd-normalize", "--fit", "--load-mode", "--lazy-mode",
        "--embedding", "--model-draft", "--mmproj", "--spec-type", "--spec-draft-n-max",
        "--spec-draft-ngl", "--spec-draft-type-k", "--spec-draft-type-v",
        "--spec-draft-p-min", "--spec-draft-sampling", "--reasoning", "--reasoning-budget",
        "--context-shift", "--no-context-shift", "--offline", "--no-cache-prompt",
        "--no-mmproj", "--no-slots", "--log-verbosity", "--host", "--port", "--alias",
        "--no-models-autoload",
        "spec-type:draft-dflash2",
    })


@pytest.mark.parametrize("profile_id,cuda", [
    ("nomic-notebook-cpu-batch8-t4", False),
    ("nomic-cuda-batch64-t2", True),
])
def test_llama_server_factory_builds_nomic_cpu_and_cuda_from_profile_settings(profile_id, cuda, tmp_path):
    executable = Path(sys.executable).resolve()
    executable_sha = hashlib.sha256(executable.read_bytes()).hexdigest()
    model_path = str(tmp_path / "nomic.gguf")
    route = {
        "model_filename": "nomic.gguf", "context_length": 512, "parallel": 1,
        "threads": 2 if cuda else 4, "threads_batch": 2 if cuda else 4,
        "batch_size": 512, "ubatch_size": 512, "gpu_layers": 99 if cuda else 0,
        "fit": "off", "cache_type_k": "f16", "cache_type_v": "f16",
        "embedding": True, "pooling": "mean", "embd_normalize": 2,
    }
    if cuda:
        route["flash_attention"] = "on"
    profile = {
        "profile_id": profile_id,
        "model": "nomic-embed-text-v2-moe-q5_k_m",
        "route_settings": route,
        "execution": {"native_args": ["--offline", "--no-cache-prompt", "--no-context-shift"],
                      **({"native_device": "CUDA0", "process_local_env": {"KMP_BLOCKTIME": "0"}} if cuda else {})},
        "runtime": {"executable_sha256": executable_sha,
                    **({"accelerator": "cuda", "device": "cuda:0"} if cuda else {})},
    }
    factory = smoke.SelectedStockLlamaServerCommandFactory(
        lambda _exe: _server_flags() | frozenset({"--device"}), device_probe=lambda *_: "CUDA0: GPU")

    invocation = factory(profile, {"model:nomic.gguf": model_path}, executable, 12401,
                         f"{profile['model']}@sha256:{'a' * 64}")

    assert invocation.argv[:3] == (str(executable), "--model", model_path)
    assert "--embedding" in invocation.argv
    assert "--gpu-layers" in invocation.argv or "--n-gpu-layers" in invocation.argv
    assert invocation.argv[invocation.argv.index("--host") + 1] == "127.0.0.1"
    assert invocation.argv[invocation.argv.index("--port") + 1] == "12401"
    assert invocation.model_alias in invocation.argv
    assert ("--flash-attn" in invocation.argv) is cuda
    assert invocation.argv[invocation.argv.index("--pooling") + 1] == "mean"


def test_vision_factory_requires_exact_single_cuda_device_and_native_flags(tmp_path):
    from copy import deepcopy
    from local_ai_hub.selected_stock_packs import _profile

    executable = Path(sys.executable).resolve()
    profile = deepcopy(_profile("qwen-vision-nvfp4-b13584-cuda"))
    profile["runtime"]["executable_sha256"] = hashlib.sha256(executable.read_bytes()).hexdigest()
    route = profile["route_settings"]
    paths = {f"model:{route['model_filename']}": str(tmp_path / "model.gguf"),
             f"model:{route['mmproj_filename']}": str(tmp_path / "projector.gguf")}
    flags = _server_flags() | frozenset({"--device", "--image-min-tokens", "--reasoning", "--mmproj"})
    factory = smoke.SelectedStockLlamaServerCommandFactory(
        lambda _: flags, device_probe=lambda *_: "CUDA0: NVIDIA test GPU\n")
    invocation = factory(profile, paths, executable, 12401, "model-alias")
    assert invocation.argv[invocation.argv.index("--device") + 1] == "CUDA0"
    assert invocation.argv[invocation.argv.index("--image-min-tokens") + 1] == "1024"
    assert invocation.argv[invocation.argv.index("--mmproj") + 1] == str(tmp_path / "projector.gguf")
    for devices in ("", "CUDA1: GPU", "CUDA0: GPU\nCUDA1: GPU", "CUDA0: "):
        factory.device_probe = lambda *_, value=devices: value
        with pytest.raises(smoke.ManagedStockSmokeError, match="cuda_device_unverified"):
            factory(profile, paths, executable, 12401, "model-alias")
    factory.device_probe = lambda *_: "CUDA0: GPU"
    factory.option_probe = lambda _: flags - {"--image-min-tokens"}
    with pytest.raises(smoke.ManagedStockSmokeError, match="option_unavailable"):
        factory(profile, paths, executable, 12401, "model-alias")


def test_llama_server_factory_builds_qwen_short_dflash_only_with_pinned_capabilities(monkeypatch, tmp_path):
    from local_ai_hub import preprocessing_speculative_presets as presets

    executable = Path(sys.executable).resolve()
    executable_sha = hashlib.sha256(executable.read_bytes()).hexdigest()
    monkeypatch.setattr(presets, "RUNNER_SHA256", executable_sha)
    monkeypatch.setattr(presets, "RUNNER_CAPABILITY", "test-pinned-dflash-runner:" + executable_sha)
    route = presets.short_speculation_parameters("qwen3.5:4b-q4_K_M", profile="short-q4")
    model_path = str(tmp_path / route["model_filename"])
    draft_path = str(tmp_path / route["spec_draft_model_filename"])
    profile = {
        "profile_id": "qwen-cuda-short-q4-dflash2-n7",
        "model": "qwen3.5:4b-q4_K_M",
        "route_settings": route,
        "execution": {"native_args": ["--no-context-shift", "--no-mmproj", "--no-slots",
                                        "--log-verbosity", "4", "--no-cache-prompt"]},
        "runtime": {"executable_sha256": executable_sha},
    }
    factory = smoke.SelectedStockLlamaServerCommandFactory(lambda _exe: _server_flags())

    invocation = factory(
        profile,
        {"model:" + route["model_filename"]: model_path,
         "model:" + route["spec_draft_model_filename"]: draft_path},
        executable,
        12402,
        f"{profile['model']}@sha256:{route['model_sha256']}",
    )

    assert invocation.argv[invocation.argv.index("--spec-type") + 1] == "draft-dflash2"
    assert invocation.argv[invocation.argv.index("--model-draft") + 1] == draft_path
    assert invocation.argv[invocation.argv.index("--spec-draft-n-max") + 1] == "7"
    assert invocation.argv[invocation.argv.index("--ctx-size") + 1] == "4096"
    assert invocation.argv[invocation.argv.index("--cache-type-k") + 1] == "q4_0"
    assert invocation.model_alias in invocation.argv


def test_factory_function_returns_installer_smoke_callback(tmp_path):
    runner = smoke.create_selected_stock_pack_smoke(
        Path(sys.executable).resolve(), option_probe=lambda _exe: _server_flags(),
    )
    assert isinstance(runner, smoke.NativeStockPackSmoke)
    assert callable(runner)
