"""Offline-only Nomic v2 MoE contrastive trainer.

Weights and training outputs stay in the canonical model store. The callback
does not download models, publish artifacts, or activate a trained candidate.
CUDA requires an explicit admission checker supplied by the owning scheduler.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Callable, Mapping

from tools.model_training.train_nomic_v2_moe import validate_disjoint_partitions
from local_ai_hub.nomic_contract import validate_nomic_embedding_dim

_MODEL_ID = "nomic-ai/nomic-embed-text-v2-moe"
_REVISION = re.compile(r"[0-9a-f]{40}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_NOMIC_PREFIXES = {"query": "search_query: ", "document": "search_document: "}


def _require_device_admission(device: str, checker: Callable[[], bool] | None) -> None:
    if device == "cuda" and checker is None:
        raise ValueError("CUDA Nomic training needs an explicit owner admission checker")
    if device == "cuda" and checker() is not True:
        raise RuntimeError("CUDA Nomic training admission was not granted")


def _training_triplet(row: Mapping[str, Any]) -> dict[str, str]:
    """Apply the same Nomic retrieval contract in training and evaluation."""
    return {"anchor": _NOMIC_PREFIXES["query"] + row["query"],
            "positive": _NOMIC_PREFIXES["document"] + row["positive"],
            "negative": _NOMIC_PREFIXES["document"] + row["negative"]}


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _prepare_partial_run(directory: Path, identity: dict[str, Any]) -> None:
    """Preserve unidentified runs and refuse resume when any input identity changed."""
    identity_path = directory / "training_identity.json"
    if (directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction())
            or identity_path.is_symlink()):
        raise ValueError("linked Nomic training identity is not allowed")
    if directory.exists():
        if not identity_path.is_file():
            raise FileExistsError("unidentified incomplete Nomic output must be preserved for review")
        if json.loads(identity_path.read_text(encoding="utf-8")) != identity:
            raise FileExistsError("incomplete Nomic run is bound to different inputs")
        return
    directory.mkdir(parents=True, exist_ok=False)
    with identity_path.open("x", encoding="utf-8") as stream:
        json.dump(identity, stream, sort_keys=True, allow_nan=False)
        stream.write("\n")


def _load_inputs(run_manifest_path: Path, dataset_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    try:
        manifest_raw = run_manifest_path.read_bytes()
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read Nomic run manifest: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != "nomic_v2_moe_training_manifest.v1":
        raise ValueError("run manifest must target Nomic v2 MoE contrastive training")
    manifest_body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    try:
        canonical_manifest = json.dumps(
            manifest_body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("Nomic run manifest is not canonical JSON") from exc
    manifest_seal = manifest.get("manifest_sha256")
    if not isinstance(manifest_seal, str) or not _SHA256.fullmatch(manifest_seal):
        raise ValueError("Nomic run manifest needs an exact internal SHA-256 seal")
    if hashlib.sha256(canonical_manifest).hexdigest() != manifest_seal:
        raise ValueError("Nomic run manifest seal is invalid")
    if manifest.get("base_model") != _MODEL_ID:
        raise ValueError("trainer only accepts the exact Nomic Embed Text v2 MoE base")
    if manifest.get("task_prefixes") != _NOMIC_PREFIXES:
        raise ValueError("Nomic run manifest must declare the exact retrieval prefixes")
    revision = manifest.get("base_model_revision")
    if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
        raise ValueError("Nomic training needs an exact 40-character base revision")
    expected = manifest.get("dataset_input")
    if not isinstance(expected, dict) or not isinstance(expected.get("sha256"), str) or not _SHA256.fullmatch(expected["sha256"]):
        raise ValueError("Nomic run manifest needs exact dataset SHA-256 provenance")
    if type(expected.get("row_count")) is not int or expected["row_count"] <= 0:
        raise ValueError("Nomic run manifest needs positive dataset row_count")
    rows: list[dict[str, Any]] = []
    dataset_digest = hashlib.sha256()
    try:
        with dataset_path.open("rb") as stream:
            for line_number, line in enumerate(stream, 1):
                dataset_digest.update(line)
                if not line.strip():
                    continue
                row = json.loads(line.decode("utf-8"))
                if not isinstance(row, dict):
                    raise ValueError(f"dataset line {line_number} must be an object")
                rows.append(row)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot parse Nomic dataset: {exc}") from exc
    if dataset_digest.hexdigest() != expected["sha256"]:
        raise ValueError("Nomic dataset bytes do not match run manifest")
    if len(rows) != expected["row_count"]:
        raise ValueError("Nomic dataset row count does not match run manifest")
    validation = validate_disjoint_partitions(rows)
    declared = manifest.get("dataset_validation")
    if (not isinstance(declared, dict) or declared.get("valid") is not True
            or declared.get("disjoint_checks_passed") is not True
            or declared.get("counts") != validation["counts"]):
        raise ValueError("Nomic run manifest lacks matching passing partition validation")
    return manifest, validation["rows_by_split"], hashlib.sha256(manifest_raw).hexdigest()


def _evaluate_triplets(model: Any, rows: list[dict[str, Any]], dimensions: list[int], batch_size: int) -> dict[str, Any]:
    """Score explicit positive vs hard-negative triplets at each Matryoshka dimension."""
    if not rows or not dimensions or type(batch_size) is not int or batch_size < 1:
        raise ValueError("triplet evaluation needs rows and target dimensions")
    if any(type(dimension) is not int or dimension < 1 for dimension in dimensions):
        raise ValueError("triplet evaluation dimensions must be positive integers")
    max_dimension = max(dimensions)
    results: dict[str, Any] = {}
    totals = {dimension: {"wins": 0, "ties": 0, "margin": 0.0} for dimension in dimensions}
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        texts = [text for row in batch for text in _training_triplet(row).values()]
        vectors = model.encode(texts, batch_size=batch_size * 3, normalize_embeddings=False,
                               show_progress_bar=False, convert_to_numpy=True, truncate_dim=max_dimension)
        try:
            vector_count = len(vectors)
        except TypeError as exc:
            raise ValueError("encoder returned embeddings without a batch dimension") from exc
        if vector_count != len(texts):
            raise ValueError(f"encoder returned {vector_count} vectors for {len(texts)} texts")
        norms: list[dict[int, float]] = []
        for vector_index, vector in enumerate(vectors):
            try:
                vector_width = len(vector)
            except TypeError as exc:
                raise ValueError(f"embedding {vector_index} has no vector dimension") from exc
            if vector_width != max_dimension:
                raise ValueError(
                    f"embedding {vector_index} has {vector_width} dimensions; exactly {max_dimension} required"
                )
            numeric: list[float] = []
            for component_index in range(max_dimension):
                try:
                    component = float(vector[component_index])
                except (TypeError, ValueError, IndexError) as exc:
                    raise ValueError(f"embedding {vector_index} contains an invalid component") from exc
                if not math.isfinite(component):
                    raise ValueError(f"embedding {vector_index} contains a non-finite component")
                numeric.append(component)
            vector_norms: dict[int, float] = {}
            for dimension in dimensions:
                norm_squared = math.fsum(numeric[index] * numeric[index] for index in range(dimension))
                if not math.isfinite(norm_squared) or norm_squared <= 0.0:
                    raise ValueError(f"embedding {vector_index} has zero or invalid norm at dimension {dimension}")
                vector_norms[dimension] = math.sqrt(norm_squared)
            norms.append(vector_norms)
        for offset in range(len(batch)):
            query, positive, negative = vectors[offset * 3:offset * 3 + 3]
            for dimension in dimensions:
                query_index = offset * 3
                positive_index = query_index + 1
                negative_index = query_index + 2

                def cosine(left: Any, right: Any, left_index: int, right_index: int) -> float:
                    dot = math.fsum(float(left[index]) * float(right[index]) for index in range(dimension))
                    value = dot / (norms[left_index][dimension] * norms[right_index][dimension])
                    if not math.isfinite(value):
                        raise ValueError("triplet evaluator produced a non-finite cosine score")
                    return value

                positive_score = cosine(query, positive, query_index, positive_index)
                negative_score = cosine(query, negative, query_index, negative_index)
                totals[dimension]["wins"] += positive_score > negative_score
                totals[dimension]["ties"] += positive_score == negative_score
                totals[dimension]["margin"] += positive_score - negative_score
    for dimension, values in totals.items():
        results[str(dimension)] = {
            "triplet_accuracy": values["wins"] / len(rows),
            "tie_count": values["ties"],
            "mean_positive_negative_margin": values["margin"] / len(rows),
            "triplet_count": len(rows),
        }
    try:
        json.dumps(results, allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("triplet evaluator produced invalid JSON metrics") from exc
    return results


def _tree_fingerprint(root: Path, *, exclude: str | None = None) -> tuple[str, int]:
    outer = hashlib.sha256()
    file_count = 0
    for path in sorted(item for item in root.rglob("*") if item.is_file() and item.relative_to(root).as_posix() != exclude):
        rel = path.relative_to(root).as_posix().encode("utf-8")
        file_digest = _digest(path)
        outer.update(len(rel).to_bytes(4, "big"))
        outer.update(rel)
        outer.update(bytes.fromhex(file_digest))
        file_count += 1
    if not file_count:
        raise ValueError("trainer produced no model files")
    return outer.hexdigest(), file_count


_CHECKPOINT_DIGEST = "checkpoint.sha256"


def _checkpoint_digest(path: Path) -> str:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("linked Nomic checkpoints are not allowed")
    for item in path.rglob("*"):
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
            raise ValueError("linked Nomic checkpoint entries are not allowed")
    return _tree_fingerprint(path, exclude=_CHECKPOINT_DIGEST)[0]


def _verify_checkpoint(path: Path) -> None:
    marker = path / _CHECKPOINT_DIGEST
    if (marker.is_symlink() or (hasattr(marker, "is_junction") and marker.is_junction())
            or not marker.is_file() or marker.stat().st_size > 65
            or marker.read_text(encoding="ascii").strip() != _checkpoint_digest(path)):
        raise ValueError("Nomic checkpoint fingerprint mismatch")


def _epoch_save_callback(callback: Callable[[Path, int], None] | None, base: type) -> Any:
    """Bridge the trainer's completed checkpoint saves to the shared job."""
    class EpochSaveCallback(base):
        def on_save(self, args, state, control, **kwargs):
            epoch = state.epoch
            step = state.global_step
            if (not isinstance(epoch, (int, float)) or isinstance(epoch, bool)
                    or not 1 <= epoch < float("inf") or int(epoch) != epoch
                    or type(step) is not int or step < 1):
                raise ValueError("Nomic checkpoint must be saved at a complete epoch")
            path = Path(args.output_dir) / f"checkpoint-{step}"
            if not path.is_dir() or path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ValueError("Nomic checkpoint directory is missing or linked")
            digest = _checkpoint_digest(path)
            with (path / _CHECKPOINT_DIGEST).open("x", encoding="ascii") as marker:
                marker.write(digest)
            if callback is not None:
                callback(path, int(epoch))
            return control

    return EpochSaveCallback()


def make_local_nomic_trainer(
    *,
    snapshot_root: str | Path = "C:/AI/models/huggingface/hub/models--nomic-ai--nomic-embed-text-v2-moe/snapshots",
    output_root: str | Path = "C:/AI/models/local-ai-hub/trained/nomic-v2-moe",
    model_store_root: str | Path = "C:/AI/models",
    device: str = "cpu",
    gpu_admission_check: Callable[[], bool] | None = None,
) -> Callable[..., Mapping[str, Any]]:
    """Create orchestrator callback bound to one local model store and device.

    Keep CUDA unavailable by default. A CUDA callback requires an external
    positive admission check before any model load or trainer allocation.
    """
    store = Path(model_store_root).resolve()
    snapshots = Path(snapshot_root).resolve()
    outputs = Path(output_root).resolve()
    if not _inside(snapshots, store) or not _inside(outputs, store):
        raise ValueError("Nomic model and training output paths must stay under canonical model store")
    if device not in {"cpu", "cuda"}:
        raise ValueError("Nomic trainer device must be explicitly cpu or cuda")
    if device == "cuda" and gpu_admission_check is None:
        raise ValueError("CUDA Nomic training needs an explicit owner admission checker")

    def train(run_manifest_path: str | Path, *, dataset_path: str | Path,
              approved_manifest_path: str | Path | None = None,
              teacher_quality: Mapping[str, Any] | None = None,
              allow_model_download: bool = False,
              epoch_callback: Callable[[Path, int], None] | None = None,
              resume_checkpoint: Path | None = None) -> Mapping[str, Any]:
        if allow_model_download is not False:
            raise ValueError("Nomic trainer refuses all model downloads")

        manifest_path = Path(run_manifest_path).resolve()
        dataset = Path(dataset_path).resolve()
        manifest, splits, manifest_sha = _load_inputs(manifest_path, dataset)
        label_counts: dict[str, int] = {}
        for rows in splits.values():
            for row in rows:
                source = row["label_source"]
                if source == "synthetic_verified":
                    raise ValueError("synthetic fixtures cannot enter real Nomic training")
                label_counts[source] = label_counts.get(source, 0) + 1
        from .pipeline_nomic_export import validate_nomic_training_approval

        approved_path = validate_nomic_training_approval(manifest, approved_manifest_path)
        # Native entry points must enforce the same gate as shared dispatch.
        # Revalidate the source after reading it, binding review to the exact
        # approved pipeline manifest before any model access.
        from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
        from .shared_training_service import _require_teacher_quality

        approved = json.loads(approved_path.read_text(encoding="utf-8"))
        validate_pipeline_manifest(approved, task_type="embedding")
        if approved["sha256"] != manifest.get("approved_pipeline_sha256"):
            raise ValueError("Nomic approved pipeline identity changed")
        _require_teacher_quality({"training": {"data_class": manifest.get("data_class"),
                                               "teacher_quality": teacher_quality}},
                                 approved, task="embedding")
        from .teacher_evidence_identity import teacher_evidence_identity

        evidence_identity = teacher_evidence_identity(teacher_quality, manifest.get("data_class"))
        revision = manifest["base_model_revision"]
        model_path = snapshots / revision
        if not _inside(model_path, store) or not model_path.is_dir():
            raise FileNotFoundError(f"pinned local Nomic snapshot unavailable: {revision}")
        if model_path.name != revision:
            raise ValueError("local Nomic snapshot directory must match pinned base revision")

        _require_device_admission(device, gpu_admission_check)

        try:
            import torch
            from datasets import Dataset
            from sentence_transformers import SentenceTransformer, SentenceTransformerTrainer, SentenceTransformerTrainingArguments
            from sentence_transformers.sentence_transformer.losses import MatryoshkaLoss, MultipleNegativesRankingLoss
            from sentence_transformers.sentence_transformer.training_args import BatchSamplers
        except ImportError as exc:
            raise RuntimeError("local Nomic training needs installed torch, datasets, and sentence-transformers") from exc
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA admission passed but CUDA runtime is unavailable")

        hyper = manifest.get("hyperparameters")
        loss_spec = manifest.get("loss")
        dimensions = manifest.get("matryoshka_dims")
        if (not isinstance(hyper, dict) or not isinstance(loss_spec, dict)
                or not isinstance(dimensions, list) or not dimensions
                or loss_spec.get("type") != "matryoshka_infonce_hard_negatives"):
            raise ValueError("Nomic manifest lacks supported contrastive training settings")
        if (type(hyper.get("epochs")) is not int or hyper["epochs"] < 1
                or type(hyper.get("batch_size")) is not int or hyper["batch_size"] < 1
                or type(hyper.get("seed")) is not int or hyper["seed"] < 0
                or not isinstance(loss_spec.get("temperature"), (int, float))
                or isinstance(loss_spec.get("temperature"), bool)
                or not 0 < float(loss_spec["temperature"]) < float("inf")):
            raise ValueError("Nomic manifest has invalid trainer hyperparameters")
        if any(type(dimension) is not int for dimension in dimensions):
            raise ValueError("Nomic Matryoshka dimensions must be integers")
        dimensions = sorted({validate_nomic_embedding_dim(dimension) for dimension in dimensions})
        if manifest.get("deploy_dimension") not in dimensions:
            raise ValueError("Nomic deployment dimension must be present in Matryoshka dimensions")
        base_model_hash, base_model_files = _tree_fingerprint(model_path)
        run_id = hashlib.sha256((manifest_sha + manifest["dataset_input"]["sha256"]).encode()).hexdigest()
        outputs.mkdir(parents=True, exist_ok=True)
        run_dir = outputs / run_id
        partial_dir = outputs / f".{run_id}.incomplete"
        if run_dir.exists():
            receipt_path = run_dir / "training_receipt.json"
            if not receipt_path.is_file():
                raise FileExistsError("Nomic output exists without a valid completion receipt")
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if (receipt.get("run_manifest_sha256") != manifest_sha
                    or receipt.get("dataset_sha256") != manifest["dataset_input"]["sha256"]
                    or receipt.get("base_snapshot_tree_sha256") != base_model_hash or receipt.get("device") != device):
                raise FileExistsError("existing Nomic output belongs to different inputs or device")
            final_model = run_dir / "final_model"
            if _tree_fingerprint(final_model)[0] != receipt.get("model_tree_sha256"):
                raise ValueError("completed Nomic model fingerprint no longer matches its receipt")
            return receipt
        identity = {"schema": "nomic-training-identity-v2", "run_manifest_sha256": manifest_sha,
                    "dataset_sha256": manifest["dataset_input"]["sha256"], "base_model_revision": revision,
                    "base_snapshot_tree_sha256": base_model_hash, "device": device, "seed": hyper.get("seed")}
        _prepare_partial_run(partial_dir, identity)
        checkpoints = sorted(path for path in partial_dir.glob("checkpoint-*") if path.is_dir())
        if any(path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) for path in checkpoints):
            raise ValueError("linked Nomic checkpoints are not allowed")
        for path in checkpoints:
            _verify_checkpoint(path)
        if resume_checkpoint is not None:
            latest = max(checkpoints, key=lambda path: int(path.name.removeprefix("checkpoint-")), default=None)
            if latest is None or resume_checkpoint.resolve() != latest.resolve():
                raise ValueError("recorded Nomic checkpoint does not match latest checkpoint")

        model = SentenceTransformer(str(model_path), revision=revision, trust_remote_code=True,
                                    local_files_only=True, device=device, truncate_dim=768)
        model.max_seq_length = 512
        train_rows = splits["train"]
        validation_rows = splits["validation"]
        holdout_rows = splits["holdout"]
        dimensions = sorted({int(dimension) for dimension in dimensions})
        baseline_validation = _evaluate_triplets(model, validation_rows, dimensions, int(hyper["batch_size"]))
        baseline_holdout = _evaluate_triplets(model, holdout_rows, dimensions, int(hyper["batch_size"]))
        train_dataset = Dataset.from_list([_training_triplet(row) for row in train_rows])
        validation_dataset = Dataset.from_list([_training_triplet(row) for row in validation_rows])
        base_loss = MultipleNegativesRankingLoss(model, scale=1.0 / float(loss_spec["temperature"]))
        loss = MatryoshkaLoss(model, base_loss, matryoshka_dims=dimensions)
        args = SentenceTransformerTrainingArguments(
            output_dir=str(partial_dir),
            num_train_epochs=int(hyper["epochs"]),
            per_device_train_batch_size=int(hyper["batch_size"]),
            per_device_eval_batch_size=max(1, min(int(hyper["batch_size"]), 16)),
            learning_rate=float(hyper["learning_rate"]),
            seed=int(hyper["seed"]),
            data_seed=int(hyper["seed"]),
            use_cpu=device == "cpu",
            batch_sampler=BatchSamplers.NO_DUPLICATES,
            report_to=[],
            eval_strategy="epoch",
            save_strategy="epoch",
            save_total_limit=2,
            logging_strategy="epoch",
            dataloader_num_workers=0,
            remove_unused_columns=False,
        )
        from transformers import TrainerCallback
        callbacks = [_epoch_save_callback(epoch_callback, TrainerCallback)]
        trainer = SentenceTransformerTrainer(
            callbacks=callbacks,
            model=model,
            args=args,
            train_dataset=train_dataset,
            eval_dataset=validation_dataset,
            loss=loss,
        )
        trainer.train(resume_from_checkpoint=True if checkpoints else None)
        candidate_validation = _evaluate_triplets(model, validation_rows, dimensions, int(hyper["batch_size"]))
        candidate_holdout = _evaluate_triplets(model, holdout_rows, dimensions, int(hyper["batch_size"]))
        model.save_pretrained(str(partial_dir / "final_model"))
        model_hash, model_files = _tree_fingerprint(partial_dir / "final_model")
        receipt = {
            "task_type": "embedding_nomic_contrastive",
            "data_class": manifest.get("data_class"),
            "teacher_evidence_identity": evidence_identity,
            "run_manifest_sha256": manifest_sha,
            "dataset_sha256": manifest["dataset_input"]["sha256"],
            "base_model": _MODEL_ID,
            "base_model_revision": revision,
            "base_snapshot_tree_sha256": base_model_hash,
            "base_snapshot_file_count": base_model_files,
            "device": device,
            "counts": {split: len(splits[split]) for split in ("train", "validation", "holdout")},
            "label_source_counts": dict(sorted(label_counts.items())),
            "baseline_validation": baseline_validation,
            "candidate_validation": candidate_validation,
            "baseline_holdout": baseline_holdout,
            "candidate_holdout": candidate_holdout,
            "model_tree_sha256": model_hash,
            "model_file_count": model_files,
            "deploy_dimension": manifest.get("deploy_dimension"),
            "activated": False,
        }
        (partial_dir / "training_receipt.json").write_text(
            json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        if run_dir.exists():
            raise FileExistsError("Nomic output was created concurrently; preserved incomplete run")
        os.replace(partial_dir, run_dir)
        return receipt

    return train
