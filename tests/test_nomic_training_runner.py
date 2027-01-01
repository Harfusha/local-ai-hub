from __future__ import annotations

import hashlib
import json

import pytest

from tools.model_training import nomic_training_runner
from tools.model_training.nomic_training_runner import _evaluate_triplets, make_local_nomic_trainer
from tools.model_training.orchestrator_adapters import NOMIC_TRAINING_TASK, register_nomic_contrastive_trainer
from tools.model_training.train_nomic_v2_moe import _seal_manifest, build_training_manifest, validate_disjoint_partitions


def _dataset(tmp_path):
    rows = []
    for split in ("train", "validation", "holdout"):
        project = f"project-{split}"
        positive = f"positive source for {project}"
        negative = f"negative source for {project}"
        rows.append({
            "triplet_id": f"triplet-{split}",
            "split": split,
            "query": f"query about {project}",
            "positive": positive,
            "negative": negative,
            "group_id": project,
            "negative_group_id": project,
            "project_id": project,
            "query_group_id": f"query-family-{split}",
            "positive_source_sha256": hashlib.sha256(positive.encode()).hexdigest(),
            "negative_source_sha256": hashlib.sha256(negative.encode()).hexdigest(),
            "label_source": "synthetic_verified",
            "label_reference": f"fixture-{split}",
        })
    dataset_path = tmp_path / "approved-triplets.jsonl"
    payload = "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in rows).encode()
    dataset_path.write_bytes(payload)
    validation = validate_disjoint_partitions(rows)
    manifest = build_training_manifest(base_model_revision="a" * 40, epochs=1, batch_size=1)
    manifest["dataset_input"] = {"sha256": hashlib.sha256(payload).hexdigest(), "row_count": len(rows)}
    manifest["dataset_validation"] = {
        "valid": True,
        "counts": validation["counts"],
        "disjoint_checks_passed": True,
    }
    manifest = _seal_manifest(manifest)
    manifest_path = tmp_path / "nomic-run.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path, dataset_path


def test_local_trainer_rejects_downloads_and_synthetic_rows_before_output(tmp_path):
    store = tmp_path / "models"
    snapshots = store / "huggingface" / "hub" / "models--nomic-ai--nomic-embed-text-v2-moe" / "snapshots"
    output = store / "local-ai-hub" / "trained" / "nomic"
    manifest, dataset = _dataset(tmp_path)
    train = make_local_nomic_trainer(snapshot_root=snapshots, output_root=output, model_store_root=store)

    with pytest.raises(ValueError, match="refuses all model downloads"):
        train(manifest, dataset_path=dataset, allow_model_download=True)
    with pytest.raises(ValueError, match="synthetic fixtures cannot enter real Nomic training"):
        train(manifest, dataset_path=dataset, allow_model_download=False)
    assert not output.exists()


def test_local_trainer_rejects_manifest_changes_outside_its_seal(tmp_path):
    store = tmp_path / "models"
    manifest, dataset = _dataset(tmp_path)
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["hyperparameters"]["epochs"] = 2
    manifest.write_text(json.dumps(value), encoding="utf-8")
    train = make_local_nomic_trainer(
        snapshot_root=store / "snapshots", output_root=store / "trained", model_store_root=store,
    )

    with pytest.raises(ValueError, match="manifest seal is invalid"):
        train(manifest, dataset_path=dataset, allow_model_download=False)


def test_device_admission_requires_explicit_true_and_does_not_invoke_for_cpu():
    calls = []
    assert nomic_training_runner._require_device_admission("cpu", lambda: calls.append("cpu")) is None
    assert calls == []

    for denied in (False, None, 1, "true"):
        with pytest.raises(RuntimeError, match="admission was not granted"):
            nomic_training_runner._require_device_admission("cuda", lambda denied=denied: denied)


def test_device_admission_runs_checker_once_and_accepts_explicit_true():
    calls = []
    nomic_training_runner._require_device_admission("cuda", lambda: calls.append("cuda") or True)
    assert calls == ["cuda"]


def test_local_trainer_blocks_cuda_without_owner_admission(tmp_path):
    store = tmp_path / "models"
    with pytest.raises(ValueError, match="explicit owner admission checker"):
        make_local_nomic_trainer(
            snapshot_root=store / "snapshots",
            output_root=store / "trained",
            model_store_root=store,
            device="cuda",
        )


def test_local_trainer_rechecks_dataset_checksum_before_model_load(tmp_path):
    store = tmp_path / "models"
    manifest, dataset = _dataset(tmp_path)
    dataset.write_text(dataset.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    train = make_local_nomic_trainer(
        snapshot_root=store / "snapshots", output_root=store / "trained", model_store_root=store,
    )
    with pytest.raises(ValueError, match="bytes do not match run manifest"):
        train(manifest, dataset_path=dataset, allow_model_download=False)


def test_orchestrator_registers_local_trainer_without_injected_fake(tmp_path):
    class Registry:
        def register(self, task, callback):
            self.task = task
            self.callback = callback

    registry = Registry()
    register_nomic_contrastive_trainer(registry, model_store_root=tmp_path / "models")
    assert registry.task == NOMIC_TRAINING_TASK
    assert callable(registry.callback)


def test_training_prefixes_are_explicit_and_manifest_bound(tmp_path):
    row = {"query": "q", "positive": "p", "negative": "n"}
    assert nomic_training_runner._training_triplet(row) == {
        "anchor": "search_query: q", "positive": "search_document: p", "negative": "search_document: n"
    }
    manifest, dataset = _dataset(tmp_path)
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value.pop("manifest_sha256")
    value["task_prefixes"]["query"] = ""
    manifest.write_text(json.dumps(_seal_manifest(value)), encoding="utf-8")
    with pytest.raises(ValueError, match="exact retrieval prefixes"):
        nomic_training_runner._load_inputs(manifest, dataset)


def test_triplet_eval_reports_accuracy_and_margin_per_dimension():
    class Encoder:
        def encode(self, texts, **_kwargs):
            assert texts == ["search_query: query", "search_document: positive", "search_document: negative"]
            vectors = {
                "search_query: query": [1.0] + [0.0] * 255,
                "search_document: positive": [1.0] + [0.0] * 255,
                "search_document: negative": [0.0, 1.0] + [0.0] * 254,
            }
            return [vectors[text] for text in texts]

    row = {"query": "query", "positive": "positive", "negative": "negative"}
    metrics = _evaluate_triplets(Encoder(), [row], [256], 1)
    assert metrics["256"]["triplet_accuracy"] == 1.0
    assert metrics["256"]["mean_positive_negative_margin"] == pytest.approx(1.0)
    assert metrics["256"]["triplet_count"] == 1
    json.dumps(metrics, allow_nan=False)


def test_triplet_eval_requires_strict_json_serialization(monkeypatch):
    row = {"query": "q", "positive": "p", "negative": "n"}

    class Encoder:
        def encode(self, texts, **_kwargs):
            return [[1.0] + [0.0] * 255 for _ in texts]

    original_dumps = json.dumps
    strict_flag = []

    def strict_dumps(value, **kwargs):
        strict_flag.append(kwargs.get("allow_nan"))
        return original_dumps(value, **kwargs)

    monkeypatch.setattr(nomic_training_runner.json, "dumps", strict_dumps)
    _evaluate_triplets(Encoder(), [row], [256], 1)
    assert strict_flag == [False]


def test_triplet_eval_rejects_bad_vector_count_and_width():
    row = {"query": "q", "positive": "p", "negative": "n"}

    class TooFew:
        def encode(self, *_args, **_kwargs):
            return [[1.0] * 256, [1.0] * 256]

    with pytest.raises(ValueError, match="returned 2 vectors for 3 texts"):
        _evaluate_triplets(TooFew(), [row], [256], 1)

    class TooShort:
        def encode(self, *_args, **_kwargs):
            return [[1.0] * 255 for _ in range(3)]

    with pytest.raises(ValueError, match="255 dimensions; exactly 256 required"):
        _evaluate_triplets(TooShort(), [row], [256], 1)

    class TooLong:
        def encode(self, *_args, **_kwargs):
            return [[1.0] * 257 for _ in range(3)]

    with pytest.raises(ValueError, match="257 dimensions; exactly 256 required"):
        _evaluate_triplets(TooLong(), [row], [256], 1)


def test_triplet_eval_rejects_nonfinite_and_zero_norm_embeddings():
    row = {"query": "q", "positive": "p", "negative": "n"}

    class Nonfinite:
        def encode(self, *_args, **_kwargs):
            return [[float("nan")] + [0.0] * 255, [1.0] * 256, [1.0] * 256]

    with pytest.raises(ValueError, match="non-finite"):
        _evaluate_triplets(Nonfinite(), [row], [256], 1)

    class ZeroNorm:
        def encode(self, *_args, **_kwargs):
            return [[0.0] * 256, [1.0] * 256, [1.0] * 256]

    with pytest.raises(ValueError, match="zero or invalid norm"):
        _evaluate_triplets(ZeroNorm(), [row], [256], 1)


def test_partial_run_binds_base_snapshot_and_device(tmp_path):
    prepare = nomic_training_runner._prepare_partial_run
    directory = tmp_path / "incomplete"
    identity = {"schema": "nomic-training-identity-v2", "base_snapshot_tree_sha256": "a" * 64,
                "device": "cpu", "seed": 42}
    prepare(directory, identity)
    assert json.loads((directory / "training_identity.json").read_text(encoding="utf-8")) == identity
    prepare(directory, identity)
    for change in ({"base_snapshot_tree_sha256": "b" * 64}, {"device": "cuda"}, {"seed": 43}):
        with pytest.raises(FileExistsError, match="different inputs"):
            prepare(directory, {**identity, **change})
    assert json.loads((directory / "training_identity.json").read_text(encoding="utf-8")) == identity


def test_partial_run_preserves_unidentified_output(tmp_path):
    directory = tmp_path / "incomplete"
    directory.mkdir()
    marker = directory / "checkpoint-1"
    marker.mkdir()
    with pytest.raises(FileExistsError, match="preserved"):
        nomic_training_runner._prepare_partial_run(directory, {"device": "cpu"})
    assert marker.is_dir()


def test_input_hashes_bind_the_bytes_parsed(tmp_path, monkeypatch):
    from pathlib import Path

    manifest, dataset = _dataset(tmp_path)
    expected = hashlib.sha256(manifest.read_bytes()).hexdigest()
    original_open = Path.open
    reads = {}

    def counted_open(path, *args, **kwargs):
        if path in (manifest, dataset):
            reads[path] = reads.get(path, 0) + 1
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted_open)
    _, splits, digest = nomic_training_runner._load_inputs(manifest, dataset)
    assert digest == expected
    assert reads == {manifest: 1, dataset: 1}
    assert all(splits[name] for name in ("train", "validation", "holdout"))
