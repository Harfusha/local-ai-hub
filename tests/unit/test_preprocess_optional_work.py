from pathlib import Path
import tomllib
import pytest

from local_ai_hub.hardware import PROFILE_OVERRIDES
from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin


def test_preprocessing_defaults_do_not_run_a_draft_or_predictive_warmup():
    root = Path(__file__).resolve().parents[2]
    for path in (root / "defaults.toml", root / "src/local_ai_hub/defaults.toml"):
        config = tomllib.loads(path.read_text(encoding="utf-8"))["preprocessing"]
        assert config["draft_model"] == ""
        assert config["task_context_warmup"] is False
    assert all(profile["preprocessing"]["draft_model"] == ""
               for profile in PROFILE_OVERRIDES.values())


def test_draft_requires_explicit_model_and_keeps_refiner_fallback():
    controls = PreprocessControlsMixin()
    controls.config = {"preprocessing": {"model": "primary", "refiner_model": "refiner"}}
    graph = controls._role_graph()
    assert graph.primary_model == "primary"
    assert graph.draft_model is None
    assert graph.fallback_models == ("refiner",)
    controls.config["preprocessing"]["draft_model"] = "draft"
    controls.config["preprocessing"]["cascade_enabled"] = True
    graph = controls._role_graph()
    assert graph.draft_model == "draft"
    assert graph.fallback_models == ("refiner", "draft")


@pytest.mark.parametrize("limit,expected", [(0, ()), (1, ("refiner",)), (2, ("refiner", "draft")),
                                           (True, ()), ("2", ()), (16, ())])
def test_file_card_fallbacks_obey_shared_limit(limit, expected):
    class Controls(PreprocessControlsMixin, PreprocessCardStoreMixin):
        pass

    controls = Controls()
    controls.config = {"preprocessing": {"model": "primary", "draft_model": "draft", "refiner_model": "refiner"},
                       "resilience": {"max_model_fallbacks": limit}}
    assert controls._file_card_dispatch_fallbacks("primary") == expected
    assert controls._file_card_fallbacks("primary") == ("refiner", "draft")
