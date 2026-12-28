"""Exact managed lazy vision aliases cannot inherit separate Ollama capability."""
from pathlib import Path
import tomllib

import pytest
from local_ai_hub import features
from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.operation_contracts import operation_actions

MODEL = "native-vision"


def _config(*, ollama: bool, selected: str, projector: str) -> dict:
    defaults = Path(features.__file__).with_name("defaults.toml")
    cfg = tomllib.loads(defaults.read_text(encoding="utf-8"))
    cfg["models"].update(vision=selected, fast_code="fixture-ollama")
    cfg["features"].update(tasks=True, local_models=True, vision=True)
    cfg["ollama"]["enabled"] = ollama
    native = cfg["llama_cpp"]
    native.pop("managed_model_logical", None)
    native.pop("managed_model_sha256", None)
    model = {"url": "http://127.0.0.1:12438", "served_model": MODEL,
             "context_length": 8192, "model_filename": "fixture.gguf", "model_sha256": "a" * 64}
    if projector in ("filename", "pinned"):
        model["mmproj_filename"] = "projector.gguf"
    if projector in ("digest", "pinned"):
        model["mmproj_sha256"] = "b" * 64
    native.update(mode="on", backend="cuda", lazy_load_models=True,
                  managed_with_ollama=False, allow_cpu_fallback=False,
                  fallback_to_ollama=False, managed_model_logicals=[MODEL],
                  explicit_model_loads=False, models={MODEL: model})
    return cfg


@pytest.mark.parametrize(("ollama", "selected", "projector", "expected"), [
    (False, MODEL, "missing", False),
    (False, MODEL, "pinned", True),
    (True, MODEL, "missing", False),
    (True, MODEL, "filename", False),
    (True, MODEL, "pinned", True),
    (True, "ordinary-ollama", "missing", True),
    (True, "", "missing", True),
])
def test_vision_admission_respects_exact_selected_provider(ollama, selected, projector, expected):
    cfg = _config(ollama=ollama, selected=selected, projector=projector)
    validate_config(cfg)
    snapshot = features.FeatureSet(cfg)
    assert snapshot.vision is expected
    assert snapshot.operation_enabled("local_ai_task", "vision") is expected
    assert ("vision" in operation_actions("local_ai_task", snapshot)) is expected


def test_digest_without_projector_filename_is_invalid_and_not_advertised():
    cfg = _config(ollama=True, selected=MODEL, projector="digest")
    with pytest.raises(ConfigError, match="mmproj_filename"):
        validate_config(cfg)
    assert features.FeatureSet(cfg).vision is False


def test_missing_managed_route_does_not_inherit_ollama_vision():
    # FeatureSet can be constructed before a malformed configuration is rejected.
    cfg = _config(ollama=True, selected=MODEL, projector="pinned")
    cfg["llama_cpp"]["models"].pop(MODEL)
    assert features.FeatureSet(cfg).vision is False
