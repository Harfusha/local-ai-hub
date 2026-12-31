"""Reasoning is disabled only for the selected pinned vision route."""
import pytest

from test_vision_image_tokens import OPTIONS, VISION, _config, _runtime


def test_pinned_vision_reasoning_off_is_in_native_preset(tmp_path):
    config = _config(tmp_path, minimum=1024)
    config["llama_cpp"]["models"][VISION]["reasoning"] = "off"
    runtime = _runtime(config)
    runtime._write_preset(device="CUDA0", supported_options=OPTIONS | {"--image-min-tokens", "--reasoning"},
                          require_capabilities=True)
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert "reasoning = off" in preset


def test_reasoning_override_requires_capability_and_pinned_vision(tmp_path):
    config = _config(tmp_path, minimum=1024)
    config["llama_cpp"]["models"][VISION]["reasoning"] = "off"
    runtime = _runtime(config)
    with pytest.raises(ValueError, match="--reasoning"):
        runtime._write_preset(device="CUDA0", supported_options=OPTIONS | {"--image-min-tokens"},
                              require_capabilities=True)
    config["llama_cpp"]["models"][VISION].pop("reasoning")
    config["llama_cpp"]["models"]["text"]["reasoning"] = "off"
    runtime = _runtime(config)
    with pytest.raises(ValueError, match="pinned vision"):
        runtime._write_preset(device="CUDA0", supported_options=OPTIONS | {"--image-min-tokens", "--reasoning"},
                              require_capabilities=True)