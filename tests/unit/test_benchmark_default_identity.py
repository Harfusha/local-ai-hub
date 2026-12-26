import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.router import ModelRouter


@pytest.mark.parametrize("primary", [None, "", " invalid ", "bad\x00identity", 123])
def test_default_benchmark_uses_valid_foreground_identity(tmp_path, primary):
    config = {"models": {"primary": primary, "fast_code": "configured-model"}}
    runner = HardwareBenchmarkRunner(tmp_path / "unused.json", config=config)
    assert runner._default_model() == ModelRouter(config).model_for_role("fast_code") == "configured-model"


def test_default_benchmark_does_not_invent_identity(tmp_path):
    runner = HardwareBenchmarkRunner(tmp_path / "unused.json", config={"models": {"primary": " invalid "}})
    assert runner._default_model() == ""
