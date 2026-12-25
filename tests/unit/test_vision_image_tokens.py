"""Explicit vision image-token budget on an actually pinned native route."""
import hashlib

import pytest

from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


VISION = "qwen3.5:9b-nvfp4-vision"
OPTIONS = frozenset({"--cache-type-k", "--cache-type-v", "--flash-attn", "--batch-size", "--ubatch-size"})


def _asset(name):
    return {"model_filename": name, "model_sha256": hashlib.sha256(name.encode()).hexdigest()}


def _config(tmp_path, *, minimum=None):
    image = {**_asset("vision.gguf"), "url": "http://127.0.0.1:12438", "served_model": "vision",
             "mmproj_filename": "projector.gguf", "mmproj_sha256": hashlib.sha256(b"projector.gguf").hexdigest(),
             "context_length": 8192, "gpu_layers": 99, "cache_type_k": "q4_0", "cache_type_v": "q4_0",
             "flash_attention": "on", "batch_size": 128, "ubatch_size": 32}
    if minimum is not None:
        image["image_min_tokens"] = minimum
    return {"local_ai_hub": {"config_schema_version": 1}, "server": {"state_dir": str(tmp_path)},
            "models": {"vision": VISION}, "llama_cpp": {"mode": "on", "backend": "cuda",
                "managed_model_logicals": [VISION, "text"], "models": {VISION: image, "text": {
                    **_asset("text.gguf"), "url": "http://127.0.0.1:12438", "served_model": "text", "context_length": 8192}}}}


def _runtime(config):
    runtime = LlamaCppManagedRuntime(config)
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    for name in ("vision.gguf", "projector.gguf", "text.gguf"):
        (runtime.model_dir / name).write_bytes(name.encode())
    return runtime


def test_exact_vision_preset_changes_only_explicit_image_minimum(tmp_path):
    baseline = _config(tmp_path)
    old = _runtime(baseline)
    old._write_preset(device="CUDA0", supported_options=OPTIONS, require_capabilities=True)
    preset = old.runtime_dir / "hub.models.ini"
    before = preset.read_text(encoding="utf-8")
    route = old._vision_preset_proof["route"]
    updated = _config(tmp_path, minimum=1024)
    validate_config(updated)
    runtime = _runtime(updated)
    runtime._write_preset(device="CUDA0", supported_options=OPTIONS | {"--image-min-tokens"}, require_capabilities=True)
    after = preset.read_text(encoding="utf-8")
    assert after.replace("image-min-tokens = 1024\n", "") == before
    assert after.count("image-min-tokens = 1024") == 1
    assert "image-min-tokens" in after.split("[vision]", 1)[1].split("[text]", 1)[0]
    assert runtime._vision_preset_proof["route"] != route
    assert runtime._vision_preset_proof["preset_sha256"] != old._vision_preset_proof["preset_sha256"]


@pytest.mark.parametrize("minimum", [True, 0, -1, 8192, 8193, "1024", 1.5])
def test_reject_invalid_image_minimum(tmp_path, minimum):
    config = _config(tmp_path, minimum=minimum)
    with pytest.raises(ConfigError, match="image_min_tokens"):
        validate_config(config)
    with pytest.raises(ValueError, match="image_min_tokens"):
        _runtime(config)._write_preset(device="CUDA0", supported_options=OPTIONS | {"--image-min-tokens"}, require_capabilities=True)


@pytest.mark.parametrize("change", ["text", "missing_pin", "missing_projector", "unselected", "other_backend"])
def test_only_selected_pinned_native_vision_may_request_minimum(tmp_path, change):
    config = _config(tmp_path, minimum=1024)
    models = config["llama_cpp"]["models"]
    if change == "text":
        models["text"]["image_min_tokens"] = models[VISION].pop("image_min_tokens")
    elif change == "missing_pin":
        models[VISION].pop("mmproj_sha256")
    elif change == "missing_projector":
        models[VISION].pop("mmproj_filename"); models[VISION].pop("mmproj_sha256")
    elif change == "unselected":
        config["llama_cpp"]["managed_model_logicals"] = ["text"]
    else:
        config["llama_cpp"]["backend"] = "auto"
    with pytest.raises(ConfigError, match="image_min_tokens"):
        validate_config(config)


@pytest.mark.parametrize("supported", [OPTIONS, frozenset()])
def test_runner_must_advertise_image_minimum(tmp_path, supported):
    runtime = _runtime(_config(tmp_path, minimum=1024))
    with pytest.raises(ValueError, match="does not advertise --image-min-tokens"):
        runtime._write_preset(device="CUDA0", supported_options=supported, require_capabilities=True)
    assert not (runtime.runtime_dir / "hub.models.ini").exists()
