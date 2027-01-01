"""Task-specific adapters for the shared durable training job orchestrator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from local_ai_hub.training_orchestrator import TrainingOrchestrator, TrainingYield


TrainManifest = Callable[..., Mapping[str, Any]]


def epoch_control(job: Mapping[str, Any]) -> Callable[[Path, int], None] | None:
    writer, status = job.get("checkpoint_writer"), job.get("control_status")
    if not callable(writer) or not callable(status):
        return None

    def checkpoint(path: Path, epoch: int) -> None:
        current = status()
        saved = {"epoch": epoch, "checkpoint_path": str(path.resolve())}
        if current.get("control_request") == "cancel":
            raise TrainingYield(saved)
        writer(saved, expected_revision=current["revision"])
        if current.get("control_request") == "pause":
            raise TrainingYield(saved)

    return checkpoint


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def register_preprocessing_sft_trainer(
    orchestrator: TrainingOrchestrator,
    *,
    train: TrainManifest | None = None,
) -> None:
    """Register Qwen SFT worker; require exact manifest identity and no pulls."""
    native = train is None
    if train is None:
        from .train import train_from_manifest

        train = train_from_manifest

    def run(job: Mapping[str, Any]) -> Mapping[str, Any]:
        recipe = job.get("recipe")
        if not isinstance(recipe, Mapping) or recipe.get("task_type") != "preprocessing_sft":
            raise ValueError("job recipe must declare preprocessing_sft")
        manifest_value = recipe.get("run_manifest_path")
        expected = job.get("manifest_sha256")
        if not isinstance(manifest_value, str) or not manifest_value.strip():
            raise ValueError("job recipe needs an exact run_manifest_path")
        manifest_path = Path(manifest_value).resolve()
        if not manifest_path.is_file() or not isinstance(expected, str):
            raise ValueError("training run manifest identity does not match queued job")
        try:
            raw_manifest = manifest_path.read_bytes()
            if hashlib.sha256(raw_manifest).hexdigest() != expected:
                raise ValueError("training run manifest identity does not match queued job")
            run_manifest = json.loads(raw_manifest.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read preprocessing SFT run manifest: {exc}") from exc
        if not isinstance(run_manifest, dict) or run_manifest.get("task_type") != "preprocessing_sft":
            raise ValueError("run manifest must target preprocessing_sft")
        if run_manifest.get("backend", "transformers_lora") != "transformers_lora":
            raise ValueError("preprocessing SFT requires the transformers_lora backend")
        if _sha256(manifest_path) != expected:
            raise ValueError("training run manifest changed during identity validation")
        options = {}
        if native:
            options["epoch_callback"] = epoch_control(job)
            saved = job.get("checkpoint") or {}
            if saved.get("checkpoint_path"):
                options["resume_from"] = Path(saved["checkpoint_path"])
        receipt = train(manifest_path, allow_model_download=False, **options)
        if not isinstance(receipt, Mapping) or receipt.get("task_type") != "preprocessing_sft":
            raise ValueError("trainer did not return a preprocessing_sft receipt")
        training = run_manifest.get("training") or {}
        data_class = training.get("data_class", run_manifest.get("data_class"))
        if data_class == "operator-reviewed-local":
            from .teacher_evidence_identity import teacher_evidence_identity, validate_teacher_evidence_identity

            actual = validate_teacher_evidence_identity(receipt.get("teacher_evidence_identity"), data_class)
            if actual != teacher_evidence_identity(training.get("teacher_quality"), data_class):
                raise ValueError("Qwen teacher evidence differs from run manifest")
        if _sha256(manifest_path) != expected:
            raise ValueError("training run manifest changed while trainer was running")
        return {
            "run_manifest_path": str(manifest_path),
            "run_manifest_sha256": expected,
            "training_receipt": dict(receipt),
        }

    orchestrator.register("preprocessing_sft_qwen35", run)


def enqueue_preprocessing_sft(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    run_manifest_path: str | Path,
    *,
    recipe: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pin exact run-manifest bytes before enqueue; never author data labels."""
    manifest_path = Path(run_manifest_path).resolve()
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    config = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or config.get("task_type") != "preprocessing_sft":
        raise ValueError("run manifest must target preprocessing_sft")
    job_recipe = dict(recipe or {})
    if job_recipe.get("trainer", "preprocessing_sft_qwen35") != "preprocessing_sft_qwen35":
        raise ValueError("preprocessing SFT jobs require preprocessing_sft_qwen35 trainer")
    job_recipe.update({
        "trainer": "preprocessing_sft_qwen35",
        "task_type": "preprocessing_sft",
        "run_manifest_path": str(manifest_path),
    })
    return orchestrator.enqueue(job_id, job_recipe, _sha256(manifest_path))


def run_preprocessing_sft(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    *,
    admit: Callable[[Mapping[str, Any]], bool],
) -> dict[str, Any]:
    """Run only after caller supplies current hardware/resource admission."""
    if not callable(admit):
        raise ValueError("an explicit resource admission callback is required")
    return orchestrator.run(job_id, admit=admit)


DECISION_CLASSICAL_TRAINER = "decision_classical"


def _decision_trainer_id(role: str) -> str:
    if not isinstance(role, str) or not role.strip():
        raise ValueError("Decision trainer role must be non-empty")
    return f"{DECISION_CLASSICAL_TRAINER}:{role}"


def _decision_job_recipe(role: str, seed: int) -> dict[str, Any]:
    if not isinstance(role, str) or not role.strip():
        raise ValueError("Decision trainer role must be non-empty")
    if type(seed) is not int or seed < 0:
        raise ValueError("Decision trainer seed must be a non-negative integer")
    return {
        "trainer": _decision_trainer_id(role),
        "kind": DECISION_CLASSICAL_TRAINER,
        "role": role,
        "seed": seed,
        "trainer_version": 1,
    }


def _decision_manifest_identity(manifest: Mapping[str, Any], *, role: str) -> str:
    if (not isinstance(manifest, Mapping)
            or type(manifest.get("schema_version")) is not int
            or manifest.get("schema_version") != 1):
        raise ValueError("approved Decision manifest must be a version 1 object")
    if not isinstance(role, str) or not role.strip():
        raise ValueError("Decision manifest role must be non-empty")
    if manifest.get("task_type") != role:
        raise ValueError("Decision manifest task_type must match the selected role")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    try:
        canonical = json.dumps(
            body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("Decision manifest must be canonical JSON") from exc
    digest = hashlib.sha256(canonical).hexdigest()
    if manifest.get("sha256") != digest:
        raise ValueError("Decision manifest SHA-256 seal is invalid")
    return digest


def register_classical_decision_trainer(
    orchestrator: TrainingOrchestrator,
    *,
    manifest: Mapping[str, Any],
    role: str,
    artifact_path: str | Path,
    report_path: str | Path,
    seed: int = 17,
    output_root: str | Path | None = None, teacher_quality=None,
    model_store_root: str | Path | None = None,
) -> None:
    """Register one sealed, role-bound CPU Decision trainer callback."""
    _decision_job_recipe(role, seed)
    _decision_manifest_identity(manifest, role=role)
    from .train_decision_classical import MODEL_STORE_ROOT, orchestrator_adapter

    trainer_id = _decision_trainer_id(role)
    orchestrator.register(trainer_id, orchestrator_adapter(
        manifest,
        role=role,
        artifact_path=artifact_path,
        report_path=report_path,
        seed=seed,
        output_root=output_root,
        trainer_id=trainer_id, teacher_quality=teacher_quality,
        model_store_root=MODEL_STORE_ROOT if model_store_root is None else model_store_root,
    ))


def enqueue_classical_decision(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    manifest: Mapping[str, Any],
    *,
    role: str,
    seed: int = 17,
) -> dict[str, Any]:
    """Queue only a sealed approved manifest; row content stays in the worker closure."""
    digest = _decision_manifest_identity(manifest, role=role)
    recipe = _decision_job_recipe(role, seed)
    return orchestrator.enqueue(job_id, recipe, digest)


def run_classical_decision(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    *,
    admit: Callable[[Mapping[str, Any]], bool],
) -> dict[str, Any]:
    """Run Decision training only after caller supplies current CPU admission."""
    if not callable(admit):
        raise ValueError("an explicit resource admission callback is required")
    return orchestrator.run(job_id, admit=admit)


NOMIC_TRAINING_TASK = "embedding_nomic_contrastive"
NOMIC_TRAINING_SCHEMA = "nomic_v2_moe_training_manifest.v1"


def _load_nomic_manifest(path: str | Path) -> tuple[Path, dict[str, Any], str]:
    manifest_path = Path(path).resolve()
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    try:
        raw = manifest_path.read_bytes()
        value = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read Nomic training manifest: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema") != NOMIC_TRAINING_SCHEMA:
        raise ValueError("run manifest must target Nomic v2 MoE contrastive training")
    base_model = value.get("base_model")
    if not isinstance(base_model, str) or "nomic-embed-text-v2-moe" not in base_model.casefold():
        raise ValueError("Nomic training manifest must identify the Nomic Embed Text v2 MoE base")
    revision = value.get("base_model_revision")
    if not isinstance(revision, str) or len(revision) != 40 or any(ch not in "0123456789abcdef" for ch in revision):
        raise ValueError("Nomic training needs an exact 40-character base_model_revision")
    dataset = value.get("dataset_input")
    dataset_hash = dataset.get("sha256") if isinstance(dataset, dict) else None
    if not isinstance(dataset_hash, str) or len(dataset_hash) != 64 or any(ch not in "0123456789abcdef" for ch in dataset_hash):
        raise ValueError("Nomic training manifest needs exact dataset SHA-256 provenance")
    if type(dataset.get("row_count")) is not int or dataset["row_count"] <= 0:
        raise ValueError("Nomic training manifest needs a positive dataset row_count")
    validation = value.get("dataset_validation")
    counts = validation.get("counts") if isinstance(validation, dict) else None
    if not isinstance(validation, dict) or validation.get("valid") is not True or validation.get("disjoint_checks_passed") is not True:
        raise ValueError("Nomic dataset validation and split-disjointness checks must pass")
    if not isinstance(counts, dict) or any(type(counts.get(split)) is not int or counts[split] <= 0 for split in ("train", "validation", "holdout")):
        raise ValueError("Nomic train, validation, and holdout splits must all be non-empty")
    body = {key: item for key, item in value.items() if key != "manifest_sha256"}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    expected_internal = hashlib.sha256(canonical).hexdigest()
    if value.get("manifest_sha256") != expected_internal:
        raise ValueError("Nomic training manifest seal is invalid")
    return manifest_path, value, hashlib.sha256(raw).hexdigest()


def _validate_nomic_dataset(path: str | Path, manifest: Mapping[str, Any]) -> Path:
    dataset_path = Path(path).expanduser().resolve()
    if not dataset_path.is_file():
        raise FileNotFoundError(dataset_path)
    expected = manifest["dataset_input"]["sha256"]
    if _sha256(dataset_path) != expected:
        raise ValueError("Nomic dataset bytes do not match sealed manifest SHA-256")
    rows = 0
    with dataset_path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                rows += 1
    if rows != manifest["dataset_input"]["row_count"]:
        raise ValueError("Nomic dataset row count does not match sealed manifest")
    return dataset_path


def register_nomic_contrastive_trainer(
    orchestrator: TrainingOrchestrator,
    *,
    train: TrainManifest | None = None,
    device: str = "cpu",
    gpu_admission_check: Callable[[], bool] | None = None,
    verify_result: Callable[[Mapping[str, Any], Mapping[str, Any]], None] | None = None,
    model_store_root: str | Path = "C:/AI/models",
    snapshot_root: str | Path | None = None,
    output_root: str | Path | None = None,
) -> None:
    """Register local Nomic trainer; CUDA needs an explicit admission checker."""
    native = train is None
    if train is None:
        from .nomic_training_runner import make_local_nomic_trainer

        store = Path(model_store_root).resolve()
        train = make_local_nomic_trainer(
            model_store_root=store,
            snapshot_root=snapshot_root or store / "huggingface" / "hub" / "models--nomic-ai--nomic-embed-text-v2-moe" / "snapshots",
            output_root=output_root or store / "local-ai-hub" / "trained" / "nomic-v2-moe",
            device=device,
            gpu_admission_check=gpu_admission_check,
        )
    if not callable(train):
        raise ValueError("an executable Nomic contrastive trainer callback is required")

    def run(job: Mapping[str, Any]) -> Mapping[str, Any]:
        recipe = job.get("recipe")
        if not isinstance(recipe, Mapping) or recipe.get("task_type") != NOMIC_TRAINING_TASK:
            raise ValueError("job recipe must declare embedding_nomic_contrastive")
        manifest_value = recipe.get("run_manifest_path")
        if not isinstance(manifest_value, str) or not manifest_value.strip():
            raise ValueError("job recipe needs an exact run_manifest_path")
        manifest_path = Path(manifest_value).resolve()
        if not manifest_path.is_file() or job.get("manifest_sha256") != _sha256(manifest_path):
            raise ValueError("Nomic training manifest identity does not match queued job")
        manifest_path, manifest, actual_hash = _load_nomic_manifest(manifest_path)
        if actual_hash != job.get("manifest_sha256"):
            raise ValueError("Nomic training manifest identity does not match queued job")
        if recipe.get("dataset_sha256") != manifest["dataset_input"]["sha256"]:
            raise ValueError("Nomic dataset identity does not match queued job recipe")
        if recipe.get("base_model_revision") != manifest["base_model_revision"]:
            raise ValueError("Nomic base revision does not match queued job")
        dataset_value = recipe.get("dataset_path")
        if not isinstance(dataset_value, str) or not dataset_value.strip():
            raise ValueError("Nomic job recipe needs a private local dataset_path")
        dataset_path = _validate_nomic_dataset(dataset_value, manifest)
        options = {}
        approved_value = recipe.get("approved_manifest_path")
        if native and (not isinstance(approved_value, str) or not approved_value.strip()):
            raise ValueError("native Nomic training requires an approved manifest path")
        if approved_value is not None:
            from .pipeline_nomic_export import validate_nomic_training_approval

            if not isinstance(approved_value, str) or not approved_value.strip():
                raise ValueError("invalid approved manifest path")
            approved_path = validate_nomic_training_approval(manifest, approved_value)
            if native:
                options["approved_manifest_path"] = approved_path
        if native:
            options["teacher_quality"] = recipe.get("teacher_quality")
            options["epoch_callback"] = epoch_control(job)
            saved = job.get("checkpoint") or {}
            if saved.get("checkpoint_path"):
                options["resume_checkpoint"] = Path(saved["checkpoint_path"])
        receipt = train(manifest_path, dataset_path=dataset_path, allow_model_download=False, **options)
        if not isinstance(receipt, Mapping) or receipt.get("task_type") != NOMIC_TRAINING_TASK:
            raise ValueError("trainer did not return an embedding_nomic_contrastive receipt")
        if _sha256(manifest_path) != actual_hash:
            raise ValueError("Nomic training manifest changed while trainer was running")
        if verify_result is not None:
            verify_result(job, receipt)
        return {
            "run_manifest_path": str(manifest_path),
            "run_manifest_sha256": actual_hash,
            "dataset_sha256": manifest["dataset_input"]["sha256"],
            "training_receipt": dict(receipt),
        }

    orchestrator.register(NOMIC_TRAINING_TASK, run)


def enqueue_nomic_contrastive(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    run_manifest_path: str | Path,
    *,
    dataset_path: str | Path,
    approved_manifest_path: str | Path | None = None,
    recipe: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue sealed manifest and exact local dataset locator without copying data."""
    manifest_path, manifest, digest = _load_nomic_manifest(run_manifest_path)
    dataset_file = _validate_nomic_dataset(dataset_path, manifest)
    job_recipe = dict(recipe or {})
    if job_recipe.get("trainer", NOMIC_TRAINING_TASK) != NOMIC_TRAINING_TASK:
        raise ValueError("Nomic embedding jobs require embedding_nomic_contrastive trainer")
    job_recipe.update({
        "trainer": NOMIC_TRAINING_TASK,
        "task_type": NOMIC_TRAINING_TASK,
        "run_manifest_path": str(manifest_path),
        "dataset_path": str(dataset_file),
        "dataset_sha256": manifest["dataset_input"]["sha256"],
        "base_model_revision": manifest["base_model_revision"],
    })
    if approved_manifest_path is not None:
        from .pipeline_nomic_export import validate_nomic_training_approval

        approved = validate_nomic_training_approval(manifest, approved_manifest_path)
        job_recipe["approved_manifest_path"] = str(approved)
    elif "approved_manifest_path" in job_recipe:
        raise ValueError("approved manifest path must be supplied explicitly")
    return orchestrator.enqueue(job_id, job_recipe, digest)


def run_nomic_contrastive(
    orchestrator: TrainingOrchestrator,
    job_id: str,
    *,
    admit: Callable[[Mapping[str, Any]], bool],
) -> dict[str, Any]:
    """Dispatch only after current hardware and resource admission succeeds."""
    if not callable(admit):
        raise ValueError("an explicit resource admission callback is required")
    return orchestrator.run(job_id, admit=admit)
