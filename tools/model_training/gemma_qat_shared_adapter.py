"""Dispatch the dedicated Gemma Q4_0-aware worker through shared training."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Mapping

from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from .artifact_identity import read_pinned_json, sha256_file
from .epoch_checkpoint import base_snapshot_digest
from .export_nomic_q5 import MODEL_STORE, _within
from .pipeline_export import export_preprocessing_sft_rows

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_REVISION = re.compile(r"[0-9a-f]{40}\Z")


def verify_gemma_receipt(receipt, *, output, approved_sha256, base_sha256, base_revision, data_class, settings,
                         teacher_evidence=None):
    """Verify the persisted research result before reporting a completed job."""
    if (not isinstance(receipt, Mapping) or receipt.get("schema") != "gemma_q4_0_qat_training.v1"
            or receipt.get("qualified") is not False or receipt.get("activated") is not False
            or receipt.get("holdout_used_for_training") is not False
            or not isinstance(receipt.get("identity"), Mapping)
            or receipt["identity"].get("approved_sha256") != approved_sha256
            or receipt["identity"].get("base_sha256") != base_sha256
            or receipt["identity"].get("base_revision") != base_revision
            or receipt["identity"].get("data_class") != data_class
            or receipt["identity"].get("base_model") != "google/gemma-4-E2B-it"
            or any(receipt["identity"].get(key) != value for key, value in settings.items())):
        raise ValueError("Gemma QAT receipt identity mismatch")
    from .teacher_evidence_identity import validate_teacher_evidence_identity

    actual = validate_teacher_evidence_identity(receipt["identity"].get("teacher_evidence_identity"), data_class)
    if actual != validate_teacher_evidence_identity(teacher_evidence, data_class):
        raise ValueError("Gemma teacher evidence differs from reviewed job")
    output = Path(output)
    persisted = json.loads((output / "result" / "training_receipt.json").read_text(encoding="utf-8"))
    if persisted != receipt:
        raise ValueError("persisted Gemma QAT receipt differs")
    adapter = output / "result" / "adapter"
    for name, key in (("qat_adapter.safetensors", "adapter_sha256"), ("qat_config.json", "adapter_config_sha256")):
        if sha256_file(adapter / name) != receipt.get(key):
            raise ValueError("Gemma QAT adapter differs from receipt")


def register_gemma_qat(orchestrator, *, base, base_sha256, base_revision, approved, approved_sha256,
                       output, settings, data_class, admit, model_store=MODEL_STORE,
                       resume_from=None, checkpoint_sha256=None, train=None, teacher_quality=None):
    """Return a sealed recipe for an explicitly admitted QAT research job."""
    if not callable(admit) or data_class not in ("synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("explicit admission and data class required")
    if (not isinstance(base_sha256, str) or not _SHA.fullmatch(base_sha256)
            or not isinstance(approved_sha256, str) or not _SHA.fullmatch(approved_sha256)
            or not isinstance(base_revision, str) or not _REVISION.fullmatch(base_revision)):
        raise ValueError("exact base and approved manifest identities required")
    teacher_quality = deepcopy(teacher_quality)
    base, output = (_within(Path(path), model_store) for path in (base, output))
    approved = Path(approved).resolve(strict=True)
    if output.is_relative_to(base) or base.is_relative_to(output):
        raise ValueError("base and output must be separate")
    required = {"rank", "alpha", "epochs", "learning_rate", "accumulation", "max_length", "seed"}
    if not isinstance(settings, Mapping) or set(settings) != required:
        raise ValueError("exact QAT settings required")
    settings = dict(settings)
    for key, low, high in (("rank", 1, 256), ("epochs", 1, 20), ("accumulation", 1, 128),
                           ("max_length", 16, 32768), ("seed", 0, 2**32 - 1)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError(f"invalid QAT setting {key}")
    for key, high in (("alpha", 1024), ("learning_rate", 1)):
        value = settings[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= high:
            raise ValueError(f"invalid QAT setting {key}")
    resume = None
    if resume_from is not None or checkpoint_sha256 is not None:
        if resume_from is None or not isinstance(checkpoint_sha256, str) or not _SHA.fullmatch(checkpoint_sha256):
            raise ValueError("resume requires a pinned checkpoint")
        directory = Path(resume_from)
        if (directory.absolute() != directory.resolve() or directory.parent != output / ".checkpoints"
                or not directory.is_dir() or (directory / "checkpoint.json").is_symlink()
                or sha256_file(directory / "checkpoint.json") != checkpoint_sha256):
            raise ValueError("resume checkpoint identity mismatch")
        resume = {"path": str(directory), "sha256": checkpoint_sha256}

    def validate():
        try:
            manifest = read_pinned_json(approved, approved_sha256)
        except ValueError as exc:
            raise ValueError("approved manifest identity changed or invalid") from exc
        validate_pipeline_manifest(manifest, task_type="preprocessing")
        if data_class == "operator-reviewed-local":
            from .shared_training_service import _require_teacher_quality

            _require_teacher_quality({"training": {"data_class": data_class, "teacher_quality": teacher_quality}}, manifest)
        rows = export_preprocessing_sft_rows(manifest)
        if data_class == "operator-reviewed-local":
            for row in manifest["examples"]:
                provenance = row["sample"].get("provenance", {})
                source = provenance.get("source", "")
                if (provenance.get("synthetic") is True or provenance.get("evidence_class") == "synthetic-fixture"
                        or isinstance(source, str) and source.casefold().startswith("synthetic")):
                    raise ValueError("synthetic data cannot be operator-reviewed")
        if resume is not None:
            metadata = Path(resume["path"]) / "checkpoint.json"
            if metadata.is_symlink() or sha256_file(metadata) != resume["sha256"]:
                raise ValueError("resume checkpoint identity changed")
        return manifest["sha256"], {name: len(split) for name, split in rows.items()}

    manifest_digest, counts = validate()
    from .teacher_evidence_identity import teacher_evidence_identity

    teacher_evidence = teacher_evidence_identity(teacher_quality, data_class)
    recipe = {"trainer": "gemma_qat:" + hashlib.sha256(json.dumps(
        [str(base), base_sha256, base_revision, str(approved), approved_sha256, str(output),
         settings, data_class, resume, teacher_evidence], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
        "task_type": "preprocessing_sft", "target": "gemma4_e2b_qat_q4",
        "base": str(base), "base_sha256": base_sha256, "base_revision": base_revision,
        "approved": str(approved), "approved_sha256": approved_sha256, "pipeline_sha256": manifest_digest,
        "output": str(output), "settings": settings, "data_class": data_class, "resume": resume,
        "split_counts": counts, "teacher_evidence_identity": teacher_evidence}

    def run(job):
        if job.get("recipe") != recipe or job.get("manifest_sha256") != approved_sha256:
            raise ValueError("Gemma QAT job identity mismatch")
        if validate() != (manifest_digest, counts):
            raise ValueError("Gemma QAT dataset identity changed")
        if admit(deepcopy(recipe)) is not True:
            raise RuntimeError("Gemma QAT resource admission denied")
        if base_snapshot_digest(base) != base_sha256:
            raise ValueError("Gemma base snapshot identity mismatch")
        worker = train
        if worker is None:
            from .train_gemma_qat import train_gemma_qat
            worker = train_gemma_qat
        receipt = worker(base=base, base_sha256=base_sha256, base_revision=base_revision,
                         approved=approved, approved_sha256=approved_sha256, output=output,
                         **settings, data_class=data_class, admitted=lambda _: admit(deepcopy(recipe)) is True,
                         resume_from=Path(resume["path"]) if resume else None, model_store=model_store,
                         **({"teacher_quality": deepcopy(teacher_quality)} if data_class == "operator-reviewed-local" else {}))
        verify_gemma_receipt(receipt, output=output, approved_sha256=approved_sha256,
                             base_sha256=base_sha256, base_revision=base_revision, data_class=data_class,
                             settings=settings, teacher_evidence=teacher_evidence)
        return {"training_receipt": dict(receipt), "qualification": "not_performed", "activation": "not_performed"}

    orchestrator.register(recipe["trainer"], run)
    return deepcopy(recipe)
