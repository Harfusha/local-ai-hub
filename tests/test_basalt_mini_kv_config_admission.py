"""Experimental MiniCPM cache policy must fail before provider initialization."""

from pathlib import Path
import tomllib

import pytest

from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
from local_ai_hub.basalt_provider import BasaltProviderRouter
from local_ai_hub.basalt_routes import configured_basalt_routes
from local_ai_hub.config import ConfigError, deep_merge, validate_config
from tools.config_migrations import _migrate_v1_single_basalt_route

QWEN = "basalt:qwen4-35b-a3b-stq3"
_MISSING = object()


@pytest.fixture
def defaults():
    import local_ai_hub.config
    return tomllib.loads(Path(local_ai_hub.config.__file__).with_name("defaults.toml").read_text(encoding="utf-8"))


def _config(defaults, *, kv=_MISSING, context=65536, disabled=False, provider_enabled=True):
    mini = {
        "native_profile": MINICPM_PROFILE, "pack": "/synthetic-fixture/mini.basalt",
        "alias": "mini", "executable": "/synthetic-fixture/no-executable",
        "cuda_dll_dir": "/synthetic-fixture/no-cuda", "identity_proof": "/synthetic-fixture/no-proof",
        "context_tokens": context, "enabled": not disabled,
    }
    if kv is not _MISSING:
        mini["kv"] = kv
    qwen = {"pack": "/synthetic-fixture/qwen.basalt", "alias": "qwen",
            "executable": "/synthetic-fixture/no-executable", "context_tokens": 262144, "kv": "nvfp4"}
    defaults["basalt"] = {"enabled": provider_enabled, "python": "/synthetic-fixture/no-executable",
                          "kv": "nvfp4", "models": {MINICPM_MODEL: mini, QWEN: qwen}}
    defaults["routing"]["fast_plain_text_model"] = MINICPM_MODEL
    return defaults


@pytest.mark.parametrize("kv", ["int8", "nvfp4", "q4_0", "q4_1", "fp8", "k8v4", "k8v5", "f32",
                                "FP16", "fp16 ", True, 4, None])
def test_invalid_explicit_enabled_mini_kv_rejected_before_provider(defaults, monkeypatch, kv):
    cfg = _config(defaults, kv=kv)
    routes = configured_basalt_routes(cfg)
    assert set(routes) == {QWEN} and routes[QWEN]["kv"] == "nvfp4"
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *_args, **_kwargs: pytest.fail("must not probe hardware"))
    with pytest.raises(ValueError, match="Invalid experimental MiniCPM route"):
        BasaltProviderRouter.from_config(cfg)
    with pytest.raises(ConfigError, match=r"Experimental MiniCPM Basalt KV must be fp16"):
        validate_config(cfg)


@pytest.mark.parametrize("context", [32768, 65536, 131072])
@pytest.mark.parametrize("kv", ["fp16", _MISSING])
def test_valid_or_default_model_local_fp16_preserves_qwen_and_context(defaults, context, kv):
    cfg = _config(defaults, kv=kv, context=context)
    validate_config(cfg)
    routes = configured_basalt_routes(cfg)
    assert set(routes) == {MINICPM_MODEL, QWEN}
    assert routes[MINICPM_MODEL]["kv"] == "fp16"
    assert routes[MINICPM_MODEL]["context_tokens"] == context
    assert routes[QWEN]["kv"] == "nvfp4" and routes[QWEN]["context_tokens"] == 262144
    assert cfg["basalt"]["kv"] == "nvfp4"  # Common Qwen setting never becomes Mini KV.


@pytest.mark.parametrize("disabled,provider_enabled,expected", [(True, True, {QWEN}), (False, False, set()), (True, False,set())])
def test_disabled_experiments_remain_dormant(defaults, disabled, provider_enabled, expected):
    cfg = _config(defaults, kv="int8", disabled=disabled, provider_enabled=provider_enabled)
    validate_config(cfg)
    assert set(configured_basalt_routes(cfg)) == expected


def test_legacy_migration_common_kv_is_not_newly_rejected_or_promoted(defaults):
    # The existing single-route migration preserves common settings and
    # creates an empty model-local table. It must not be reinterpreted as
    # an explicit unsupported Mini KV, nor silently qualify an old route.
    legacy = f'''[local_ai_hub]\nconfig_schema_version = 1\n[basalt]\nenabled = true\nmodel = "{MINICPM_MODEL}"\nkv = "nvfp4"\n'''
    data = tomllib.loads(legacy)
    migrated = tomllib.loads(_migrate_v1_single_basalt_route(legacy, data, Path("/synthetic-fixture/config.toml")))
    assert migrated["basalt"]["models"] == {MINICPM_MODEL: {}}
    assert migrated["basalt"]["kv"] == "nvfp4"
    cfg = deep_merge(defaults, migrated)
    validate_config(cfg)
    assert configured_basalt_routes(cfg) == {}
