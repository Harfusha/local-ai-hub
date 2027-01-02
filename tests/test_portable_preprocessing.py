import pytest

from test_pipeline_export import _example, _seal
from tools.model_training.portable_preprocessing import (
    _label,
    _tokens,
    orchestrator_adapter,
    train_synthetic_preprocessing,
)


def test_synthetic_preprocessing_rejects_invalid_inputs():
    assert _tokens("Source source_2") == {"source": 1, "source_2": 1}
    for source in (None, "x" * 65537):
        with pytest.raises(ValueError):
            _tokens(source)
    for label in ('[]', '{"score": NaN}', None):
        with pytest.raises(ValueError):
            _label(label)
    with pytest.raises((ValueError, KeyError)):
        train_synthetic_preprocessing({"task_type": "preprocessing"})


def test_portable_preprocessing_synthetic_train_eval_is_reproducible():
    manifest = _seal({
        "task_type": "preprocessing",
        "examples": [
            _example("smoke-train-1", "train", "def add_item(items, item): return items + [item]"),
            _example("smoke-train-2", "train", "class ItemStore: pass"),
            _example("smoke-dev", "dev", "def remove_item(items, item): return [x for x in items if x != item]"),
            _example("smoke-test", "test", "class ItemCatalog: pass"),
        ],
    })
    adapter = orchestrator_adapter(manifest)
    job = {
        "manifest_sha256": manifest["sha256"],
        "recipe": {"trainer": "portable_preprocessing_smoke"},
    }

    first = adapter(job)
    second = adapter(job)

    assert first == second
    assert first["output_sha256"] == "a0feda2c5b0a472e283b61507d8d1a4c984cb7ebeedca87655fe300a35eff43d"
    assert first["dataset_manifest_sha256"] == "d34c8a2057b8b1adfe2a65a589faa94bf6bbd7b13ee46c02dfb95de0e242cb1b"
    assert first["metrics"]["dev"]["count"] == 1
    assert first["metrics"]["test"]["count"] == 1
    assert first["qualification"] == "not_assessed"
    assert first["runtime_eligible"] is False
    assert first["synthetic_only"] is True
    with pytest.raises(ValueError, match="manifest digest"):
        adapter({**job, "manifest_sha256": "0" * 64})
