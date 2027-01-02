import tomllib
from pathlib import Path

from local_ai_hub.model_tiers import (
    MAX_FALLBACK_MODEL_ID,
    MAX_MODEL_ID,
    MAX_MODEL_REVISION,
    MAX_MODEL_SHA256,
    MAX_TIER,
    max_model_route_ready,
    max_tier_config_error,
)
from local_ai_hub.config import ConfigError, load_config
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.pipeline import LocalAgentPipeline
from local_ai_hub.router import ModelRouter, foreground_route_role


def _qualified_config(tmp_path: Path) -> dict:
    store = tmp_path / "models"
    store.mkdir()
    model_path = store / "NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf"
    model_path.write_bytes(b"provider preflight owns artifact verification")
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    executable = runtime_root / "magnitude.exe"
    executable.write_bytes(b"runtime fixture")
    installation = runtime_root / "installation.json"
    installation.write_text("{}", encoding="utf-8")
    return {
        "hardware": {"profile": "low"},
        "models": {"heavy_code": MAX_FALLBACK_MODEL_ID, "max": MAX_MODEL_ID},
        "routing": {"max_tier_enabled": True, "heavy_min_score": 1,
                    "review_heavy_min_score": 1, "max_min_score": 2,
                    "complex_terms": ["security", "migration"]},
        "magnitude": {
            "enabled": True,
            "model": MAX_MODEL_ID,
            "model_path": str(model_path),
            "revision": MAX_MODEL_REVISION,
            "sha256": MAX_MODEL_SHA256,
            "executable": str(executable),
            "installation": str(installation),
            "model_store": str(store),
            "cache_root": str(tmp_path / "cache"),
            "port": 18080,
            "context_tokens": 131072,
            "vram_cap_bytes": 13 * 1024**3,
            "vram_reserve_mib": 1024,
            "qualification_status": "qualified",
            "qualification_receipt_id": "frozen27-qualified-receipt",
        },
    }


def test_exact_max_role_can_be_selected_before_magnitude_route_is_installed():
    config = {"models": {"max": MAX_MODEL_ID}, "routing": {"max_tier_enabled": True}}

    assert max_tier_config_error(config) is None
    assert not max_model_route_ready(config)
    assert ModelRouter(config).model_for_role("max") == ""


def test_max_is_separate_non_default_model_tier():
    assert MAX_TIER.tier_id == "max"
    assert MAX_TIER.is_default is False
    assert MAX_TIER.hardware_profile is None
    assert MAX_TIER.provider == "magnitude"
    assert ModelRouter({"models": {"heavy_code": MAX_FALLBACK_MODEL_ID}}).model_for_role("max") == ""


def test_shipped_defaults_do_not_register_or_enable_max():
    defaults_path = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "defaults.toml"
    defaults = tomllib.loads(defaults_path.read_text(encoding="utf-8"))

    assert "max" not in defaults.get("models", {})
    assert defaults.get("routing", {}).get("max_tier_enabled", False) is False


def test_max_role_uses_exact_configured_route_without_quality_receipt(tmp_path):
    config = _qualified_config(tmp_path)
    config["magnitude"].pop("qualification_status")
    config["magnitude"].pop("qualification_receipt_id")

    assert max_model_route_ready(config)
    assert max_tier_config_error(config) is None
    assert ModelRouter(config).model_for_role("max") == MAX_MODEL_ID

    config["magnitude"]["sha256"] = "0" * 64
    assert not max_model_route_ready(config)
    assert max_tier_config_error(config) == "models.max requires an exact configured Magnitude route"
    assert ModelRouter(config).model_for_role("max") == ""


def test_max_is_selected_only_for_highest_scored_tasks_and_reports_reason(tmp_path):
    config = _qualified_config(tmp_path)
    router = ModelRouter(config)

    below = router.classify("security", task_type="review")
    assert below["model"] == MAX_FALLBACK_MODEL_ID
    assert below["model_tier"] == "heavy"
    assert below["fallback_used"] is False
    assert "below configured threshold" in below["model_tier_reason"]

    selected = router.classify("security migration", task_type="review")
    assert selected["model"] == MAX_MODEL_ID
    assert selected["model_tier"] == "max"
    assert selected["fallback_used"] is False
    assert "score 2 meets configured threshold 2" in selected["model_tier_reason"]


def test_unavailable_max_keeps_configured_route_without_quality_gate():
    config = {
        "models": {"heavy_code": MAX_FALLBACK_MODEL_ID},
        "routing": {"max_tier_enabled": True, "heavy_min_score": 1,
                    "review_heavy_min_score": 1, "max_min_score": 2,
                    "complex_terms": ["security", "migration"]},
    }
    route = ModelRouter(config).classify("security migration", task_type="review")
    assert route["model"] == MAX_FALLBACK_MODEL_ID
    assert route["model_tier"] == "heavy"
    assert route["fallback_used"] is True
    assert "existing configured route retained" in route["model_tier_reason"]

    config["models"]["heavy_code"] = "unqualified-model"
    route = ModelRouter(config).classify("security migration", task_type="review")
    assert route["model"] == "unqualified-model"
    assert route["model_tier"] == "heavy"
    assert route["fallback_used"] is True
    assert "existing configured route retained" in route["model_tier_reason"]


def test_max_role_identity_is_independent_of_hardware_configuration(tmp_path):
    config = _qualified_config(tmp_path)
    config.pop("hardware")
    assert ModelRouter(config).model_for_role("max") == MAX_MODEL_ID


def test_project_model_role_selection_does_not_require_hardware_tier():
    policy = ModelExecutionPolicy({
        "models": {"max": MAX_MODEL_ID, "fast_code": "fast-model"},
    })
    selected, payload = policy.apply_project_settings(
        MAX_MODEL_ID, {"model": MAX_MODEL_ID}, settings={"model_profile": "max"}, role="max",
    )

    assert selected == MAX_MODEL_ID
    assert payload["model"] == MAX_MODEL_ID


def test_model_override_allows_exact_configured_max_without_quality_receipt(tmp_path):
    config = _qualified_config(tmp_path)
    config["magnitude"]["qualification_status"] = "pending"
    config["magnitude"].pop("qualification_receipt_id")
    router = ModelRouter(config)

    overridden = router.apply_model_override({"model": "heavy"}, MAX_MODEL_ID)
    assert overridden["model"] == MAX_MODEL_ID
    assert overridden["model_tier"] == "max"


def test_qualified_max_route_survives_worker_selection_and_override(tmp_path):
    config = _qualified_config(tmp_path)
    router = ModelRouter(config)
    route = router.classify("security migration", task_type="review")
    overridden = router.apply_model_override(route, MAX_MODEL_ID)

    assert overridden["model_tier"] == "max"
    assert "Explicit OpenCode model selection" in overridden["model_tier_reason"]
    assert foreground_route_role(overridden) == "max"
    assert LocalAgentPipeline._select_worker_model(
        overridden, "quality", 100, 100, "fast-model", MAX_FALLBACK_MODEL_ID,
        MAX_FALLBACK_MODEL_ID, MAX_FALLBACK_MODEL_ID,
    ) == MAX_MODEL_ID


def test_unqualified_max_fallback_survives_worker_selection():
    config = {
        "models": {"heavy_code": MAX_FALLBACK_MODEL_ID},
        "routing": {"max_tier_enabled": True, "heavy_min_score": 1,
                    "review_heavy_min_score": 1, "max_min_score": 2,
                    "complex_terms": ["security", "migration"]},
    }
    route = ModelRouter(config).classify("security migration", task_type="review")
    assert route["fallback_used"] is True
    assert foreground_route_role(route) == "heavy_code"
    assert LocalAgentPipeline._select_worker_model(
        route, "quality", 100, 100, "fast-model", MAX_FALLBACK_MODEL_ID,
        MAX_FALLBACK_MODEL_ID, MAX_FALLBACK_MODEL_ID,
    ) == MAX_FALLBACK_MODEL_ID


def test_high_and_max_hardware_profiles_can_select_the_magnitude_model_role(tmp_path):
    for profile in ("high", "max"):
        root = tmp_path / profile
        root.mkdir()
        config = _qualified_config(root)
        config["hardware"]["profile"] = profile

        assert max_tier_config_error(config) is None
        assert max_model_route_ready(config)
        assert ModelRouter(config).classify("security migration", task_type="review")["model"] == MAX_MODEL_ID

    high_without_magnitude = {
        "hardware": {"profile": "high"},
        "models": {"heavy_code": MAX_FALLBACK_MODEL_ID},
        "routing": {"max_tier_enabled": True, "heavy_min_score": 1,
                    "review_heavy_min_score": 1, "max_min_score": 2,
                    "complex_terms": ["security", "migration"]},
    }
    selected = ModelRouter(high_without_magnitude).classify("security migration", task_type="review")
    assert selected["model"] == MAX_FALLBACK_MODEL_ID
    assert selected["model_tier"] == "heavy"
    assert selected["fallback_used"] is True


def test_config_schema_rejects_an_alternate_max_quantization(tmp_path):
    config_path = tmp_path / "max.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[models]\nmax = "magnitude:nemochonk-nano-95b-a7b-iq3"\n',
        encoding="utf-8",
    )

    try:
        load_config(config_path, probe_hardware=False)
    except ConfigError as exc:
        assert "selected Magnitude IQ2_XXS identity" in str(exc)
    else:
        raise AssertionError("alternate Max quantization must be rejected by config loading")
