import math
from pathlib import Path
import tomllib

import pytest

from local_ai_hub.config import ConfigError, _number, save_runtime_overrides, validate_config


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True])
def test_numeric_limits_reject_nonfinite_and_boolean_values(value):
    with pytest.raises(ConfigError):
        _number({"limit": value}, "limit", minimum=0, maximum=10)


@pytest.mark.parametrize("value", [0, 0.5, 10])
def test_numeric_limits_accept_finite_boundaries(value):
    _number({"limit": value}, "limit", minimum=0, maximum=10)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_invalid_override_preserves_existing_file(tmp_path, value):
    config = tmp_path / "config.toml"
    target = save_runtime_overrides(config, {"work": {"max_seconds": 60}})
    previous = target.read_bytes()
    with pytest.raises(ConfigError, match="finite"):
        save_runtime_overrides(config, {"work": {"max_seconds": value}})
    assert target.read_bytes() == previous


@pytest.mark.parametrize("magnitude", [{"enabled": True}, {"enabled": "true"}, "invalid"])
def test_invalid_magnitude_config_rejected_at_load(magnitude):
    defaults = Path(__file__).resolve().parents[1] / "defaults.toml"
    config = tomllib.loads(defaults.read_text(encoding="utf-8"))
    config["magnitude"] = magnitude
    with pytest.raises(ConfigError, match="Magnitude|magnitude"):
        validate_config(config)


@pytest.mark.parametrize("routing", ["invalid", False, 1, []])
def test_invalid_routing_table_rejected_at_load(routing):
    defaults = Path(__file__).resolve().parents[1] / "defaults.toml"
    config = tomllib.loads(defaults.read_text(encoding="utf-8"))
    config["routing"] = routing
    with pytest.raises(ConfigError, match=r"\[routing\] must be a TOML table"):
        validate_config(config)
