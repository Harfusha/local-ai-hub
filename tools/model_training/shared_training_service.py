"""Composition and sealed-data dispatch for the shared training orchestrator."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Callable

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest

from .artifact_identity import read_pinned_json, sha256_file
from .epoch_checkpoint import base_snapshot_digest
from .export_nomic_q5 import MODEL_STORE, _within
from .manifest import load_run_manifest, validate_dataset_pair
from .orchestrator_adapters import register_classical_decision_trainer, register_nomic_contrastive_trainer
from .pipeline_export import export_preprocessing_sft_rows, validate_preprocessing_data_class
from .train_gemma_qat import register_gemma_qat_trainer

QWEN_TRAINER = "preprocessing_qwen_shared"
GEMMA_TRAINER = "preprocessing_gemma_qat"


def _require_teacher_quality(manifest: dict, approved: dict, *, task: str = "preprocessing") -> dict | None:
    training = manifest["training"]
    if training.get("data_class") != "operator-reviewed-local":
        return
    quality = training.get("teacher_quality")
    keys = {"database_path", "gold_path", "gold_sha256", "policy_path", "policy_sha256",
            "teacher_model", "teacher_revision", "evaluation_sha256", "review_path", "review_sha256"}
    if not isinstance(quality, dict) or set(quality) != keys:
        raise ValueError("reviewed training requires pinned teacher quality evidence")
    for key in ("database_path", "gold_path", "policy_path", "review_path"):
        value = quality[key]
        if not isinstance(value, str) or not Path(value).is_absolute() or Path(value).is_symlink() or not Path(value).is_file():
            raise ValueError("teacher evidence requires absolute existing regular files")
    for key in ("teacher_model", "teacher_revision"):
        if not isinstance(quality[key], str) or not quality[key].strip():
            raise ValueError("exact teacher identity required")
    gold_hash = quality["gold_sha256"]
    if not isinstance(gold_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", gold_hash):
        raise ValueError("invalid pinned teacher gold SHA-256")
    with Path(quality["gold_path"]).open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != gold_hash:
        raise ValueError("teacher gold identity mismatch or size limit exceeded")
    gold = json.loads(raw.decode("utf-8"))
    policy = read_pinned_json(Path(quality["policy_path"]), quality["policy_sha256"])
    if policy.get("data_class") != "operator-reviewed-local" or policy.get("task") != task:
        raise ValueError("reviewed training requires matching teacher policy")
    from .evaluate_teacher_holdout import evaluate_teacher_training_admission

    assessment = evaluate_teacher_training_admission(Path(quality["database_path"]), approved, gold,
        teacher_model=quality["teacher_model"], teacher_revision=quality["teacher_revision"], policy=policy)
    evaluation_bytes = json.dumps(assessment["evaluation"], ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False).encode("utf-8")
    if (assessment["status"] != "review_required" or assessment["data_class"] != "operator-reviewed-local"
            or hashlib.sha256(evaluation_bytes).hexdigest() != quality["evaluation_sha256"]):
        raise ValueError("teacher quality assessment rejected or identity changed")
    from datetime import datetime

    review = read_pinned_json(Path(quality["review_path"]), quality["review_sha256"])
    expected = {"schema": "teacher-training-review-v1", "decision": "approved",
                "task": task, "manifest_sha256": approved["sha256"],
                "gold_sha256": quality["gold_sha256"], "policy_sha256": quality["policy_sha256"],
                "evaluation_sha256": quality["evaluation_sha256"],
                "teacher": {"model": quality["teacher_model"], "revision": quality["teacher_revision"]}}
    if (set(review) != set(expected) | {"reviewer", "reviewed_at"}
            or any(review.get(key) != value for key, value in expected.items())
            or not isinstance(review["reviewer"], str) or not review["reviewer"].strip()
            or not isinstance(review["reviewed_at"], str)):
        raise ValueError("operator teacher review identity mismatch")
    try:
        reviewed_at = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("invalid operator teacher review timestamp") from exc
    if reviewed_at.tzinfo is None:
        raise ValueError("operator teacher review requires timezone")
    from .teacher_evidence_identity import teacher_evidence_identity

    return teacher_evidence_identity(quality, "operator-reviewed-local")


def _verify_teacher_receipt(receipt: dict, data_class: str, quality) -> None:
    from .teacher_evidence_identity import teacher_evidence_identity, validate_teacher_evidence_identity

    expected = teacher_evidence_identity(quality, data_class)
    actual = validate_teacher_evidence_identity(receipt.get("teacher_evidence_identity"), data_class)
    if actual != expected or (data_class == "operator-reviewed-local" and receipt.get("data_class") != data_class):
        raise ValueError("completed teacher evidence identity changed")


def _decision_teacher_preflight(job: dict, approved: dict, role: str, quality: dict | None) -> None:
    from .orchestrator_adapters import _decision_manifest_identity

    if job.get("manifest_sha256") != _decision_manifest_identity(approved, role=role):
        raise ValueError("queued Decision manifest identity changed")
    from .decision_training_admission import decision_training_admission

    decision_training_admission(approved, role, quality)


def _nomic_teacher_preflight(job: dict) -> None:
    from .pipeline_nomic_export import validate_nomic_training_approval

    recipe = job["recipe"]
    manifest = read_pinned_json(Path(recipe["run_manifest_path"]), job["manifest_sha256"])
    if manifest.get("data_class") == "synthetic-fixture":
        return
    if manifest.get("data_class") != "operator-reviewed-local":
        raise ValueError("explicit Nomic data class required")
    approved_path = validate_nomic_training_approval(manifest, recipe.get("approved_manifest_path"))
    approved = json.loads(approved_path.read_text(encoding="utf-8"))
    validate_pipeline_manifest(approved, task_type="embedding")
    if approved["sha256"] != manifest.get("approved_pipeline_sha256"):
        raise ValueError("queued Nomic approved manifest identity changed")
    _require_teacher_quality({"training": {"data_class": "operator-reviewed-local",
                                           "teacher_quality": recipe.get("teacher_quality")}},
                             approved, task="embedding")


def _preprocessing_inputs(manifest_path: Path, approved_path: Path, target: str) -> tuple[dict, str]:
    manifest_path = manifest_path.resolve(strict=True)
    approved_path = approved_path.resolve(strict=True)
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if not isinstance(manifest, dict) or manifest.get("task_type") != "preprocessing_sft":
        raise ValueError("expected preprocessing SFT manifest")
    meta = manifest.get("preprocessing_target")
    expected = {"qwen": ("qwen3.5-4b", "Q4_K_M"), "gemma": ("gemma4-e2b", "QAT-Q4_0")}[target]
    if not isinstance(meta, dict) or (meta.get("model_family"), meta.get("deployment_quantization")) != expected:
        raise ValueError("preprocessing target mismatch")
    approved = read_pinned_json(approved_path, manifest.get("approved_manifest_sha256", ""))
    validate_pipeline_manifest(approved, task_type="preprocessing")
    training = manifest.get("training")
    if not isinstance(training, dict):
        raise ValueError("preprocessing training settings required")
    validate_preprocessing_data_class(approved, training.get("data_class"))
    _require_teacher_quality(manifest, approved)
    rows = export_preprocessing_sft_rows(approved)
    seen = {key: {} for key in ("id", "group_id", "source_sha256")}
    for split, examples in rows.items():
        for example in examples:
            for key, owners in seen.items():
                value = example[key]
                if value in owners and owners[value] != split:
                    raise ValueError(f"{key} leaks across preprocessing splits")
                owners[value] = split
    return {"manifest": manifest, "rows": rows, "manifest_path": manifest_path,
            "approved_path": approved_path, "manifest_bytes": manifest_bytes}, hashlib.sha256(manifest_bytes).hexdigest()


def validate_qwen_shared_job(manifest_path: Path, approved_path: Path, *, model_store: Path = MODEL_STORE) -> dict:
    bound, digest = _preprocessing_inputs(manifest_path, approved_path, "qwen")
    manifest, meta = bound["manifest"], bound["manifest"]["preprocessing_target"]
    config = load_run_manifest(bound["manifest_path"], manifest_bytes=bound["manifest_bytes"])
    training = manifest.get("training", {})
    revision = meta.get("base_model_revision")
    if (manifest.get("backend", "transformers_lora") != "transformers_lora"
            or not isinstance(training, dict) or training.get("epoch_checkpoints") is not True
            or training.get("data_class") not in ("synthetic-fixture", "operator-reviewed-local")
            or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or manifest.get("revision") != revision or meta.get("base_model") != "Qwen/Qwen3.5-4B"
            or not Path(manifest["base_model"]).is_absolute()):
        raise ValueError("Qwen requires pinned revision, data class and epoch checkpoints")
    base = _within(Path(manifest["base_model"]), model_store)
    output = _within(Path(config["output_dir"]), model_store)
    if output.is_relative_to(base) or base_snapshot_digest(base) != meta.get("base_snapshot_sha256"):
        raise ValueError("Qwen base snapshot or output identity mismatch")
    pins = {"manifest": digest}
    for key, split in (("train_file", "train"), ("evaluation_file", "dev")):
        path = Path(config[key])
        expected = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in bound["rows"][split])
        expected_hash = hashlib.sha256(expected.encode("utf-8")).hexdigest()
        if sha256_file(path) != expected_hash:
            raise ValueError(f"{key} differs from approved {split} split")
        pins["train" if split == "train" else "evaluation"] = expected_hash
    validate_dataset_pair(config["train_file"], config["evaluation_file"], task_type="preprocessing_sft",
                          output_schema=config["output_schema"])
    return pins


def validate_gemma_shared_job(manifest_path: Path, approved_path: Path, *, model_store: Path = MODEL_STORE) -> dict:
    """Validate the exact offline Gemma recipe before queueing. Never load a model."""
    from .train_gemma_qat import validate_qat_settings

    bound, digest = _preprocessing_inputs(manifest_path, approved_path, "gemma")
    manifest = bound["manifest"]
    target, training = manifest["preprocessing_target"], manifest.get("training")
    if (target.get("base_model") != "google/gemma-4-E2B-it" or not isinstance(training, dict)
            or not isinstance(manifest.get("base_model"), str)
            or not isinstance(manifest.get("output_dir"), str)
            or not Path(manifest["base_model"]).is_absolute() or not Path(manifest["output_dir"]).is_absolute()):
        raise ValueError("Gemma requires an absolute base/output and selected model identity")
    revision = target.get("base_model_revision")
    if manifest.get("revision") != revision:
        raise ValueError("Gemma base revision mismatch")
    validate_qat_settings(base_revision=revision, rank=training.get("rank"), alpha=training.get("alpha"),
                          epochs=training.get("epochs"), learning_rate=training.get("learning_rate"),
                          accumulation=training.get("gradient_accumulation_steps"),
                          max_length=training.get("max_length"), seed=training.get("seed"),
                          data_class=training.get("data_class"))
    base = _within(Path(manifest["base_model"]), model_store)
    output = _within(Path(manifest["output_dir"]), model_store)
    if output.is_relative_to(base) or base.is_relative_to(output):
        raise ValueError("Gemma output must be separate from base")
    if base_snapshot_digest(base) != target.get("base_snapshot_sha256"):
        raise ValueError("Gemma base snapshot identity mismatch")
    return {"manifest": digest, "base_snapshot_sha256": target["base_snapshot_sha256"]}


def enqueue_shared_preprocessing(orchestrator, job_id: str, *, target: str, manifest: Path,
                                 approved: Path, model_store: Path = MODEL_STORE,
                                 resume_from: Path | None = None) -> dict:
    if target not in ("qwen", "gemma"):
        raise ValueError("unknown preprocessing target")
    if target == "qwen":
        digest = validate_qwen_shared_job(manifest, approved, model_store=model_store)["manifest"]
    else:
        digest = validate_gemma_shared_job(manifest, approved, model_store=model_store)["manifest"]
    recipe = {"trainer": QWEN_TRAINER if target == "qwen" else GEMMA_TRAINER,
              "task_type": "preprocessing_sft", "run_manifest_path": str(manifest.resolve()),
              "approved_manifest_path": str(approved.resolve())}
    if resume_from is not None:
        checkpoint = _within(resume_from, model_store)
        if not checkpoint.is_dir() or checkpoint.parent.name != ".checkpoints":
            raise ValueError("resume requires an existing epoch checkpoint")
        recipe["resume_from"] = str(checkpoint)
    return orchestrator.enqueue(job_id, recipe, digest)


def verify_completed_nomic_job(job: dict, model_store: Path) -> None:
    """Check a completed local Nomic result without loading or training a model."""
    from .nomic_training_runner import _tree_fingerprint
    from .orchestrator_adapters import NOMIC_TRAINING_TASK

    recipe = job["recipe"]
    manifest = read_pinned_json(Path(recipe["run_manifest_path"]), job["manifest_sha256"])
    from .pipeline_nomic_export import validate_nomic_training_approval

    approved = recipe.get("approved_manifest_path")
    if not isinstance(approved, str) or not approved.strip():
        raise ValueError("completed Nomic approval identity unavailable")
    validate_nomic_training_approval(manifest, approved)
    dataset_sha = manifest["dataset_input"]["sha256"]
    if (recipe.get("dataset_sha256") != dataset_sha
            or recipe.get("base_model_revision") != manifest["base_model_revision"]
            or sha256_file(Path(recipe["dataset_path"])) != dataset_sha):
        raise ValueError("completed Nomic input identity changed")
    run_id = hashlib.sha256((job["manifest_sha256"] + dataset_sha).encode()).hexdigest()
    directory = Path(model_store).resolve() / "local-ai-hub" / "trained" / "nomic-v2-moe" / run_id
    if directory.resolve() != directory:
        raise ValueError("linked Nomic output is not allowed")
    receipt_path, model = directory / "training_receipt.json", directory / "final_model"
    if receipt_path.is_symlink() or model.is_symlink():
        raise ValueError("linked Nomic output is not allowed")
    for path in model.rglob("*"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("linked Nomic output is not allowed")
    with receipt_path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Nomic receipt exceeds size limit")
    receipt = json.loads(raw)
    if (not isinstance(receipt, dict) or receipt != job["checkpoint"].get("training_receipt")
            or receipt.get("task_type") != NOMIC_TRAINING_TASK or receipt.get("activated") is not False
            or receipt.get("run_manifest_sha256") != job["manifest_sha256"]
            or receipt.get("dataset_sha256") != dataset_sha
            or receipt.get("base_model_revision") != manifest["base_model_revision"]):
        raise ValueError("completed Nomic receipt identity changed")
    _verify_teacher_receipt(receipt, manifest.get("data_class"), recipe.get("teacher_quality"))
    digest, count = _tree_fingerprint(model)
    if digest != receipt.get("model_tree_sha256") or count != receipt.get("model_file_count"):
        raise ValueError("completed Nomic model fingerprint changed")


def verify_completed_qwen_job(job: dict, model_store: Path) -> None:
    """Revalidate sealed inputs and the persisted adapter before reusing a result."""
    from .artifact_identity import artifact_sha256_map

    recipe, checkpoint = job["recipe"], job["checkpoint"]
    manifest = Path(recipe["run_manifest_path"])
    approved = Path(recipe["approved_manifest_path"])
    pins = validate_qwen_shared_job(manifest, approved, model_store=model_store)
    if pins["manifest"] != job["manifest_sha256"]:
        raise ValueError("completed Qwen manifest identity changed")
    config = read_pinned_json(manifest, pins["manifest"])
    output_path = Path(config["output_dir"]).absolute()
    output = _within(output_path, model_store)
    if output != output_path or (output / "training_run.json").is_symlink():
        raise ValueError("linked Qwen output is not allowed")
    receipt = checkpoint.get("training_receipt")
    if (not isinstance(receipt, dict) or checkpoint.get("qualified") is not False
            or checkpoint.get("activated") is not False
            or checkpoint.get("run_manifest_sha256") != pins["manifest"]
            or receipt.get("schema") != "local-ai-hub-finetune-run-v1"
            or receipt.get("task_type") != "preprocessing_sft"
            or receipt.get("run_manifest_sha256") != pins["manifest"]
            or receipt.get("base_revision") != config.get("revision")
            or receipt.get("resolved_model_revision") not in (None, config.get("revision"))
            or not isinstance(receipt.get("base_model"), str)
            or Path(receipt["base_model"]).resolve() != Path(config["base_model"]).resolve()
            or not isinstance(receipt.get("adapter_path"), str)
            or Path(receipt["adapter_path"]).resolve() != output
            or receipt.get("train_sha256") != pins["train"]
            or receipt.get("evaluation_sha256") != pins["evaluation"]):
        raise ValueError("completed Qwen receipt identity changed")
    training = config["training"]
    receipt_training = receipt.get("training", {})
    if not isinstance(receipt_training, dict):
        raise ValueError("completed Qwen training settings invalid")
    _verify_teacher_receipt({**receipt, "data_class": receipt_training.get("data_class")},
                            training["data_class"], training.get("teacher_quality"))
    with (output / "training_run.json").open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or json.loads(raw) != receipt:
        raise ValueError("persisted Qwen receipt differs")
    adapter_files = artifact_sha256_map(output)
    if (not {"adapter_model.safetensors", "adapter_config.json"} <= set(adapter_files)
            or adapter_files != receipt.get("adapter_sha256")):
        raise ValueError("completed Qwen adapter differs")


class SharedTrainingService:
    """Explicitly composed workers. The operator owns all resource admission."""
    def __init__(self, state_path: Path, *, admit: Callable[[dict], bool],
                 decision_specs: tuple[dict, ...] = (), decision_selection_specs: tuple[dict, ...] = (),
                 decision_teacher_quality: dict | None = None,
                 model_store: Path = MODEL_STORE,
                 nomic_device: str = "cpu"):
        if not callable(admit):
            raise ValueError("resource admission callback required")
        self.admit, self.model_store = admit, model_store
        self.orchestrator = TrainingOrchestrator(ModelPipelineStore(state_path))
        self.decision_outputs = {}
        self._teacher_checks = {}
        quality_by_role = json.loads(json.dumps(decision_teacher_quality or {}, allow_nan=False))
        self._decision_teacher_quality = quality_by_role

        def guard(trainer, check):
            original = self.orchestrator._trainers[trainer]

            def checked(job):
                check(job)
                return original(job)

            self.orchestrator._trainers[trainer] = checked
            self._teacher_checks[trainer] = check

        for spec in decision_specs:
            from .orchestrator_adapters import _decision_manifest_identity

            spec = {**spec, "manifest": json.loads(json.dumps(spec["manifest"], allow_nan=False))}
            role = spec["role"]
            manifest_id = _decision_manifest_identity(spec["manifest"], role=role)
            store_root = Path(self.model_store).expanduser().resolve(strict=True)
            artifact_path = Path(spec["artifact_path"]).expanduser()
            try:
                artifact_path.resolve(strict=False).relative_to(store_root)
            except ValueError:
                artifact_path = store_root / "decision_ml" / "trained" / role / f"{manifest_id}.json"
            spec["artifact_path"] = artifact_path
            spec["model_store_root"] = store_root
            register_classical_decision_trainer(self.orchestrator, **spec, teacher_quality=quality_by_role.get(role))
            approved = spec["manifest"]
            guard(f"decision_classical:{role}", lambda job, a=approved, r=role:
                  _decision_teacher_preflight(job, a, r, quality_by_role.get(r)))
            self.decision_outputs[f"decision_classical:{role}"] = (
                Path(spec["artifact_path"]).resolve(), Path(spec["report_path"]).resolve(),
                _decision_manifest_identity(spec["manifest"], role=role), role)
        if decision_selection_specs:
            from .selected_decision_adapter import _contract, register_selected_decision
            for spec in decision_selection_specs:
                spec = {**spec, "manifest": json.loads(json.dumps(spec["manifest"], allow_nan=False))}
                register_selected_decision(self.orchestrator, **spec, teacher_quality=quality_by_role.get(spec["role"]))
                digest, recipe, _, destination, _ = _contract(**spec, teacher_quality=quality_by_role.get(spec["role"]))
                approved, role = spec["manifest"], spec["role"]
                guard(recipe["trainer"], lambda job, a=approved, r=role:
                      _decision_teacher_preflight(job, a, r, quality_by_role.get(r)))
                self.decision_outputs[recipe["trainer"]] = (
                    destination / "decision.json", destination / "training.json", digest, spec["role"])
        def verify_nomic_result(job, receipt):
            verify_completed_nomic_job({**job, "checkpoint": {"training_receipt": receipt}}, model_store)

        register_nomic_contrastive_trainer(self.orchestrator, device=nomic_device, model_store_root=model_store,
            verify_result=verify_nomic_result,
            gpu_admission_check=lambda: self.admit({"phase": "gpu", "trainer": "embedding_nomic_contrastive"}) is True)
        guard("embedding_nomic_contrastive", _nomic_teacher_preflight)
        register_gemma_qat_trainer(self.orchestrator,
            admitted=lambda identity: self.admit({"phase": "gpu", "trainer": GEMMA_TRAINER, "identity": identity}) is True,
            model_store=model_store)

        def qwen(job):
            recipe = job["recipe"]
            if recipe.get("task_type") != "preprocessing_sft":
                raise ValueError("invalid Qwen job")
            manifest, approved = Path(recipe["run_manifest_path"]), Path(recipe["approved_manifest_path"])
            pins = validate_qwen_shared_job(manifest, approved, model_store=model_store)
            digest = pins["manifest"]
            if digest != job["manifest_sha256"]:
                raise ValueError("queued Qwen manifest changed")
            from .train import train_from_manifest
            from .orchestrator_adapters import epoch_control

            check = lambda: self.admit({"phase": "gpu", "trainer": QWEN_TRAINER, "manifest_sha256": digest}) is True
            saved = job.get("checkpoint") or {}
            resume = saved.get("checkpoint_path") or recipe.get("resume_from")
            receipt = train_from_manifest(manifest, allow_model_download=False, gpu_admission_check=check, input_pins=pins,
                resume_from=Path(resume) if resume else None, approved_manifest_path=approved,
                epoch_callback=epoch_control(job))
            result = {"run_manifest_sha256": digest, "training_receipt": receipt, "qualified": False, "activated": False}
            verify_completed_qwen_job({**job, "checkpoint": result}, model_store)
            return result

        self.orchestrator.register(QWEN_TRAINER, qwen)

    def verify_completed_decision(self, job: dict) -> None:
        trainer = job["recipe"]["trainer"]
        if trainer not in self.decision_outputs:
            raise ValueError("completed Decision output binding unavailable")
        artifact, report, digest, role = self.decision_outputs[trainer]
        checkpoint = job["checkpoint"]
        if (job["manifest_sha256"] != digest or job["recipe"].get("role") != role
                or artifact.resolve() != artifact or report.resolve() != report
                or sha256_file(artifact) != checkpoint.get("artifact_sha256")):
            raise ValueError("completed Decision artifact identity changed")
        receipt = read_pinned_json(report, checkpoint.get("report_sha256", ""))
        _verify_teacher_receipt(receipt, receipt.get("data_class"), self._decision_teacher_quality.get(role))
        if (receipt.get("dataset_manifest_sha256") != digest
                or receipt.get("artifact_sha256") != checkpoint["artifact_sha256"]
                or receipt.get("role") != role or receipt.get("qualification") != "training_only_not_qualified"
                or receipt.get("activation") != "not_performed"):
            raise ValueError("completed Decision report identity changed")

    def run(self, job_id: str) -> dict:
        job = self.orchestrator.store.get_job(job_id)
        if job is not None and job["recipe"].get("trainer") == GEMMA_TRAINER:
            recipe = job["recipe"]
            manifest = read_pinned_json(Path(recipe["run_manifest_path"]), job["manifest_sha256"])
            if manifest.get("training", {}).get("data_class") == "operator-reviewed-local":
                approved_path = recipe.get("approved_manifest_path")
                if not isinstance(approved_path, str) or not approved_path:
                    raise ValueError("reviewed Gemma job requires approved manifest")
                pins = validate_gemma_shared_job(Path(recipe["run_manifest_path"]), Path(approved_path),
                                                 model_store=self.model_store)
                if pins["manifest"] != job["manifest_sha256"]:
                    raise ValueError("queued Gemma manifest changed")
        result = self.orchestrator.run(
            job_id, admit=lambda recipe: self.admit({"phase": "dispatch", "recipe": dict(recipe)}) is True)
        if result.get("reused") is True:
            job = self.orchestrator.store.get_job(job_id)
            from .orchestrator_adapters import NOMIC_TRAINING_TASK

            if job is not None:
                check = self._teacher_checks.get(job["recipe"].get("trainer"))
                if check is not None:
                    check(job)
            if job is not None and job["recipe"].get("kind") in ("decision_classical", "decision_selected"):
                self.verify_completed_decision(job)
            if job is not None and job["recipe"].get("trainer") == NOMIC_TRAINING_TASK:
                verify_completed_nomic_job(job, self.model_store)
            if job is not None and job["recipe"].get("trainer") == QWEN_TRAINER:
                verify_completed_qwen_job(job, self.model_store)
            if job is not None and job["recipe"].get("trainer") == GEMMA_TRAINER:
                from .gemma_qat_shared_adapter import verify_gemma_receipt

                recipe = job["recipe"]
                manifest = read_pinned_json(Path(recipe["run_manifest_path"]), job["manifest_sha256"])
                target, training = manifest["preprocessing_target"], manifest["training"]
                output = _within(Path(manifest["output_dir"]), self.model_store)
                from .teacher_evidence_identity import teacher_evidence_identity

                teacher_evidence = teacher_evidence_identity(training.get("teacher_quality"), training["data_class"])
                verify_gemma_receipt(job["checkpoint"], output=output, teacher_evidence=teacher_evidence,
                    approved_sha256=manifest["approved_manifest_sha256"],
                    base_sha256=target["base_snapshot_sha256"], base_revision=target["base_model_revision"],
                    data_class=training["data_class"],
                    settings={"rank": training["rank"], "alpha": training["alpha"], "epochs": training["epochs"],
                              "learning_rate": training["learning_rate"],
                              "accumulation": training["gradient_accumulation_steps"],
                              "max_length": training["max_length"], "seed": training["seed"]})
        return result
