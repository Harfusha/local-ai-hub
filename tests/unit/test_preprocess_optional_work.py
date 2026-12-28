from pathlib import Path
from types import SimpleNamespace
import tomllib
import pytest

from local_ai_hub import preprocess
from local_ai_hub.hardware import PROFILE_OVERRIDES
from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from local_ai_hub.preprocess_phases import PreprocessPhaseMixin
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin


@pytest.mark.parametrize("background_allowed,foreground_busy", [(False, False), (True, True)])
def test_optional_external_index_defers_when_background_admission_is_closed(
    tmp_path, background_allowed, foreground_busy,
):
    phase = object.__new__(PreprocessPhaseMixin)
    phase.config = {"code_intelligence": {"preprocess_serena": True, "serena_enabled": True}}
    phase.external_tools = SimpleNamespace(enabled=True)
    phase.scheduler = SimpleNamespace(foreground_busy=lambda: foreground_busy)
    phase._scheduler_background_allowed = lambda: background_allowed

    with pytest.raises(preprocess._RetryablePreprocessingError) as deferred:
        phase._step_external_index({"root": str(tmp_path)}, "serena", "modules")

    assert deferred.value.retry_after_seconds == 60.0
    assert deferred.value.error_code == "external_index_background_deferred"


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


@pytest.mark.parametrize("switch,expected", [
    (True, True),
    (False, False),
    ("true", False),
    (1, False),
    (None, False),
])
def test_preprocessing_role_graph_rejects_malformed_fallback_switch(switch, expected):
    controls = PreprocessControlsMixin()
    controls.config = {
        "preprocessing": {"model": "primary", "draft_model": "draft", "refiner_model": "refiner"},
        "resilience": {"model_fallback_enabled": switch},
    }

    graph = controls._role_graph()

    assert graph.fallback_enabled is expected
    assert graph.fallback_models == (("refiner", "draft") if expected else ())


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
