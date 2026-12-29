"""Bulk download defaults and explicit choices on low-capacity Ollama setups."""
import pytest

from local_ai_hub.features import FeatureSet
from tools import setup, windows_setup


@pytest.fixture(params=[("low", 16384), ("high", 4096)], ids=["selected-low", "physical-low"])
def low_config(request, tmp_path):
    profile, vram = request.param
    cfg = {
        "server": {"state_dir": str(tmp_path), "auto_start_ollama": True},
        "hardware": {"profile": profile},
        "_hardware": {
            "profile": profile, "ram": {"total_gb": 32},
            "gpus": [{"vendor": "nvidia", "integrated": False, "vram_mb": vram}],
        },
        "ollama": {"enabled": True},
        "llama_cpp": {"mode": "off", "fallback_to_ollama": True},
        "features": {"tasks": True, "vision": True, "pull_models_during_setup": True},
        "models": {
            "fast_code": "fast:1b", "heavy_code": "heavy:14b", "reasoning": "reason:8b",
            "draft_code": "draft:2b", "vision": "vision:7b",
        },
        "ollama_subagents": {"enabled": False},
    }
    assert FeatureSet(cfg).text_capability_profile == "low"
    return cfg


def windows_selection(cfg, **request):
    choices = {"pull_ollama_models": True, "download_hf_models": False,
               "local_nlp": False, "openvino": False, "laya_runtime": False}
    rows = windows_setup._models(cfg, choices, request)
    return [row["model"] for row in rows if row["source"] == "Ollama" and row["selected"]]


def test_bulk_pull_keeps_only_fast_role(low_config):
    assert setup.configured_ollama_models(low_config) == ["fast:1b"]


def test_windows_bulk_preview_keeps_only_fast_role(low_config):
    assert windows_selection(low_config) == ["fast:1b"]


@pytest.mark.parametrize("role", ["heavy_code", "reasoning", "draft_code", "vision"])
def test_explicit_configured_model_remains_selectable(low_config, role):
    chosen = low_config["models"][role]
    assert windows_selection(low_config, ollama_models=[chosen]) == [chosen]
    assert setup.configured_ollama_models({**low_config, "_setup_ollama_models": [chosen]}) == [chosen]
