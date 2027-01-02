import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from test_pipeline_export import _example, _seal
from tools.model_training.portable_preprocessing import (
    _label,
    _tokens,
    orchestrator_adapter,
    train_synthetic_preprocessing,
)


def _synthetic_manifest():
    return _seal({
        "task_type": "preprocessing",
        "examples": [
            _example("smoke-train-1", "train", "def add_item(items, item): return items + [item]"),
            _example("smoke-train-2", "train", "class ItemStore: pass"),
            _example("smoke-dev", "dev", "def remove_item(items, item): return [x for x in items if x != item]"),
            _example("smoke-test", "test", "class ItemCatalog: pass"),
        ],
    })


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
    manifest = _synthetic_manifest()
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


def test_portable_preprocessing_cli_runs_and_writes_synthetic_artifact(tmp_path):
    manifest = _synthetic_manifest()
    raw = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    manifest_path = tmp_path / "synthetic-manifest.json"
    output_path = tmp_path / "synthetic-artifact.json"
    manifest_path.write_bytes(raw)

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.model_training.portable_preprocessing",
            "--manifest",
            str(manifest_path),
            "--manifest-file-sha256",
            hashlib.sha256(raw).hexdigest(),
            "--output",
            str(output_path),
        ],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        capture_output=True,
        text=True,
    )

    printed = json.loads(completed.stdout)
    artifact = json.loads(output_path.read_text(encoding="utf-8"))
    expected_fingerprint = "a0feda2c5b0a472e283b61507d8d1a4c984cb7ebeedca87655fe300a35eff43d"
    assert printed["artifact_sha256"] == expected_fingerprint
    assert artifact["artifact_sha256"] == expected_fingerprint
    assert artifact["qualification"] == "not_assessed"
    assert artifact["deployable"] is False
