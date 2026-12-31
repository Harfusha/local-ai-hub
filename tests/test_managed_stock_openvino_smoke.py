from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import managed_stock_smoke as smoke
from local_ai_hub import selected_stock_packs as stock


NATIVE_DEVICES = "  OPENVINO0: Intel CPU\n  OPENVINO1: Intel(R) Arc(TM) Graphics (iGPU)\n"

OPTIONS = frozenset({
    "--n-gpu-layers", "--ctx-size", "--parallel", "--threads", "--threads-batch",
    "--batch-size", "--ubatch-size", "--cache-type-k", "--cache-type-v", "--flash-attn",
    "--fit", "--device", "--reasoning", "--offline", "--no-cache-prompt",
    "--no-context-shift", "--no-warmup", "--no-mmproj", "--host", "--port", "--alias",
})


@pytest.mark.parametrize("profile_id,disable_fallback", [
    ("gemma-notebook-arc-ov-4096", False), ("gemma-notebook-arc-ov-16384", True),
])
def test_openvino_smoke_scopes_environment_to_child(tmp_path, monkeypatch, profile_id, disable_fallback):
    profile = stock._profile(profile_id)
    executable = tmp_path / "llama-server.exe"
    model = tmp_path / profile["route_settings"]["model_filename"]
    paths = {"runtime:llama-server.exe": str(executable), "model:" + model.name: str(model)}
    monkeypatch.setattr(smoke, "_sha256_file", lambda _p: (1, profile["runtime"]["executable_sha256"]))
    monkeypatch.setattr(smoke, "_verify_stage", lambda _stage: (profile, paths, "c" * 64, "model-id"))
    monkeypatch.setenv("GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY", "1")
    monkeypatch.setenv("GGML_OPENVINO_ENABLE_FALLBACK", "unexpected")
    calls = []

    class Process:
        stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def terminate(self):
            self.stopped = True

        def wait(self, timeout):
            return 0

    def popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return Process()

    runner = smoke.NativeStockPackSmoke(executable, smoke.SelectedStockLlamaServerCommandFactory(lambda _: OPTIONS, lambda *_: NATIVE_DEVICES),
        popen_factory=popen, health_probe=lambda *_: True, identity_probe=lambda *_: {"model-id"})
    receipt = runner(SimpleNamespace(profile_id=profile_id, manifest_sha256="b" * 64), 5)
    argv, kwargs = calls[0]
    assert argv[argv.index("--device") + 1] == "OPENVINO1"
    assert kwargs["env"]["GGML_OPENVINO_DEVICE"] == "GPU"
    assert "GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY" not in kwargs["env"]
    assert ("GGML_OPENVINO_ENABLE_FALLBACK" in kwargs["env"]) is disable_fallback
    assert smoke.os.environ["GGML_OPENVINO_ENABLE_FALLBACK"] == "unexpected"
    assert receipt["process_terminated"] and not receipt["physical_qualification"]


def test_openvino_requires_advertised_device_option(tmp_path, monkeypatch):
    profile = stock._profile("gemma-notebook-arc-ov-4096")
    monkeypatch.setattr(smoke, "_sha256_file", lambda _p: (1, profile["runtime"]["executable_sha256"]))
    paths = {"model:" + profile["route_settings"]["model_filename"]: str(tmp_path / "model.gguf")}
    factory = smoke.SelectedStockLlamaServerCommandFactory(
        lambda _: OPTIONS - {"--device"}, lambda *_: NATIVE_DEVICES)
    with pytest.raises(smoke.ManagedStockSmokeError, match="option_unavailable"):
        factory(profile, paths, Path("llama-server.exe"), 1234, "model-id")


@pytest.mark.parametrize("devices", [
    "",
    "OPENVINO0: Intel Arc Graphics",
    "OPENVINO1: Intel Arc A770",
    "OPENVINO1: Intel Arc Graphics\nOPENVINO2: Intel Iris Graphics",
    "OPENVINO1: Intel CPU",
])
def test_openvino_rejects_unverified_native_device(tmp_path, monkeypatch, devices):
    profile = stock._profile("gemma-notebook-arc-ov-4096")
    monkeypatch.setattr(smoke, "_sha256_file", lambda _p: (1, profile["runtime"]["executable_sha256"]))
    paths = {"model:" + profile["route_settings"]["model_filename"]: str(tmp_path / "model.gguf")}
    factory = smoke.SelectedStockLlamaServerCommandFactory(lambda _: OPTIONS, lambda *_: devices)
    with pytest.raises(smoke.ManagedStockSmokeError, match="openvino_device_unverified"):
        factory(profile, paths, Path("llama-server.exe"), 1234, "model-id")


def test_smoke_never_reports_success_when_job_cleanup_is_unconfirmed(tmp_path, monkeypatch):
    from local_ai_hub import paired_preprocessing_exclusive as exclusive

    profile = stock._profile("gemma-notebook-arc-ov-4096")
    exe = tmp_path / "llama-server.exe"
    model = tmp_path / profile["route_settings"]["model_filename"]
    paths = {"runtime:llama-server.exe": str(exe), "model:" + model.name: str(model)}
    monkeypatch.setattr(smoke, "_sha256_file", lambda _p: (1, profile["runtime"]["executable_sha256"]))
    monkeypatch.setattr(smoke, "_verify_stage", lambda _stage: (profile, paths, "c" * 64, "model-id"))
    monkeypatch.setattr(exclusive, "_stop_job", lambda _process: False)
    runner = smoke.NativeStockPackSmoke(exe, smoke.SelectedStockLlamaServerCommandFactory(lambda _: OPTIONS, lambda *_: NATIVE_DEVICES),
        popen_factory=lambda *a, **k: SimpleNamespace(_local_ai_job_handle=object(), poll=lambda: None),
        health_probe=lambda *_: True, identity_probe=lambda *_: {"model-id"})
    with pytest.raises(smoke.ManagedStockSmokeError, match="incomplete"):
        runner(SimpleNamespace(profile_id=profile["profile_id"], manifest_sha256="b" * 64), 5)
