import pytest

from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.laya_lifecycle import validate_idle_unload_seconds


def _config_with_idle_unload(seconds):
    return {
        "local_ai_hub": {"config_schema_version": 1},
        "laya": {"idle_unload_seconds": seconds},
    }


def test_runtime_preserves_explicit_zero_instead_of_substituting_a_default():
    import local_ai_hub.app  # finish package cross-import before direct submodule import
    from local_ai_hub.app_runtime import _create_laya_lifecycle

    timer = _create_laya_lifecycle({"idle_unload_seconds": 0}, None)
    assert timer.poll_idle_unload() == "disabled"
    assert _create_laya_lifecycle({}, None).idle_unload_seconds == 600
    assert _create_laya_lifecycle({"idle_unload_seconds": 0.5}, None).idle_unload_seconds == 0.5


@pytest.mark.parametrize("seconds", [0, 0.5, 30, 300, 600, 3600, 86400])
def test_operator_config_uses_documented_idle_timer_range(seconds):
    assert validate_idle_unload_seconds(seconds) == seconds
    validate_config(_config_with_idle_unload(seconds))


@pytest.mark.parametrize(
    "seconds",
    [-1, 86401, 10**400, float("nan"), float("inf"), float("-inf"), True, "600"],
)
def test_config_rejects_invalid_idle_unload_values(seconds):
    with pytest.raises(ConfigError, match="laya.idle_unload_seconds"):
        validate_config(_config_with_idle_unload(seconds))
