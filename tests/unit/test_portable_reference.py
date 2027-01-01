from __future__ import annotations

import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.portable_reference import (
    _canonical,
    _sha256,
    _text_hash,
    main,
    orchestrator_adapter,
    synthetic_manifest,
    train_manifest,
)


def test_synthetic_smoke_is_reproducible_and_returns_exact_manifest(capsys):
    first = train_manifest(synthetic_manifest())
    second = train_manifest(synthetic_manifest())
    assert first["dataset_manifest_sha256"] == second["dataset_manifest_sha256"]
    assert first["output_sha256"] == second["output_sha256"]
    assert first["manifest"]["sha256"] == first["dataset_manifest_sha256"]
    assert len(first["recipe_sha256"]) == 64
    assert first["split_counts"] == {"train": 4, "dev": 2, "test": 2}
    assert first["qualification"] == "not_qualified"
    assert first["runtime_eligible"] is False
    assert first["synthetic_only"] is True
    assert main(["--smoke"]) == 0
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["output_sha256"] == first["output_sha256"]


def test_manifest_rejects_cross_split_near_duplicate_after_rehash():
    manifest = synthetic_manifest()
    altered = dict(manifest)
    rows = [dict(row) for row in manifest["examples"]]
    rows[-1]["query"] = rows[0]["query"] + "!"
    rows[-1]["source_sha256"] = [
        _text_hash(rows[-1][name]) for name in ("query", "positive", "negative")
    ]
    altered["examples"] = rows
    body = {key: value for key, value in altered.items() if key != "sha256"}
    altered["sha256"] = _sha256(_canonical(body))
    with pytest.raises(ValueError, match="duplicate|near-duplicate|source hash"):
        train_manifest(altered)


def test_shared_orchestrator_runs_bound_synthetic_adapter(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    fixture = synthetic_manifest()
    trainer = "portable_reference_embedding_smoke"
    orchestrator = TrainingOrchestrator(store)
    orchestrator.register(trainer, orchestrator_adapter(fixture))
    recipe = {"trainer": trainer, "role": "embedding", "seed": 17}
    orchestrator.enqueue("portable-smoke", recipe, fixture["sha256"])
    receipt = orchestrator.run("portable-smoke", admit=lambda _: True)
    assert receipt["state"] == "complete"
    assert receipt["dataset_manifest_sha256"] == fixture["sha256"]
    assert receipt["qualification"] == "not_qualified"
    assert receipt["runtime_eligible"] is False
    assert receipt["synthetic_only"] is True
    assert store.get_job("portable-smoke")["checkpoint"]["output_sha256"] == receipt["output_sha256"]


def test_exact_manifest_can_be_written_once_and_replayed(tmp_path, capsys):
    manifest_path = tmp_path / "synthetic-manifest.json"
    assert main(["--write-manifest", str(manifest_path)]) == 0
    raw = manifest_path.read_bytes()
    assert main(["--manifest", str(manifest_path)]) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["dataset_manifest_sha256"] == json.loads(raw)["sha256"]
    assert replay["output_sha256"] == train_manifest(json.loads(raw))["output_sha256"]
    with pytest.raises(FileExistsError):
        main(["--write-manifest", str(manifest_path)])


def test_adapter_binds_manifest_and_rejects_real_data_relabeling():
    fixture = synthetic_manifest()
    adapter = orchestrator_adapter(fixture)
    with pytest.raises(ValueError, match="manifest digest differs"):
        adapter({
            "manifest_sha256": "0" * 64,
            "recipe": {"trainer": "portable_reference_embedding_smoke"},
        })

    relabelled = {**fixture, "dataset_kind": "approved_real"}
    body = {key: value for key, value in relabelled.items() if key != "sha256"}
    relabelled["sha256"] = _sha256(_canonical(body))
    with pytest.raises(ValueError, match="synthetic_fixture only"):
        train_manifest(relabelled)
