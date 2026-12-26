import pytest

from local_ai_hub.hardware import profile_overrides


@pytest.mark.parametrize(("ram", "vram", "expected"), [
    (8, 4096, "qwen3.5:2b-q4_K_M"),
    (16, 6144, "qwen3.5:4b-q4_K_M"),
    (32, 16384, "qwen3.5:4b-q4_K_M"),
    (16, 3072, ""),
])
def test_low_profile_keeps_bounded_foreground_route_on_capable_gpu(ram, vram, expected):
    profile = profile_overrides("low", {
        "ram": {"total_gb": ram},
        "gpus": [{"vendor": "nvidia", "name": "fixture", "vram_mb": vram}],
    })
    assert profile["models"]["fast_code"] == expected
    assert profile["models"]["reasoning"] == expected
